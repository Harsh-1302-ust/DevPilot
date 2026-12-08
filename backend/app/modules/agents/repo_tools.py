"""Repository tools: plain Python functions that read one repository.

They are the single implementation behind three callers:
  - the ADK agents (wrapped in adk_tools.py),
  - the MCP server (mcp_server/server.py),
  - direct API use.

Rules every tool follows:
  - It only touches the repository it is given (repo_id), and paths are looked
    up as database keys, so a path can never escape the repository.
  - It is read-only, except propose_change / propose_test, which only create a
    proposal that a human must approve.
  - Its output is small (the free LLM tier allows few tokens per minute), and
    secrets are redacted before the text can reach the LLM.
"""

import json
import re

from app.core.database import get_db
from app.modules.agents.analyzer import analyze_source
from app.modules.approvals import service as approvals
from app.modules.guardrails import service as guardrails
from app.modules.rag import retriever

MAX_TOOL_CHARS = 2200
READ_MAX_LINES = 80
_PLACEHOLDER = re.compile(r"\[REDACTED:\w+\]")


def _clip(text: str, limit: int = MAX_TOOL_CHARS) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n... [truncated, {len(text) - limit} more characters]"


def _safe(text: str, tool: str) -> str:
    """Redact secrets and log indirect prompt injection in tool output."""
    guardrails.scan_context(text, where=f"tool:{tool}")
    return guardrails.sanitize_for_llm(text, where=f"tool:{tool}")


def search_repository(repo_id: str, query: str, top_k: int = 4, language: str | None = None) -> str:
    """Hybrid (semantic + keyword) search over the indexed code."""
    top_k = max(1, min(int(top_k), 6))
    hits, _ = retriever.retrieve(repo_id, query, top_k, mode="hybrid", rerank=True, language=language)
    if not hits:
        return "No matching code found."
    blocks = []
    for h in hits:
        m = h["metadata"]
        body = h["document"].split("\n\n", 1)[-1][:450]
        blocks.append(f"{m['path']} ({m['kind']} {m['name']}, lines {m['start_line']}-{m['end_line']})\n{body}")
    return _safe(_clip("\n\n---\n\n".join(blocks)), "search_repository")


def search_documentation(repo_id: str, query: str) -> str:
    """Search only documentation files (Markdown / text)."""
    hits, _ = retriever.retrieve(repo_id, query, 3, mode="hybrid", rerank=True, language="markdown")
    if not hits:
        hits, _ = retriever.retrieve(repo_id, query, 3, mode="hybrid", rerank=True, language="text")
    if not hits:
        return "No documentation found for that query."
    blocks = [
        f"{h['metadata']['path']} (lines {h['metadata']['start_line']}-{h['metadata']['end_line']})\n"
        + h["document"].split("\n\n", 1)[-1][:600]
        for h in hits
    ]
    return _safe(_clip("\n\n---\n\n".join(blocks)), "search_documentation")


def list_files(repo_id: str, path_prefix: str = "", limit: int = 120) -> str:
    """List file paths, optionally under a folder prefix."""
    query: dict = {"repo_id": repo_id}
    docs = get_db()["repo_files"].find(query, {"path": 1, "size_bytes": 1}).sort("path", 1)
    paths = [d for d in docs if d["path"].startswith(path_prefix or "")]
    if not paths:
        return f"No files under '{path_prefix}'."
    lines = [f"{d['path']} ({d['size_bytes']} B)" for d in paths[:limit]]
    if len(paths) > limit:
        lines.append(f"... and {len(paths) - limit} more files. Use a path_prefix to narrow down.")
    return _clip("\n".join(lines))


def _suggest_path(repo_id: str, path: str) -> str:
    """If the model used a slightly wrong path, point it at the closest real one."""
    name = path.replace("\\", "/").split("/")[-1]
    matches = [
        d["path"] for d in get_db()["repo_files"].find({"repo_id": repo_id, "name": name}, {"path": 1}).limit(3)
    ]
    return f" Did you mean: {', '.join(matches)}?" if matches else " Use list_files to see valid paths."


