"""Restricted test execution.

Running a repository's tests means running its code, so this is the most
dangerous feature in DevPilot. The restrictions:

- It only runs when a signed-in user explicitly confirms (confirm=true).
- Files are written to a fresh temporary folder that is deleted afterwards.
- The command is fixed (`python -m pytest`); nothing from the LLM or the user
  reaches the command line.
- The child process gets a minimal environment: none of DevPilot's secrets
  (API keys, JWT secret, database URL) are passed on.
- A hard timeout kills the whole process tree.
- Output is truncated and secrets are redacted before it is stored.

Honest limit: this is NOT a real sandbox. The tests still run as your Windows
user and can reach your files and the network. A container or VM would be
needed for true isolation, so only run tests for code you trust.
"""

import os
import re
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.audit import audit
from app.core.config import settings
from app.core.database import get_db
from app.modules.approvals import service as approvals
from app.modules.approvals.schemas import TestRunResponse
from app.modules.guardrails.detectors import redact_secrets
from app.modules.repositories.service import _force_rmtree, get_repo_doc

_MAX_OUTPUT_CHARS = 20_000
_SAFE_ENV_KEYS = ("SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PATHEXT", "COMSPEC", "NUMBER_OF_PROCESSORS")


def _runs():
    return get_db()["test_runs"]


def _to_response(doc: dict) -> TestRunResponse:
    return TestRunResponse(
        id=str(doc["_id"]),
        repo_id=doc["repo_id"],
        source=doc["source"],
        status=doc["status"],
        exit_code=doc.get("exit_code"),
        duration_seconds=doc.get("duration_seconds"),
        summary=doc.get("summary", ""),
        output=doc.get("output", ""),
        created_at=doc["created_at"],
    )


def _child_env() -> dict:
    env = {k: os.environ[k] for k in _SAFE_ENV_KEYS if k in os.environ}
    # Only the interpreter's own folders on PATH, so `python -m pytest` works.
    env["PATH"] = os.pathsep.join([os.path.dirname(sys.executable), os.environ.get("SYSTEMROOT", "") + "\\System32"])
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    return env


def _kill_tree(proc: subprocess.Popen) -> None:
    if os.name == "nt":
        subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
    else:
        proc.kill()


def _summary_line(output: str) -> str:
    # pytest's last line looks like "3 passed, 1 failed in 0.42s"
    for line in reversed(output.strip().splitlines()):
        if re.search(r"\b(passed|failed|error|errors|no tests ran)\b", line):
            return line.strip(" =")[:200]
    return ""


def start_test_run(owner_id: str, repo_id: str, source: str, confirm: bool) -> dict:
    """Validate the request and create the run document (status 'running')."""
    get_repo_doc(owner_id, repo_id)
    if not confirm:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST,
            "Running tests executes the repository's code on this machine. "
            "Confirm explicitly to continue.",
        )
    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "source": source,
        "status": "running",
        "created_at": datetime.now(timezone.utc),
    }
    doc["_id"] = _runs().insert_one(doc).inserted_id
    audit(owner_id, "tests.run", source, repo_id=repo_id, test_run_id=str(doc["_id"]))
    return doc


def execute_test_run(run_id: str) -> None:
    """Background job: write the files to a temp folder and run pytest there."""
    doc = _runs().find_one({"_id": ObjectId(run_id)})
    if not doc:
        return
    repo_id = doc["repo_id"]
    files = approvals.working_tree(repo_id) if doc["source"] == "working" else approvals.original_tree(repo_id)

    workdir = tempfile.mkdtemp(prefix="devpilot-tests-")
    started = time.perf_counter()
    result: dict = {}
    try:
        for path, content in files.items():
            target = os.path.abspath(os.path.join(workdir, path))
            if not target.startswith(os.path.abspath(workdir) + os.sep):
                continue  # never write outside the temp folder
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with open(target, "w", encoding="utf-8", newline="") as fh:
                fh.write(content)

        proc = subprocess.Popen(
            [sys.executable, "-m", "pytest", "-q", "--no-header", "-p", "no:cacheprovider", "--color=no"],
            cwd=workdir, env=_child_env(),
            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace",
        )
        try:
            output, _ = proc.communicate(timeout=settings.test_timeout_seconds)
            code = proc.returncode
            # pytest exit codes: 0 all passed, 1 some failed, 5 no tests collected.
            state = "passed" if code == 0 else "failed" if code == 1 else "error"
        except subprocess.TimeoutExpired:
            _kill_tree(proc)
            output, _ = proc.communicate()
            code, state = None, "timeout"
        output = (output or "").replace(workdir, "<repo>")
        output, _ = redact_secrets(output[-_MAX_OUTPUT_CHARS:])
        summary = _summary_line(output)
        if state == "timeout":
            summary = f"Stopped after {settings.test_timeout_seconds}s (timeout)"
        elif code == 5:
            summary = "No tests were found"
        result = {"status": state, "exit_code": code, "output": output, "summary": summary}
    except Exception as exc:  # noqa: BLE001
        result = {"status": "error", "output": f"{type(exc).__name__}: {exc}", "summary": "Could not run tests"}
    finally:
        _force_rmtree(workdir)
    result["duration_seconds"] = round(time.perf_counter() - started, 1)
    _runs().update_one({"_id": doc["_id"]}, {"$set": result})


def list_test_runs(owner_id: str, repo_id: str) -> list[TestRunResponse]:
    get_repo_doc(owner_id, repo_id)
    docs = _runs().find({"repo_id": repo_id, "owner_id": owner_id}).sort("created_at", -1).limit(20)
    return [_to_response(d) for d in docs]


def get_test_run(owner_id: str, run_id: str) -> TestRunResponse:
    try:
        oid = ObjectId(run_id)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Test run not found")
    doc = _runs().find_one({"_id": oid, "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Test run not found")
    return _to_response(doc)


def latest_test_run(repo_id: str) -> dict | None:
    return _runs().find_one({"repo_id": repo_id, "status": {"$ne": "running"}}, sort=[("created_at", -1)])
