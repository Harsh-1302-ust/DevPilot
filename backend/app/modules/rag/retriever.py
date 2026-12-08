"""Retrieval: find the chunks most relevant to a question, as LangChain retrievers.

Modes:
- semantic: SemanticRetriever asks the Chroma vector store for the nearest chunks (meaning).
- keyword:  KeywordRetriever scores every chunk with BM25 (exact tokens such as symbol names).
- hybrid:   LangChain's EnsembleRetriever runs both and fuses the rankings with
            Reciprocal Rank Fusion (RRF). RRF needs no score normalisation: it
            rewards chunks ranked high by either method.

Optional steps:
- metadata filter: restrict to a path prefix and/or a language.
- rerank: a local cross-encoder re-scores the candidate pool (see reranker.py).
"""

import re
import time

from langchain_classic.retrievers import EnsembleRetriever
from langchain_core.documents import Document
from langchain_core.retrievers import BaseRetriever
from rank_bm25 import BM25Okapi

from app.core.config import settings
from app.modules.rag import vector_store

MODES = ("semantic", "keyword", "hybrid")
_RRF_K = 60  # standard RRF constant; dampens the effect of low ranks

# BM25 index cache: {repo_id: (chunk_count, chunks, bm25)}
_bm25_cache: dict[str, tuple[int, list[dict], object]] = {}


def _stem(token: str) -> str:
    """Very light stemming so 'hashed', 'hashing' and 'hashes' all match 'hash'."""
    if len(token) > 4:
        for suffix in ("ing", "ed", "es", "s"):
            if token.endswith(suffix) and len(token) - len(suffix) >= 3:
                return token[: -len(suffix)]
    return token


def _tokenize(text: str) -> list[str]:
    """Lowercase, stemmed word tokens, also splitting snake_case and camelCase names."""
    tokens: list[str] = []
    for word in re.findall(r"[A-Za-z0-9_]+", text):
        tokens.append(_stem(word.lower()))
        parts = re.findall(r"[A-Z]?[a-z0-9]+|[A-Z]+(?![a-z])", word.replace("_", " "))
        if len(parts) > 1:
            tokens.extend(_stem(p.lower()) for p in parts)
    return tokens


def _matches(meta: dict, path_prefix: str | None, language: str | None) -> bool:
    if path_prefix and not meta.get("path", "").startswith(path_prefix):
        return False
    if language and meta.get("language") != language:
        return False
    return True


def _bm25_index(repo_id: str):
    total = vector_store.count(repo_id)
    cached = _bm25_cache.get(repo_id)
    if cached and cached[0] == total:
        return cached[1], cached[2]
    chunks = vector_store.get_all(repo_id)
    bm25 = BM25Okapi([_tokenize(c["document"]) for c in chunks]) if chunks else None
    _bm25_cache[repo_id] = (total, chunks, bm25)
    return chunks, bm25


def invalidate_cache(repo_id: str) -> None:
    _bm25_cache.pop(repo_id, None)


def keyword_search(repo_id: str, question: str, limit: int,
                   path_prefix: str | None = None, language: str | None = None) -> list[dict]:
    chunks, bm25 = _bm25_index(repo_id)
    if not chunks:
        return []
    scores = bm25.get_scores(_tokenize(question))
    order = sorted(range(len(chunks)), key=lambda i: scores[i], reverse=True)
    hits = []
    for i in order:
        if scores[i] <= 0:
            break
        if not _matches(chunks[i]["metadata"], path_prefix, language):
            continue
        hits.append({**chunks[i], "score": float(scores[i])})
        if len(hits) >= limit:
            break
    return hits


def semantic_search(repo_id: str, question: str, limit: int,
                    path_prefix: str | None = None, language: str | None = None) -> list[dict]:
    where = {"language": language} if language else None
    # Chroma has no "starts with" filter, so over-fetch and filter the path here.
    fetch = limit * 4 if path_prefix else limit
    hits = vector_store.search(repo_id, question, fetch, where=where)
    if path_prefix:
        hits = [h for h in hits if _matches(h["metadata"], path_prefix, None)]
    return hits[:limit]


