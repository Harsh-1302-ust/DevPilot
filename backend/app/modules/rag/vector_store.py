"""ChromaDB wrapper. One collection per repository.

Chroma runs in-process and persists to settings.chroma_dir on disk. We always
pass our own embeddings, so Chroma never loads its built-in embedding model.

Distance is cosine, so similarity = 1 - distance.
"""

from functools import lru_cache

from app.core.config import settings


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


def _collection(repo_id: str):
    return _client().get_or_create_collection(
        name=_collection_name(repo_id),
        metadata={"hnsw:space": "cosine"},
    )


def reset_collection(repo_id: str):
    """Drop and recreate the repo's collection (used before a full re-index)."""
    delete_repo(repo_id)
    return _collection(repo_id)


def add_chunks(repo_id: str, ids: list[str], embeddings: list[list[float]],
               documents: list[str], metadatas: list[dict]) -> None:
    _collection(repo_id).add(
        ids=ids, embeddings=embeddings, documents=documents, metadatas=metadatas
    )


def delete_repo(repo_id: str) -> None:
    try:
        _client().delete_collection(_collection_name(repo_id))
    except Exception:
        pass  # did not exist yet


def count(repo_id: str) -> int:
    try:
        return _collection(repo_id).count()
    except Exception:
        return 0


def get_all(repo_id: str) -> list[dict]:
    """Every stored chunk as [{id, document, metadata}] (used for BM25 keyword search)."""
    data = _collection(repo_id).get(include=["documents", "metadatas"])
    ids = data.get("ids") or []
    docs = data.get("documents") or []
    metas = data.get("metadatas") or []
    return [{"id": ids[i], "document": docs[i], "metadata": metas[i]} for i in range(len(ids))]


def query(repo_id: str, query_embedding: list[float], n_results: int,
          where: dict | None = None) -> list[dict]:
    """Semantic search. Returns hits as [{id, document, metadata, score}]."""
    total = count(repo_id)
    if total == 0:
        return []
    res = _collection(repo_id).query(
        query_embeddings=[query_embedding],
        n_results=min(n_results, total),
        where=where or None,
        include=["documents", "metadatas", "distances"],
    )
    ids = res.get("ids", [[]])[0]
    docs = res.get("documents", [[]])[0]
    metas = res.get("metadatas", [[]])[0]
    dists = res.get("distances", [[]])[0]
    return [
        {
            "id": ids[i],
            "document": docs[i],
            "metadata": metas[i],
            "score": 1.0 - dists[i],  # cosine similarity
        }
        for i in range(len(ids))
    ]
