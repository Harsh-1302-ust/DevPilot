from datetime import datetime

from pydantic import BaseModel, Field


class RunCreate(BaseModel):
    request: str = Field(..., min_length=5, max_length=2000)
    kind: str = Field("single", pattern="^(single|team)$")


class RunSummary(BaseModel):
    id: str
    repo_id: str
    kind: str                     # single | team
    request: str
    status: str                   # queued | running | completed | error
    usage: dict = {}
    proposal_count: int = 0
    error: str | None = None
    cancel_requested: bool = False
    created_at: datetime
    finished_at: datetime | None = None


class RunDetail(RunSummary):
    steps: list[dict] = []
    stages: list[dict] = []
    final_answer: str = ""
