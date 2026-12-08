from datetime import datetime

from pydantic import BaseModel, Field


class RagIndexRequest(BaseModel):
    strategy: str = Field("code_aware", pattern="^(code_aware|recursive|fixed|semantic)$")


class RagIndexResponse(BaseModel):
    detail: str
    repo_id: str


class RagStatusResponse(BaseModel):
    status: str                      # none | indexing | ready | error
    chunk_count: int = 0
    strategy: str | None = None
    progress: int = 0                # percent, while indexing
    error: str | None = None
    embedded_at: datetime | None = None


class Citation(BaseModel):
    path: str
    name: str
    kind: str                        # function | class | module | chunk
    start_line: int
    end_line: int
    score: float
    snippet: str = ""


class AskRequest(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    top_k: int = Field(5, ge=1, le=10)
    mode: str = Field("hybrid", pattern="^(semantic|keyword|hybrid)$")
    rerank: bool = True
    path_prefix: str | None = Field(None, max_length=300)
    language: str | None = Field(None, max_length=30)


class AskResponse(BaseModel):
    answer: str
    citations: list[Citation] = []
    retrieval: dict = {}


class SearchResponse(BaseModel):
    citations: list[Citation] = []
    retrieval: dict = {}
