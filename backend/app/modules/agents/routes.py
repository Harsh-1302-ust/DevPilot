from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import PlainTextResponse

from app.core.security import get_current_user
from app.modules.agents import service
from app.modules.agents.schemas import RunCreate, RunDetail, RunSummary

router = APIRouter(prefix="/api", tags=["Agents"])


@router.post("/repositories/{repo_id}/agent-runs", response_model=RunDetail, status_code=202)
def start_agent_run(
    repo_id: str,
    body: RunCreate,
    background: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    """Start a single-agent run (kind=single) or the multi-agent team (kind=team)."""
    run_id = service.start_run(current_user["user_id"], repo_id, body.request, body.kind)
    background.add_task(service.execute_run, run_id, body.kind)
    return service.get_run(current_user["user_id"], run_id)


@router.get("/agent-runs", response_model=list[RunSummary])
def list_agent_runs(repo_id: str | None = None, current_user: dict = Depends(get_current_user)):
    return service.list_runs(current_user["user_id"], repo_id)


@router.get("/agent-runs/{run_id}", response_model=RunDetail)
def get_agent_run(run_id: str, current_user: dict = Depends(get_current_user)):
    return service.get_run(current_user["user_id"], run_id)


@router.get("/agent-runs/{run_id}/report", response_class=PlainTextResponse)
def get_agent_run_report(run_id: str, current_user: dict = Depends(get_current_user)):
    return PlainTextResponse(
        service.build_report(current_user["user_id"], run_id), media_type="text/markdown"
    )


@router.post("/agent-runs/{run_id}/cancel", response_model=RunDetail)
def cancel_agent_run(run_id: str, current_user: dict = Depends(get_current_user)):
    """Stop a running agent run (the Stop button)."""
    return service.cancel_run(current_user["user_id"], run_id)


@router.delete("/agent-runs/{run_id}")
def delete_agent_run(run_id: str, current_user: dict = Depends(get_current_user)):
    return service.delete_run(current_user["user_id"], run_id)
