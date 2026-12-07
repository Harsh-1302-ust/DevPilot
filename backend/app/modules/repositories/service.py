"""Repository management: store repo metadata in MongoDB and the actual
files on disk under <storage_dir>/repos/<user_id>/<repo_id>/.

Design notes:
- A repo document is owned by one user; every query is scoped by owner_id so
  users can never see or delete another user's repositories.
- ZIP extraction is guarded against "zip slip" (archive members that try to
  escape the destination directory with ../ paths).
- GitHub connect downloads the public zipball synchronously. That is fine for
  a baseline; moving it to a background task belongs with Module 3 (ingestion).
"""

import io
import os
import shutil
import stat
import subprocess
import zipfile
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.database import get_db
from app.modules.repositories.schemas import (
    FileNode,
    GithubRepoCreate,
    RepositoryResponse,
    RepositoryStatus,
    SourceType,
)

# Directories we never count or show — noise, huge, or not source code.
_IGNORED_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", ".idea", ".vscode", "dist", "build"}
_CLONE_TIMEOUT_SECONDS = 300


# --------------------------------------------------------------------------- #
# storage helpers
# --------------------------------------------------------------------------- #
def _repo_collection():
    return get_db()["repositories"]


def _repo_dir(user_id: str, repo_id: str) -> str:
    return os.path.join(settings.storage_dir, "repos", user_id, repo_id)


def _force_rmtree(path: str) -> None:
    """Delete a tree even if it contains read-only files.

    Git marks files under .git as read-only on Windows, which makes a plain
    shutil.rmtree fail. We clear the read-only bit and retry on each failure.
    """
    def on_error(func, p, _exc):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=on_error)


def _parse_object_id(repo_id: str) -> ObjectId:
    try:
        return ObjectId(repo_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Repository not found")


def _safe_extract(zip_bytes: bytes, dest: str) -> None:
    """Extract a zip, rejecting any member that would write outside dest."""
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


def _count_files(root: str) -> int:
    count = 0
    for cur, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in _IGNORED_DIRS]
        count += len(files)
    return count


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
    )


# --------------------------------------------------------------------------- #
# create
# --------------------------------------------------------------------------- #
def _insert_and_extract(user_id: str, base_doc: dict, zip_bytes: bytes) -> RepositoryResponse:
    col = _repo_collection()
    result = col.insert_one(base_doc)
    repo_id = str(result.inserted_id)
    dest = _repo_dir(user_id, repo_id)
    os.makedirs(dest, exist_ok=True)
    try:
        _safe_extract(zip_bytes, dest)
        file_count = _count_files(dest)
    except HTTPException:
        if os.path.exists(dest):
            _force_rmtree(dest)
        col.delete_one({"_id": result.inserted_id})
        raise
    col.update_one(
        {"_id": result.inserted_id},
        {"$set": {"status": RepositoryStatus.ready.value, "file_count": file_count}},
    )
    base_doc["_id"] = result.inserted_id
    base_doc["status"] = RepositoryStatus.ready.value
    base_doc["file_count"] = file_count
    return _to_response(base_doc)


def create_from_upload(user_id: str, name: str, zip_bytes: bytes) -> RepositoryResponse:
    if not zipfile.is_zipfile(io.BytesIO(zip_bytes)):
        raise HTTPException(status.HTTP_400_BAD_REQUEST, "Uploaded file is not a valid ZIP")
    doc = {
        "owner_id": user_id,
        "name": name,
        "source_type": SourceType.upload.value,
        "github_url": None,
        "branch": None,
        "status": RepositoryStatus.indexing.value,
        "file_count": 0,
        "created_at": datetime.now(timezone.utc),
    }
    return _insert_and_extract(user_id, doc, zip_bytes)


