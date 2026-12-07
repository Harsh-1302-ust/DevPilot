"""Code ingestion: scan a repository on disk, filter to real source files,
parse each one, and store per-file metadata in the `code_files` collection.

Flow:
  repo status: ready --> indexing (while this runs) --> indexed (or error)
  code_files:  one document per parsed file, keyed by repo_id.

Re-running ingestion replaces the repo's previous code_files (a simple
"full re-index"; true incremental diffing can come later).
"""

import os
from datetime import datetime, timezone

from bson import ObjectId

from app.core.database import get_db
from app.modules.ingestion.parsers import parse_python
from app.modules.ingestion.schemas import CodeFileResponse
from app.modules.repositories.schemas import RepositoryStatus
from app.modules.repositories.service import get_repo_doc, repo_storage_dir

# Directories that are noise / huge / not source — never scanned.
IGNORED_DIRS = {
    ".git", "node_modules", "__pycache__", "venv", ".venv",
    ".idea", ".vscode", "dist", "build", ".pytest_cache", ".mypy_cache",
}

# File extension -> language label. Only these extensions are ingested.
LANGUAGE_BY_EXT = {
    ".py": "python",
    ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript",
    ".java": "java", ".go": "go", ".rs": "rust",
    ".c": "c", ".h": "c", ".cpp": "cpp", ".hpp": "cpp",
    ".cs": "csharp", ".rb": "ruby", ".php": "php",
    ".html": "html", ".css": "css", ".scss": "css",
    ".json": "json", ".yaml": "yaml", ".yml": "yaml",
    ".md": "markdown", ".txt": "text", ".sh": "shell", ".sql": "sql",
}

# Skip files bigger than this to protect an 8 GB laptop and avoid huge blobs.
MAX_FILE_BYTES = 1_000_000  # 1 MB


def _code_files():
    return get_db()["code_files"]


def _detect_language(path: str) -> str | None:
    return LANGUAGE_BY_EXT.get(os.path.splitext(path)[1].lower())


def _looks_binary(data: bytes) -> bool:
    # A NUL byte in the first chunk is a strong signal the file is not text.
    return b"\x00" in data[:1024]


def _iter_source_files(root: str):
    for current, dirs, files in os.walk(root):
        dirs[:] = [d for d in dirs if d not in IGNORED_DIRS]
        for name in files:
            full = os.path.join(current, name)
            rel = os.path.relpath(full, root).replace(os.sep, "/")
            yield full, rel


def ingest_repository(owner_id: str, repo_id: str) -> dict:
    """Parse all source files in a repo. Returns the index stats dict."""
    repo_doc = get_repo_doc(owner_id, repo_id)  # raises 404 if not owned
    repos = get_db()["repositories"]
    repos.update_one(
        {"_id": repo_doc["_id"]},
        {"$set": {"status": RepositoryStatus.indexing.value}},
    )

    code_files = _code_files()
    code_files.delete_many({"repo_id": repo_id})  # full re-index

    root = repo_storage_dir(owner_id, repo_id)
    stats = {
        "files_parsed": 0,
        "files_skipped": 0,
        "functions": 0,
        "classes": 0,
        "languages": {},
    }
    docs: list[dict] = []

    for full, rel in _iter_source_files(root):
        language = _detect_language(rel)
        if language is None:
            stats["files_skipped"] += 1
            continue
        try:
            size = os.path.getsize(full)
        except OSError:
            stats["files_skipped"] += 1
            continue
        if size > MAX_FILE_BYTES:
            stats["files_skipped"] += 1
            continue

        with open(full, "rb") as fh:
            raw = fh.read()
        if _looks_binary(raw):
            stats["files_skipped"] += 1
            continue

        text = raw.decode("utf-8", errors="replace")
        line_count = text.count("\n") + 1

        functions: list[dict] = []
        classes: list[dict] = []
        imports: list[dict] = []
        parsed = False
        parse_error = None

        if language == "python":
            try:
                result = parse_python(text)
                functions = result["functions"]
                classes = result["classes"]
                imports = result["imports"]
                parsed = True
            except SyntaxError as exc:
                parse_error = f"SyntaxError: {exc}"
        # Non-Python languages: file-level metadata only (deep parse = Module 3b).

        stats["files_parsed"] += 1
        stats["functions"] += len(functions)
        stats["classes"] += len(classes)
        stats["languages"][language] = stats["languages"].get(language, 0) + 1

        docs.append(
            {
                "repo_id": repo_id,
                "owner_id": owner_id,
                "path": rel,
                "language": language,
                "size_bytes": size,
                "line_count": line_count,
                "functions": functions,
                "classes": classes,
                "imports": imports,
                "parsed": parsed,
                "parse_error": parse_error,
                "created_at": datetime.now(timezone.utc),
            }
        )

    if docs:
        code_files.insert_many(docs)

    repos.update_one(
        {"_id": repo_doc["_id"]},
        {
            "$set": {
                "status": RepositoryStatus.indexed.value,
                "indexed_at": datetime.now(timezone.utc),
                "index_stats": stats,
            }
        },
    )
    return stats


def run_ingestion_safe(owner_id: str, repo_id: str) -> None:
    """Background entrypoint: runs ingestion and records 'error' status on failure.

    This runs AFTER the HTTP response is sent, so there is no caller to raise to —
    any exception must be captured and reflected in the repo document.
    """
    try:
        ingest_repository(owner_id, repo_id)
    except Exception as exc:  # noqa: BLE001 - must not crash the background worker
        get_db()["repositories"].update_one(
            {"owner_id": owner_id, "_id": ObjectId(repo_id)},
            {
                "$set": {
                    "status": RepositoryStatus.error.value,
                    "index_error": str(exc)[:300],
                }
            },
        )


def _to_code_file_response(doc: dict) -> CodeFileResponse:
    return CodeFileResponse(
        id=str(doc["_id"]),
        path=doc["path"],
        language=doc["language"],
        size_bytes=doc["size_bytes"],
        line_count=doc["line_count"],
        functions=doc.get("functions", []),
        classes=doc.get("classes", []),
        imports=doc.get("imports", []),
        parsed=doc.get("parsed", False),
        parse_error=doc.get("parse_error"),
    )


def list_code_files(owner_id: str, repo_id: str) -> list[CodeFileResponse]:
    get_repo_doc(owner_id, repo_id)  # ownership check
    docs = _code_files().find({"repo_id": repo_id}).sort("path", 1)
    return [_to_code_file_response(d) for d in docs]


def get_index_status(owner_id: str, repo_id: str) -> dict:
    doc = get_repo_doc(owner_id, repo_id)
    return {
        "status": doc["status"],
        "indexed_at": doc.get("indexed_at"),
        "index_stats": doc.get("index_stats"),
    }
