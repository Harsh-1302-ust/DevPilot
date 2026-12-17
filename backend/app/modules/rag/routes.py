from fastapi import APIRouter, BackgroundTasks, Depends
from fastapi.responses import StreamingResponse

from app.core.security import get_current_user
from app.modules.rag.schemas import (
    AskRequest,
    AskResponse,
    RagIndexRequest,
    RagIndexResponse,
    RagStatusResponse,
    SearchResponse,
)
from app.modules.rag.service import (
    ask,
    get_rag_status,
    run_rag_index_safe,
    search_only,
    stream_ask,
)
from app.modules.repositories.service import get_repo  # ownership check

router = APIRouter(prefix="/api/repositories", tags=["RAG"])


@router.post("/{repo_id}/rag/index", response_model=RagIndexResponse, status_code=202)
def start_rag_index(
    repo_id: str,
    background: BackgroundTasks,
    body: RagIndexRequest | None = None,
    current_user: dict = Depends(get_current_user),
):
    get_repo(current_user["user_id"], repo_id)  # 404 now if missing/not owned
    strategy = body.strategy if body else "code_aware"
    background.add_task(run_rag_index_safe, current_user["user_id"], repo_id, strategy)
    return RagIndexResponse(detail=f"RAG indexing started ({strategy})", repo_id=repo_id)


@router.get("/{repo_id}/rag/status", response_model=RagStatusResponse)
def rag_status(repo_id: str, current_user: dict = Depends(get_current_user)):
    return get_rag_status(current_user["user_id"], repo_id)


@router.post("/{repo_id}/rag/search", response_model=SearchResponse)
def rag_search(repo_id: str, body: AskRequest, current_user: dict = Depends(get_current_user)):
    """Retrieval only (no LLM call): shows which chunks a question finds."""
    return search_only(
        current_user["user_id"], repo_id, body.question, body.top_k,
        mode=body.mode, rerank=body.rerank,
        path_prefix=body.path_prefix, language=body.language,
    )


@router.post("/{repo_id}/rag/ask", response_model=AskResponse)
def rag_ask(repo_id: str, body: AskRequest, current_user: dict = Depends(get_current_user)):
    return ask(
        current_user["user_id"], repo_id, body.question, body.top_k,
        mode=body.mode, rerank=body.rerank,
        path_prefix=body.path_prefix, language=body.language,
    )


@router.post("/{repo_id}/rag/ask/stream")
def rag_ask_stream(repo_id: str, body: AskRequest, current_user: dict = Depends(get_current_user)):
    """Streamed answer as Server-Sent Events: `citations`, many `token`s, then `done`."""
    stream = stream_ask(
        current_user["user_id"], repo_id, body.question, body.top_k,
        mode=body.mode, rerank=body.rerank,
        path_prefix=body.path_prefix, language=body.language,
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )
