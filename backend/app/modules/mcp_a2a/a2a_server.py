"""A2A (Agent-to-Agent) server side.

MCP connects an agent to *tools*. A2A connects an agent to *other agents*:
independent services that may be built by another team, in another framework.
An A2A agent publishes an "agent card" (who am I, what can I do, where to
call me), and other agents send it tasks over JSON-RPC.

This module exposes two DevPilot agents over A2A:
  - code-reviewer     reviews a piece of code or a diff
  - security-auditor  static analysis + LLM summary of security problems

Implemented parts of the A2A protocol (JSON-RPC 2.0 over HTTP):
  agent card discovery          GET  /.well-known/agent-card.json, /a2a/agents
  message/send                  create a task from a message
  tasks/get                     read a task (state, artifacts, history)
  tasks/cancel                  cancel a task that is still running

Task lifecycle:  submitted -> working -> completed | failed | canceled

The shapes follow the A2A specification. This is a hand-written server rather
than the a2a-sdk package, to keep dependencies small; streaming and push
notifications are not implemented and the agent card says so.
"""

import threading
import uuid
from datetime import datetime, timezone

from app.core.config import settings
from app.core.database import get_db
from app.integrations.groq import client as groq
from app.modules.agents.analyzer import analyze_source
from app.modules.guardrails import detectors
from app.modules.guardrails import service as guardrails
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context

PROTOCOL_VERSION = "0.3.0"
MAX_INPUT_CHARS = 6000
TERMINAL_STATES = {"completed", "failed", "canceled", "rejected"}

AGENTS: dict[str, dict] = {
    "code-reviewer": {
        "name": "DevPilot Code Reviewer",
        "description": "Reviews a code snippet or a unified diff and reports bugs, risks and improvements.",
        "skills": [{
            "id": "review_code",
            "name": "Code review",
            "description": "Review code or a diff and list findings by severity.",
            "tags": ["code-review", "quality"],
            "examples": ["Review this function for bugs: def div(a, b): return a / b"],
        }],
    },
    "security-auditor": {
        "name": "DevPilot Security Auditor",
        "description": "Runs static security checks on Python code and explains the findings.",
        "skills": [{
            "id": "audit_security",
            "name": "Security audit",
            "description": "Find vulnerabilities such as injection, unsafe eval and hardcoded secrets.",
            "tags": ["security", "static-analysis"],
            "examples": ["Audit this code: import os; os.system(user_input)"],
        }],
    },
}


# JSON-RPC / A2A error codes
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS = -32700, -32600, -32601, -32602
TASK_NOT_FOUND, TASK_NOT_CANCELABLE = -32001, -32002


