"""Turn a repository's files into retrieval chunks.

Four strategies, so they can be compared in the evaluation page:

- code_aware (default): Python/JS/TS files that were parsed in ingestion get one
  chunk per top-level function and one per class, sliced by the stored line
  ranges. Everything else falls back to the recursive splitter.
- recursive: LangChain's RecursiveCharacterTextSplitter. It tries to split on
  blank lines, then lines, then spaces, so chunks end at natural boundaries.
- fixed: plain fixed-size character windows with overlap. Simple baseline.
- semantic: split into paragraphs/blocks, embed each one, and start a new chunk
  where the meaning shifts (cosine similarity between neighbours drops).

Each chunk carries metadata (path, language, kind, name, line range) that later
becomes the citation shown with an answer. Secrets are redacted before a chunk
is stored, so they are never embedded or sent to the LLM.
"""

import os

from app.core.database import get_db
from app.modules.guardrails.detectors import redact_secrets

STRATEGIES = ("code_aware", "recursive", "fixed", "semantic")

CHUNK_CHARS = 1500        # target size for recursive / fixed / semantic chunks
CHUNK_OVERLAP = 200       # characters shared between neighbouring chunks
MAX_CHUNK_CHARS = 6000    # hard cap so one chunk never dominates the prompt
SEMANTIC_THRESHOLD = 0.45  # start a new chunk when similarity falls below this

_LANG_BY_EXT = {
    ".py": "python", ".js": "javascript", ".jsx": "javascript", ".mjs": "javascript",
    ".ts": "typescript", ".tsx": "typescript", ".md": "markdown", ".json": "json",
    ".yaml": "yaml", ".yml": "yaml", ".html": "html", ".css": "css", ".sql": "sql",
    ".java": "java", ".go": "go", ".rs": "rust", ".sh": "shell", ".txt": "text",
}


def _language(path: str) -> str:
    return _LANG_BY_EXT.get(os.path.splitext(path)[1].lower(), "text")


def _line_of(content: str, offset: int) -> int:
    return content.count("\n", 0, offset) + 1


def _make_chunk(repo_id: str, path: str, language: str, kind: str, name: str,
                start: int, end: int, body: str, index: int) -> dict:
    header = f"# File: {path}\n# {kind}: {name}\n\n"
    text, _ = redact_secrets((header + body)[:MAX_CHUNK_CHARS])
    return {
        "id": f"{repo_id}:{path}:{start}-{end}:{index}",
        "text": text,
        "metadata": {
            "repo_id": repo_id,
            "path": path,
            "language": language,
            "kind": kind,
            "name": name,
            "start_line": start,
            "end_line": end,
        },
    }


def _from_spans(repo_id: str, path: str, language: str, content: str,
                spans: list[tuple[int, str]]) -> list[dict]:
    """Build chunks from (start_offset, text) spans."""
    chunks = []
    for i, (offset, body) in enumerate(spans):
        if not body.strip():
            continue
        start = _line_of(content, offset)
        end = start + body.count("\n")
        chunks.append(_make_chunk(repo_id, path, language, "chunk", path, start, end, body, i))
    return chunks


# --------------------------------------------------------------------------- #
# strategies
# --------------------------------------------------------------------------- #
def _fixed(repo_id: str, path: str, language: str, content: str) -> list[dict]:
    spans = []
    step = CHUNK_CHARS - CHUNK_OVERLAP
    for offset in range(0, len(content), step):
        spans.append((offset, content[offset : offset + CHUNK_CHARS]))
        if offset + CHUNK_CHARS >= len(content):
            break
    return _from_spans(repo_id, path, language, content, spans)


def _recursive(repo_id: str, path: str, language: str, content: str) -> list[dict]:
    from langchain_text_splitters import RecursiveCharacterTextSplitter

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=CHUNK_CHARS, chunk_overlap=CHUNK_OVERLAP, add_start_index=True,
    )
    docs = splitter.create_documents([content])
    spans = [(d.metadata.get("start_index", 0), d.page_content) for d in docs]
    return _from_spans(repo_id, path, language, content, spans)


def _semantic(repo_id: str, path: str, language: str, content: str) -> list[dict]:
    from app.integrations.huggingface import embeddings

    # Blocks = runs of text separated by blank lines, with their start offsets.
    blocks: list[tuple[int, str]] = []
    offset = 0
    for part in content.split("\n\n"):
        if part.strip():
            blocks.append((offset, part))
        offset += len(part) + 2
    if len(blocks) <= 1:
        return _recursive(repo_id, path, language, content)

    vectors = embeddings.embed_texts([b[1][:1000] for b in blocks])
    spans: list[tuple[int, str]] = []
    cur_offset, cur_text = blocks[0]
    for i in range(1, len(blocks)):
        similarity = sum(a * b for a, b in zip(vectors[i - 1], vectors[i]))
        too_big = len(cur_text) + len(blocks[i][1]) > CHUNK_CHARS * 2
        if similarity < SEMANTIC_THRESHOLD or too_big:
            spans.append((cur_offset, cur_text))
            cur_offset, cur_text = blocks[i]
        else:
            cur_text = cur_text + "\n\n" + blocks[i][1]
    spans.append((cur_offset, cur_text))
    return _from_spans(repo_id, path, language, content, spans)


def _code_aware(repo_id: str, path: str, content: str, cf: dict | None) -> list[dict]:
    language = cf["language"] if cf else _language(path)
    if not cf or not (cf.get("functions") or cf.get("classes")):
        return _recursive(repo_id, path, language, content)

    lines = content.splitlines()
    chunks: list[dict] = []
    units = [("function", f) for f in cf.get("functions", [])] + [
        ("class", c) for c in cf.get("classes", [])
    ]
    covered: set[int] = set()
    for i, (kind, unit) in enumerate(units):
        start, end = unit["start_line"], unit["end_line"]
        body = "\n".join(lines[start - 1 : end])  # AST lines are 1-based, inclusive
        covered.update(range(start, end + 1))
        chunks.append(_make_chunk(repo_id, path, language, kind, unit["name"], start, end, body, i))

    # Module-level code outside any function/class (imports, constants, routes).
    rest = [ln for n, ln in enumerate(lines, start=1) if n not in covered]
    rest_text = "\n".join(rest).strip()
    if len(rest_text) > 80:
        chunks.append(
            _make_chunk(repo_id, path, language, "module", os.path.basename(path),
                        1, len(lines), rest_text, len(units))
        )
    return chunks


# --------------------------------------------------------------------------- #
# entry point
# --------------------------------------------------------------------------- #
def build_chunks(repo_id: str, strategy: str = "code_aware") -> list[dict]:
    """Build all chunks for a repo from repo_files (content) + code_files (structure)."""
    if strategy not in STRATEGIES:
        raise ValueError(f"Unknown chunking strategy: {strategy}")
    db = get_db()

    structure: dict[str, dict] = {}
    if strategy == "code_aware":
        for cf in db["code_files"].find({"repo_id": repo_id, "parsed": True}):
            structure[cf["path"]] = cf

    chunks: list[dict] = []
    for f in db["repo_files"].find({"repo_id": repo_id, "is_text": True}):
        path = f["path"]
        content = f.get("content") or ""
        if not content.strip():
            continue
        language = _language(path)
        if strategy == "code_aware":
            chunks.extend(_code_aware(repo_id, path, content, structure.get(path)))
        elif strategy == "recursive":
            chunks.extend(_recursive(repo_id, path, language, content))
        elif strategy == "fixed":
            chunks.extend(_fixed(repo_id, path, language, content))
        else:
            chunks.extend(_semantic(repo_id, path, language, content))
    return chunks