def read_file(repo_id: str, path: str, start_line: int = 1, max_lines: int = READ_MAX_LINES,
              run_id: str | None = None) -> str:
    """Read part of a file with line numbers.

    Shows the working-branch version, or the current agent run's own pending
    draft of the file if it has proposed a change to it.
    """
    content = approvals.read_draft(repo_id, path, run_id)
    if content is None:
        return f"File not found or not a text file: {path}.{_suggest_path(repo_id, path)}"
    lines = content.splitlines()
    start = max(1, int(start_line))
    count = max(1, min(int(max_lines), READ_MAX_LINES))
    selected = lines[start - 1 : start - 1 + count]
    numbered = "\n".join(f"{start + i:>4}| {ln}" for i, ln in enumerate(selected))
    footer = ""
    if start - 1 + count < len(lines):
        footer = f"\n... file has {len(lines)} lines; call read_file with start_line={start + count} for more."
    return _safe(_clip(f"{path} (lines {start}-{start + len(selected) - 1} of {len(lines)})\n{numbered}{footer}"), "read_file")


def get_function_details(repo_id: str, name: str) -> str:
    """Find a function, method or class by name and return its location and source."""
    matches = []
    for cf in get_db()["code_files"].find({"repo_id": repo_id, "parsed": True}):
        for fn in cf.get("functions", []):
            if fn["name"] == name:
                matches.append((cf["path"], "function", fn))
        for cls in cf.get("classes", []):
            if cls["name"] == name:
                matches.append((cf["path"], "class", cls))
            for method in cls.get("methods", []):
                if method["name"] == name:
                    matches.append((cf["path"], f"method of {cls['name']}", method))
    if not matches:
        return f"No function, method or class named '{name}' was found."
    blocks = []
    for path, kind, unit in matches[:3]:
        content = approvals.read_working(repo_id, path) or ""
        source = "\n".join(content.splitlines()[unit["start_line"] - 1 : unit["end_line"]])
        info = f"{path} — {kind} `{name}` (lines {unit['start_line']}-{unit['end_line']})"
        if unit.get("args"):
            info += f"\nargs: {', '.join(unit['args'])}"
        if unit.get("docstring"):
            info += f"\ndocstring: {unit['docstring'][:200]}"
        blocks.append(f"{info}\n{source[:1500]}")
    if len(matches) > 3:
        blocks.append(f"... {len(matches) - 3} more matches not shown.")
    return _safe(_clip("\n\n---\n\n".join(blocks)), "get_function_details")


def analyze_code(repo_id: str, path: str) -> str:
    """Run the static analyzer on one file and return its findings."""
    content = approvals.read_working(repo_id, path)
    if content is None:
        return f"File not found or not a text file: {path}."
    findings = analyze_source(path, content)
    if not findings:
        return f"{path}: no issues found by the static analyzer."
    lines = [f"[{f['severity']}] line {f['line']}: {f['message']} ({f['rule']})" for f in findings[:25]]
    if len(findings) > 25:
        lines.append(f"... {len(findings) - 25} more findings.")
    return _clip(f"{path}: {len(findings)} findings\n" + "\n".join(lines))


def scan_repository(repo_id: str, max_files: int = 400) -> str:
    """Run the static analyzer over every code file and summarise the worst problems."""
    rows = []
    totals = {"high": 0, "medium": 0, "low": 0}
    code_ext = (".py", ".js", ".jsx", ".ts", ".tsx", ".mjs")
    cursor = get_db()["repo_files"].find({"repo_id": repo_id, "is_text": True}, {"path": 1, "content": 1})
    for doc in cursor.limit(max_files):
        if not doc["path"].endswith(code_ext):
            continue
        content = approvals.read_working(repo_id, doc["path"]) or ""
        for f in analyze_source(doc["path"], content):
            totals[f["severity"]] += 1
            if f["severity"] in ("high", "medium"):
                rows.append((0 if f["severity"] == "high" else 1, doc["path"], f))
    rows.sort(key=lambda r: (r[0], r[1], r[2]["line"]))
    lines = [f"[{f['severity']}] {path}:{f['line']} {f['message']}" for _, path, f in rows[:30]]
    header = f"Static scan: {totals['high']} high, {totals['medium']} medium, {totals['low']} low findings."
    if not lines:
        return header + " No high or medium issues."
    return _clip(header + "\n" + "\n".join(lines))


