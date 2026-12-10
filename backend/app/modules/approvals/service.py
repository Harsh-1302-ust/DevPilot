"""Human-in-the-loop change management.

Agents never modify repository files. They create *proposals*. A person then
approves, rejects or asks for a revision. Only an approved proposal can be
applied, and applying writes to a separate working branch (`branch_files`),
never to the original files (`repo_files`). An applied change can be rolled
back. Every step is appended to the proposal's history and the audit log.

State machine (anything else is refused):

    pending ──approve──> approved ──apply──> applied ──rollback──> rolled_back
       │  ╲
       │   ╲──reject──> rejected
       └──request revision──> revision_requested ──(agent revises)──> pending
"""

import ast
import difflib
import io
import zipfile
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.audit import audit
from app.core.config import settings
from app.core.database import get_db
from app.integrations.groq import client as groq
from app.modules.approvals.schemas import (
    BranchFile,
    ProposalDetail,
    ProposalListItem,
    ProposalResponse,
)
from app.modules.guardrails import detectors
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context
from app.modules.repositories.service import _is_secret_file, get_repo_doc

MAX_PROPOSAL_BYTES = 200_000

_TRANSITIONS = {
    "approve": ({"pending"}, "approved"),
    "reject": ({"pending", "approved"}, "rejected"),
    "request_revision": ({"pending"}, "revision_requested"),
    "apply": ({"approved"}, "applied"),
    "rollback": ({"applied"}, "rolled_back"),
}


def _proposals():
    return get_db()["change_proposals"]


def _branch():
    return get_db()["branch_files"]


def _now() -> datetime:
    return datetime.now(timezone.utc)


# --------------------------------------------------------------------------- #
# reading files: original vs working branch
# --------------------------------------------------------------------------- #
def read_original(repo_id: str, path: str) -> str | None:
    doc = get_db()["repo_files"].find_one({"repo_id": repo_id, "path": path}, {"content": 1, "is_text": 1})
    if not doc or not doc.get("is_text"):
        return None
    return doc.get("content", "")


def read_working(repo_id: str, path: str) -> str | None:
    """File content as it is on the working branch (applied changes over the original)."""
    doc = _branch().find_one({"repo_id": repo_id, "branch": settings.working_branch, "path": path})
    if doc:
        return doc["content"]
    return read_original(repo_id, path)


def pending_draft(repo_id: str, path: str, run_id: str | None) -> dict | None:
    """The pending proposal for this file created earlier in the same agent run, if any."""
    if not run_id:
        return None
    return _proposals().find_one(
        {"repo_id": repo_id, "path": path, "run_id": run_id, "status": "pending"}
    )


def read_draft(repo_id: str, path: str, run_id: str | None) -> str | None:
    """Latest content an agent should build on: its own pending draft, else the working branch."""
    draft = pending_draft(repo_id, path, run_id)
    if draft:
        return draft["new_content"]
    return read_working(repo_id, path)


# --------------------------------------------------------------------------- #
# creating proposals (called by agent tools)
# --------------------------------------------------------------------------- #
def validate_path(path: str) -> str:
    """Normalise and check a repo-relative path. Raises ValueError if unsafe."""
    path = (path or "").strip().replace("\\", "/")
    while path.startswith("./"):
        path = path[2:]
    parts = path.split("/")
    if not path or path.startswith("/") or ":" in path or ".." in parts or "" in parts:
        raise ValueError(f"Invalid path: {path!r}")
    if _is_secret_file(parts[-1]) or ".git" in parts:
        raise ValueError(f"Refusing to write a protected file: {path}")
    return path


def _make_diff(original: str, new: str, path: str) -> tuple[str, int, int]:
    lines = list(
        difflib.unified_diff(
            original.splitlines(), new.splitlines(),
            fromfile=f"a/{path}", tofile=f"b/{path}", lineterm="", n=3,
        )
    )
    additions = sum(1 for ln in lines if ln.startswith("+") and not ln.startswith("+++"))
    deletions = sum(1 for ln in lines if ln.startswith("-") and not ln.startswith("---"))
    return "\n".join(lines), additions, deletions


def _automatic_checks(path: str, content: str) -> list[str]:
    checks: list[str] = []
    if path.endswith(".py"):
        try:
            ast.parse(content)
        except SyntaxError as exc:
            checks.append(f"Python syntax error on line {exc.lineno}: {exc.msg}")
    secrets = detectors.detect_secrets(content)
    if secrets:
        kinds = sorted({s["type"] for s in secrets})
        checks.append("Possible secret in the new content: " + ", ".join(kinds))
    return checks


