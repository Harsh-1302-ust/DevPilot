"""ADK-facing tools.

Each function here is what the LLM sees: its name, type hints and docstring
become the tool description. The real work is done by repo_tools.py.

Who is calling (user, repository, run) comes from the ADK session state via
`tool_context`, never from the LLM, so the model cannot point a tool at a
different repository.

Security:
  - TOOL_POLICY is a least-privilege table: each agent may call only the tools
    listed for it. `enforce_tool_policy` checks it before every tool call, even
    though each agent is also only given its own tools (defence in depth).
  - Every call is timed and recorded in `tool_calls`.
  - A tool that raises returns an error string to the model instead of
    crashing the run, so the agent can try something else.
"""

import functools
import time

from google.adk.tools import ToolContext

from app.core.config import settings
from app.integrations.groq import client as groq
from app.modules.agents import repo_tools
from app.modules.guardrails import service as guardrails
from app.modules.llmops.tracer import record_tool_call, trace_context

READ_TOOLS = {
    "search_repository", "search_documentation", "list_files", "read_file",
    "get_function_details", "analyze_code", "scan_repository", "get_dependencies",
}

# agent name -> tools it is allowed to call
TOOL_POLICY: dict[str, set[str]] = {
    "devpilot_agent": READ_TOOLS | {"generate_tests"},
    "planner": {"list_files", "get_dependencies"},
    "code_analysis": READ_TOOLS,
    "security": READ_TOOLS,
    "developer": {"read_file", "get_function_details", "search_repository", "propose_edit", "propose_new_file"},
    "tester": {"read_file", "get_function_details", "list_files", "propose_new_file"},
    "reviewer": {"read_file"},
    "supervisor_report": set(),
}


# Reads each agent may make per run. Every read is re-sent to the model on the
# next call, so an unlimited number of reads is what makes the runs slow.
READ_BUDGET = {"developer": 6}


def enforce_tool_policy(tool, args: dict, tool_context: ToolContext):
    """before_tool_callback: block any tool the calling agent is not allowed to use."""
    agent = tool_context.agent_name
    if tool.name not in TOOL_POLICY.get(agent, set()):
        guardrails.log_event(
            "tool_permission", "blocked",
            [{"agent": agent, "tool": tool.name}], where=f"tool:{tool.name}",
        )
        return {"error": f"Agent '{agent}' is not permitted to call '{tool.name}'."}
    budget = READ_BUDGET.get(agent)
    if budget is not None and tool.name in READ_TOOLS:
        key = f"{agent}_reads"
        used = tool_context.state.get(key, 0) + 1
        tool_context.state[key] = used
        if used > budget:
            return {"error": f"Read limit of {budget} reached. Write your proposal now from the files you already read."}
    return None


def _scope(tool_context: ToolContext) -> tuple[str, str, str | None]:
    state = tool_context.state
    return state["owner_id"], state["repo_id"], state.get("run_id")


def traced(fn):
    """Record the call (latency, status, arguments) and turn exceptions into text."""

    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        tool_context = kwargs.get("tool_context")
        agent = tool_context.agent_name if tool_context is not None else None
        shown = {k: v for k, v in kwargs.items() if k != "tool_context"}
        start = time.perf_counter()
        status, error = "ok", None
        with trace_context(agent=agent):
            try:
                result = fn(*args, **kwargs)
            except Exception as exc:  # noqa: BLE001
                status, error = "error", f"{type(exc).__name__}: {exc}"
                result = f"Tool error: {error}"
            record_tool_call(
                tool=fn.__name__, args=shown, latency_ms=(time.perf_counter() - start) * 1000,
                status=status, error=error, result_preview=str(result),
            )
        return result

    return wrapper


# --------------------------------------------------------------------------- #
# read-only tools
# --------------------------------------------------------------------------- #
@traced
def search_repository(query: str, tool_context: ToolContext) -> str:
    """Search the repository's code by meaning and keywords.

    Args:
        query: What to look for, e.g. "password hashing" or a function name.

    Returns:
        The best matching code chunks with file paths and line numbers.
    """
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.search_repository(repo_id, query)


@traced
def search_documentation(query: str, tool_context: ToolContext) -> str:
    """Search the repository's documentation files (README, docs, Markdown).

    Args:
        query: What to look for in the documentation.
    """
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.search_documentation(repo_id, query)


