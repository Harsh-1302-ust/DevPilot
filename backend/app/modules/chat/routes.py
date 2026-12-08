from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse

from app.core.security import get_current_user
from app.modules.chat.schemas import (
    ConversationCreate,
    ConversationResponse,
    MessageCreate,
    MessageResponse,
)
from app.modules.chat.service import (
    create_conversation,
    delete_conversation,
    list_conversations,
    list_messages,
    send_message,
    stream_message,
)

router = APIRouter(prefix="/api", tags=["Chat"])


@router.get("/repositories/{repo_id}/conversations", response_model=list[ConversationResponse])
def get_conversations(repo_id: str, current_user: dict = Depends(get_current_user)):
    return list_conversations(current_user["user_id"], repo_id)


@router.post("/repositories/{repo_id}/conversations", response_model=ConversationResponse, status_code=201)
def new_conversation(
    repo_id: str,
    body: ConversationCreate | None = None,
    current_user: dict = Depends(get_current_user),
):
    return create_conversation(current_user["user_id"], repo_id, body.title if body else None)


@router.get("/conversations/{conversation_id}/messages", response_model=list[MessageResponse])
def get_messages(conversation_id: str, current_user: dict = Depends(get_current_user)):
    return list_messages(current_user["user_id"], conversation_id)


@router.post("/conversations/{conversation_id}/messages", response_model=MessageResponse)
def post_message(
    conversation_id: str, body: MessageCreate, current_user: dict = Depends(get_current_user)
):
    return send_message(
        current_user["user_id"], conversation_id, body.content, mode=body.mode, rerank=body.rerank
    )


@router.post("/conversations/{conversation_id}/messages/stream")
def post_message_stream(
    conversation_id: str, body: MessageCreate, current_user: dict = Depends(get_current_user)
):
    """Streamed answer as Server-Sent Events."""
    stream = stream_message(
        current_user["user_id"], conversation_id, body.content, mode=body.mode, rerank=body.rerank
    )
    return StreamingResponse(
        stream,
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.delete("/conversations/{conversation_id}")
def remove_conversation(conversation_id: str, current_user: dict = Depends(get_current_user)):
    return delete_conversation(current_user["user_id"], conversation_id)
