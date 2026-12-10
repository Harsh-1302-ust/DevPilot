"""Running ADK agents and recording what they do.

An agent run is stored in the `agent_runs` collection. While the agent works,
every ADK event is converted into small "steps" (thought, tool call, tool
result, message) and appended to the run document, so the UI can show the
execution live by polling.

Lifecycle of a run:  queued -> running -> completed | error

The run executes in a worker thread with its own asyncio event loop, so a
long agent run never blocks the web server.
"""

import os

# LiteLLM tries to download a price list at import time. Behind the corporate
# proxy that fails slowly, so tell it to use its bundled copy instead.
os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")

import asyncio  # noqa: E402
import re  # noqa: E402
import time  # noqa: E402
import warnings  # noqa: E402
from datetime import datetime, timezone  # noqa: E402

from bson import ObjectId  # noqa: E402
from google.adk.agents.run_config import RunConfig  # noqa: E402
from google.adk.models.lite_llm import LiteLlm  # noqa: E402
from google.adk.runners import Runner  # noqa: E402
from google.adk.sessions import InMemorySessionService  # noqa: E402
from google.genai import types  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.core.database import get_db  # noqa: E402
from app.core.logging import logger  # noqa: E402
from app.modules.guardrails import service as guardrails  # noqa: E402
from app.modules.llmops.tracer import new_trace_id, record_llm_call, trace_context  # noqa: E402

warnings.filterwarnings("ignore", message=".*deprecated.*", module="google.adk.*")
warnings.filterwarnings("ignore", category=UserWarning, module="google.adk.*")

APP_NAME = "devpilot"
_STEP_TEXT_LIMIT = 1500


def _runs():
    return get_db()["agent_runs"]


# --------------------------------------------------------------------------- #
# model + tracing callbacks
# --------------------------------------------------------------------------- #
_MAX_ATTEMPTS = 6
_RETRYABLE_GENERATION_ERRORS = ("parsing failed", "tool call validation", "failed_generation", "failed to call a function")


def _rate_limit_wait(message: str) -> float | None:
    """Seconds to wait if this is a rate-limit error, else None."""
    lowered = message.lower()
    if "rate limit" not in lowered and "ratelimit" not in lowered and "429" not in lowered:
        return None
    # Groq says e.g. "Please try again in 12.34s" (or "1m2.5s").
    match = re.search(r"try again in (?:(\d+)m)?([\d.]+)s", lowered)
    if match:
        return min(int(match.group(1) or 0) * 60 + float(match.group(2)) + 1.0, 90.0)
    return 30.0


class ResilientLiteLlm(LiteLlm):
    """LiteLlm that survives the free tier.

    - Rate limit (429): wait exactly as long as Groq asks, then retry. The free
      tier allows 8,000 tokens per minute per model, so an agent loop regularly
      has to pause; that is normal, not a failure.
    - Malformed tool call ("Parsing failed", "Tool call validation failed"):
      small open models occasionally emit a broken tool call. Asking again
      usually works.
    Any other error is raised immediately.
    """

    async def generate_content_async(self, llm_request, stream: bool = False):
        for attempt in range(1, _MAX_ATTEMPTS + 1):
            try:
                async for response in super().generate_content_async(llm_request, stream):
                    yield response
                return
            except Exception as exc:  # noqa: BLE001
                message = str(exc)
                wait = _rate_limit_wait(message)
                malformed = any(marker in message.lower() for marker in _RETRYABLE_GENERATION_ERRORS)
                if attempt == _MAX_ATTEMPTS or (wait is None and not malformed):
                    raise
                record_llm_call(
                    model=self.model, status="error",
                    error=("rate limited, retrying: " if wait else "malformed tool call, retrying: ") + message[:200],
                )
                await asyncio.sleep(wait if wait is not None else 1.5)


def make_model(model_name: str, max_tokens: int = 3500) -> LiteLlm:
    """A Groq model for ADK, through LiteLLM."""
    options: dict = {}
    if "gpt-oss" in model_name:
        options["reasoning_effort"] = "low"  # less hidden reasoning = fewer tokens
    return ResilientLiteLlm(
        model=f"groq/{model_name}",
        api_key=settings.groq_api_key,
        num_retries=0,          # retries are handled above, with the right wait
        timeout=120,
        temperature=0.2,
        max_tokens=max_tokens,  # the provider default (2048) truncates generated files
        **options,
    )


