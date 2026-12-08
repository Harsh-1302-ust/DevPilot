"""The repository analysis pipeline: ingestion (Module 3) then RAG indexing (Module 4).

It runs in the background right after a repository is added, and again when
the user asks for a re-analysis. Each step records its own status on the repo
document, so the UI can show progress and errors.
"""

from app.core.logging import logger
from app.modules.ingestion.service import run_ingestion_safe
from app.modules.rag.service import run_rag_index_safe
from app.modules.repositories.service import get_repo_doc


def analyze_repository(owner_id: str, repo_id: str, strategy: str = "code_aware") -> None:
    try:
        run_ingestion_safe(owner_id, repo_id)
        doc = get_repo_doc(owner_id, repo_id)
        if doc.get("status") == "indexed":  # only embed if parsing succeeded
            run_rag_index_safe(owner_id, repo_id, strategy)
    except Exception:  # noqa: BLE001 - e.g. the repo was deleted while analysing
        logger.exception("Analysis pipeline failed for repo %s", repo_id)
