"""Repository management.

Storage design (no permanent folder on disk):
- `repositories`: one document per repo (metadata, status, counts).
- `repo_files`: one document per visible file. Text files under MAX_TEXT_BYTES
  keep their content; other files keep metadata only.
- Uploads and GitHub clones are staged in a temporary folder. That folder is
  deleted before the request returns, so it never outlives the request.
- Secret-looking files (.env, private keys, ...) are never stored, so they can
  never be shown in the explorer or parsed.

Every query is scoped by owner_id so users can only see their own repositories.
"""

import io
import os
import shutil
import stat
import subprocess
import tempfile
import zipfile
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.database import get_db
from app.core.logging import logger
from app.modules.repositories.schemas import (
    FileNode,
    GithubRepoCreate,
    RepositoryResponse,
    RepositoryStatus,
    SourceType,
)

# Directories that are noise, huge, or not source code.
IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", "venv", ".venv",
    ".idea", ".vscode", "dist", "build", ".pytest_cache", ".mypy_cache",
}

MAX_TEXT_BYTES = 1_000_000   # text files above this keep metadata only
INSERT_BATCH_SIZE = 500      # insert file documents in chunks
_CLONE_TIMEOUT_SECONDS = 300


# --------------------------------------------------------------------------- #
# collections and small helpers
# --------------------------------------------------------------------------- #
def _repo_collection():
    return get_db()["repositories"]


def _files_collection():
    return get_db()["repo_files"]


def _parse_object_id(repo_id: str) -> ObjectId:
    try:
        return ObjectId(repo_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")


def _force_rmtree(path: str) -> None:
    """Delete a tree even if it contains read-only files.

    Git marks files under .git as read-only on Windows, which makes a plain
    shutil.rmtree fail. We clear the read-only bit and retry on each failure.
    """
    def on_error(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=on_error)


def _is_secret_file(name: str) -> bool:
    """True for files that must never be stored: .env files and key material.

    `.env.example` is allowed because it is meant to be shared.
    """
    if name == ".env" or (name.startswith(".env.") and not name.endswith(".example")):
        return True
    lowered = name.lower()
    return lowered.endswith((".pem", ".key", ".p12", ".pfx")) or lowered in {
        "id_rsa", "id_ed25519", "credentials.json",
    }


def _looks_binary(data: bytes) -> bool:
    # A NUL byte in the first chunk is a strong signal the file is not text.
    return b"\x00" in data[:1024]


def _safe_extract(zip_bytes: bytes, dest: str) -> None:
    """Extract a zip, rejecting any member that would write outside dest (zip slip)."""
    dest_abs = os.path.abspath(dest)
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.namelist():
            target = os.path.abspath(os.path.join(dest, member))
            if target != dest_abs and not target.startswith(dest_abs + os.sep):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST,
                    f"Unsafe path in archive: {member}",
                )
        zf.extractall(dest)


def _reject_zip_slip(zip_bytes: bytes) -> None:
    """Raise 400 immediately if any member would extract outside the repo root.

    This runs in the request (not the background import) so the user gets instant
    feedback on an unsafe archive, matching the old synchronous behaviour.
    """
    root = os.path.abspath("devpilot-repo-root")  # notional extraction root
    with zipfile.ZipFile(io.BytesIO(zip_bytes)) as zf:
        for member in zf.namelist():
            target = os.path.abspath(os.path.join(root, member))
            if target != root and not target.startswith(root + os.sep):
                raise HTTPException(
                    status.HTTP_400_BAD_REQUEST, f"Unsafe path in archive: {member}"
                )


def _to_response(doc: dict) -> RepositoryResponse:
    return RepositoryResponse(
        id=str(doc["_id"]),
        name=doc["name"],
        source_type=doc["source_type"],
        github_url=doc.get("github_url"),
        branch=doc.get("branch"),
        status=doc["status"],
        file_count=doc.get("file_count", 0),
        created_at=doc["created_at"],
        index_stats=doc.get("index_stats"),
        rag_status=doc.get("rag_status", "none"),
        rag_progress=doc.get("rag_progress", 0),
        rag_chunk_count=doc.get("rag_chunk_count", 0),
        error=doc.get("index_error") or doc.get("rag_error"),
    )