class A2AError(Exception):
    def __init__(self, code: int, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _tasks():
    return get_db()["a2a_tasks"]


# --------------------------------------------------------------------------- #
# agent cards (discovery)
# --------------------------------------------------------------------------- #
def agent_card(agent_id: str, base_url: str) -> dict:
    agent = AGENTS[agent_id]
    return {
        "protocolVersion": PROTOCOL_VERSION,
        "name": agent["name"],
        "description": agent["description"],
        "url": f"{base_url.rstrip('/')}/a2a/{agent_id}",
        "preferredTransport": "JSONRPC",
        "version": "1.0.0",
        "provider": {"organization": "DevPilot"},
        "capabilities": {"streaming": False, "pushNotifications": False, "stateTransitionHistory": True},
        "defaultInputModes": ["text/plain"],
        "defaultOutputModes": ["text/markdown"],
        "skills": agent["skills"],
        "securitySchemes": {"bearer": {"type": "http", "scheme": "bearer", "bearerFormat": "JWT"}},
        "security": [{"bearer": []}],
    }


def all_cards(base_url: str) -> list[dict]:
    return [{"id": agent_id, **agent_card(agent_id, base_url)} for agent_id in AGENTS]


# --------------------------------------------------------------------------- #
# tasks
# --------------------------------------------------------------------------- #
def _to_task(doc: dict) -> dict:
    """MongoDB document -> A2A Task object."""
    status: dict = {"state": doc["state"], "timestamp": doc["updated_at"]}
    if doc.get("status_message"):
        status["message"] = {
            "kind": "message", "role": "agent", "messageId": uuid.uuid4().hex,
            "parts": [{"kind": "text", "text": doc["status_message"]}],
        }
    return {
        "kind": "task",
        "id": doc["task_id"],
        "contextId": doc["context_id"],
        "status": status,
        "artifacts": doc.get("artifacts", []),
        "history": doc.get("history", []),
        "metadata": {"agent": doc["agent_id"], "transitions": doc.get("transitions", [])},
    }


def _set_state(task_id: str, state: str, *, message: str | None = None, artifacts: list | None = None,
               only_if_active: bool = True) -> bool:
    """Move a task to a new state. Returns False if it was already finished."""
    query: dict = {"task_id": task_id}
    if only_if_active:
        query["state"] = {"$nin": list(TERMINAL_STATES)}
    now = _now()
    update: dict = {
        "$set": {"state": state, "updated_at": now, "status_message": message},
        "$push": {"transitions": {"state": state, "at": now}},
    }
    if artifacts is not None:
        update["$set"]["artifacts"] = artifacts
    return _tasks().update_one(query, update).modified_count == 1


def _text_of(message: dict) -> str:
    parts = message.get("parts") or []
    return "\n".join(p.get("text", "") for p in parts if p.get("kind", "text") == "text").strip()


def _run_task(task_id: str, agent_id: str, owner_id: str, text: str) -> None:
    """Worker thread: do the agent's job and record the result on the task."""
    if not _set_state(task_id, "working"):
        return
    try:
        if detectors.has_high_severity(detectors.detect_injection(text)):
            guardrails.log_event("prompt_injection", "blocked", detectors.detect_injection(text),
                                 user_id=owner_id, where="a2a")
            _set_state(task_id, "failed", message="The message was rejected by the prompt-injection guardrail.")
            return
        code, _ = detectors.redact_secrets(text[:MAX_INPUT_CHARS])
        system, version = get_prompt("a2a_reviewer")
        prompt = f"CODE TO REVIEW:\n{code}"
        if agent_id == "security-auditor":
            findings = analyze_source("snippet.py", code)
            listed = "\n".join(f"- [{f['severity']}] line {f['line']}: {f['message']}" for f in findings[:20])
            prompt = (
                "Focus on security only. Static analysis findings:\n"
                f"{listed or '- none'}\n\n{prompt}"
            )
        with trace_context(user_id=owner_id, kind="a2a", agent=agent_id,
                           prompt_name="a2a_reviewer", prompt_version=version, trace_id=task_id):
            answer = groq.generate(prompt, system=system, model=settings.groq_fast_model)
        answer = guardrails.sanitize_output(answer)
        artifact = {
            "artifactId": uuid.uuid4().hex,
            "name": "security-report" if agent_id == "security-auditor" else "code-review",
            "description": f"Result produced by {AGENTS[agent_id]['name']}",
            "parts": [{"kind": "text", "text": answer}],
        }
        _set_state(task_id, "completed", artifacts=[artifact])
    except Exception as exc:  # noqa: BLE001
        _set_state(task_id, "failed", message=f"{type(exc).__name__}: {exc}"[:300])


def send_message(agent_id: str, owner_id: str, params: dict) -> dict:
    """message/send: validate the message, create a task and start working on it."""
    message = (params or {}).get("message")
    if not isinstance(message, dict):
        raise A2AError(INVALID_PARAMS, "params.message is required")
    text = _text_of(message)
    if not text:
        raise A2AError(INVALID_PARAMS, "The message must contain a non-empty text part")
    if not groq.is_configured():
        raise A2AError(INVALID_REQUEST, "The agent's LLM is not configured")

    now = _now()
    task_id = uuid.uuid4().hex
    user_message = {
        "kind": "message", "role": "user",
        "messageId": message.get("messageId") or uuid.uuid4().hex,
        "parts": [{"kind": "text", "text": text[:MAX_INPUT_CHARS]}],
        "taskId": task_id,
    }
    doc = {
        "task_id": task_id,
        "context_id": message.get("contextId") or uuid.uuid4().hex,
        "agent_id": agent_id,
        "owner_id": owner_id,
        "state": "submitted",
        "status_message": None,
        "artifacts": [],
        "history": [user_message],
        "transitions": [{"state": "submitted", "at": now}],
        "created_at": datetime.now(timezone.utc),
        "updated_at": now,
    }
    _tasks().insert_one(doc)
    threading.Thread(target=_run_task, args=(task_id, agent_id, owner_id, text), daemon=True).start()
    return _to_task(doc)


def _find(owner_id: str, params: dict) -> dict:
    task_id = (params or {}).get("id")
    if not task_id:
        raise A2AError(INVALID_PARAMS, "params.id is required")
    doc = _tasks().find_one({"task_id": task_id, "owner_id": owner_id})
    if not doc:
        raise A2AError(TASK_NOT_FOUND, "Task not found")
    return doc


def get_task(owner_id: str, params: dict) -> dict:
    return _to_task(_find(owner_id, params))


def cancel_task(owner_id: str, params: dict) -> dict:
    doc = _find(owner_id, params)
    if doc["state"] in TERMINAL_STATES:
        raise A2AError(TASK_NOT_CANCELABLE, f"Task is already {doc['state']}")
    _set_state(doc["task_id"], "canceled", message="Canceled by the client")
    return _to_task(_find(owner_id, params))


def handle_rpc(agent_id: str, owner_id: str, body) -> dict:
    """Dispatch one JSON-RPC request and build the JSON-RPC response."""
    request_id = body.get("id") if isinstance(body, dict) else None
    try:
        if not isinstance(body, dict) or body.get("jsonrpc") != "2.0" or not isinstance(body.get("method"), str):
            raise A2AError(INVALID_REQUEST, "Not a valid JSON-RPC 2.0 request")
        method, params = body["method"], body.get("params") or {}
        if method == "message/send":
            result = send_message(agent_id, owner_id, params)
        elif method == "tasks/get":
            result = get_task(owner_id, params)
        elif method == "tasks/cancel":
            result = cancel_task(owner_id, params)
        else:
            raise A2AError(METHOD_NOT_FOUND, f"Method not found: {method}")
        return {"jsonrpc": "2.0", "id": request_id, "result": result}
    except A2AError as exc:
        return {"jsonrpc": "2.0", "id": request_id, "error": {"code": exc.code, "message": exc.message}}


def list_tasks(owner_id: str, limit: int = 30) -> list[dict]:
    docs = _tasks().find({"owner_id": owner_id}).sort("created_at", -1).limit(limit)
    return [_to_task(d) for d in docs]
