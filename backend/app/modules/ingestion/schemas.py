from datetime import datetime

from pydantic import BaseModel


class FunctionInfo(BaseModel):
    name: str
    start_line: int
    end_line: int
    args: list[str] = []
    is_async: bool = False
    docstring: str | None = None
    decorators: list[str] = []


class ClassInfo(BaseModel):
    name: str
    start_line: int
    end_line: int
    bases: list[str] = []
    docstring: str | None = None
    methods: list[FunctionInfo] = []


class ImportInfo(BaseModel):
    module: str
    name: str
    line: int


class CodeFileResponse(BaseModel):
    id: str
    path: str
    language: str
    size_bytes: int
    line_count: int
    functions: list[FunctionInfo] = []
    classes: list[ClassInfo] = []
    imports: list[ImportInfo] = []
    parsed: bool
    parse_error: str | None = None


class IndexStatusResponse(BaseModel):
    status: str
    indexed_at: datetime | None = None
    index_stats: dict | None = None


class IndexTriggerResponse(BaseModel):
    detail: str
    repo_id: str