def create_proposal(owner_id: str, repo_id: str, *, path: str, new_content: str, rationale: str,
                    kind: str = "fix", agent: str = "agent", run_id: str | None = None) -> dict:
    """Store a proposed change. Returns a small summary dict for the agent."""
    path = validate_path(path)
    if len(new_content.encode("utf-8")) > MAX_PROPOSAL_BYTES:
        raise ValueError("Proposed file is too large")
    base = read_working(repo_id, path)
    is_new = base is None
    original = base or ""
    if not is_new and original.strip() == new_content.strip():
        raise ValueError("The proposed content is identical to the current file")

    diff, additions, deletions = _make_diff(original, new_content, path)
    now = _now()

    # One proposal per file per agent run: a second change to the same file
    # updates the pending proposal instead of creating a competing one.
    draft = pending_draft(repo_id, path, run_id) if run_id else None
    if draft:
        _proposals().update_one(
            {"_id": draft["_id"]},
            {
                "$set": {
                    "new_content": new_content, "diff": diff, "additions": additions,
                    "deletions": deletions, "checks": _automatic_checks(path, new_content),
                    "rationale": (draft["rationale"] + "\n" + rationale)[:2000], "updated_at": now,
                },
                "$push": {"history": {"action": "updated", "by": agent, "comment": rationale[:300], "at": now}},
            },
        )
        return {
            "proposal_id": str(draft["_id"]), "path": path, "status": "pending",
            "additions": additions, "deletions": deletions,
            "checks": _automatic_checks(path, new_content),
        }

    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "run_id": run_id,
        "path": path,
        "kind": kind,
        "agent": agent,
        "rationale": rationale[:2000],
        "status": "pending",
        "version": 1,
        "is_new_file": is_new,
        "original_content": original,
        "new_content": new_content,
        "diff": diff,
        "additions": additions,
        "deletions": deletions,
        "checks": _automatic_checks(path, new_content),
        "history": [{"action": "proposed", "by": agent, "comment": rationale[:300], "at": now}],
        "created_at": now,
        "updated_at": now,
    }
    doc["_id"] = _proposals().insert_one(doc).inserted_id
    audit(owner_id, "proposal.create", path, repo_id=repo_id, proposal_id=str(doc["_id"]), agent=agent)
    return {
        "proposal_id": str(doc["_id"]),
        "path": path,
        "status": "pending",
        "additions": additions,
        "deletions": deletions,
        "checks": doc["checks"],
    }


# --------------------------------------------------------------------------- #
# reading proposals
# --------------------------------------------------------------------------- #
def _fields(doc: dict) -> dict:
    return {
        "id": str(doc["_id"]),
        "repo_id": doc["repo_id"],
        "run_id": doc.get("run_id"),
        "path": doc["path"],
        "kind": doc["kind"],
        "agent": doc["agent"],
        "rationale": doc["rationale"],
        "status": doc["status"],
        "version": doc["version"],
        "is_new_file": doc["is_new_file"],
        "additions": doc["additions"],
        "deletions": doc["deletions"],
        "diff": doc["diff"],
        "checks": doc.get("checks", []),
        "history": doc.get("history", []),
        "created_at": doc["created_at"],
        "updated_at": doc["updated_at"],
    }


