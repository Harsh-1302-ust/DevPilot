"""LLM call tracing.

Every call to the LLM (chat, RAG answer, agent step, evaluation judge) is
written to the `llm_calls` collection with model, token usage, latency, status
and which prompt version was used. The monitoring dashboard is built from
aggregations over this collection.

Who made the call (user, repo, feature, trace id) travels in a context
variable, so the low-level client does not need those passed through every
function signature.
"""

import contextvars
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone

from app.core.database import get_db

_context: contextvars.ContextVar[dict] = contextvars.ContextVar("llm_context", default={})


def new_trace_id() -> str:
    return uuid.uuid4().hex


@contextmanager
def trace_context(**fields):
    """Attach fields (user_id, repo_id, kind, trace_id, ...) to LLM calls made inside."""
    merged = {**_context.get(), **{k: v for k, v in fields.items() if v is not None}}
    token = _context.set(merged)
    try:
        yield merged
    finally:
        _context.reset(token)


def current_context() -> dict:
    return dict(_context.get())


def record_llm_call(
    *,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    latency_ms: float = 0.0,
    status: str = "ok",
    error: str | None = None,
    input_preview: str = "",
    output_preview: str = "",
    **extra,
) -> None:
    ctx = current_context()
    doc = {
        "user_id": ctx.get("user_id"),
        "repo_id": ctx.get("repo_id"),
        "kind": ctx.get("kind", "other"),
        "trace_id": ctx.get("trace_id"),
        "agent": ctx.get("agent"),
        "prompt_name": ctx.get("prompt_name"),
        "prompt_version": ctx.get("prompt_version"),
        "model": model,
        "input_tokens": int(input_tokens or 0),
        "output_tokens": int(output_tokens or 0),
        "latency_ms": round(float(latency_ms), 1),
        "status": status,
        "error": (error or "")[:500] or None,
        "input_preview": input_preview[:300],
        "output_preview": output_preview[:300],
        "created_at": datetime.now(timezone.utc),
        **extra,
    }
    try:
        get_db()["llm_calls"].insert_one(doc)
    except Exception:
        pass  # tracing must never break the request it is observing


def record_tool_call(
    *, tool: str, args: dict, latency_ms: float, status: str = "ok",
    error: str | None = None, result_preview: str = "",
) -> None:
    ctx = current_context()
    try:
        get_db()["tool_calls"].insert_one(
            {
                "user_id": ctx.get("user_id"),
                "repo_id": ctx.get("repo_id"),
                "trace_id": ctx.get("trace_id"),
                "agent": ctx.get("agent"),
                "tool": tool,
                "args": {k: str(v)[:200] for k, v in (args or {}).items()},
                "latency_ms": round(float(latency_ms), 1),
                "status": status,
                "error": (error or "")[:300] or None,
                "result_preview": result_preview[:300],
                "created_at": datetime.now(timezone.utc),
            }
        )
    except Exception:
        pass
