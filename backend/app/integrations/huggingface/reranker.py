"""Local cross-encoder reranker (Hugging Face, runs on this machine).

An embedding model scores the question and each chunk separately, which is
fast but rough. A cross-encoder reads the question and one chunk together and
gives a much better relevance score, but it is slower, so we only run it on
the small candidate pool that retrieval already found.
"""

from functools import lru_cache

from app.core.config import settings


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import CrossEncoder

    return CrossEncoder(settings.reranker_model)


def rerank(question: str, hits: list[dict], top_k: int) -> list[dict]:
    """Re-score hits against the question and return the best top_k."""
    if not hits:
        return []
    pairs = [(question, h["document"][:2000]) for h in hits]
    scores = _model().predict(pairs, show_progress_bar=False)
    ranked = sorted(zip(hits, scores), key=lambda pair: float(pair[1]), reverse=True)
    results = []
    for hit, score in ranked[:top_k]:
        item = dict(hit)
        item["score"] = float(score)
        results.append(item)
    return results
