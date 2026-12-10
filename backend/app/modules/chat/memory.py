"""Conversation memory for chat, on LangChain's chat-history interface.

`MongoChatHistory` is a LangChain `BaseChatMessageHistory`, so any LangChain
component that takes a message history can use it. It reads and writes the same
`messages` collection the chat service already uses, so existing conversations
keep their memory.

Memory is a window: only the most recent `WINDOW` messages are returned to the
model, which keeps each request inside the free tier's token limit.
"""

from collections.abc import Sequence
from datetime import datetime, timezone

from langchain_core.chat_history import BaseChatMessageHistory
from langchain_core.messages import AIMessage, BaseMessage, HumanMessage

from app.core.database import get_db

WINDOW = 8  # most recent messages handed to the model as memory


def _role(message: BaseMessage) -> str:
    return "user" if message.type == "human" else "assistant"


class MongoChatHistory(BaseChatMessageHistory):
    def __init__(self, owner_id: str, conversation_id: str, window: int = WINDOW) -> None:
        self.owner_id = owner_id
        self.conversation_id = conversation_id
        self.window = window

    @property
    def messages(self) -> list[BaseMessage]:
        docs = (
            get_db()["messages"]
            .find({"conversation_id": self.conversation_id}, {"role": 1, "content": 1})
            .sort("created_at", -1)
            .limit(self.window)
        )
        return [
            HumanMessage(content=d["content"]) if d["role"] == "user" else AIMessage(content=d["content"])
            for d in reversed(list(docs))
        ]

    def add_messages(self, messages: Sequence[BaseMessage]) -> None:
        now = datetime.now(timezone.utc)
        docs = [
            {
                "conversation_id": self.conversation_id,
                "owner_id": self.owner_id,
                "role": _role(m),
                "content": str(m.content),
                "citations": [],
                "created_at": now,
            }
            for m in messages
        ]
        if docs:
            get_db()["messages"].insert_many(docs)

    def clear(self) -> None:
        get_db()["messages"].delete_many({"conversation_id": self.conversation_id})