# --------------------------------------------------------------------------- #
# storing files in MongoDB
# --------------------------------------------------------------------------- #
def _store_files(owner_id: str, repo_id: str, root: str) -> int:
    """Read the staged folder and save each visible file to repo_files.

    Returns how many file documents were stored.
    """
    files = _files_collection()
    # The (repo_id, path) unique index is created once at startup (ensure_indexes),
    # so we no longer rebuild it on every import.
    now = datetime.now(timezone.utc)
    batch: list[dict] = []
    stored = 0

    for current, dirs, names in os.walk(root):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for name in names:
            if _is_secret_file(name):
                continue
            full = os.path.join(current, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            size = os.path.getsize(full)

            is_text = False
            content = None
            if size <= MAX_TEXT_BYTES:
                with open(full, "rb") as fh:
                    raw = fh.read()
                if not _looks_binary(raw):
                    try:
                        content = raw.decode("utf-8")
                        is_text = True
                    except UnicodeDecodeError:
                        pass

            doc = {
                "repo_id": repo_id,
                "owner_id": owner_id,
                "path": rel,
                "name": name,
                "size_bytes": size,
                "is_text": is_text,
                "created_at": now,
            }
            if is_text:
                doc["content"] = content
            batch.append(doc)

            if len(batch) >= INSERT_BATCH_SIZE:
                files.insert_many(batch)
                stored += len(batch)
                batch = []

    if batch:
        files.insert_many(batch)
        stored += len(batch)
    return stored


# Every collection that stores documents keyed by repo_id.
_REPO_SCOPED_COLLECTIONS = (
    "repo_files", "code_files", "branch_files", "change_proposals", "agent_runs",
    "test_runs", "reports", "eval_datasets", "eval_runs", "rag_traces",
)


def _delete_rows(repo_oid: ObjectId, repo_id: str) -> None:
    """Remove a repo and everything that belongs to it."""
    db = get_db()
    for name in _REPO_SCOPED_COLLECTIONS:
        db[name].delete_many({"repo_id": repo_id})
    # Imported here to avoid import cycles (these modules import this one).
    from app.modules.chat.service import delete_for_repo
    from app.modules.rag import vector_store

    delete_for_repo(repo_id)
    vector_store.delete_repo(repo_id)
    _repo_collection().delete_one({"_id": repo_oid})


def _create_pending(owner_id: str, *, name: str, source_type: str,
                    github_url: str | None = None, branch: str | None = None) -> dict:
    """Insert the repository document before its files exist.

    The slow work (clone/extract, storing files, AI indexing) runs in the
    background, so the HTTP request returns immediately with status 'indexing'.
    The UI already polls the repository and shows files once it is 'ready'.
    """
    doc = {
        "owner_id": owner_id,
        "name": name,
        "source_type": source_type,
        "github_url": github_url,
        "branch": branch,
        "status": RepositoryStatus.indexing.value,
        "file_count": 0,
        "created_at": datetime.now(timezone.utc),
    }
    doc["_id"] = _repo_collection().insert_one(doc).inserted_id
    return doc


def _mark_ready(repo_id: str, file_count: int) -> None:
    _repo_collection().update_one(
        {"_id": _parse_object_id(repo_id)},
        {"$set": {"status": RepositoryStatus.ready.value,
                  "file_count": file_count, "index_error": None}},
    )


def _mark_failed(repo_id: str, exc: Exception) -> None:
    detail = exc.detail if isinstance(exc, HTTPException) else str(exc)
    logger.exception("Importing repository %s failed", repo_id)
    _repo_collection().update_one(
        {"_id": _parse_object_id(repo_id)},
        {"$set": {"status": RepositoryStatus.error.value, "index_error": str(detail)[:500]}},
    )


def _run_analysis(owner_id: str, repo_id: str) -> None:
    # Imported here to avoid an import cycle (pipeline imports this module).
    from app.modules.pipeline import analyze_repository

    analyze_repository(owner_id, repo_id)


# --------------------------------------------------------------------------- #
# create
# --------------------------------------------------------------------------- #
def create_from_upload(user_id: str, name: str, zip_bytes: bytes) -> RepositoryResponse:
    """Validate the ZIP synchronously, then create the repo. Files are stored by
    `import_upload` in the background, so the request returns right away."""
    if not zipfile.is_zipfile(io.BytesIO(zip_bytes)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Uploaded file is not a valid ZIP")
    _reject_zip_slip(zip_bytes)  # immediate feedback on an unsafe archive
    doc = _create_pending(user_id, name=name, source_type=SourceType.upload.value)
    return _to_response(doc)


def import_upload(user_id: str, repo_id: str, zip_bytes: bytes) -> None:
    """Background: extract the ZIP, store its files, then run the analysis pipeline."""
    try:
        staging = tempfile.mkdtemp(prefix="devpilot-upload-")
        try:
            _safe_extract(zip_bytes, staging)
            root = _unwrap_single_folder(staging)
            file_count = _store_files(user_id, repo_id, root)
        finally:
            _force_rmtree(staging)
        _mark_ready(repo_id, file_count)
    except Exception as exc:  # noqa: BLE001
        _mark_failed(repo_id, exc)
        return
    _run_analysis(user_id, repo_id)


def _unwrap_single_folder(path: str) -> str:
    """If a ZIP holds exactly one top-level folder (as GitHub downloads do), use it as the root.

    That way paths are `app/main.py`, not `my-project-main/app/main.py`, which
    is what the project's own imports and the agents expect.
    """
    entries = [e for e in os.listdir(path) if e not in ("__MACOSX",)]
    if len(entries) == 1 and os.path.isdir(os.path.join(path, entries[0])):
        return os.path.join(path, entries[0])
    return path


def _clone(clone_url: str, branch: str, dest: str) -> None:
    """Shallow-clone into dest. Uses the Windows cert store (Zscaler-friendly)."""
    cmd = [
        "git",
        "-c", "http.sslBackend=schannel",
        "clone",
        "--depth", "1",
        "--single-branch",
        "--branch", branch,
        clone_url,
        dest,
    ]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # never hang on a credential prompt
    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=_CLONE_TIMEOUT_SECONDS, env=env
        )
    except subprocess.TimeoutExpired:
        raise HTTPException(status.HTTP_504_GATEWAY_TIMEOUT, "Cloning the repository timed out")
    except FileNotFoundError:
        raise HTTPException(status.HTTP_500_INTERNAL_SERVER_ERROR, "git is not installed on the server")

    if proc.returncode != 0:
        err = proc.stderr.lower()
        if "remote branch" in err:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"Branch '{branch}' not found")
        if "not found" in err:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found (is it public?)")
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"git clone failed: {proc.stderr.strip()[:300]}")


