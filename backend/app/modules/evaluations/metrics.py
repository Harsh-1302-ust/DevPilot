"""Retrieval metrics. Pure functions, easy to unit-test.

Inputs:
  retrieved: the file paths of the returned chunks, best first (may repeat a path)
  relevant:  the set of file paths that should have been found

- precision@k: what share of the returned chunks are relevant?
- recall@k:    what share of the relevant files were found?
- hit rate:    was at least one relevant chunk returned? (1 or 0)
- MRR:         1 / rank of the first relevant chunk (higher = found sooner)
- nDCG@k:      like precision, but rewards relevant chunks for being near the top
"""

import math


def precision_at_k(retrieved: list[str], relevant: set[str]) -> float:
    if not retrieved:
        return 0.0
    return sum(1 for path in retrieved if path in relevant) / len(retrieved)


def recall_at_k(retrieved: list[str], relevant: set[str]) -> float:
    if not relevant:
        return 0.0
    return len(set(retrieved) & relevant) / len(relevant)


def hit_rate(retrieved: list[str], relevant: set[str]) -> float:
    return 1.0 if any(path in relevant for path in retrieved) else 0.0


def reciprocal_rank(retrieved: list[str], relevant: set[str]) -> float:
    for rank, path in enumerate(retrieved, start=1):
        if path in relevant:
            return 1.0 / rank
    return 0.0


def ndcg_at_k(retrieved: list[str], relevant: set[str]) -> float:
    # Each relevant file counts once (the first time it appears).
    seen: set[str] = set()
    dcg = 0.0
    for rank, path in enumerate(retrieved, start=1):
        if path in relevant and path not in seen:
            seen.add(path)
            dcg += 1.0 / math.log2(rank + 1)
    ideal_hits = min(len(relevant), len(retrieved))
    idcg = sum(1.0 / math.log2(rank + 1) for rank in range(1, ideal_hits + 1))
    return dcg / idcg if idcg else 0.0


def score(retrieved: list[str], relevant: set[str]) -> dict:
    return {
        "precision": precision_at_k(retrieved, relevant),
        "recall": recall_at_k(retrieved, relevant),
        "hit_rate": hit_rate(retrieved, relevant),
        "mrr": reciprocal_rank(retrieved, relevant),
        "ndcg": ndcg_at_k(retrieved, relevant),
    }


def average(rows: list[dict]) -> dict:
    if not rows:
        return {"precision": 0, "recall": 0, "hit_rate": 0, "mrr": 0, "ndcg": 0}
    return {key: round(sum(r[key] for r in rows) / len(rows), 3) for key in rows[0]}
