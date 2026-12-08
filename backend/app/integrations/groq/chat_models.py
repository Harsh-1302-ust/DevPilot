"""LangChain chat models for Groq, used by the RAG pipeline.

`get_chat_model` returns a LangChain ChatGroq object. A callback handler writes
every call to the `llm_calls` collection (model, tokens, latency, errors), so the
Monitoring page sees RAG calls the same way it sees the other LLM calls.

The older direct client in client.py still serves the agents' helpers and
the approval revision; only RAG uses these models.
"""

import time
from typing import Any
from uuid import UUID

from langchain_core.callbacks import BaseCallbackHandler
from langchain_core.language_models.chat_models import BaseChatModel
from langchain_groq import ChatGroq

from app.core.config import settings
from app.modules.llmops.tracer import record_llm_call


class LlmTraceHandler(BaseCallbackHandler):
    """Records each chat model call (success or failure) through the tracer."""

    def __init__(self, model_name: str):
        self.model_name = model_name
        self._started: dict[UUID, float] = {}

    def on_chat_model_start(self, serialized: dict[str, Any], messages, *, run_id: UUID, **kwargs) -> None:
        self._started[run_id] = time.perf_counter()

    def on_llm_end(self, response, *, run_id: UUID, **kwargs) -> None:
        started = self._started.pop(run_id, None)
        generation = response.generations[0][0]
        usage = getattr(generation.message, "usage_metadata", None) or {}
        record_llm_call(
            model=self.model_name,
            input_tokens=usage.get("input_tokens", 0),
            output_tokens=usage.get("output_tokens", 0),
            latency_ms=(time.perf_counter() - started) * 1000 if started else 0.0,
            output_preview=generation.text[:300],
        )

    def on_llm_error(self, error: BaseException, *, run_id: UUID, **kwargs) -> None:
        started = self._started.pop(run_id, None)
        record_llm_call(
            model=self.model_name,
            latency_ms=(time.perf_counter() - started) * 1000 if started else 0.0,
            status="error",
            error=f"{type(error).__name__}: {error}"[:300],
        )


def get_chat_model(model: str | None = None, *, temperature: float = 0.2,
                   max_tokens: int | None = None) -> BaseChatModel:
    """A LangChain chat model for Groq. Rate-limit and server errors are retried by the SDK."""
    model_name = model or settings.groq_model
    return ChatGroq(
        model=model_name,
        api_key=settings.groq_api_key,
        temperature=temperature,
        max_tokens=max_tokens,
        max_retries=3,
        timeout=90,
        callbacks=[LlmTraceHandler(model_name)],
    )
