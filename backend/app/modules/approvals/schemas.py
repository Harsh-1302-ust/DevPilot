from datetime import datetime

from pydantic import BaseModel, Field


class ProposalResponse(BaseModel):
    id: str
    repo_id: str
    run_id: str | None = None
    path: str
    kind: str                      # fix | test
    agent: str
    rationale: str
    status: str                    # pending | approved | rejected | revision_requested | applied | rolled_back
    version: int
    is_new_file: bool
    additions: int
    deletions: int
    diff: str
    checks: list[str] = []         # automatic warnings (syntax error, secret found, ...)
    history: list[dict] = []
    created_at: datetime
    updated_at: datetime


class ProposalListItem(BaseModel):
    """Lightweight row for the proposals list.

    Omits the heavy, unbounded fields (`diff`, `history`) and the full file
    contents; those are loaded per-proposal from /api/proposals/{id}. This keeps
    the list response small even with hundreds of proposals.
    """

    id: str
    repo_id: str
    run_id: str | None = None
    path: str
    kind: str
    agent: str
    status: str
    version: int
    is_new_file: bool
    additions: int
    deletions: int
    checks: list[str] = []
    created_at: datetime
    updated_at: datetime


class ProposalDetail(ProposalResponse):
    new_content: str
    original_content: str


class DecisionRequest(BaseModel):
    comment: str = Field("", max_length=2000)


class RevisionRequest(BaseModel):
    comment: str = Field(..., min_length=3, max_length=2000)


class BranchFile(BaseModel):
    path: str
    proposal_id: str | None = None
    applied_at: datetime
    size_bytes: int


class TestRunRequest(BaseModel):
    source: str = Field("working", pattern="^(working|original)$")
    # The user must tick a box: running tests executes the repository's code.
    confirm: bool = False


class TestRunResponse(BaseModel):
    id: str
    repo_id: str
    source: str
    status: str                    # running | passed | failed | error | timeout
    exit_code: int | None = None
    duration_seconds: float | None = None
    summary: str = ""
    output: str = ""
    created_at: datetime
