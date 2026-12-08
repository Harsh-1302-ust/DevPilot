"""Groq chat client (OpenAI-style chat completions, free tier).

All direct LLM chat calls go through this file, so switching providers later
only changes this module. Every call is timed and written to the `llm_calls`
collection (see modules/llmops/tracer.py), including failures.

The SDK retries rate-limit (429) and transient server errors by itself;
`max_retries` below controls how many times.
"""

import time
from collections.abc import Iterator
from functools import lru_cache

from fastapi import HTTPException, status

from app.core.config import settings
from app.modules.llmops.tracer import record_llm_call


class GroqNotConfigured(RuntimeError):
    """Raised when a chat call is attempted without GROQ_API_KEY set."""


@lru_cache(maxsize=1)
def _client():
    if not settings.groq_api_key:
        raise GroqNotConfigured(
            "GROQ_API_KEY is not set. Add it to backend/.env to use AI answers."
        )
    from groq import Groq

    return Groq(api_key=settings.groq_api_key, max_retries=3, timeout=90.0)


def is_configured() -> bool:
    return bool(settings.groq_api_key)


def require_configured() -> None:
    if not is_configured():
        raise HTTPException(
            status.HTTP_503_SERVICE_UNAVAILABLE,
            "GROQ_API_KEY is not set. Add it to backend/.env to use AI features.",
        )


def _preview(messages: list[dict]) -> str:
    return str(messages[-1].get("content", ""))[:300] if messages else ""


def chat(messages: list[dict], *, temperature: float = 0.2, model: str | None = None,
         max_tokens: int | None = None) -> str:
    """Chat completion from a list of {role, content} messages. Returns the text."""
    model = model or settings.groq_model
    start = time.perf_counter()
    try:
        resp = _client().chat.completions.create(
            model=model, messages=messages, temperature=temperature, max_tokens=max_tokens,
        )
    except Exception as exc:
        record_llm_call(
            model=model, latency_ms=(time.perf_counter() - start) * 1000,
            status="error", error=f"{type(exc).__name__}: {exc}",
            input_preview=_preview(messages),
        )
        raise
    text = resp.choices[0].message.content or ""
    usage = resp.usage
    record_llm_call(
        model=model,
        input_tokens=getattr(usage, "prompt_tokens", 0),
        output_tokens=getattr(usage, "completion_tokens", 0),
        latency_ms=(time.perf_counter() - start) * 1000,
        input_preview=_preview(messages),
        output_preview=text,
    )
    return text


def chat_stream(messages: list[dict], *, temperature: float = 0.2,
                model: str | None = None) -> Iterator[str]:
    """Streaming chat completion. Yields text pieces as they arrive."""
    model = model or settings.groq_model
    start = time.perf_counter()
    pieces: list[str] = []
    in_tokens = out_tokens = 0
    try:
        stream = _client().chat.completions.create(
            model=model, messages=messages, temperature=temperature, stream=True,
        )
        for chunk in stream:
            if chunk.choices and chunk.choices[0].delta.content:
                piece = chunk.choices[0].delta.content
                pieces.append(piece)
                yield piece
            # Groq sends token usage on the final chunk.
            usage = getattr(getattr(chunk, "x_groq", None), "usage", None) or getattr(chunk, "usage", None)
            if usage:
                in_tokens = getattr(usage, "prompt_tokens", 0) or in_tokens
                out_tokens = getattr(usage, "completion_tokens", 0) or out_tokens
    except Exception as exc:
        record_llm_call(
            model=model, latency_ms=(time.perf_counter() - start) * 1000,
            status="error", error=f"{type(exc).__name__}: {exc}",
            input_preview=_preview(messages), output_preview="".join(pieces),
        )
        raise
    record_llm_call(
        model=model, input_tokens=in_tokens, output_tokens=out_tokens,
        latency_ms=(time.perf_counter() - start) * 1000,
        input_preview=_preview(messages), output_preview="".join(pieces),
    )


def generate(prompt: str, *, system: str | None = None, temperature: float = 0.2,
             model: str | None = None) -> str:
    """Single-turn helper: optional system prompt + one user message."""
    messages = []
    if system:
        messages.append({"role": "system", "content": system})
    messages.append({"role": "user", "content": prompt})
    return chat(messages, temperature=temperature, model=model)
