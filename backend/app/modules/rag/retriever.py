"""Retrieval: find the chunks most relevant to a question.

Modes:
- semantic: embed the question, ask Chroma for the nearest chunks (meaning).
- keyword:  BM25 over the same chunks (exact tokens such as symbol names).
- hybrid:   both, fused with Reciprocal Rank Fusion (RRF). RRF needs no score
            normalisation: it rewards chunks ranked high by either method.

Optional steps:
- metadata filter: restrict to a path prefix and/or a language.
- rerank: a local cross-encoder re-scores the candidate pool (see reranker.py).
"""

import re
import time

from app.core.config import settings
from app.integrations.huggingface import embeddings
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
    from rank_bm25 import BM25Okapi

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
    query_vec = embeddings.embed_query(question)
    where = {"language": language} if language else None
    # Chroma has no "starts with" filter, so over-fetch and filter the path here.
    fetch = limit * 4 if path_prefix else limit
    hits = vector_store.query(repo_id, query_vec, n_results=fetch, where=where)
    if path_prefix:
        hits = [h for h in hits if _matches(h["metadata"], path_prefix, None)]
    return hits[:limit]


def _rrf_fuse(rankings: list[list[dict]], limit: int) -> list[dict]:
    scores: dict[str, float] = {}
    best: dict[str, dict] = {}
    for ranked in rankings:
        for rank, hit in enumerate(ranked):
            cid = hit["id"]
            scores[cid] = scores.get(cid, 0.0) + 1.0 / (_RRF_K + rank + 1)
            best.setdefault(cid, hit)
    fused = sorted(scores.items(), key=lambda kv: kv[1], reverse=True)[:limit]
    return [{**best[cid], "score": score} for cid, score in fused]


def retrieve(repo_id: str, question: str, top_k: int = 5, *, mode: str = "hybrid",
             rerank: bool | None = None, path_prefix: str | None = None,
             language: str | None = None) -> tuple[list[dict], dict]:
    """Return (hits, info). `info` records what was done, for retrieval tracing."""
    if mode not in MODES:
        raise ValueError(f"Unknown retrieval mode: {mode}")
    # RERANK_ENABLED=false switches the reranker off everywhere (e.g. low-memory machines, tests).
    use_rerank = settings.rerank_enabled and (rerank is None or rerank)
    pool = max(top_k * 4, 20)  # fetch a wider pool, then narrow down
    start = time.perf_counter()

    if mode == "semantic":
        hits = semantic_search(repo_id, question, pool, path_prefix, language)
    elif mode == "keyword":
        hits = keyword_search(repo_id, question, pool, path_prefix, language)
    else:
        hits = _rrf_fuse(
            [
                semantic_search(repo_id, question, pool, path_prefix, language),
                keyword_search(repo_id, question, pool, path_prefix, language),
            ],
            pool,
        )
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