def create_from_github(user_id: str, data: GithubRepoCreate) -> RepositoryResponse:
    """Create the repo immediately; the clone + file store run in `import_github`.

    The clone is network-bound (and slow behind a corporate proxy), so keeping it
    out of the request stops the browser from waiting minutes on it. Clone errors
    (bad branch, private repo) surface on the repository's status + error fields,
    which the UI polls.
    """
    doc = _create_pending(
        user_id, name=data.name, source_type=SourceType.github.value,
        github_url=data.github_url, branch=data.branch,
    )
    return _to_response(doc)


def import_github(user_id: str, repo_id: str, data: GithubRepoCreate) -> None:
    """Background: shallow-clone the repo, store its files, then run analysis.

    We clone from github.com rather than downloading codeload.github.com zipballs,
    because some corporate proxies (e.g. Zscaler) block the codeload host.
    """
    owner_repo = data.github_url.rstrip("/").removeprefix("https://github.com/")
    clone_url = f"https://github.com/{owner_repo}.git"
    try:
        staging = tempfile.mkdtemp(prefix="devpilot-clone-")
        try:
            dest = os.path.join(staging, "repo")
            _clone(clone_url, data.branch, dest)
            git_dir = os.path.join(dest, ".git")  # we only keep the working tree
            if os.path.exists(git_dir):
                _force_rmtree(git_dir)
            file_count = _store_files(user_id, repo_id, dest)
        finally:
            _force_rmtree(staging)
        _mark_ready(repo_id, file_count)
    except Exception as exc:  # noqa: BLE001
        _mark_failed(repo_id, exc)
        return
    _run_analysis(user_id, repo_id)


