from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field

from app.core.audit import audit
from app.core.config import settings
from app.core.security import get_current_user, require_role
from app.modules.llmops import prompts, service

router = APIRouter(prefix="/api/llmops", tags=["LLMOps"])


class PromptVersionCreate(BaseModel):
    text: str = Field(..., min_length=20, max_length=6000)
    note: str = Field("", max_length=200)


@router.get("/overview")
def get_overview(days: int = 14, current_user: dict = Depends(get_current_user)):
    return service.overview(current_user["user_id"], max(1, min(days, 90)))


@router.get("/calls")
def get_calls(limit: int = 50, current_user: dict = Depends(get_current_user)):
    return service.recent_calls(current_user["user_id"], max(1, min(limit, 200)))


@router.get("/traces/{trace_id}")
def get_trace(trace_id: str, current_user: dict = Depends(get_current_user)):
    return service.trace(current_user["user_id"], trace_id)


@router.get("/models")
def get_models(_: dict = Depends(get_current_user)):
    """Model configuration: which model does which job."""
    return {
        "provider": "Groq (free tier)",
        "chat_model": settings.groq_model,
        "fast_model": settings.groq_fast_model,
        "alt_model": settings.groq_alt_model,
        "embedding_model": settings.embedding_model,
        "reranker_model": settings.reranker_model if settings.rerank_enabled else None,
        "roles": {
            "RAG answers, single agent, developer, final report": settings.groq_model,
            "query rewrite, planner, security, reviewer, test generation, judge": settings.groq_fast_model,
            "code analysis, tester": settings.groq_alt_model,
            "embeddings (local)": settings.embedding_model,
            "reranking (local)": settings.reranker_model,
        },
    }


@router.get("/prompts")
def get_prompts(_: dict = Depends(get_current_user)):
    return prompts.list_prompts()


# Prompts are shared by everyone, so only an admin may change them.
@router.post("/prompts/{name}/versions", status_code=201)
def new_prompt_version(
    name: str, body: PromptVersionCreate, admin: dict = Depends(require_role("admin"))
):
    result = prompts.create_version(name, body.text, body.note)
    audit(admin["user_id"], "prompt.new_version", name, version=result["version"])
    return result


@router.post("/prompts/{name}/activate/{version}")
def activate_prompt_version(name: str, version: int, admin: dict = Depends(require_role("admin"))):
    result = prompts.activate_version(name, version)
    audit(admin["user_id"], "prompt.activate", name, version=version)
    return result
