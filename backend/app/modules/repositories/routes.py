from fastapi import APIRouter, Depends, File, Form, UploadFile, HTTPException, status

from app.core.security import get_current_user
from app.modules.repositories.schemas import (
    FileNode,
    GithubRepoCreate,
    RepositoryResponse,
)
from app.modules.repositories.service import (
    create_from_github,
    create_from_upload,
    delete_repo,
    get_file_tree,
    get_repo,
    list_repos,
)

router = APIRouter(prefix="/api/repositories", tags=["Repositories"])

_MAX_UPLOAD_BYTES = 100 * 1024 * 1024  # 100 MB


@router.get("", response_model=list[RepositoryResponse])
def list_my_repositories(current_user: dict = Depends(get_current_user)):
    return list_repos(current_user["user_id"])


@router.post("/github", response_model=RepositoryResponse, status_code=201)
def connect_github_repository(
    data: GithubRepoCreate, current_user: dict = Depends(get_current_user)
):
    return create_from_github(current_user["user_id"], data)


@router.post("/upload", response_model=RepositoryResponse, status_code=201)
async def upload_repository(
    name: str = Form(..., min_length=1, max_length=200),
    file: UploadFile = File(...),
    current_user: dict = Depends(get_current_user),
):
    contents = await file.read()
    if len(contents) > _MAX_UPLOAD_BYTES:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, "ZIP is larger than 100 MB"
        )
    return create_from_upload(current_user["user_id"], name, contents)


@router.get("/{repo_id}", response_model=RepositoryResponse)
def get_repository(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_repo(current_user["user_id"], repo_id)


@router.get("/{repo_id}/files", response_model=list[FileNode])
def get_repository_files(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_file_tree(current_user["user_id"], repo_id)


@router.delete("/{repo_id}")
def delete_repository(repo_id: str, current_user: dict = Depends(get_current_user)):
    return delete_repo(current_user["user_id"], repo_id)
