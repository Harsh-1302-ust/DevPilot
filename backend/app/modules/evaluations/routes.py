from fastapi import APIRouter, BackgroundTasks, Depends
from pydantic import BaseModel, Field

from app.core.security import get_current_user
from app.modules.evaluations import service

router = APIRouter(prefix="/api", tags=["Evaluations"])


class DatasetGenerate(BaseModel):
    size: int = Field(12, ge=3, le=40)


class DatasetItem(BaseModel):
    question: str = Field(..., min_length=5, max_length=500)
    expected_paths: list[str] = Field(..., min_length=1, max_length=5)


class EvalRunCreate(BaseModel):
    dataset_id: str
    top_k: int = Field(5, ge=1, le=10)
    with_judge: bool = False


@router.get("/repositories/{repo_id}/eval/datasets")
def get_datasets(repo_id: str, current_user: dict = Depends(get_current_user)):
    return service.list_datasets(current_user["user_id"], repo_id)


@router.post("/repositories/{repo_id}/eval/datasets", status_code=201)
def create_dataset(
    repo_id: str, body: DatasetGenerate | None = None,
    current_user: dict = Depends(get_current_user),
):
    return service.generate_dataset(current_user["user_id"], repo_id, body.size if body else 12)


@router.post("/eval/datasets/{dataset_id}/items")
def add_dataset_item(dataset_id: str, body: DatasetItem, current_user: dict = Depends(get_current_user)):
    return service.add_item(current_user["user_id"], dataset_id, body.question, body.expected_paths)


@router.delete("/eval/datasets/{dataset_id}")
def remove_dataset(dataset_id: str, current_user: dict = Depends(get_current_user)):
    return service.delete_dataset(current_user["user_id"], dataset_id)


@router.get("/repositories/{repo_id}/eval/runs")
def get_runs(repo_id: str, current_user: dict = Depends(get_current_user)):
    return service.list_runs(current_user["user_id"], repo_id)


@router.post("/repositories/{repo_id}/eval/runs", status_code=202)
def create_run(
    repo_id: str, body: EvalRunCreate, background: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    run = service.start_run(current_user["user_id"], repo_id, body.dataset_id, body.top_k, body.with_judge)
    background.add_task(service.execute_run, run["id"])
    return run


@router.get("/eval/runs/{run_id}")
def get_run(run_id: str, current_user: dict = Depends(get_current_user)):
    return service.get_run(current_user["user_id"], run_id)
