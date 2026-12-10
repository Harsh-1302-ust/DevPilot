from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status

from app.core.audit import audit
from app.core.security import get_current_user
from app.modules.pipeline import analyze_repository
from app.modules.repositories.schemas import (
    FileContentResponse,
    FileNode,
    GithubRepoCreate,
    RepositoryResponse,
)
from app.modules.repositories.service import (
    create_from_github,
    create_from_upload,
    delete_repo,
    get_file_content,
    get_file_tree,
    get_repo,
    import_github,
    import_upload,
    list_repos,
)

router = APIRouter(prefix="/api/repositories", tags=["Repositories"])

_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


@router.get("", response_model=list[RepositoryResponse])
def list_my_repositories(current_user: dict = Depends(get_current_user)):
    return list_repos(current_user["user_id"])


@router.post("/github", response_model=RepositoryResponse, status_code=201)
def connect_github_repository(
    data: GithubRepoCreate,
    background: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    repo = create_from_github(current_user["user_id"], data)
    audit(current_user["user_id"], "repository.connect", repo.name, repo_id=repo.id, source="github")
    # Clone, store files and build the AI index in the background.
    background.add_task(import_github, current_user["user_id"], repo.id, data)
    return repo


@router.post("/upload", response_model=RepositoryResponse, status_code=201)
async def upload_repository(
    background: BackgroundTasks,
    name: str = Form(..., min_length=1, max_length=200),
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    contents = await file.read()
    if len(contents) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "ZIP is larger than 100 MB"
        )
    repo = create_from_upload(current_user["user_id"], name, contents)
    audit(current_user["user_id"], "repository.upload", repo.name, repo_id=repo.id, source="upload")
    # Extract, store files and build the AI index in the background.
    background.add_task(import_upload, current_user["user_id"], repo.id, contents)
    return repo


@router.get("/{repo_id}", response_model=RepositoryResponse)
def get_repository(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_repo(current_user["user_id"], repo_id)


@router.post("/{repo_id}/analyze", status_code=202)
def reanalyze_repository(
    repo_id: str,
    background: BackgroundTasks,
    strategy: str = "code_aware",
    current_user: dict = Depends(get_current_user),
):
    """Re-run parsing and AI indexing (optionally with another chunking strategy)."""
    get_repo(current_user["user_id"], repo_id)
    if strategy not in ("code_aware", "recursive", "fixed", "semantic"):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, "Unknown chunking strategy")
    background.add_task(analyze_repository, current_user["user_id"], repo_id, strategy)
    return {"detail": "Analysis started", "repo_id": repo_id, "strategy": strategy}


@router.get("/{repo_id}/files", response_model=list[FileNode])
def get_repository_files(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_file_tree(current_user["user_id"], repo_id)


@router.get("/{repo_id}/files/content", response_model=FileContentResponse)
def get_repository_file_content(
    repo_id: str, path: str, current_user: dict = Depends(get_current_user)
):
    return get_file_content(current_user["user_id"], repo_id, path)


@router.delete("/{repo_id}")
def delete_repository(repo_id: str, current_user: dict = Depends(get_current_user)):
    result = delete_repo(current_user["user_id"], repo_id)
    audit(current_user["user_id"], "repository.delete", repo_id, repo_id=repo_id)
    return result