def _owned(owner_id: str, proposal_id: str) -> dict:
    try:
        oid = ObjectId(proposal_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposal not found")
    doc = _proposals().find_one({"_id": oid, "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Proposal not found")
    return doc


def _list_query(owner_id: str, repo_id: str | None, status_filter: str | None,
                run_id: str | None) -> dict:
    query: dict = {"owner_id": owner_id}
    if repo_id:
        query["repo_id"] = repo_id
    if status_filter:
        query["status"] = status_filter
    if run_id:
        query["run_id"] = run_id
    return query


def list_proposals(owner_id: str, repo_id: str | None = None, status_filter: str | None = None,
                   run_id: str | None = None) -> list[ProposalResponse]:
    """Full proposals (including diff). Used internally by the report and the team."""
    docs = _proposals().find(_list_query(owner_id, repo_id, status_filter, run_id)).sort("created_at", -1).limit(200)
    return [ProposalResponse(**_fields(d)) for d in docs]


def list_proposal_summaries(owner_id: str, repo_id: str | None = None, status_filter: str | None = None,
                            run_id: str | None = None) -> list[ProposalListItem]:
    """Lightweight list for the API: skips diff/history/contents at the database level."""
    projection = {"diff": 0, "history": 0, "new_content": 0, "original_content": 0, "rationale": 0}
    docs = (
        _proposals().find(_list_query(owner_id, repo_id, status_filter, run_id), projection)
        .sort("created_at", -1).limit(200)
    )
    return [
        ProposalListItem(
            id=str(d["_id"]), repo_id=d["repo_id"], run_id=d.get("run_id"), path=d["path"],
            kind=d["kind"], agent=d["agent"], status=d["status"], version=d["version"],
            is_new_file=d["is_new_file"], additions=d["additions"], deletions=d["deletions"],
            checks=d.get("checks", []), created_at=d["created_at"], updated_at=d["updated_at"],
        )
        for d in docs
    ]


def get_proposal(owner_id: str, proposal_id: str) -> ProposalDetail:
    doc = _owned(owner_id, proposal_id)
    return ProposalDetail(
        **_fields(doc), new_content=doc["new_content"], original_content=doc["original_content"]
    )


def pending_count(owner_id: str) -> int:
    return _proposals().count_documents({"owner_id": owner_id, "status": "pending"})


# --------------------------------------------------------------------------- #
# decisions
# --------------------------------------------------------------------------- #
def _transition(owner_id: str, proposal_id: str, action: str, comment: str = "", **extra) -> dict:
    doc = _owned(owner_id, proposal_id)
    allowed_from, new_status = _TRANSITIONS[action]
    if doc["status"] not in allowed_from:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            f"Cannot {action.replace('_', ' ')} a proposal that is '{doc['status']}'",
        )
    now = _now()
    _proposals().update_one(
        {"_id": doc["_id"]},
        {
            "$set": {"status": new_status, "updated_at": now, **extra},
            "$push": {"history": {"action": action, "by": "human", "comment": comment[:500], "at": now}},
        },
    )
    audit(owner_id, f"proposal.{action}", doc["path"], repo_id=doc["repo_id"],
          proposal_id=proposal_id, comment=comment[:300])
    return _owned(owner_id, proposal_id)


def approve(owner_id: str, proposal_id: str, comment: str = "") -> ProposalResponse:
    return ProposalResponse(**_fields(_transition(owner_id, proposal_id, "approve", comment)))


def reject(owner_id: str, proposal_id: str, comment: str = "") -> ProposalResponse:
    return ProposalResponse(**_fields(_transition(owner_id, proposal_id, "reject", comment)))


def request_revision(owner_id: str, proposal_id: str, comment: str) -> ProposalResponse:
    """Send the proposal back with feedback; the developer model writes a new version."""
    groq.require_configured()
    if len(_owned(owner_id, proposal_id)["new_content"]) > 7000:
        # The whole file must fit in one request on the free LLM tier.
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            "This file is too large for an automatic revision. Reject it and run the "
            "agents again with your feedback in the request.",
        )
    doc = _transition(owner_id, proposal_id, "request_revision", comment)
    system, version = get_prompt("revise_change")
    # Rebuild on the file as it is now, in case the working branch moved on.
    current = read_working(doc["repo_id"], doc["path"]) or ""
    doc["original_content"] = current
    prompt = (
        f"FILE: {doc['path']}\n\nHUMAN FEEDBACK:\n{comment}\n\n"
        f"CURRENT FILE:\n{current[:6000]}\n\n"
        f"YOUR PREVIOUS PROPOSAL:\n{doc['new_content'][:6000]}"
    )
    try:
        with trace_context(user_id=owner_id, repo_id=doc["repo_id"], kind="revise_change",
                           prompt_name="revise_change", prompt_version=version):
            revised = groq.generate(prompt, system=system)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(
            status.HTTP_502_BAD_GATEWAY,
            f"Feedback was saved, but the revision could not be generated: {exc}"[:300],
        )
    revised = _strip_code_fence(revised)
    diff, additions, deletions = _make_diff(doc["original_content"], revised, doc["path"])
    now = _now()
    _proposals().update_one(
        {"_id": doc["_id"]},
        {
            "$set": {
                "status": "pending", "new_content": revised, "diff": diff,
                "original_content": doc["original_content"],
                "additions": additions, "deletions": deletions,
                "checks": _automatic_checks(doc["path"], revised),
                "version": doc["version"] + 1, "updated_at": now,
            },
            "$push": {"history": {"action": "revised", "by": "developer_agent",
                                  "comment": f"Version {doc['version'] + 1}", "at": now}},
        },
    )
    audit(owner_id, "proposal.revised", doc["path"], repo_id=doc["repo_id"], proposal_id=proposal_id)
    return ProposalResponse(**_fields(_owned(owner_id, proposal_id)))