def create_from_github(user_id: str, data: GithubRepoCreate) -> RepositoryResponse:
    """Shallow-clone a public GitHub repo into the repo's storage directory.

    We use `git clone` (which talks to github.com) rather than downloading a
    zipball from codeload.github.com, because some corporate proxies (e.g.
    Zscaler) block the codeload host. `http.sslBackend=schannel` makes git use
    the Windows certificate store, which already trusts the corporate CA.
    """
    owner_repo = data.github_url.rstrip("/").removeprefix("https://github.com/")
    clone_url = f"https://github.com/{owner_repo}.git"

    col = _repo_collection()
    doc = {
        "owner_id": user_id,
        "name": data.name,
        "source_type": SourceType.github.value,
        "github_url": data.github_url,
        "branch": data.branch,
        "status": RepositoryStatus.indexing.value,
        "file_count": 0,
        "created_at": datetime.now(timezone.utc),
    }
    result = col.insert_one(doc)
    dest = _repo_dir(user_id, str(result.inserted_id))
    os.makedirs(dest, exist_ok=True)

    cmd = [
        "git",
        "-c", "http.sslBackend=schannel",   # use Windows cert store (Zscaler-friendly)
        "clone",
        "--depth", "1",                       # shallow: no history, light on disk/RAM
        "--single-branch",
        "--branch", data.branch,
        clone_url,
        dest,
    ]
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0"}  # never hang on a credential prompt

    def _fail(status_code: int, detail: str):
        if os.path.exists(dest):
            _force_rmtree(dest)
        col.delete_one({"_id": result.inserted_id})
        raise HTTPException(status_code, detail)

    try:
        proc = subprocess.run(
            cmd, capture_output=True, text=True, timeout=_CLONE_TIMEOUT_SECONDS, env=env
        )
    except subprocess.TimeoutExpired:
        _fail(status.HTTP_504_GATEWAY_TIMEOUT, "Cloning the repository timed out")
    except FileNotFoundError:
        _fail(status.HTTP_500_INTERNAL_SERVER_ERROR, "git is not installed on the server")

    if proc.returncode != 0:
        err = proc.stderr.lower()
        if "could not find remote branch" in err or "remote branch" in err:
            _fail(status.HTTP_404_NOT_FOUND, f"Branch '{data.branch}' not found")
        if "repository not found" in err or "not found" in err:
            _fail(status.HTTP_404_NOT_FOUND, "Repository not found (is it public?)")
        _fail(status.HTTP_502_BAD_GATEWAY, f"git clone failed: {proc.stderr.strip()[:300]}")

    # Drop the .git directory — we only need the working tree, and it saves space.
    git_dir = os.path.join(dest, ".git")
    if os.path.exists(git_dir):
        _force_rmtree(git_dir)

    file_count = _count_files(dest)
    col.update_one(
        {"_id": result.inserted_id},
        {"$set": {"status": RepositoryStatus.ready.value, "file_count": file_count}},
    )
    doc["_id"] = result.inserted_id
    doc["status"] = RepositoryStatus.ready.value
    doc["file_count"] = file_count
    return _to_response(doc)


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


# Public helpers for other modules (e.g. ingestion) — enforce ownership and
# reuse the storage-path convention instead of duplicating it.
def get_repo_doc(user_id: str, repo_id: str) -> dict:
    """Return the raw repository document, raising 404 unless the user owns it."""
    return _get_owned_doc(user_id, repo_id)


def repo_storage_dir(user_id: str, repo_id: str) -> str:
    """Absolute-ish path to where this repo's files live on disk."""
    return _repo_dir(user_id, repo_id)


def delete_repo(user_id: str, repo_id: str) -> dict:
    doc = _get_owned_doc(user_id, repo_id)
    repo_path = _repo_dir(user_id, repo_id)
    if os.path.exists(repo_path):
        _force_rmtree(repo_path)
    _repo_collection().delete_one({"_id": doc["_id"]})
    return {"detail": "Repository deleted"}


# --------------------------------------------------------------------------- #
# file browsing
# --------------------------------------------------------------------------- #
def _build_tree(path: str, rel: str = "") -> list[FileNode]:
    nodes: list[FileNode] = []
    try:
        entries = sorted(
            os.scandir(path),
            key=lambda e: (e.is_file(), e.name.lower()),  # dirs first, then files
        )
    except FileNotFoundError:
        return nodes
    for entry in entries:
        if entry.name in _IGNORED_DIRS:
            continue
        child_rel = f"{rel}/{entry.name}" if rel else entry.name
        if entry.is_dir():
            nodes.append(
                FileNode(
                    name=entry.name,
                    path=child_rel,
                    type="dir",
                    children=_build_tree(entry.path, child_rel),
                )
            )
        else:
            nodes.append(
                FileNode(
                    name=entry.name,
                    path=child_rel,
                    type="file",
                    size=entry.stat().st_size,
                )
            )
    return nodes


def get_file_tree(user_id: str, repo_id: str) -> list[FileNode]:
    _get_owned_doc(user_id, repo_id)  # ownership check
    return _build_tree(_repo_dir(user_id, repo_id))
