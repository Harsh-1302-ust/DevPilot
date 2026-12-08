"""Local text embeddings with LangChain's Hugging Face integration.

The model is downloaded once from the Hugging Face Hub, cached on disk, and
then runs entirely on this machine. No API key, no per-call cost, and code
never leaves the laptop during indexing.

The model is created lazily on first use, so importing this module is cheap.
"""

from functools import lru_cache

from langchain_core.embeddings import Embeddings
from langchain_huggingface import HuggingFaceEmbeddings

from app.core.config import settings


@lru_cache(maxsize=1)
def get_embeddings() -> Embeddings:
    """One shared LangChain embeddings object (normalized, so cosine = dot product)."""
    return HuggingFaceEmbeddings(
        model_name=settings.embedding_model,
        encode_kwargs={"normalize_embeddings": True},
    )


def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return get_embeddings().embed_documents(texts)


def embed_query(text: str) -> list[float]:
    return get_embeddings().embed_query(text)