_call_started: dict[str, float] = {}


def before_model(callback_context, llm_request):
    _call_started[f"{callback_context.invocation_id}:{callback_context.agent_name}"] = time.perf_counter()
    return None


def after_model(callback_context, llm_response):
    key = f"{callback_context.invocation_id}:{callback_context.agent_name}"
    started = _call_started.pop(key, None)
    usage = llm_response.usage_metadata
    with trace_context(agent=callback_context.agent_name):
        record_llm_call(
            model=llm_response.model_version or "groq",
            input_tokens=getattr(usage, "prompt_token_count", 0) or 0,
            output_tokens=getattr(usage, "candidates_token_count", 0) or 0,
            latency_ms=(time.perf_counter() - started) * 1000 if started else 0,
            status="error" if llm_response.error_code else "ok",
            error=llm_response.error_message,
        )
    return None


# --------------------------------------------------------------------------- #
# run documents
# --------------------------------------------------------------------------- #
def create_run(owner_id: str, repo_id: str, kind: str, request: str) -> str:
    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "kind": kind,                 # single | team
        "request": request,
        "status": "queued",
        "steps": [],
        "stages": [],
        "final_answer": "",
        "error": None,
        "usage": {"input_tokens": 0, "output_tokens": 0, "llm_calls": 0, "tool_calls": 0},
        "trace_id": new_trace_id(),
        "created_at": datetime.now(timezone.utc),
        "finished_at": None,
    }
    return str(_runs().insert_one(doc).inserted_id)


def push_step(run_id: str, step: dict) -> None:
    step["at"] = datetime.now(timezone.utc)
    _runs().update_one({"_id": ObjectId(run_id)}, {"$push": {"steps": step}})


def set_stage(run_id: str, name: str, title: str, status: str, detail: str = "") -> None:
    """Create or update one stage of a multi-agent run (task tracking)."""
    now = datetime.now(timezone.utc)
    result = _runs().update_one(
        {"_id": ObjectId(run_id), "stages.name": name},
        {"$set": {"stages.$.status": status, "stages.$.detail": detail[:300], "stages.$.updated_at": now}},
    )
    if result.matched_count == 0:
        _runs().update_one(
            {"_id": ObjectId(run_id)},
            {"$push": {"stages": {"name": name, "title": title, "status": status,
                                  "detail": detail[:300], "started_at": now, "updated_at": now}}},
        )


def _event_steps(event) -> tuple[list[dict], str]:
    """Convert one ADK event to UI steps. Also returns its visible (non-thought) text."""
    steps: list[dict] = []
    visible = ""
    parts = event.content.parts if event.content and event.content.parts else []
    for part in parts:
        if getattr(part, "function_call", None):
            call = part.function_call
            args = {k: (str(v)[:300] + "…" if len(str(v)) > 300 else v) for k, v in (call.args or {}).items()}
            steps.append({"agent": event.author, "type": "tool_call", "name": call.name, "args": args})
        elif getattr(part, "function_response", None):
            resp = part.function_response
            payload = resp.response or {}
            text = str(payload.get("result", payload))[:_STEP_TEXT_LIMIT]
            steps.append({"agent": event.author, "type": "tool_result", "name": resp.name, "text": text})
        elif getattr(part, "text", None):
            if getattr(part, "thought", False):
                steps.append({"agent": event.author, "type": "thought", "text": part.text[:_STEP_TEXT_LIMIT]})
            else:
                visible += part.text
    if visible.strip():
        steps.append({"agent": event.author, "type": "message", "text": visible.strip()[:6000]})
    return steps, visible.strip()


class RunCanceled(Exception):
    """Raised inside a run when the user pressed Stop."""


def is_cancel_requested(run_id: str) -> bool:
    doc = _runs().find_one({"_id": ObjectId(run_id)}, {"cancel_requested": 1})
    return bool(doc and doc.get("cancel_requested"))


