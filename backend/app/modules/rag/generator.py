"""Generation: build a grounded prompt from retrieved chunks and call the LLM.

The system prompt (versioned in MongoDB) forces the model to answer only from
the provided context and to say when the answer is not there. Each source is
numbered so the model and the user can cite it.

Context construction and compression: every chunk is capped, and the whole
context has a character budget, because the free LLM tier allows only a few
thousand tokens per request.
"""

from collections.abc import Iterator

from app.core.config import settings
from app.integrations.groq import client as groq
from app.modules.guardrails import service as guardrails
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context

PER_CHUNK_CHARS = 1800
CONTEXT_BUDGET_CHARS = 9000
HISTORY_MESSAGES = 6
HISTORY_CHARS = 600


def build_context(hits: list[dict]) -> str:
    blocks: list[str] = []
    used = 0
    for i, hit in enumerate(hits, start=1):
        m = hit["metadata"]
        label = f"[{i}] {m['path']} ({m['kind']} {m['name']}, lines {m['start_line']}-{m['end_line']})"
        body = hit["document"][:PER_CHUNK_CHARS]
        if used + len(body) > CONTEXT_BUDGET_CHARS:
            body = body[: max(0, CONTEXT_BUDGET_CHARS - used)]
        if not body:
            break
        used += len(body)
        blocks.append(f"{label}\n{body}")
    context = "\n\n---\n\n".join(blocks) if blocks else "(no relevant code found)"
    guardrails.scan_context(context, where="context")  # indirect prompt injection
    return guardrails.sanitize_for_llm(context, where="context")


def build_messages(question: str, hits: list[dict], history: list[dict] | None = None) -> tuple[list[dict], int]:
    system, version = get_prompt("rag_answer")
    messages = [{"role": "system", "content": system}]
    for msg in (history or [])[-HISTORY_MESSAGES:]:
        messages.append({"role": msg["role"], "content": msg["content"][:HISTORY_CHARS]})
    messages.append(
        {"role": "user", "content": f"CONTEXT:\n{build_context(hits)}\n\nQUESTION: {question}"}
    )
    return messages, version


def rewrite_question(question: str, history: list[dict]) -> str:
    """Query transformation: turn a follow-up into a standalone search question."""
    if not history:
        return question
    system, version = get_prompt("query_rewrite")
    transcript = "\n".join(
        f"{m['role']}: {m['content'][:300]}" for m in history[-HISTORY_MESSAGES:]
    )
    with trace_context(kind="query_rewrite", prompt_name="query_rewrite", prompt_version=version):
        try:
            rewritten = groq.chat(
                [
                    {"role": "system", "content": system},
                    {"role": "user", "content": f"CONVERSATION:\n{transcript}\n\nLATEST MESSAGE: {question}"},
                ],
                model=settings.groq_fast_model,
                temperature=0.0,
            ).strip()
        except Exception:
            return question  # retrieval still works with the raw question
    return rewritten[:500] or question


def answer(question: str, hits: list[dict], history: list[dict] | None = None) -> str:
    messages, version = build_messages(question, hits, history)
    with trace_context(kind="rag_answer", prompt_name="rag_answer", prompt_version=version):
        text = groq.chat(messages)
    return guardrails.sanitize_output(text)


def answer_stream(question: str, hits: list[dict], history: list[dict] | None = None) -> Iterator[str]:
    messages, version = build_messages(question, hits, history)
    with trace_context(kind="rag_answer", prompt_name="rag_answer", prompt_version=version):
        yield from groq.chat_stream(messages)
