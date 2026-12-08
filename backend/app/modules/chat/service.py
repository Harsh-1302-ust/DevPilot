"""Chat with a repository.

A conversation belongs to one user and one repository. Each question is
answered with RAG, and the earlier messages of the conversation are used in
two places so follow-up questions work:
  1. query rewriting  — "what about its tests?" becomes a standalone search
     question using the conversation so far;
  2. the answer prompt — the last few turns are included as chat history.

Collections:
  conversations: { owner_id, repo_id, title, created_at, updated_at }
  messages:      { conversation_id, owner_id, role, content, citations, created_at }
"""

import json
import queue
import threading
from collections.abc import Iterator
from datetime import datetime, timezone

from bson import ObjectId
from bson.errors import InvalidId
from fastapi import HTTPException, status

from app.core.database import get_db
from app.integrations.groq import client as groq
from app.modules.chat.schemas import ConversationResponse, MessageResponse
from app.modules.guardrails import service as guardrails
from app.modules.llmops.tracer import new_trace_id, trace_context
from app.modules.rag import generator
from app.modules.rag import service as rag
from app.modules.repositories.service import get_repo_doc

HISTORY_LIMIT = 8  # messages loaded as conversation memory

# Recent messages of each conversation, kept in this process so a question does not
# re-read the history from MongoDB. Filled on first use, appended on every save.
_history_cache: dict[str, list[dict]] = {}
_cache_lock = threading.Lock()  # answers are saved from a worker thread


def _conversations():
    return get_db()["conversations"]


def _messages():
    return get_db()["messages"]


def _oid(value: str) -> ObjectId:
    try:
        return ObjectId(value)
    except (InvalidId, TypeError):
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")


def _owned(owner_id: str, conversation_id: str) -> dict:
    doc = _conversations().find_one({"_id": _oid(conversation_id), "owner_id": owner_id})
    if not doc:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Conversation not found")
    return doc


def _to_conversation(doc: dict) -> ConversationResponse:
    return ConversationResponse(
        id=str(doc["_id"]),
        repo_id=doc["repo_id"],
        title=doc["title"],
        message_count=_messages().count_documents({"conversation_id": str(doc["_id"])}),
        created_at=doc["created_at"],
        updated_at=doc["updated_at"],
    )


def _to_message(doc: dict) -> MessageResponse:
    return MessageResponse(
        id=str(doc["_id"]),
        role=doc["role"],
        content=doc["content"],
        citations=doc.get("citations", []),
        created_at=doc["created_at"],
    )


# --------------------------------------------------------------------------- #
# conversations
# --------------------------------------------------------------------------- #
def create_conversation(owner_id: str, repo_id: str, title: str | None) -> ConversationResponse:
    get_repo_doc(owner_id, repo_id)  # ownership
    now = datetime.now(timezone.utc)
    doc = {
        "owner_id": owner_id,
        "repo_id": repo_id,
        "title": title or "New conversation",
        "created_at": now,
        "updated_at": now,
    }
    doc["_id"] = _conversations().insert_one(doc).inserted_id
    return _to_conversation(doc)


def list_conversations(owner_id: str, repo_id: str) -> list[ConversationResponse]:
    get_repo_doc(owner_id, repo_id)
    docs = _conversations().find({"owner_id": owner_id, "repo_id": repo_id}).sort("updated_at", -1)
    return [_to_conversation(d) for d in docs]


def list_messages(owner_id: str, conversation_id: str) -> list[MessageResponse]:
    _owned(owner_id, conversation_id)
    docs = _messages().find({"conversation_id": conversation_id}).sort("created_at", 1)
    return [_to_message(d) for d in docs]


def _forget(conversation_ids: list[str]) -> None:
    with _cache_lock:
        for conversation_id in conversation_ids:
            _history_cache.pop(conversation_id, None)


def delete_conversation(owner_id: str, conversation_id: str) -> dict:
    doc = _owned(owner_id, conversation_id)
    _messages().delete_many({"conversation_id": conversation_id})
    _conversations().delete_one({"_id": doc["_id"]})
    _forget([conversation_id])
    return {"detail": "Conversation deleted"}


def delete_for_repo(repo_id: str) -> None:
    ids = [str(c["_id"]) for c in _conversations().find({"repo_id": repo_id}, {"_id": 1})]
    if ids:
        _messages().delete_many({"conversation_id": {"$in": ids}})
        _conversations().delete_many({"repo_id": repo_id})
        _forget(ids)


