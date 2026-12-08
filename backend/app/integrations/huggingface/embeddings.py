"""Local text embeddings with a Hugging Face model via sentence-transformers.

The model is downloaded once from the Hugging Face Hub, cached on disk, and
then runs entirely on this machine. No API key, no per-call cost, and code
never leaves the laptop during indexing.

The model is loaded lazily on first use, so importing this module is cheap.
"""

from functools import lru_cache

from app.core.config import settings


@lru_cache(maxsize=1)
def _model():
    from sentence_transformers import SentenceTransformer

    return SentenceTransformer(settings.embedding_model)


def embed_texts(texts: list[str]) -> list[list[float]]:
    """One normalized vector per input text (normalized, so cosine = dot product)."""
    if not texts:
        return []
    vectors = _model().encode(texts, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vectors]


def embed_query(text: str) -> list[float]:
    return embed_texts([text])[0]
