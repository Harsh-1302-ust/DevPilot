from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import Response

from app.core.audit import recent_audit
from app.core.security import get_current_user
from app.modules.approvals import service, testing
from app.modules.approvals.schemas import (
    BranchFile,
    DecisionRequest,
    ProposalDetail,
    ProposalListItem,
    ProposalResponse,
    RevisionRequest,
    TestRunRequest,
    TestRunResponse,
)

router = APIRouter(prefix="/api", tags=["Approvals"])


# ---- proposals ------------------------------------------------------------- #
@router.get("/proposals", response_model=list[ProposalListItem])
def list_proposals(
    repo_id: str | None = None,
    status: str | None = None,
    run_id: str | None = None,
    current_user: dict = Depends(get_current_user),
):
    # The slim list omits diff/history; the full change is at /proposals/{id}.
    return service.list_proposal_summaries(current_user["user_id"], repo_id, status, run_id)


@router.get("/proposals/{proposal_id}", response_model=ProposalDetail)
def get_proposal(proposal_id: str, current_user: dict = Depends(get_current_user)):
    return service.get_proposal(current_user["user_id"], proposal_id)


@router.post("/proposals/{proposal_id}/approve", response_model=ProposalResponse)
def approve_proposal(
    proposal_id: str, body: DecisionRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    return service.approve(current_user["user_id"], proposal_id, body.comment if body else "")


@router.post("/proposals/{proposal_id}/reject", response_model=ProposalResponse)
def reject_proposal(
    proposal_id: str, body: DecisionRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    return service.reject(current_user["user_id"], proposal_id, body.comment if body else "")


@router.post("/proposals/{proposal_id}/revise", response_model=ProposalResponse)
def revise_proposal(
    proposal_id: str, body: RevisionRequest, current_user: dict = Depends(get_current_user)
):
    return service.request_revision(current_user["user_id"], proposal_id, body.comment)


@router.post("/proposals/{proposal_id}/apply", response_model=ProposalResponse)
def apply_proposal(proposal_id: str, current_user: dict = Depends(get_current_user)):
    return service.apply(current_user["user_id"], proposal_id)


@router.post("/proposals/{proposal_id}/rollback", response_model=ProposalResponse)
def rollback_proposal(proposal_id: str, current_user: dict = Depends(get_current_user)):
    return service.rollback(current_user["user_id"], proposal_id)


# ---- working branch -------------------------------------------------------- #
@router.get("/repositories/{repo_id}/branch", response_model=list[BranchFile])
def working_branch(repo_id: str, current_user: dict = Depends(get_current_user)):
    return service.list_branch_files(current_user["user_id"], repo_id)


@router.get("/repositories/{repo_id}/branch/export")
def export_branch(repo_id: str, current_user: dict = Depends(get_current_user)):
    data = service.export_working_branch(current_user["user_id"], repo_id)
    return Response(
        content=data,
        media_type="application/zip",
        headers={"Content-Disposition": 'attachment; filename="devpilot-working-branch.zip"'},
    )


# ---- tests ----------------------------------------------------------------- #
@router.post("/repositories/{repo_id}/tests/run", response_model=TestRunResponse, status_code=202)
def run_tests(
    repo_id: str,
    body: TestRunRequest,
    background: BackgroundTasks,
    current_user: dict = Depends(get_current_user),
):
    doc = testing.start_test_run(current_user["user_id"], repo_id, body.source, body.confirm)
    background.add_task(testing.execute_test_run, str(doc["_id"]))
    return testing.get_test_run(current_user["user_id"], str(doc["_id"]))


@router.get("/repositories/{repo_id}/tests", response_model=list[TestRunResponse])
def list_tests(repo_id: str, current_user: dict = Depends(get_current_user)):
    return testing.list_test_runs(current_user["user_id"], repo_id)


@router.get("/tests/{run_id}", response_model=TestRunResponse)
def get_test(run_id: str, current_user: dict = Depends(get_current_user)):
    return testing.get_test_run(current_user["user_id"], run_id)


# ---- audit trail ----------------------------------------------------------- #
@router.get("/audit")
def audit_trail(
    repo_id: str | None = None, limit: int = 100,
    current_user: dict = Depends(get_current_user),
):
    return recent_audit(current_user["user_id"], min(limit, 300), repo_id)
