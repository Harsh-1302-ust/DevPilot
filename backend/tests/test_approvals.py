import io
import zipfile

import pytest

from app.modules.agents import repo_tools
from app.modules.approvals import service as approvals


def _propose(user, repo, path="shop/cart.py", old="    return eval(code)", new="    return float(code)",
             run_id=None):
    return repo_tools.propose_edit(
        user["user"]["id"], repo["id"], path, old, new, "Remove eval", agent="developer", run_id=run_id
    )


def _pending(client, user, repo):
    r = client.get("/api/proposals", headers=user["headers"], params={"repo_id": repo["id"], "status": "pending"})
    return r.json()


def test_full_approval_flow(client, user, repo):
    assert "waiting for human approval" in _propose(user, repo)
    proposal = _pending(client, user, repo)[0]
    pid = proposal["id"]
    assert proposal["additions"] == 1 and proposal["deletions"] == 1
    # The list is a lightweight summary; the diff comes from the detail endpoint.
    detail = client.get(f"/api/proposals/{pid}", headers=user["headers"]).json()
    assert "-    return eval(code)" in detail["diff"]

    # Not approved yet: cannot be applied.
    assert client.post(f"/api/proposals/{pid}/apply", headers=user["headers"]).status_code == 409

    assert client.post(f"/api/proposals/{pid}/approve", headers=user["headers"], json={"comment": "ok"}).json()["status"] == "approved"
    assert client.post(f"/api/proposals/{pid}/apply", headers=user["headers"]).json()["status"] == "applied"

    # The working branch has the change; the original file does not.
    branch = client.get(f"/api/repositories/{repo['id']}/branch", headers=user["headers"]).json()
    assert [b["path"] for b in branch] == ["shop/cart.py"]
    assert "float(code)" in approvals.read_working(repo["id"], "shop/cart.py")
    original = client.get(f"/api/repositories/{repo['id']}/files/content", headers=user["headers"],
                          params={"path": "shop/cart.py"}).json()["content"]
    assert "eval(code)" in original

    # Export contains the changed file.
    r = client.get(f"/api/repositories/{repo['id']}/branch/export", headers=user["headers"])
    archive = zipfile.ZipFile(io.BytesIO(r.content))
    assert "float(code)" in archive.read("shop/cart.py").decode()

    # Rollback restores the original on the branch.
    assert client.post(f"/api/proposals/{pid}/rollback", headers=user["headers"]).json()["status"] == "rolled_back"
    assert "eval(code)" in approvals.read_working(repo["id"], "shop/cart.py")
    assert client.get(f"/api/repositories/{repo['id']}/branch", headers=user["headers"]).json() == []

    history = client.get(f"/api/proposals/{pid}", headers=user["headers"]).json()["history"]
    assert [h["action"] for h in history] == ["proposed", "approve", "apply", "rollback"]
    actions = [a["action"] for a in client.get("/api/audit", headers=user["headers"]).json()]
    assert {"proposal.create", "proposal.approve", "proposal.apply", "proposal.rollback"} <= set(actions)


def test_reject_and_illegal_transitions(client, user, repo):
    _propose(user, repo)
    pid = _pending(client, user, repo)[0]["id"]
    assert client.post(f"/api/proposals/{pid}/reject", headers=user["headers"]).json()["status"] == "rejected"
    for action in ("approve", "apply", "rollback"):
        assert client.post(f"/api/proposals/{pid}/{action}", headers=user["headers"]).status_code == 409


def test_other_users_cannot_decide(client, user, repo):
    from tests.conftest import make_user

    _propose(user, repo)
    pid = _pending(client, user, repo)[0]["id"]
    stranger = make_user(client)
    assert client.post(f"/api/proposals/{pid}/approve", headers=stranger["headers"]).status_code == 404


def test_edits_in_one_run_merge_into_one_proposal(client, user, repo):
    _propose(user, repo, run_id="run-1")
    _propose(user, repo, old="applied=[]", new="applied=None", run_id="run-1")
    pending = _pending(client, user, repo)
    assert len(pending) == 1
    detail = client.get(f"/api/proposals/{pending[0]['id']}", headers=user["headers"]).json()
    assert "float(code)" in detail["new_content"] and "applied=None" in detail["new_content"]


def test_conflict_when_the_file_changed_after_the_proposal(client, user, repo):
    _propose(user, repo, run_id="run-a")
    _propose(user, repo, old="applied=[]", new="applied=None", run_id="run-b")
    first, second = sorted(_pending(client, user, repo), key=lambda p: p["created_at"])
    for pid in (first["id"], second["id"]):
        client.post(f"/api/proposals/{pid}/approve", headers=user["headers"])
    assert client.post(f"/api/proposals/{first['id']}/apply", headers=user["headers"]).status_code == 200
    r = client.post(f"/api/proposals/{second['id']}/apply", headers=user["headers"])
    assert r.status_code == 409 and "changed" in r.json()["detail"]


