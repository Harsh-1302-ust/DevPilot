"""Vector store on LangChain's Chroma integration. One collection per repository.

Chroma runs in-process and persists to settings.chroma_dir on disk. The
embedding function is LangChain's embeddings object, so every chunk is embedded
by the same model that embeds the question. Distance is cosine, so similarity =
1 - distance, which LangChain returns as the relevance score.

Hits leave this module as plain dicts: {id, document, metadata, score}.
"""

from functools import lru_cache

from langchain_chroma import Chroma
from langchain_core.documents import Document

from app.core.config import settings
from app.integrations.huggingface import embeddings


@lru_cache(maxsize=1)
def _client():
    import chromadb
    from chromadb.config import Settings as ChromaSettings

    return chromadb.PersistentClient(
        path=settings.chroma_dir,
        settings=ChromaSettings(anonymized_telemetry=False),
    )


def _collection_name(repo_id: str) -> str:
    return f"repo_{repo_id}"


def _store(repo_id: str) -> Chroma:
    return Chroma(
        collection_name=_collection_name(repo_id),
        embedding_function=embeddings.get_embeddings(),
        client=_client(),
        collection_metadata={"hnsw:space": "cosine"},
    )


def _hit(doc: Document, score: float) -> dict:
    metadata = {k: v for k, v in doc.metadata.items() if k != "chunk_id"}
    return {"id": doc.metadata["chunk_id"], "document": doc.page_content, "metadata": metadata, "score": score}


def reset_collection(repo_id: str) -> None:
    """Drop the repo's collection before a full re-index."""
    delete_repo(repo_id)


def add_chunks(repo_id: str, chunks: list[dict]) -> None:
    """Embed (LangChain does this) and store a batch of chunks: {id, text, metadata}."""
    docs = [
        Document(id=c["id"], page_content=c["text"], metadata={**c["metadata"], "chunk_id": c["id"]})
        for c in chunks
    ]
    _store(repo_id).add_documents(docs, ids=[c["id"] for c in chunks])


def delete_repo(repo_id: str) -> None:
    try:
        _client().delete_collection(_collection_name(repo_id))
    except Exception:
        pass  # did not exist yet


def count(repo_id: str) -> int:
    try:
        return _client().get_collection(_collection_name(repo_id)).count()
    except Exception:
        return 0


def get_all(repo_id: str) -> list[dict]:
    """Every stored chunk as [{id, document, metadata}] (used for keyword search)."""
    data = _client().get_collection(_collection_name(repo_id)).get(include=["documents", "metadatas"])
    return [
        {"id": cid, "document": text, "metadata": {k: v for k, v in meta.items() if k != "chunk_id"}}
        for cid, text, meta in zip(data["ids"], data["documents"], data["metadatas"])
    ]


def search(repo_id: str, question: str, k: int, where: dict | None = None) -> list[dict]:
    """Semantic search by meaning. Returns hits as [{id, document, metadata, score}]."""
    total = count(repo_id)
    if total == 0:
        return []
    pairs = _store(repo_id).similarity_search_with_relevance_scores(
        question, k=min(k, total), filter=where or None
    )
    return [_hit(doc, float(score)) for doc, score in pairs]
