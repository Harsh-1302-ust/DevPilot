from datetime import datetime

from pydantic import BaseModel, Field

from app.modules.rag.schemas import Citation


class ConversationCreate(BaseModel):
    title: str | None = Field(None, max_length=120)


class ConversationResponse(BaseModel):
    id: str
    repo_id: str
    title: str
    message_count: int = 0
    created_at: datetime
    updated_at: datetime


class MessageCreate(BaseModel):
    content: str = Field(..., min_length=2, max_length=2000)
    mode: str = Field("hybrid", pattern="^(semantic|keyword|hybrid)$")
    rerank: bool = True


class MessageResponse(BaseModel):
    id: str
    role: str                 # user | assistant
    content: str
    citations: list[Citation] = []
    created_at: datetime