def test_revision_creates_a_new_version(client, user, repo, fakes):
    _propose(user, repo)
    pid = _pending(client, user, repo)[0]["id"]
    fakes.reply = "```python\ndef apply_coupon(total, code):\n    return total\n```"
    r = client.post(f"/api/proposals/{pid}/revise", headers=user["headers"], json={"comment": "Do not use float"})
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "pending" and body["version"] == 2
    detail = client.get(f"/api/proposals/{pid}", headers=user["headers"]).json()
    assert detail["new_content"].startswith("def apply_coupon") and "```" not in detail["new_content"]
    assert [h["action"] for h in detail["history"]] == ["proposed", "request_revision", "revised"]


@pytest.mark.parametrize("path", ["../outside.py", "/etc/passwd", "C:/Windows/x.py", ".env", ".git/config", "a//b.py", ""])
def test_unsafe_paths_are_refused(user, repo, path):
    result = repo_tools.propose_change(user["user"]["id"], repo["id"], path, "x = 1\n", "test")
    assert result.startswith("Proposal rejected")


def test_edit_rules(user, repo):
    owner, rid = user["user"]["id"], repo["id"]
    assert "not found" in repo_tools.propose_edit(owner, rid, "shop/cart.py", "no such text", "x", "r")
    assert "appears" in repo_tools.propose_edit(owner, rid, "shop/cart.py", "total", "sum", "r")
    assert "File not found" in repo_tools.propose_edit(owner, rid, "nope.py", "a", "b", "r")


def test_a_redacted_secret_line_can_still_be_edited(user, repo):
    owner, rid = user["user"]["id"], repo["id"]
    shown = repo_tools.read_file(rid, "shop/auth.py")
    assert "[REDACTED:" in shown and "sk-live-" not in shown

    # Keeping the placeholder would keep the secret, so that is refused.
    kept = repo_tools.propose_edit(owner, rid, "shop/auth.py",
                                   'API_SECRET = "[REDACTED:openai_style_key]"',
                                   'SECRET = "[REDACTED:openai_style_key]"', "rename")
    assert "placeholder" in kept

    result = repo_tools.propose_edit(owner, rid, "shop/auth.py",
                                     'API_SECRET = "[REDACTED:openai_style_key]"',
                                     'API_SECRET = os.environ["API_SECRET"]', "Load from the environment")
    assert "waiting for human approval" in result
    proposal = approvals.list_proposals(owner, rid, "pending")[0]
    detail = approvals.get_proposal(owner, proposal.id)
    assert "sk-live-" not in detail.new_content and 'os.environ["API_SECRET"]' in detail.new_content
    assert proposal.checks == []  # the new content no longer contains a secret


def test_automatic_checks_flag_broken_python_and_secrets(user, repo):
    owner, rid = user["user"]["id"], repo["id"]
    repo_tools.propose_change(owner, rid, "shop/new_module.py", "def broken(:\n", "bad syntax")
    repo_tools.propose_change(owner, rid, "shop/keys.py", 'TOKEN = "ghp_abcdefghijklmnopqrstuvwxyz0123456789"\n', "leak")
    checks = {p.path: p.checks for p in approvals.list_proposals(owner, rid, "pending")}
    assert any("syntax error" in c for c in checks["shop/new_module.py"])
    assert any("secret" in c.lower() for c in checks["shop/keys.py"])


def test_running_tests_needs_confirmation_and_works(client, user, repo):
    rid = repo["id"]
    r = client.post(f"/api/repositories/{rid}/tests/run", headers=user["headers"], json={"source": "original"})
    assert r.status_code == 400

    test_file = "from shop.cart import cart_total\n\n\ndef test_total():\n    assert cart_total([10, 20]) == 30\n"
    repo_tools.propose_change(user["user"]["id"], rid, "tests/test_cart.py", test_file, "cart test", kind="test")
    pid = _pending(client, user, repo)[0]["id"]
    client.post(f"/api/proposals/{pid}/approve", headers=user["headers"])
    client.post(f"/api/proposals/{pid}/apply", headers=user["headers"])

    r = client.post(f"/api/repositories/{rid}/tests/run", headers=user["headers"],
                    json={"source": "working", "confirm": True})
    assert r.status_code == 202
    run = client.get(f"/api/tests/{r.json()['id']}", headers=user["headers"]).json()
    assert run["status"] == "passed" and "1 passed" in run["summary"]

    # The original files have no tests.
    r = client.post(f"/api/repositories/{rid}/tests/run", headers=user["headers"],
                    json={"source": "original", "confirm": True})
    run = client.get(f"/api/tests/{r.json()['id']}", headers=user["headers"]).json()
    assert run["status"] == "error" and run["summary"] == "No tests were found"