# --------------------------------------------------------------------------- #
# LangChain retrievers
# --------------------------------------------------------------------------- #
class _ChunkRetriever(BaseRetriever):
    """Shared shape: a repo, how many chunks to return, and optional filters."""

    repo_id: str
    k: int
    path_prefix: str | None = None
    language: str | None = None

    def _hits(self, question: str) -> list[dict]:
        raise NotImplementedError

    def _get_relevant_documents(self, query: str, *, run_manager=None) -> list[Document]:
        return [
            Document(
                page_content=h["document"],
                metadata={**h["metadata"], "chunk_id": h["id"], "score": h["score"]},
            )
            for h in self._hits(query)
        ]


class SemanticRetriever(_ChunkRetriever):
    def _hits(self, question: str) -> list[dict]:
        return semantic_search(self.repo_id, question, self.k, self.path_prefix, self.language)


class KeywordRetriever(_ChunkRetriever):
    def _hits(self, question: str) -> list[dict]:
        return keyword_search(self.repo_id, question, self.k, self.path_prefix, self.language)


def _docs_to_hits(docs: list[Document], *, use_rank_score: bool) -> list[dict]:
    """Back to the hit dicts used by the rest of RAG (citations, prompts, reranker)."""
    hits = []
    for rank, doc in enumerate(docs):
        score = 1.0 / (_RRF_K + rank + 1) if use_rank_score else doc.metadata["score"]
        metadata = {k: v for k, v in doc.metadata.items() if k not in ("chunk_id", "score")}
        hits.append({"id": doc.metadata["chunk_id"], "document": doc.page_content,
                     "metadata": metadata, "score": float(score)})
    return hits


def retrieve(repo_id: str, question: str, top_k: int = 5, *, mode: str = "hybrid",
             rerank: bool | None = None, path_prefix: str | None = None,
             language: str | None = None) -> tuple[list[dict], dict]:
    """Return (hits, info). `info` records what was done, for retrieval tracing."""
    if mode not in MODES:
        raise ValueError(f"Unknown retrieval mode: {mode}")
    # RERANK_ENABLED=false switches the reranker off everywhere (e.g. low-memory machines, tests).
    use_rerank = settings.rerank_enabled and (rerank is None or rerank)
    pool = max(top_k * 4, 20)  # fetch a wider pool, then narrow down
    filters = {"repo_id": repo_id, "k": pool, "path_prefix": path_prefix, "language": language}
    start = time.perf_counter()

    if mode == "semantic":
        docs = SemanticRetriever(**filters).invoke(question)
        hits = _docs_to_hits(docs, use_rank_score=False)
    elif mode == "keyword":
        docs = KeywordRetriever(**filters).invoke(question)
        hits = _docs_to_hits(docs, use_rank_score=False)
    else:
        ensemble = EnsembleRetriever(
            retrievers=[SemanticRetriever(**filters), KeywordRetriever(**filters)],
            weights=[0.5, 0.5],
            c=_RRF_K,
            id_key="chunk_id",
        )
        docs = ensemble.invoke(question)[:pool]
        hits = _docs_to_hits(docs, use_rank_score=True)
    retrieve_ms = (time.perf_counter() - start) * 1000

    rerank_ms = 0.0
    if use_rerank and hits:
        from app.integrations.huggingface import reranker

        start = time.perf_counter()
        hits = reranker.rerank(question, hits, top_k)
        rerank_ms = (time.perf_counter() - start) * 1000
    else:
        hits = hits[:top_k]

    info = {
        "mode": mode,
        "reranked": bool(use_rerank),
        "retrieve_ms": round(retrieve_ms, 1),
        "rerank_ms": round(rerank_ms, 1),
        "pool": pool,
    }
    return hits, info