# --------------------------------------------------------------------------- #
# read / delete
# --------------------------------------------------------------------------- #
def list_repos(user_id: str) -> list[RepositoryResponse]:
    docs = _repo_collection().find({"owner_id": user_id}).sort("created_at", -1)
    return [_to_response(d) for d in docs]


def _get_owned_doc(user_id: str, repo_id: str) -> dict:
    doc = _repo_collection().find_one(
        {"_id": _parse_object_id(repo_id), "owner_id": user_id}
    )
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")
    return doc


def get_repo(user_id: str, repo_id: str) -> RepositoryResponse:
    return _to_response(_get_owned_doc(user_id, repo_id))


# Public helper for other modules (e.g. ingestion) — enforces ownership.
def get_repo_doc(user_id: str, repo_id: str) -> dict:
    """Return the raw repository document, raising 404 unless the user owns it."""
    return _get_owned_doc(user_id, repo_id)


def delete_repo(user_id: str, repo_id: str) -> dict:
    doc = _get_owned_doc(user_id, repo_id)
    _delete_rows(doc["_id"], repo_id)
    return {"detail": "Repository deleted"}


# --------------------------------------------------------------------------- #
# file browsing
# --------------------------------------------------------------------------- #
def _build_tree(entries: list[dict]) -> list[FileNode]:
    """Turn flat paths like 'app/main.py' into a nested tree."""
    root: dict = {"type": "dir", "children": {}}
    for entry in entries:
        parts = entry["path"].split("/")
        node = root
        for part in parts[:-1]:
            node = node["children"].setdefault(part, {"type": "dir", "children": {}})
        node["children"][parts[-1]] = {"type": "file", "size": entry["size_bytes"]}
    return _to_nodes(root["children"], prefix="")


def _to_nodes(children: dict, prefix: str) -> list[FileNode]:
    nodes: list[FileNode] = []
    # Folders first, then files, each sorted by name.
    items = sorted(children.items(), key=lambda kv: (kv[1]["type"] == "file", kv[0].lower()))
    for name, value in items:
        path = f"{prefix}{name}"
        if value["type"] == "dir":
            nodes.append(
                FileNode(
                    name=name,
                    path=path,
                    type="dir",
                    children=_to_nodes(value["children"], prefix=f"{path}/"),
                )
            )
        else:
            nodes.append(FileNode(name=name, path=path, type="file", size=value["size"]))
    return nodes


def get_file_tree(user_id: str, repo_id: str) -> list[FileNode]:
    _get_owned_doc(user_id, repo_id)  # ownership check
    entries = _files_collection().find(
        {"repo_id": repo_id}, {"_id": 0, "path": 1, "size_bytes": 1}
    )
    return _build_tree(list(entries))


def get_file_content(user_id: str, repo_id: str, path: str) -> dict:
    _get_owned_doc(user_id, repo_id)  # ownership check
    # The path is only used as a database lookup key, so it cannot escape anything.
    doc = _files_collection().find_one(
        {"repo_id": repo_id, "path": path},
        {"_id": 0, "path": 1, "is_text": 1, "content": 1},
    )
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "File not found")
    return {"path": doc["path"], "is_text": doc["is_text"], "content": doc.get("content")}
