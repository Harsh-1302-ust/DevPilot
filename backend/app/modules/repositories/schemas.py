from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class SourceType(str, Enum):
    upload = "upload"
    github = "github"


class RepositoryStatus(str, Enum):
    ready = "ready"          # files extracted and browsable
    indexing = "indexing"    # (future) ingestion / RAG indexing running
    indexed = "indexed"      # (future) ready for AI queries
    error = "error"


class GithubRepoCreate(BaseModel):
    """Connect a public GitHub repository by URL."""

    name: str = Field(..., min_length=1, max_length=200)
    github_url: str = Field(
        ...,
        pattern=r"^https://github\.com/[\w.-]+/[\w.-]+/?$",
        description="e.g. https://github.com/tiangolo/fastapi",
    )
    branch: str = Field("main", min_length=1, max_length=100)


class RepositoryResponse(BaseModel):
    id: str
    name: str
    source_type: SourceType
    github_url: str | None = None
    branch: str | None = None
    status: RepositoryStatus
    file_count: int
    created_at: datetime


class FileNode(BaseModel):
    """One node in a repository's file tree (a file or a directory)."""

    name: str
    path: str                      # path relative to the repo root
    type: str                      # "file" or "dir"
    size: int | None = None        # bytes, for files only
    children: list["FileNode"] | None = None


FileNode.model_rebuild()