def _strip_code_fence(text: str) -> str:
    text = text.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines[1:])
    return text + "\n"


def apply(owner_id: str, proposal_id: str) -> ProposalResponse:
    """Write an approved change to the working branch. The original file is untouched."""
    doc = _owned(owner_id, proposal_id)
    if doc["status"] != "approved":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "Only an approved proposal can be applied. Approve it first.",
        )
    # Conflict check: the file must still look like it did when the change was proposed.
    current = read_working(doc["repo_id"], doc["path"]) or ""
    if current != doc["original_content"]:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This file changed on the working branch after the proposal was made. "
            "Request a revision so the change is rebuilt on the current file.",
        )
    key = {"repo_id": doc["repo_id"], "branch": settings.working_branch, "path": doc["path"]}
    previous = _branch().find_one(key)
    _branch().update_one(
        key,
        {"$set": {**key, "owner_id": owner_id, "content": doc["new_content"],
                  "proposal_id": proposal_id, "applied_at": _now()}},
        upsert=True,
    )
    # Remember what the branch held before, so a rollback restores it exactly.
    updated = _transition(
        owner_id, proposal_id, "apply",
        previous_branch_content=previous["content"] if previous else None,
        previous_branch_proposal=previous.get("proposal_id") if previous else None,
    )
    return ProposalResponse(**_fields(updated))


def rollback(owner_id: str, proposal_id: str) -> ProposalResponse:
    doc = _owned(owner_id, proposal_id)
    if doc["status"] != "applied":
        raise HTTPException(status.HTTP_409_CONFLICT, "Only an applied proposal can be rolled back")
    key = {"repo_id": doc["repo_id"], "branch": settings.working_branch, "path": doc["path"]}
    current = _branch().find_one(key)
    if current and current.get("proposal_id") != proposal_id:
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "A later change was applied to this file. Roll that one back first.",
        )
    if doc.get("previous_branch_content") is not None:
        _branch().update_one(
            key,
            {"$set": {"content": doc["previous_branch_content"],
                      "proposal_id": doc.get("previous_branch_proposal"), "applied_at": _now()}},
        )
    else:
        _branch().delete_one(key)
    return ProposalResponse(**_fields(_transition(owner_id, proposal_id, "rollback")))


# --------------------------------------------------------------------------- #
# working branch
# --------------------------------------------------------------------------- #
def list_branch_files(owner_id: str, repo_id: str) -> list[BranchFile]:
    get_repo_doc(owner_id, repo_id)
    docs = _branch().find({"repo_id": repo_id, "branch": settings.working_branch}).sort("path", 1)
    return [
        BranchFile(path=d["path"], proposal_id=d.get("proposal_id"), applied_at=d["applied_at"],
                   size_bytes=len(d["content"].encode("utf-8")))
        for d in docs
    ]


def working_tree(repo_id: str) -> dict[str, str]:
    """All text files as {path: content}, with working-branch changes applied on top."""
    files: dict[str, str] = {}
    for d in get_db()["repo_files"].find({"repo_id": repo_id, "is_text": True}, {"path": 1, "content": 1}):
        files[d["path"]] = d.get("content", "")
    for d in _branch().find({"repo_id": repo_id, "branch": settings.working_branch}):
        files[d["path"]] = d["content"]
    return files


def original_tree(repo_id: str) -> dict[str, str]:
    return {
        d["path"]: d.get("content", "")
        for d in get_db()["repo_files"].find({"repo_id": repo_id, "is_text": True}, {"path": 1, "content": 1})
    }


def export_working_branch(owner_id: str, repo_id: str) -> bytes:
    """ZIP of the working branch, so approved changes can be taken into a real repository."""
    get_repo_doc(owner_id, repo_id)
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as zf:
        for path, content in sorted(working_tree(repo_id).items()):
            zf.writestr(path, content)
    audit(owner_id, "branch.export", settings.working_branch, repo_id=repo_id)
    return buffer.getvalue()
