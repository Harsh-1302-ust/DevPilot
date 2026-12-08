"""DevPilot MCP server.

MCP (Model Context Protocol) is a standard way for an AI application (the
"host", through an MCP "client") to discover and call tools offered by a
separate program (the MCP "server"). This file is such a server. Any MCP
client can launch it and use DevPilot's repository tools:

    python -m mcp_server.server            (run from the backend/ folder)

Transport: stdio. The client starts this process and exchanges JSON-RPC
messages over its stdin/stdout, so nothing here may print to stdout.

Scope and safety:
- The server is locked to ONE user and ONE repository, given by the
  environment variables DEVPILOT_OWNER_ID and DEVPILOT_REPO_ID. Tool arguments
  cannot choose another repository.
- Read tools are always available.
- run_tests only works when DEVPILOT_ALLOW_TESTS=1, which the DevPilot backend
  sets only after the user explicitly confirmed test execution.
- The git-style tools follow the approval rules: an agent can propose a
  change, but git_apply_change refuses anything a human has not approved.
"""

import os
import sys

import truststore

truststore.inject_into_ssl()
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

from mcp.server.mcpserver import MCPServer  # noqa: E402

from app.core.database import connect_db, get_db  # noqa: E402
from app.modules.agents import repo_tools  # noqa: E402
from app.modules.approvals import service as approvals  # noqa: E402
from app.modules.approvals import testing  # noqa: E402
from app.modules.repositories.service import get_repo_doc  # noqa: E402

OWNER_ID = os.environ.get("DEVPILOT_OWNER_ID", "")
REPO_ID = os.environ.get("DEVPILOT_REPO_ID", "")
ALLOW_TESTS = os.environ.get("DEVPILOT_ALLOW_TESTS") == "1"

server = MCPServer(
    name="devpilot",
    instructions=(
        "Tools for one code repository managed by DevPilot. Read tools are safe. "
        "Changes are proposals that need human approval before they can be applied."
    ),
)


# ---- tools: read-only ------------------------------------------------------ #
@server.tool()
def search_repository(query: str) -> str:
    """Search the repository's code by meaning and keywords (hybrid search with reranking)."""
    return repo_tools.search_repository(REPO_ID, query)


@server.tool()
def read_file(path: str, start_line: int = 1) -> str:
    """Read up to 90 lines of a file, with line numbers, starting at start_line."""
    return repo_tools.read_file(REPO_ID, path, start_line)


@server.tool()
def list_files(path_prefix: str = "") -> str:
    """List repository files, optionally under a folder prefix such as "app/"."""
    return repo_tools.list_files(REPO_ID, path_prefix)


@server.tool()
def analyze_code(path: str) -> str:
    """Run DevPilot's static analyzer on one file and return bugs and security findings."""
    return repo_tools.analyze_code(REPO_ID, path)


# ---- tools: restricted ----------------------------------------------------- #
@server.tool()
def run_tests(source: str = "working") -> str:
    """Run the repository's pytest suite in a temporary folder with a timeout.

    source is "working" (with approved changes applied) or "original".
    Disabled unless the user confirmed test execution in DevPilot.
    """
    if not ALLOW_TESTS:
        return "Refused: test execution was not confirmed by the user for this session."
    if source not in ("working", "original"):
        return 'Refused: source must be "working" or "original".'
    doc = testing.start_test_run(OWNER_ID, REPO_ID, source, confirm=True)
    testing.execute_test_run(str(doc["_id"]))
    run = testing.get_test_run(OWNER_ID, str(doc["_id"]))
    return f"Tests {run.status}: {run.summary}\n\n{run.output[-1500:]}"


@server.tool()
def git_status() -> str:
    """Show the working branch: files changed by approved proposals, and pending proposals."""
    branch = approvals.list_branch_files(OWNER_ID, REPO_ID)
    pending = approvals.list_proposals(OWNER_ID, REPO_ID, "pending")
    approved = approvals.list_proposals(OWNER_ID, REPO_ID, "approved")
    lines = [f"Working branch: {len(branch)} changed file(s)"]
    lines += [f"  M {f.path}" for f in branch]
    lines.append(f"Pending approval: {len(pending)}")
    lines += [f"  {p.id} {p.path} (+{p.additions}/-{p.deletions})" for p in pending]
    lines.append(f"Approved, not applied yet: {len(approved)}")
    lines += [f"  {p.id} {p.path}" for p in approved]
    return "\n".join(lines)


@server.tool()
def git_propose_edit(path: str, old_text: str, new_text: str, rationale: str) -> str:
    """Propose replacing one exact piece of text in a file. Creates a proposal for human approval."""
    return repo_tools.propose_edit(OWNER_ID, REPO_ID, path, old_text, new_text, rationale, agent="mcp_client")


@server.tool()
def git_apply_change(proposal_id: str) -> str:
    """Apply a proposal to the working branch. Only works if a human already approved it."""
    try:
        result = approvals.apply(OWNER_ID, proposal_id)
    except Exception as exc:  # HTTPException carries the reason in .detail
        return f"Refused: {getattr(exc, 'detail', exc)}"
    return f"Applied {result.path} to the working branch."


# ---- resources: read-only data a client can load --------------------------- #
@server.resource("repo://info")
def repo_info() -> str:
    """Name, source and analysis statistics of the repository."""
    doc = get_repo_doc(OWNER_ID, REPO_ID)
    stats = doc.get("index_stats") or {}
    return (
        f"name: {doc['name']}\nsource: {doc['source_type']}\nfiles: {doc.get('file_count', 0)}\n"
        f"functions: {stats.get('functions', 0)}\nclasses: {stats.get('classes', 0)}\n"
        f"languages: {stats.get('languages', {})}\nai_index: {doc.get('rag_status', 'none')}"
    )


@server.resource("repo://tree")
def repo_tree() -> str:
    """Every file path in the repository, one per line."""
    docs = get_db()["repo_files"].find({"repo_id": REPO_ID}, {"path": 1}).sort("path", 1)
    return "\n".join(d["path"] for d in docs)


# ---- prompts: reusable prompt templates ------------------------------------ #
@server.prompt()
def code_review(path: str) -> str:
    """A prompt asking for a code review of one file."""
    return (
        f"Review the file `{path}`. First call read_file and analyze_code for it, then "
        "list concrete bugs, security issues and improvements with line numbers."
    )


def main() -> None:
    if not OWNER_ID or not REPO_ID:
        print("DEVPILOT_OWNER_ID and DEVPILOT_REPO_ID must be set.", file=sys.stderr)
        sys.exit(2)
    connect_db()
    get_repo_doc(OWNER_ID, REPO_ID)  # fail fast if the repo is not this user's
    server.run("stdio")


if __name__ == "__main__":
    main()
