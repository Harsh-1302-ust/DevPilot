import io
import zipfile

from tests.conftest import make_user


def _paths(nodes, prefix=""):
    out = []
    for n in nodes:
        if n["type"] == "file":
            out.append(n["path"])
        else:
            out.extend(_paths(n["children"] or []))
    return out


def test_upload_stores_files_and_skips_secrets(client, user, repo):
    assert repo["file_count"] == 8
    tree = client.get(f"/api/repositories/{repo['id']}/files", headers=user["headers"]).json()
    paths = _paths(tree)
    # The single top-level folder of the ZIP is unwrapped.
    assert "shop/auth.py" in paths
    assert not any(p.startswith("sample-shop/") for p in paths)
    # Secret files are never stored.
    assert ".env" not in paths


def test_file_content_and_missing_file(client, user, repo):
    r = client.get(f"/api/repositories/{repo['id']}/files/content", headers=user["headers"],
                   params={"path": "shop/cart.py"})
    assert r.status_code == 200 and "def cart_total" in r.json()["content"]
    r = client.get(f"/api/repositories/{repo['id']}/files/content", headers=user["headers"],
                   params={"path": "../../etc/passwd"})
    assert r.status_code == 404


def test_other_users_cannot_see_the_repo(client, repo):
    stranger = make_user(client)
    assert client.get(f"/api/repositories/{repo['id']}", headers=stranger["headers"]).status_code == 404
    assert client.delete(f"/api/repositories/{repo['id']}", headers=stranger["headers"]).status_code == 404
    assert client.get("/api/repositories", headers=stranger["headers"]).json() == []


def test_rejects_non_zip_and_zip_slip(client, user):
    r = client.post("/api/repositories/upload", headers=user["headers"], data={"name": "bad"},
                    files={"file": ("x.zip", b"this is not a zip", "application/zip")})
    assert r.status_code == 400

    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as zf:
        zf.writestr("../../evil.py", "print('escaped')")
    r = client.post("/api/repositories/upload", headers=user["headers"], data={"name": "slip"},
                    files={"file": ("x.zip", buffer.getvalue(), "application/zip")})
    assert r.status_code == 400
    assert "Unsafe path" in r.json()["detail"]


def test_github_url_validation(client, user):
    r = client.post("/api/repositories/github", headers=user["headers"],
                    json={"name": "x", "github_url": "https://evil.example.com/a/b", "branch": "main"})
    assert r.status_code == 422


def test_delete_removes_everything(client, user, repo):
    from app.core.database import get_db

    assert client.delete(f"/api/repositories/{repo['id']}", headers=user["headers"]).status_code == 200
    db = get_db()
    assert db["repo_files"].count_documents({"repo_id": repo["id"]}) == 0
    assert db["code_files"].count_documents({"repo_id": repo["id"]}) == 0
    assert client.get(f"/api/repositories/{repo['id']}", headers=user["headers"]).status_code == 404
