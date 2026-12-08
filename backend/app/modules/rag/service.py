"""RAG orchestration: index a repo (chunk -> embed -> store) and answer questions.

Indexing runs in the background because embedding many chunks takes a while.
The repo document carries the RAG state:
  rag_status: none -> indexing -> ready (or error)
  rag_chunk_count, rag_strategy, rag_progress, rag_embedded_at

Every retrieval is written to `rag_traces` (question, mode, timings, which
chunks came back) so retrieval quality can be inspected later.
"""

from datetime import datetime, timezone

from bson import ObjectId
from fastapi import HTTPException, status

from app.core.config import settings
from app.core.database import get_db
from app.integrations.groq import client as groq
from app.integrations.huggingface import embeddings
from app.modules.guardrails import service as guardrails
from app.modules.llmops.tracer import trace_context
from app.modules.rag import generator, retriever, vector_store
from app.modules.rag.chunker import build_chunks
from app.modules.rag.schemas import AskResponse, Citation, SearchResponse
from app.modules.repositories.service import get_repo_doc

_EMBED_BATCH = 32  # chunks embedded per batch (keeps memory use flat)


def _repos():
    return get_db()["repositories"]


def _set_rag(repo_oid: ObjectId, **fields) -> None:
    _repos().update_one({"_id": repo_oid}, {"$set": fields})


# --------------------------------------------------------------------------- #
# indexing
# --------------------------------------------------------------------------- #
def index_repository_rag(owner_id: str, repo_id: str, strategy: str = "code_aware") -> int:
    """Chunk the repo, embed every chunk locally, and store vectors in Chroma."""
    repo_doc = get_repo_doc(owner_id, repo_id)  # ownership + existence
    _set_rag(repo_doc["_id"], rag_status="indexing", rag_progress=0, rag_error=None)

    chunks = build_chunks(repo_id, strategy)
    redacted = sum(1 for c in chunks if "[REDACTED:" in c["text"])
    if redacted:
        guardrails.log_event("secret", "redacted", [{"chunks": redacted}],
                             user_id=owner_id, repo_id=repo_id, where="index")
    vector_store.reset_collection(repo_id)
    retriever.invalidate_cache(repo_id)

    for start in range(0, len(chunks), _EMBED_BATCH):
        batch = chunks[start : start + _EMBED_BATCH]
        vectors = embeddings.embed_texts([c["text"] for c in batch])
        vector_store.add_chunks(
            repo_id,
            ids=[c["id"] for c in batch],
            embeddings=vectors,
            documents=[c["text"] for c in batch],
            metadatas=[c["metadata"] for c in batch],
        )
        done = min(start + _EMBED_BATCH, len(chunks))
        _set_rag(repo_doc["_id"], rag_progress=int(done * 100 / max(len(chunks), 1)))

    retriever.invalidate_cache(repo_id)
    if settings.rerank_enabled and chunks:
        # Load the reranker now (first use downloads it), so the first question is fast.
        from app.integrations.huggingface import reranker

        reranker.rerank("warm up", [{"document": chunks[0]["text"], "score": 0.0}], 1)
    _set_rag(
        repo_doc["_id"],
        rag_status="ready",
        rag_chunk_count=len(chunks),
        rag_strategy=strategy,
        rag_progress=100,
        rag_embedded_at=datetime.now(timezone.utc),
    )
    return len(chunks)


def run_rag_index_safe(owner_id: str, repo_id: str, strategy: str = "code_aware") -> None:
    """Background entrypoint: records 'error' status on failure."""
    try:
        index_repository_rag(owner_id, repo_id, strategy)
    except Exception as exc:  # noqa: BLE001
        get_db()["repositories"].update_one(
            {"owner_id": owner_id, "_id": ObjectId(repo_id)},
            {"$set": {"rag_status": "error", "rag_error": f"{type(exc).__name__}: {exc}"[:300]}},
        )


def get_rag_status(owner_id: str, repo_id: str) -> dict:
    doc = get_repo_doc(owner_id, repo_id)
    return {
        "status": doc.get("rag_status", "none"),
        "chunk_count": doc.get("rag_chunk_count", 0),
        "strategy": doc.get("rag_strategy"),
        "progress": doc.get("rag_progress", 0),
        "error": doc.get("rag_error"),
        "embedded_at": doc.get("rag_embedded_at"),
    }


# --------------------------------------------------------------------------- #
# retrieval + answering
# --------------------------------------------------------------------------- #
def require_ready(owner_id: str, repo_id: str) -> dict:
    doc = get_repo_doc(owner_id, repo_id)
    if doc.get("rag_status") != "ready":
        raise HTTPException(
            status.HTTP_409_CONFLICT,
            "This repository is not ready for AI yet. Wait for analysis to finish.",
        )
    return doc


def to_citations(hits: list[dict]) -> list[Citation]:
    citations = []
    for h in hits:
        m = h["metadata"]
        # Drop the two header lines the chunker adds, keep a short code preview.
        body = h["document"].split("\n\n", 1)[-1]
        citations.append(
            Citation(
                path=m["path"], name=m["name"], kind=m["kind"],
                start_line=m["start_line"], end_line=m["end_line"],
                score=round(float(h["score"]), 4), snippet=body[:400],
            )
        )
    return citations


def _trace_retrieval(owner_id: str, repo_id: str, question: str, hits: list[dict], info: dict) -> None:
    get_db()["rag_traces"].insert_one(
        {
            "user_id": owner_id,
            "repo_id": repo_id,
            "question": question[:500],
            **info,
            "results": [
                {"path": h["metadata"]["path"], "name": h["metadata"]["name"],
                 "score": round(float(h["score"]), 4)}
                for h in hits
            ],
            "created_at": datetime.now(timezone.utc),
        }
    )


def search(owner_id: str, repo_id: str, question: str, top_k: int = 5, *, mode: str = "hybrid",
           rerank: bool | None = None, path_prefix: str | None = None,
           language: str | None = None) -> tuple[list[dict], dict]:
    """Retrieval only. Returns (hits, info) and records a retrieval trace."""
    require_ready(owner_id, repo_id)
    hits, info = retriever.retrieve(
        repo_id, question, top_k, mode=mode, rerank=rerank,
        path_prefix=path_prefix or None, language=language or None,
    )
    _trace_retrieval(owner_id, repo_id, question, hits, info)
    return hits, info


def search_only(owner_id: str, repo_id: str, question: str, top_k: int, **options) -> SearchResponse:
    hits, info = search(owner_id, repo_id, question, top_k, **options)
    return SearchResponse(citations=to_citations(hits), retrieval=info)


def ask(owner_id: str, repo_id: str, question: str, top_k: int = 5, *, mode: str = "hybrid",
        rerank: bool | None = None, path_prefix: str | None = None,
        language: str | None = None, history: list[dict] | None = None) -> AskResponse:
    groq.require_configured()
    guardrails.check_user_input(question, user_id=owner_id, repo_id=repo_id)
    with trace_context(user_id=owner_id, repo_id=repo_id):
        search_question = generator.rewrite_question(question, history or [])
        hits, info = search(
            owner_id, repo_id, search_question, top_k, mode=mode, rerank=rerank,
            path_prefix=path_prefix, language=language,
        )
        text = generator.answer(question, hits, history)
    info["search_question"] = search_question
    return AskResponse(answer=text, citations=to_citations(hits), retrieval=info)