def get_dependencies(repo_id: str) -> str:
    """Declared dependencies (requirements / package.json) and the most imported modules."""
    db = get_db()
    parts = []
    manifest_names = ("requirements.txt", "pyproject.toml", "package.json", "Pipfile", "setup.py")
    for doc in db["repo_files"].find({"repo_id": repo_id, "name": {"$in": list(manifest_names)}, "is_text": True}):
        content = doc.get("content", "")
        if doc["name"] == "package.json":
            try:
                data = json.loads(content)
                deps = {**data.get("dependencies", {}), **data.get("devDependencies", {})}
                content = "\n".join(f"{k} {v}" for k, v in deps.items())
            except ValueError:
                pass
        parts.append(f"{doc['path']}:\n{content[:700]}")

    counts: dict[str, int] = {}
    for cf in db["code_files"].find({"repo_id": repo_id, "parsed": True}, {"imports": 1}):
        for imp in cf.get("imports", []):
            root = (imp.get("module") or imp.get("name") or "").split(".")[0].split("/")[0]
            if root:
                counts[root] = counts.get(root, 0) + 1
    top = sorted(counts.items(), key=lambda kv: kv[1], reverse=True)[:20]
    if top:
        parts.append("Most imported modules: " + ", ".join(f"{name} ({n})" for name, n in top))
    return _safe(_clip("\n\n".join(parts) or "No dependency information found."), "get_dependencies")


def propose_edit(owner_id: str, repo_id: str, path: str, old_text: str, new_text: str,
                 rationale: str, *, agent: str = "agent", run_id: str | None = None) -> str:
    """Propose replacing one exact piece of text in a file (a small, targeted fix)."""
    current = approvals.read_draft(repo_id, path, run_id)
    if current is None:
        return f"File not found: {path}.{_suggest_path(repo_id, path)} Use propose_new_file to create a file."
    if not old_text:
        return "Edit rejected: old_text is empty."

    # The model only ever sees secrets as [REDACTED:type] placeholders. Turn each
    # placeholder into a wildcard so it can still edit (and remove) such a line.
    pieces = _PLACEHOLDER.split(old_text)
    pattern = re.compile(r"[^\n]+?".join(re.escape(piece) for piece in pieces))
    matches = list(pattern.finditer(current))
    if not matches:
        return (
            "Edit rejected: old_text was not found in the file. Copy it exactly from "
            "read_file output (without the line-number prefix), including indentation."
        )
    if len(matches) > 1:
        return f"Edit rejected: old_text appears {len(matches)} times. Include more surrounding lines so it is unique."
    if _PLACEHOLDER.search(new_text):
        return (
            "Edit rejected: new_text still contains a [REDACTED:...] placeholder. "
            "Replace the hardcoded secret with a safe alternative, e.g. os.environ[...]."
        )
    start, end = matches[0].span()
    return propose_change(
        owner_id, repo_id, path, current[:start] + new_text + current[end:], rationale,
        kind="fix", agent=agent, run_id=run_id,
    )


def propose_change(owner_id: str, repo_id: str, path: str, new_content: str, rationale: str,
                   *, kind: str = "fix", agent: str = "agent", run_id: str | None = None) -> str:
    """Create a change proposal (pending human approval). Never edits the repository."""
    try:
        result = approvals.create_proposal(
            owner_id, repo_id, path=path, new_content=new_content, rationale=rationale,
            kind=kind, agent=agent, run_id=run_id,
        )
    except ValueError as exc:
        return f"Proposal rejected: {exc}"
    note = f" Warnings: {'; '.join(result['checks'])}" if result["checks"] else ""
    return (
        f"Proposal {result['proposal_id']} created for {result['path']} "
        f"(+{result['additions']} / -{result['deletions']}). It is waiting for human approval.{note}"
    )