async def _execute(agent, run_id: str, owner_id: str, repo_id: str, request: str,
                   max_llm_calls: int, final_author: str | None) -> str:
    sessions = InMemorySessionService()
    session = await sessions.create_session(
        app_name=APP_NAME, user_id=owner_id,
        state={"owner_id": owner_id, "repo_id": repo_id, "run_id": run_id, "request": request},
    )
    runner = Runner(agent=agent, app_name=APP_NAME, session_service=sessions)
    message = types.Content(role="user", parts=[types.Part(text=request)])

    async def drive() -> str:
        final_text = ""
        async for event in runner.run_async(
            user_id=owner_id, session_id=session.id, new_message=message,
            run_config=RunConfig(max_llm_calls=max_llm_calls),
        ):
            steps, visible = _event_steps(event)
            inc = {"usage.tool_calls": sum(1 for s in steps if s["type"] == "tool_call")}
            usage = event.usage_metadata
            if usage:
                inc["usage.input_tokens"] = usage.prompt_token_count or 0
                inc["usage.output_tokens"] = usage.candidates_token_count or 0
                inc["usage.llm_calls"] = 1
            update: dict = {"$inc": inc}
            if steps:
                now = datetime.now(timezone.utc)
                update["$push"] = {"steps": {"$each": [{**s, "at": now} for s in steps]}}
            _runs().update_one({"_id": ObjectId(run_id)}, update)
            if visible and event.is_final_response() and (final_author is None or event.author == final_author):
                final_text = visible
        return final_text

    # The run is a task so a Stop can cancel it at once, even while it waits on a
    # rate limit or a slow LLM call. Cancelling the task interrupts those waits.
    task = asyncio.create_task(drive())
    stopped = {"by_user": False}
    watcher = asyncio.create_task(_watch_for_stop(run_id, task, stopped))
    try:
        return await task
    except asyncio.CancelledError:
        if stopped["by_user"]:
            raise RunCanceled()
        raise
    finally:
        watcher.cancel()


async def _watch_for_stop(run_id: str, task: asyncio.Task, stopped: dict) -> None:
    """Check the Stop flag once a second and cancel the run when it is set."""
    while not task.done():
        await asyncio.sleep(1.0)
        if await asyncio.to_thread(is_cancel_requested, run_id):
            stopped["by_user"] = True
            task.cancel()
            return


def run_agent_job(agent_factory, run_id: str, *, max_llm_calls: int = 12,
                  final_author: str | None = None) -> None:
    """Background entrypoint. `agent_factory()` builds the root agent for this run."""
    run = _runs().find_one({"_id": ObjectId(run_id)})
    if not run:
        return
    if is_cancel_requested(run_id):  # stopped while still queued
        _runs().update_one({"_id": run["_id"]},
                           {"$set": {"status": "canceled", "error": "Stopped by you.", "finished_at": datetime.now(timezone.utc)}})
        return
    _runs().update_one({"_id": run["_id"]}, {"$set": {"status": "running"}})
    kind = "agent" if run["kind"] == "single" else "multi_agent"
    try:
        with trace_context(user_id=run["owner_id"], repo_id=run["repo_id"],
                           trace_id=run["trace_id"], kind=kind):
            final_text = asyncio.run(
                _execute(agent_factory(), run_id, run["owner_id"], run["repo_id"],
                         run["request"], max_llm_calls, final_author)
            )
            final_text = guardrails.sanitize_output(final_text)
        status_fields = {"status": "completed", "final_answer": final_text}
        if not final_text:
            status_fields = {"status": "error", "error": "The agent finished without an answer."}
    except RunCanceled:
        logger.info("Agent run %s stopped by the user", run_id)
        status_fields = {"status": "canceled", "error": "Stopped by you."}
    except Exception as exc:  # noqa: BLE001
        logger.exception("Agent run %s failed", run_id)
        message = f"{type(exc).__name__}: {exc}"
        if "rate" in message.lower() and "limit" in message.lower():
            message = "The free LLM rate limit was reached. Wait a minute and try again. " + message[:200]
        status_fields = {"status": "error", "error": message[:500]}
    status_fields["finished_at"] = datetime.now(timezone.utc)
    _runs().update_one({"_id": run["_id"]}, {"$set": status_fields})
