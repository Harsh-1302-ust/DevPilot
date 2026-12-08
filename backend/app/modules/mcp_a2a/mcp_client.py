"""MCP client: DevPilot's backend acting as an MCP host.

It launches the DevPilot MCP server as a subprocess (stdio transport), performs
the MCP handshake, and then either discovers what the server offers (tools,
resources, prompts) or invokes one tool.

Each call starts a fresh server process and closes it afterwards. That is
simple and safe (the server is scoped to one user + repository per launch),
at the cost of a short start-up delay per call.
"""

import asyncio
import os
import sys
import time

from mcp import Client, StdioServerParameters

from app.core.audit import audit
from app.modules.llmops.tracer import record_tool_call, trace_context

_BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))))
_CALL_TIMEOUT_SECONDS = 180


def _server_params(owner_id: str, repo_id: str, allow_tests: bool = False) -> StdioServerParameters:
    env = {
        **os.environ,
        "DEVPILOT_OWNER_ID": owner_id,
        "DEVPILOT_REPO_ID": repo_id,
        "DEVPILOT_ALLOW_TESTS": "1" if allow_tests else "0",
        "PYTHONIOENCODING": "utf-8",
    }
    return StdioServerParameters(
        command=sys.executable, args=["-m", "mcp_server.server"], cwd=_BACKEND_DIR, env=env,
    )


def _dump(model) -> dict:
    return model.model_dump(mode="json", by_alias=True, exclude_none=True)


async def _discover(params: StdioServerParameters) -> dict:
    async with Client(params) as client:
        tools = await client.list_tools()
        resources = await client.list_resources()
        prompts = await client.list_prompts()
        info = client.server_info
        return {
            "server": {"name": getattr(info, "name", "devpilot"), "version": getattr(info, "version", "")},
            "transport": "stdio",
            "tools": [_dump(t) for t in tools.tools],
            "resources": [_dump(r) for r in resources.resources],
            "prompts": [_dump(p) for p in prompts.prompts],
        }


async def _call(params: StdioServerParameters, name: str, arguments: dict) -> dict:
    async with Client(params) as client:
        result = await asyncio.wait_for(client.call_tool(name, arguments), _CALL_TIMEOUT_SECONDS)
        data = _dump(result)
        text = "\n".join(
            block.get("text", "") for block in data.get("content", []) if block.get("type") == "text"
        )
        return {"is_error": bool(data.get("isError", False)), "text": text}


async def _read_resource(params: StdioServerParameters, uri: str) -> dict:
    async with Client(params) as client:
        data = _dump(await client.read_resource(uri))
        text = "\n".join(c.get("text", "") for c in data.get("contents", []))
        return {"uri": uri, "text": text}


def discover(owner_id: str, repo_id: str) -> dict:
    """Tool discovery: ask the server what it offers."""
    return asyncio.run(_discover(_server_params(owner_id, repo_id)))


def call_tool(owner_id: str, repo_id: str, name: str, arguments: dict, allow_tests: bool = False) -> dict:
    """Tool invocation, recorded in the tool-call log and the audit trail."""
    start = time.perf_counter()
    status, error, result = "ok", None, {}
    try:
        result = asyncio.run(_call(_server_params(owner_id, repo_id, allow_tests), name, arguments))
        if result["is_error"]:
            status, error = "error", result["text"][:300]
    except Exception as exc:  # noqa: BLE001
        status, error = "error", f"{type(exc).__name__}: {exc}"
        result = {"is_error": True, "text": error}
    latency_ms = (time.perf_counter() - start) * 1000
    with trace_context(user_id=owner_id, repo_id=repo_id, agent="mcp_client"):
        record_tool_call(tool=f"mcp:{name}", args=arguments, latency_ms=latency_ms,
                         status=status, error=error, result_preview=result.get("text", ""))
    audit(owner_id, "mcp.call_tool", name, repo_id=repo_id, status=status)
    return {**result, "latency_ms": round(latency_ms)}


def read_resource(owner_id: str, repo_id: str, uri: str) -> dict:
    return asyncio.run(_read_resource(_server_params(owner_id, repo_id), uri))