@traced
def list_files(path_prefix: str, tool_context: ToolContext) -> str:
    """List the files in the repository.

    Args:
        path_prefix: Folder prefix to list, e.g. "app/". Use "" for the whole repository.
    """
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.list_files(repo_id, path_prefix or "")


@traced
def read_file(path: str, start_line: int, tool_context: ToolContext) -> str:
    """Read up to 80 lines of a file, with line numbers.

    Args:
        path: Repository-relative file path exactly as shown by list_files.
        start_line: First line to read. Use 1 for the beginning of the file.
    """
    _, repo_id, run_id = _scope(tool_context)
    return repo_tools.read_file(repo_id, path, start_line or 1, run_id=run_id)


@traced
def get_function_details(name: str, tool_context: ToolContext) -> str:
    """Find a function, method or class by its exact name and show its source.

    Args:
        name: The function, method or class name, e.g. "login_user".
    """
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.get_function_details(repo_id, name)


@traced
def analyze_code(path: str, tool_context: ToolContext) -> str:
    """Run the static analyzer on one file to find bugs and security issues.

    Args:
        path: Repository-relative file path.
    """
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.analyze_code(repo_id, path)


@traced
def scan_repository(tool_context: ToolContext) -> str:
    """Run the static analyzer over the whole repository and list the worst findings."""
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.scan_repository(repo_id)


@traced
def get_dependencies(tool_context: ToolContext) -> str:
    """Show the project's declared dependencies and its most imported modules."""
    _, repo_id, _ = _scope(tool_context)
    return repo_tools.get_dependencies(repo_id)


# --------------------------------------------------------------------------- #
# proposal tools (create a proposal for human approval; never edit the repo)
# --------------------------------------------------------------------------- #
@traced
def propose_edit(path: str, old_text: str, new_text: str, rationale: str, tool_context: ToolContext) -> str:
    """Propose a targeted fix: replace one exact piece of text in an existing file.

    The change is NOT applied. It becomes a proposal that a human must approve.

    Args:
        path: Repository-relative path of the file to change.
        old_text: The exact existing text to replace (copy it from read_file, without line numbers). Must be unique in the file.
        new_text: The replacement text.
        rationale: One or two sentences explaining why this change is needed.
    """
    owner_id, repo_id, run_id = _scope(tool_context)
    return repo_tools.propose_edit(
        owner_id, repo_id, path, old_text, new_text, rationale,
        agent=tool_context.agent_name, run_id=run_id,
    )


@traced
def propose_new_file(path: str, content: str, rationale: str, tool_context: ToolContext) -> str:
    """Propose creating a new file (for example a test file).

    The file is NOT created. It becomes a proposal that a human must approve.

    Args:
        path: Repository-relative path for the new file, e.g. "tests/test_auth.py".
        content: The complete file content.
        rationale: One or two sentences explaining what the file is for.
    """
    owner_id, repo_id, run_id = _scope(tool_context)
    kind = "test" if "test" in path.lower() else "fix"
    return repo_tools.propose_change(
        owner_id, repo_id, path, content, rationale,
        kind=kind, agent=tool_context.agent_name, run_id=run_id,
    )


@traced
def generate_tests(path: str, target: str, tool_context: ToolContext) -> str:
    """Write pytest unit tests for a function or class and save them as a proposal.

    Args:
        path: Repository-relative path of the source file.
        target: Name of the function or class to test.
    """
    owner_id, repo_id, run_id = _scope(tool_context)
    source = repo_tools.get_function_details(repo_id, target)
    if source.startswith("No function"):
        return source
    module = path[:-3].replace("/", ".") if path.endswith(".py") else path
    with trace_context(kind="generate_tests"):
        code = groq.generate(
            f"Write pytest unit tests for `{target}` from the module `{module}`.\n\n{source}\n\n"
            "Return only the Python test file content, no explanation and no code fences.",
            system="You are a careful Python test engineer. Test behaviour, including edge cases.",
            model=settings.groq_fast_model,
        )
    code = code.strip()
    if code.startswith("```"):
        code = "\n".join(code.splitlines()[1:]).rsplit("```", 1)[0]
    test_path = f"tests/test_{target.lower()}.py"
    result = repo_tools.propose_change(
        owner_id, repo_id, test_path, code.strip() + "\n", f"Unit tests for {target} in {path}",
        kind="test", agent=tool_context.agent_name, run_id=run_id,
    )
    return f"{result}\nPreview:\n{code[:600]}"
