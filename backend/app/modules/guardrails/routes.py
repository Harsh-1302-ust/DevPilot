from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.security import get_current_user
from app.modules.guardrails import service

router = APIRouter(prefix="/api/guardrails", tags=["Guardrails"])


class AnalyzeRequest(BaseModel):
    text: str = Field(..., min_length=1, max_length=8000)


@router.get("/events")
def get_events(limit: int = 100, current_user: dict = Depends(get_current_user)):
    return service.list_events(current_user["user_id"], max(1, min(limit, 300)))


@router.get("/summary")
def get_summary(current_user: dict = Depends(get_current_user)):
    return service.summary(current_user["user_id"])


@router.post("/analyze")
def analyze(body: AnalyzeRequest, _: dict = Depends(get_current_user)):
    """Run every detector on a piece of text. Nothing is stored or sent to an LLM."""
    return service.analyze_text(body.text)


@router.get("/policy")
def get_policy(_: dict = Depends(get_current_user)):
    """The least-privilege table: which agent may call which tools."""
    from app.modules.agents.adk_tools import TOOL_POLICY

    return [{"agent": agent, "tools": sorted(tools)} for agent, tools in TOOL_POLICY.items()]
