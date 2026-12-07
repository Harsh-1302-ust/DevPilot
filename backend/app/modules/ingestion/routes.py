from fastapi import APIRouter, BackgroundTasks, Depends

from app.core.security import get_current_user
from app.modules.ingestion.schemas import (
    CodeFileResponse,
    IndexStatusResponse,
    IndexTriggerResponse,
)
from app.modules.ingestion.service import (
    get_index_status,
    list_code_files,
    run_ingestion_safe,
)
from app.modules.repositories.service import get_repo  # ownership + existence check

# Shares the /api/repositories prefix: ingestion is a sub-resource of a repo.
router = APIRouter(prefix="/api/repositories", tags=["Ingestion"])


@router.post("/{repo_id}/index", response_model=IndexTriggerResponse, status_code=202)
def trigger_indexing(
    repo_id: str,
    background: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    # Raises 404 now if the repo is missing / not owned, before scheduling work.
    get_repo(current_user["user_id"], repo_id)
    background.add_task(run_ingestion_safe, current_user["user_id"], repo_id)
    return IndexTriggerResponse(detail="Indexing started", repo_id=repo_id)


@router.get("/{repo_id}/index", response_model=IndexStatusResponse)
def index_status(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_index_status(current_user["user_id"], repo_id)


@router.get("/{repo_id}/code-files", response_model=list[CodeFileResponse])
def code_files(repo_id: str, current_user: dict = Depends(get_current_user)):
    return list_code_files(current_user["user_id"], repo_id)
