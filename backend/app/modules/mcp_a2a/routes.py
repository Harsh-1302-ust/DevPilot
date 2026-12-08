from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field

from app.core.audit import audit
from app.core.security import bearer_scheme, decode_access_token, get_current_user
from app.modules.mcp_a2a import a2a_client, a2a_server, mcp_client
from app.modules.repositories.service import get_repo

router = APIRouter(tags=["MCP and A2A"])


# =========================================================================== #
# MCP: DevPilot as an MCP host talking to its own MCP server
# =========================================================================== #
class McpCallRequest(BaseModel):
    name: str = Field(..., min_length=1, max_length=80)
    arguments: dict = {}
    # Must be true to let the MCP server run tests (executes repository code).
    confirm_tests: bool = False


@router.get("/api/repositories/{repo_id}/mcp")
def mcp_discover(repo_id: str, current_user: dict = Depends(get_current_user)):
    """Tool discovery: list the tools, resources and prompts the MCP server offers."""
    get_repo(current_user["user_id"], repo_id)
    try:
        return mcp_client.discover(current_user["user_id"], repo_id)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"MCP server error: {exc}"[:300])


@router.post("/api/repositories/{repo_id}/mcp/call")
def mcp_call(repo_id: str, body: McpCallRequest, current_user: dict = Depends(get_current_user)):
    """Tool invocation through the MCP protocol."""
    get_repo(current_user["user_id"], repo_id)
    return mcp_client.call_tool(
        current_user["user_id"], repo_id, body.name, body.arguments, allow_tests=body.confirm_tests
    )


@router.get("/api/repositories/{repo_id}/mcp/resource")
def mcp_resource(repo_id: str, uri: str, current_user: dict = Depends(get_current_user)):
    get_repo(current_user["user_id"], repo_id)
    try:
        return mcp_client.read_resource(current_user["user_id"], repo_id, uri)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, f"MCP server error: {exc}"[:300])


# =========================================================================== #
# A2A server: agent cards are public, task endpoints need a bearer token
# =========================================================================== #
def _base_url(request: Request) -> str:
    return str(request.base_url).rstrip("/")


@router.get("/.well-known/agent-card.json")
def default_agent_card(request: Request):
    return a2a_server.agent_card("code-reviewer", _base_url(request))


@router.get("/a2a/agents")
def discover_agents(request: Request):
    """Agent discovery: every agent this server hosts, with its card."""
    return a2a_server.all_cards(_base_url(request))


@router.get("/a2a/{agent_id}/.well-known/agent-card.json")
def agent_card(agent_id: str, request: Request):
    if agent_id not in a2a_server.AGENTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown agent")
    return a2a_server.agent_card(agent_id, _base_url(request))


@router.post("/a2a/{agent_id}")
async def a2a_rpc(agent_id: str, request: Request,
                  credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)):
    """JSON-RPC 2.0 endpoint: message/send, tasks/get, tasks/cancel."""
    user = decode_access_token(credentials.credentials)
    if agent_id not in a2a_server.AGENTS:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown agent")
    try:
        body = await request.json()
    except Exception:  # noqa: BLE001
        return {"jsonrpc": "2.0", "id": None,
                "error": {"code": a2a_server.PARSE_ERROR, "message": "Invalid JSON"}}
    return a2a_server.handle_rpc(agent_id, user["user_id"], body)


# =========================================================================== #
# A2A client: used by the UI to delegate a task to an agent
# =========================================================================== #
class DelegateRequest(BaseModel):
    agent_id: str = Field("code-reviewer", max_length=60)
    text: str = Field(..., min_length=3, max_length=6000)
    timeout_seconds: int = Field(60, ge=1, le=180)
    # Optional: the card URL of an external A2A agent. Empty = this server's agent.
    card_url: str | None = Field(None, max_length=300, pattern=r"^https?://")
    # Token for the external agent, if it needs one. DevPilot's own token is
    # never sent to an external URL.
    external_token: str | None = Field(None, max_length=2000)


@router.post("/api/a2a/delegate")
def delegate(body: DelegateRequest, request: Request,
             credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme)):
    """Discover an agent by its card, send it a task over A2A, and wait for the result."""
    user = decode_access_token(credentials.credentials)
    base = _base_url(request)
    if body.card_url:
        card_url, token = body.card_url, body.external_token or ""
    else:
        if body.agent_id not in a2a_server.AGENTS:
            raise HTTPException(status.HTTP_404_NOT_FOUND, "Unknown agent")
        card_url, token = f"{base}/a2a/{body.agent_id}/.well-known/agent-card.json", credentials.credentials
    try:
        card = a2a_client.fetch_card(card_url)
        if not body.card_url and not str(card.get("url", "")).startswith(base):
            raise HTTPException(status.HTTP_502_BAD_GATEWAY, "Agent card points to an unexpected URL")
        result = a2a_client.delegate(card, token, body.text, body.timeout_seconds)
    except a2a_client.A2AClientError as exc:
        raise HTTPException(status.HTTP_502_BAD_GATEWAY, str(exc)[:300])
    audit(user["user_id"], "a2a.delegate", card.get("name", body.agent_id),
          state=result["task"]["status"]["state"], timed_out=result["timed_out"])
    return {"card": card, **result}


@router.get("/api/a2a/tasks")
def a2a_tasks(current_user: dict = Depends(get_current_user)):
    return a2a_server.list_tasks(current_user["user_id"])
