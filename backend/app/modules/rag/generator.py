"""Generation: build a grounded prompt from retrieved chunks and call the LLM.

Built on LangChain: prompts are ChatPromptTemplates, the model is a ChatGroq
object, and each answer is a chain (prompt | model | parser).

The system prompt (versioned in MongoDB) forces the model to answer only from
the provided context and to say when the answer is not there. Each source is
numbered so the model and the user can cite it.

Context construction and compression: every chunk is capped, and the whole
context has a character budget, because the free LLM tier allows only a few
thousand tokens per request.
"""

from collections.abc import Iterator

from langchain_core.messages import BaseMessage
from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

from app.core.config import settings
from app.integrations.groq import chat_models
from app.modules.guardrails import service as guardrails
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context

PER_CHUNK_CHARS = 1800
CONTEXT_BUDGET_CHARS = 9000
HISTORY_MESSAGES = 6
HISTORY_CHARS = 1500

ANSWER_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system}"),
    MessagesPlaceholder("history"),
    ("human", "CONTEXT:\n{context}\n\nQUESTION: {question}"),
])

REWRITE_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system}"),
    ("human", "CONVERSATION:\n{transcript}\n\nLATEST MESSAGE: {question}"),
])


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


def _recent(history: list[BaseMessage] | None) -> list[BaseMessage]:
    """The latest turns, each capped in length, for the chat placeholder."""
    return [type(m)(content=str(m.content)[:HISTORY_CHARS]) for m in (history or [])[-HISTORY_MESSAGES:]]


def rewrite_question(question: str, history: list[BaseMessage]) -> str:
    """Query transformation: turn a follow-up into a standalone search question."""
    if not history:
        return question
    system, version = get_prompt("query_rewrite")
    transcript = "\n".join(
        f"{'user' if m.type == 'human' else 'assistant'}: {str(m.content)[:300]}"
        for m in history[-HISTORY_MESSAGES:]
    )
    with trace_context(kind="query_rewrite", prompt_name="query_rewrite", prompt_version=version):
        try:
            model = chat_models.get_chat_model(settings.groq_fast_model, temperature=0.0)
            chain = REWRITE_PROMPT | model | StrOutputParser()
            rewritten = chain.invoke({"system": system, "transcript": transcript, "question": question}).strip()
        except Exception:
            return question  # retrieval still works with the raw question
    return rewritten[:500] or question


def _answer_chain(question: str, hits: list[dict], history: list[BaseMessage] | None, system: str):
    """The chain for one grounded answer, with its inputs."""
    inputs = {
        "system": system,
        "history": _recent(history),
        "context": build_context(hits),
        "question": question,
    }
    model = chat_models.get_chat_model(settings.groq_model)
    return ANSWER_PROMPT | model | StrOutputParser(), inputs


def answer(question: str, hits: list[dict], history: list[BaseMessage] | None = None) -> str:
    system, version = get_prompt("rag_answer")
    with trace_context(kind="rag_answer", prompt_name="rag_answer", prompt_version=version):
        chain, inputs = _answer_chain(question, hits, history, system)
        text = chain.invoke(inputs)
    return guardrails.sanitize_output(text)


def answer_stream(question: str, hits: list[dict], history: list[BaseMessage] | None = None) -> Iterator[str]:
    system, version = get_prompt("rag_answer")
    with trace_context(kind="rag_answer", prompt_name="rag_answer", prompt_version=version):
        chain, inputs = _answer_chain(question, hits, history, system)
        yield from chain.stream(inputs)