# --------------------------------------------------------------------------- #
# messages
# --------------------------------------------------------------------------- #
def _history(conversation_id: str) -> list[dict]:
    with _cache_lock:
        cached = _history_cache.get(conversation_id)
    if cached is None:
        docs = (
            _messages()
            .find({"conversation_id": conversation_id})
            .sort("created_at", -1)
            .limit(HISTORY_LIMIT)
        )
        cached = [{"role": d["role"], "content": d["content"]} for d in reversed(list(docs))]
        with _cache_lock:
            _history_cache[conversation_id] = cached
    return list(cached)


def _save_message(conversation: dict, role: str, content: str, citations: list | None = None) -> dict:
    doc = {
        "conversation_id": str(conversation["_id"]),
        "owner_id": conversation["owner_id"],
        "role": role,
        "content": content,
        "citations": [c.model_dump() for c in (citations or [])],
        "created_at": datetime.now(timezone.utc),
    }
    doc["_id"] = _messages().insert_one(doc).inserted_id
    with _cache_lock:
        cached = _history_cache.get(doc["conversation_id"])
        if cached is not None:  # only if loaded; otherwise the next read starts from MongoDB
            cached.append({"role": role, "content": content})
            del cached[:-HISTORY_LIMIT]
    update: dict = {"updated_at": doc["created_at"]}
    if role == "user" and conversation["title"] == "New conversation":
        update["title"] = content[:60]
        conversation["title"] = update["title"]
    _conversations().update_one({"_id": conversation["_id"]}, {"$set": update})
    return doc


def _prepare(owner_id: str, conversation_id: str, content: str):
    """Shared checks before answering. Returns (conversation, history)."""
    conversation = _owned(owner_id, conversation_id)
    groq.require_configured()
    rag.require_ready(owner_id, conversation["repo_id"])
    guardrails.check_user_input(content, user_id=owner_id, repo_id=conversation["repo_id"])
    history = _history(conversation_id)  # memory = messages before this one
    _save_message(conversation, "user", content)
    return conversation, history


def send_message(owner_id: str, conversation_id: str, content: str, *,
                 mode: str = "hybrid", rerank: bool = True) -> MessageResponse:
    conversation, history = _prepare(owner_id, conversation_id, content)
    repo_id = conversation["repo_id"]
    with trace_context(user_id=owner_id, repo_id=repo_id, trace_id=new_trace_id()):
        search_question = generator.rewrite_question(content, history)
        hits, _info = rag.search(owner_id, repo_id, search_question, 5, mode=mode, rerank=rerank)
        text = generator.answer(content, hits, history)
    saved = _save_message(conversation, "assistant", text, rag.to_citations(hits))
    return _to_message(saved)


def _sse(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


def stream_message(owner_id: str, conversation_id: str, content: str, *,
                   mode: str = "hybrid", rerank: bool = True) -> Iterator[str]:
    """Server-Sent Events stream: `citations`, many `token`s, then `done` (or `error`).

    The checks in _prepare run immediately (so a bad request still gets a normal
    HTTP error), and the returned iterator does the streaming. The work runs in
    one worker thread that feeds a queue. That keeps the tracing context
    consistent for the whole answer, which a generator driven from a thread
    pool cannot guarantee.
    """
    conversation, history = _prepare(owner_id, conversation_id, content)
    return _stream(owner_id, conversation, history, content, mode, rerank)


def _stream(owner_id: str, conversation: dict, history: list[dict], content: str,
            mode: str, rerank: bool) -> Iterator[str]:
    repo_id = conversation["repo_id"]
    events: queue.Queue = queue.Queue()

    def work():
        try:
            with trace_context(user_id=owner_id, repo_id=repo_id, trace_id=new_trace_id()):
                search_question = generator.rewrite_question(content, history)
                hits, info = rag.search(owner_id, repo_id, search_question, 5, mode=mode, rerank=rerank)
                citations = rag.to_citations(hits)
                events.put(_sse("citations", {
                    "citations": [c.model_dump() for c in citations],
                    "search_question": search_question,
                    "retrieval": info,
                }))
                pieces: list[str] = []
                for piece in generator.answer_stream(content, hits, history):
                    pieces.append(piece)
                    events.put(_sse("token", {"text": piece}))
                final = guardrails.sanitize_output("".join(pieces))
                saved = _save_message(conversation, "assistant", final, citations)
                events.put(_sse("done", {"id": str(saved["_id"]), "content": final}))
        except Exception as exc:  # noqa: BLE001
            message = getattr(exc, "detail", None) or f"{type(exc).__name__}: {exc}"
            events.put(_sse("error", {"detail": str(message)[:300]}))
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()
    while True:
        item = events.get()
        if item is None:
            break
        yield item
