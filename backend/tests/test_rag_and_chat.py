import json

import pytest

from app.modules.rag import chunker


def test_repo_is_indexed_for_ai(repo):
    assert repo["rag_status"] == "ready"
    assert repo["rag_chunk_count"] > 0


@pytest.mark.parametrize("strategy", ["code_aware", "recursive", "fixed", "semantic"])
def test_chunking_strategies(repo, strategy):
    chunks = chunker.build_chunks(repo["id"], strategy)
    assert chunks, strategy
    assert len({c["id"] for c in chunks}) == len(chunks)  # ids are unique
    for c in chunks:
        m = c["metadata"]
        assert m["start_line"] >= 1 and m["end_line"] >= m["start_line"]
    # The hardcoded secret in shop/auth.py is redacted before chunks are stored.
    assert not any("sk-live-" in c["text"] for c in chunks)


def test_code_aware_chunks_follow_functions_and_classes(repo):
    chunks = chunker.build_chunks(repo["id"], "code_aware")
    kinds = {(c["metadata"]["kind"], c["metadata"]["name"]) for c in chunks}
    assert ("function", "hash_password") in kinds
    assert ("class", "OrderRepository") in kinds
    assert ("function", "renderCart") in kinds  # JavaScript, via tree-sitter


@pytest.mark.parametrize("mode", ["semantic", "keyword", "hybrid"])
def test_search_modes_find_the_right_file(client, user, repo, mode):
    r = client.post(f"/api/repositories/{repo['id']}/rag/search", headers=user["headers"],
                    json={"question": "hash password before storing", "mode": mode, "top_k": 3})
    assert r.status_code == 200
    assert r.json()["retrieval"]["mode"] == mode
    assert "shop/auth.py" in [c["path"] for c in r.json()["citations"]]


def test_metadata_filter(client, user, repo):
    r = client.post(f"/api/repositories/{repo['id']}/rag/search", headers=user["headers"],
                    json={"question": "cart items", "language": "javascript"})
    paths = {c["path"] for c in r.json()["citations"]}
    assert paths == {"web/cart.js"}


def test_ask_returns_grounded_answer_with_citations(client, user, repo, fakes):
    r = client.post(f"/api/repositories/{repo['id']}/rag/ask", headers=user["headers"],
                    json={"question": "How are passwords hashed?"})
    assert r.status_code == 200
    body = r.json()
    assert body["answer"] == fakes.reply and body["citations"]
    prompt = fakes.calls[-1]
    assert prompt[0]["role"] == "system"
    assert "CONTEXT:" in prompt[-1]["content"] and "[1]" in prompt[-1]["content"]
    # Secrets never reach the LLM.
    assert "sk-live-" not in json.dumps(fakes.calls)


def test_ask_streams_citations_tokens_and_done(client, user, repo, fakes):
    with client.stream("POST", f"/api/repositories/{repo['id']}/rag/ask/stream",
                       headers=user["headers"], json={"question": "How are passwords hashed?"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [line[7:] for line in r.iter_lines() if line.startswith("event: ")]
    assert events[0] == "citations" and events[-1] == "done" and "token" in events


def test_ask_requires_an_indexed_repo(client, user, repo):
    from app.core.database import get_db
    from bson import ObjectId

    get_db()["repositories"].update_one({"_id": ObjectId(repo["id"])}, {"$set": {"rag_status": "none"}})
    r = client.post(f"/api/repositories/{repo['id']}/rag/ask", headers=user["headers"],
                    json={"question": "anything at all?"})
    assert r.status_code == 409


def test_chat_remembers_the_conversation(client, user, repo, fakes):
    conv = client.post(f"/api/repositories/{repo['id']}/conversations", headers=user["headers"]).json()
    r = client.post(f"/api/conversations/{conv['id']}/messages", headers=user["headers"],
                    json={"content": "How does login work?"})
    assert r.status_code == 200 and r.json()["role"] == "assistant"

    fakes.calls.clear()
    client.post(f"/api/conversations/{conv['id']}/messages", headers=user["headers"],
                json={"content": "Is it secure?"})
    # Follow-up: first a query-rewrite call that contains the earlier question...
    rewrite_call = fakes.calls[0]
    assert "How does login work?" in rewrite_call[-1]["content"]
    # ...then the answer call, which carries the earlier turns as chat history.
    answer_call = fakes.calls[-1]
    assert [m["role"] for m in answer_call[:3]] == ["system", "user", "assistant"]

    messages = client.get(f"/api/conversations/{conv['id']}/messages", headers=user["headers"]).json()
    assert [m["role"] for m in messages] == ["user", "assistant", "user", "assistant"]
    listed = client.get(f"/api/repositories/{repo['id']}/conversations", headers=user["headers"]).json()
    assert listed[0]["title"] == "How does login work?" and listed[0]["message_count"] == 4


def test_chat_streaming_events(client, user, repo, fakes):
    conv = client.post(f"/api/repositories/{repo['id']}/conversations", headers=user["headers"]).json()
    with client.stream("POST", f"/api/conversations/{conv['id']}/messages/stream",
                       headers=user["headers"], json={"content": "Explain the cart total"}) as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        events = [line[7:] for line in r.iter_lines() if line.startswith("event: ")]
    assert events[0] == "citations" and events[-1] == "done" and "token" in events
    saved = client.get(f"/api/conversations/{conv['id']}/messages", headers=user["headers"]).json()
    assert saved[-1]["role"] == "assistant" and saved[-1]["content"].strip() == fakes.reply


def test_delete_conversation(client, user, repo):
    conv = client.post(f"/api/repositories/{repo['id']}/conversations", headers=user["headers"]).json()
    assert client.delete(f"/api/conversations/{conv['id']}", headers=user["headers"]).status_code == 200
    assert client.get(f"/api/conversations/{conv['id']}/messages", headers=user["headers"]).status_code == 404
