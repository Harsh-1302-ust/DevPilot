"""Contextual enrichment: an LLM "agent" step that runs on top of the deterministic
parse, after chunking and before embedding.

ast / tree-sitter already give exact structure and line ranges (see ingestion),
and the chunker turns those into chunks. Neither can say what a chunk *means* in
its file. This step asks a fast LLM, for each chunk, to write one situating
sentence ("what this is + how it fits the file"), and prepends it to the chunk
text so the sentence is embedded and BM25-indexed with the code. This is the
Contextual Retrieval technique, and it lifts retrieval on short or cryptic
chunks (a helper named `_h`, a route with no docstring) that plain code embeds
poorly.

It is strictly additive and best-effort:
- Exact line numbers and citations are untouched (the context goes into the
  header, which citations already strip).
- It only runs when enabled and Groq is configured; otherwise indexing proceeds
  with plain chunks.
- One chunk failing (rate limit, timeout) leaves that chunk as-is; it never
  stops the index run.
"""

from collections.abc import Callable

from langchain_core.output_parsers import StrOutputParser
from langchain_core.prompts import ChatPromptTemplate

from app.core.config import settings
from app.core.database import get_db
from app.integrations.groq import chat_models, client as groq
from app.modules.guardrails.detectors import redact_secrets
from app.modules.llmops.prompts import get_prompt
from app.modules.llmops.tracer import trace_context

FILE_CONTEXT_CHARS = 4000  # how much of the surrounding file the LLM sees per chunk
SNIPPET_CHARS = 1500       # how much of the chunk itself the LLM sees
CONTEXT_CHARS = 300        # cap on the generated sentence

_PROMPT = ChatPromptTemplate.from_messages([
    ("system", "{system}"),
    ("human", "FILE ({path}):\n{file}\n\nSNIPPET ({name}):\n{snippet}"),
])


def _file_contents(repo_id: str, paths: set[str]) -> dict[str, str]:
    """Fetch each file's text once, redacted, so a chunk's context sees its whole file."""
    docs = get_db()["repo_files"].find(
        {"repo_id": repo_id, "path": {"$in": list(paths)}, "is_text": True},
        {"_id": 0, "path": 1, "content": 1},
    )
    contents: dict[str, str] = {}
    for d in docs:
        redacted, _ = redact_secrets((d.get("content") or "")[:FILE_CONTEXT_CHARS])
        contents[d["path"]] = redacted
    return contents


def _with_context(text: str, context: str) -> str:
    """Add the context as the last header line, keeping the single blank line before
    the body so citation snippets (which strip the header) are unchanged."""
    head, sep, body = text.partition("\n\n")
    if not sep:  # no header/body split; put the context in front of the whole chunk
        return f"# Context: {context}\n\n{text}"
    return f"{head}\n# Context: {context}{sep}{body}"


def enrich_chunks(repo_id: str, chunks: list[dict],
                  progress_cb: Callable[[int, int], None] | None = None) -> int:
    """Add a one-line context to each chunk in place. Returns how many were enriched."""
    if not settings.enrich_enabled or not groq.is_configured() or not chunks:
        return 0

    system, version = get_prompt("chunk_context")
    files = _file_contents(repo_id, {c["metadata"]["path"] for c in chunks})
    model = chat_models.get_chat_model(settings.groq_fast_model, temperature=0.0, max_tokens=80)
    chain = _PROMPT | model | StrOutputParser()

    enriched = 0
    total = len(chunks)
    with trace_context(kind="chunk_context", prompt_name="chunk_context", prompt_version=version):
        for i, chunk in enumerate(chunks):
            meta = chunk["metadata"]
            # The chunk body is already redacted by the chunker; drop its header for the prompt.
            snippet = chunk["text"].partition("\n\n")[2] or chunk["text"]
            try:
                context = chain.invoke({
                    "system": system,
                    "path": meta["path"],
                    "file": files.get(meta["path"], snippet),
                    "name": f"{meta['kind']} {meta['name']}",
                    "snippet": snippet[:SNIPPET_CHARS],
                }).strip()
            except Exception:  # noqa: BLE001 - rate limit / timeout: keep the plain chunk
                context = ""
            if context:
                context = context[:CONTEXT_CHARS]
                chunk["text"] = _with_context(chunk["text"], context)
                meta["context"] = context
                enriched += 1
            if progress_cb and (i + 1) % 10 == 0:
                progress_cb(i + 1, total)
    return enriched
