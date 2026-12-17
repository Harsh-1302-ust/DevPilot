"""Shared test setup.

- Tests use their own MongoDB database (`devpilot_test`) and a temporary
  ChromaDB folder, so they never touch real data. Both are removed afterwards.
- The LLM is replaced with a fake, so tests are free, fast and deterministic.
- Embeddings are replaced with a tiny hashed bag-of-words vector, so the
  90 MB embedding model is not loaded. Reranking is switched off.

Run from the backend/ folder:   ../venv/Scripts/python.exe -m pytest -q
"""

import hashlib
import math
import os
import re
import shutil
import tempfile

# These must be set before the app (and its settings) are imported.
_CHROMA_DIR = tempfile.mkdtemp(prefix="devpilot-test-chroma-")
os.environ["MONGODB_DB_NAME"] = "devpilot_test"
os.environ["CHROMA_DIR"] = _CHROMA_DIR
os.environ["GROQ_API_KEY"] = "test-key-not-real"
os.environ["RERANK_ENABLED"] = "false"
# Keep indexing offline: contextual enrichment makes a real LLM call per chunk.
# Tests that want it enable it explicitly (see the enrichment test).
os.environ["ENRICH_ENABLED"] = "false"

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from langchain_core.embeddings import Embeddings  # noqa: E402
from langchain_core.language_models.chat_models import BaseChatModel  # noqa: E402
from langchain_core.messages import AIMessage, AIMessageChunk  # noqa: E402
from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult  # noqa: E402

from app.core.database import get_db  # noqa: E402
from app.main import app  # noqa: E402
from scripts.sample_repo import build_zip  # noqa: E402

PASSWORD = "secret12"
_DIM = 256


def fake_embed(texts: list[str]) -> list[list[float]]:
    """Deterministic stand-in for the embedding model: hashed bag of words."""
    vectors = []
    for text in texts:
        vec = [0.0] * _DIM
        for token in re.findall(r"[a-z0-9]+", text.lower()):
            vec[int(hashlib.md5(token.encode()).hexdigest(), 16) % _DIM] += 1.0
        norm = math.sqrt(sum(v * v for v in vec)) or 1.0
        vectors.append([v / norm for v in vec])
    return vectors


class FakeEmbeddings(Embeddings):
    """A LangChain embeddings object backed by fake_embed."""

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return fake_embed(texts)

    def embed_query(self, text: str) -> list[float]:
        return fake_embed([text])[0]


def make_fake_chat_model(llm: "FakeLLM"):
    """A LangChain chat model that answers with llm.reply and records every call in llm.calls."""

    class FakeChatModel(BaseChatModel):
        @property
        def _llm_type(self) -> str:
            return "fake"

        def _generate(self, messages, stop=None, run_manager=None, **kwargs):
            llm.calls.append(_as_dicts(messages))
            _trace(messages, llm.reply)
            return ChatResult(generations=[ChatGeneration(message=AIMessage(content=llm.reply))])

        def _stream(self, messages, stop=None, run_manager=None, **kwargs):
            llm.calls.append(_as_dicts(messages))
            _trace(messages, llm.reply)
            for word in llm.reply.split(" "):
                yield ChatGenerationChunk(message=AIMessageChunk(content=word + " "))

    return FakeChatModel()


_ROLES = {"human": "user", "ai": "assistant", "system": "system"}


def _trace(messages, reply: str) -> None:
    """Write the same monitoring record the real LlmTraceHandler writes."""
    from app.modules.llmops.tracer import record_llm_call

    record_llm_call(model="fake-model", input_tokens=10, output_tokens=5, latency_ms=1.0,
                    input_preview=str(messages[-1].content), output_preview=reply)


def _as_dicts(messages) -> list[dict]:
    return [{"role": _ROLES.get(m.type, m.type), "content": m.content} for m in messages]


class FakeLLM:
    """Records every call and returns a canned answer."""

    def __init__(self):
        self.calls: list[list[dict]] = []
        self.reply = "This is a fake answer citing [1]."

    def chat(self, messages, **_kwargs):
        from app.modules.llmops.tracer import record_llm_call

        self.calls.append(messages)
        record_llm_call(model="fake-model", input_tokens=10, output_tokens=5, latency_ms=1.0,
                        input_preview=str(messages[-1]["content"]), output_preview=self.reply)
        return self.reply

    def chat_stream(self, messages, **_kwargs):
        self.calls.append(messages)
        for word in self.reply.split(" "):
            yield word + " "

    def generate(self, prompt, *, system=None, **kwargs):
        messages = ([{"role": "system", "content": system}] if system else []) + [
            {"role": "user", "content": prompt}
        ]
        return self.chat(messages, **kwargs)


@pytest.fixture(scope="session")
def client():
    with TestClient(app) as test_client:  # runs startup: connects to MongoDB
        get_db().client.drop_database("devpilot_test")
        from app.core.database import ensure_indexes

        ensure_indexes()
        yield test_client
        get_db().client.drop_database("devpilot_test")
    shutil.rmtree(_CHROMA_DIR, ignore_errors=True)


@pytest.fixture(autouse=True)
def fakes(monkeypatch):
    """Every test gets the fake LLM and fake embeddings."""
    from app.integrations.groq import chat_models, client as groq
    from app.integrations.huggingface import embeddings

    llm = FakeLLM()
    monkeypatch.setattr(groq, "chat", llm.chat)
    monkeypatch.setattr(groq, "chat_stream", llm.chat_stream)
    monkeypatch.setattr(groq, "generate", llm.generate)
    monkeypatch.setattr(chat_models, "get_chat_model", lambda *a, **k: make_fake_chat_model(llm))
    monkeypatch.setattr(embeddings, "get_embeddings", lambda: FakeEmbeddings())
    return llm


_counter = 0


def make_user(client: TestClient, name: str = "Tester") -> dict:
    """Register + log in a new user. Returns {headers, user, refresh_token}."""
    global _counter
    _counter += 1
    email = f"user{_counter}@example.com"
    r = client.post("/api/auth/register", json={"name": name, "email": email, "password": PASSWORD})
    assert r.status_code == 201, r.text
    r = client.post("/api/auth/login", json={"email": email, "password": PASSWORD})
    assert r.status_code == 200, r.text
    body = r.json()
    return {
        "headers": {"Authorization": f"Bearer {body['access_token']}"},
        "user": body["user"],
        "refresh_token": body["refresh_token"],
        "email": email,
    }


@pytest.fixture()
def user(client):
    return make_user(client)


@pytest.fixture()
def repo(client, user):
    """An uploaded and fully analysed sample repository (owned by `user`)."""
    r = client.post(
        "/api/repositories/upload", headers=user["headers"], data={"name": "Sample Shop"},
        files={"file": ("sample.zip", build_zip(), "application/zip")},
    )
    assert r.status_code == 201, r.text
    # Background tasks run before TestClient returns, so analysis is finished.
    r = client.get(f"/api/repositories/{r.json()['id']}", headers=user["headers"])
    return r.json()
