import { useEffect, useRef, useState } from "react";
import api, { API_BASE, authHeaders, errMsg, timeAgo } from "../api/client";
import { invalidate, useResource } from "../store/useStore";
import RepoPicker, { useRepoId } from "../components/RepoPicker";
import { Button, Card, Empty, Notice, PageHeader, inputClass } from "../components/ui";

// Read a Server-Sent Events response from fetch (EventSource cannot send a POST body or headers).
async function streamSSE(url, body, onEvent) {
  const res = await fetch(`${API_BASE}${url}`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...authHeaders() },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    const data = await res.json().catch(() => ({}));
    // FastAPI returns a list of problems for invalid input, and a text message otherwise.
    const detail = Array.isArray(data.detail) ? data.detail.map((d) => d.msg).join("; ") : data.detail;
    throw new Error(detail || `Request failed (${res.status})`);
  }
  const reader = res.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let end;
    while ((end = buffer.indexOf("\n\n")) !== -1) {
      const block = buffer.slice(0, end);
      buffer = buffer.slice(end + 2);
      let event = "message";
      let data = "";
      for (const line of block.split("\n")) {
        if (line.startsWith("event: ")) event = line.slice(7);
        if (line.startsWith("data: ")) data += line.slice(6);
      }
      if (data) onEvent(event, JSON.parse(data));
    }
  }
}

function Citations({ items }) {
  if (!items?.length) return null;
  return (
    <div className="mt-3 flex flex-wrap gap-2">
      {items.map((c, i) => (
        <span
          key={i}
          title={c.snippet}
          className="rounded-md bg-slate-950/70 px-2 py-1 font-mono text-[11px] text-slate-400 ring-1 ring-slate-800"
        >
          [{i + 1}] {c.path.split("/").slice(-2).join("/")} · {c.name} · L{c.start_line}–{c.end_line}
        </span>
      ))}
    </div>
  );
}

export default function Chat() {
  const [repoId, setRepoId] = useRepoId();
  const { data: conversationData } = useResource(
    `conversations:${repoId}`,
    repoId ? `/api/repositories/${repoId}/conversations` : null
  );
  const conversations = conversationData ?? [];
  const [activeId, setActiveId] = useState("");
  const [messages, setMessages] = useState([]);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const bottomRef = useRef(null);

  // Refresh the cached conversation list after a change (no direct request here).
  const loadConversations = () => invalidate("conversations:");

  useEffect(() => {
    setActiveId("");
    setMessages([]);
  }, [repoId]);

  useEffect(() => {
    if (!activeId) return;
    api.get(`/api/conversations/${activeId}/messages`).then((r) => setMessages(r.data)).catch((e) => setError(errMsg(e)));
  }, [activeId]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages]);

  const newConversation = async () => {
    const r = await api.post(`/api/repositories/${repoId}/conversations`, {});
    setActiveId(r.data.id);
    setMessages([]);
    loadConversations(repoId);
  };

  const deleteConversation = async (id) => {
    if (!window.confirm("Delete this conversation?")) return;
    await api.delete(`/api/conversations/${id}`);
    if (activeId === id) {
      setActiveId("");
      setMessages([]);
    }
    loadConversations(repoId);
  };

  const send = async (e) => {
    e.preventDefault();
    const text = draft.trim();
    if (text.length < 2 || busy) return;
    let conversation = activeId;
    const userId = "user-" + Date.now();
    setError("");
    setBusy(true);
    setDraft("");
    try {
      if (!conversation) {
        const r = await api.post(`/api/repositories/${repoId}/conversations`, {});
        conversation = r.data.id;
        setActiveId(conversation);
      }
      const pending = { id: "pending", role: "assistant", content: "", citations: [], streaming: true };
      setMessages((m) => [...m, { id: userId, role: "user", content: text, citations: [] }, pending]);
      await streamSSE(
        `/api/conversations/${conversation}/messages/stream`,
        { content: text, mode: "hybrid", rerank: false },
        (event, data) => {
          if (event === "citations") {
            setMessages((m) => m.map((x) => (x.id === "pending" ? { ...x, citations: data.citations } : x)));
          } else if (event === "token") {
            setMessages((m) => m.map((x) => (x.id === "pending" ? { ...x, content: x.content + data.text } : x)));
          } else if (event === "done") {
            setMessages((m) => m.map((x) => (x.id === "pending" ? { ...x, id: data.id, streaming: false } : x)));
          } else if (event === "error") {
            throw new Error(data.detail);
          }
        }
      );
      loadConversations(repoId);
    } catch (err) {
      // The server did not accept or finish the message, so remove it from the view
      // and put the text back in the box so it can be edited and sent again.
      setError(errMsg(err));
      setMessages((m) => m.filter((x) => x.id !== "pending" && x.id !== userId));
      setDraft(text);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <PageHeader
        title="Chat with your code"
        subtitle="Ask in plain language. Answers cite the exact files and lines they came from."
        actions={<RepoPicker repoId={repoId} onChange={setRepoId} />}
      />
      {error && <div className="mb-4"><Notice>{error}</Notice></div>}

      {!repoId ? (
        <Empty>Choose a repository to start a conversation.</Empty>
      ) : (
        <div className="grid h-[calc(100vh-14rem)] gap-6 lg:grid-cols-[17rem_1fr]">
          <Card className="flex min-h-0 flex-col" title="Conversations" action={<Button variant="subtle" onClick={newConversation}>New</Button>}>
            <div className="-mx-2 flex-1 space-y-1 overflow-auto">
              {conversations.length === 0 && <Empty>No conversations yet.</Empty>}
              {conversations.map((c) => (
                <div
                  key={c.id}
                  className={`group flex items-center justify-between rounded-lg px-3 py-2 text-sm ${
                    c.id === activeId ? "bg-indigo-600/20 text-indigo-200" : "text-slate-300 hover:bg-slate-800/70"
                  }`}
                >
                  <button className="min-w-0 flex-1 text-left" onClick={() => setActiveId(c.id)}>
                    <div className="truncate">{c.title}</div>
                    <div className="text-xs text-slate-500">{timeAgo(c.updated_at)}</div>
                  </button>
                  <button
                    onClick={() => deleteConversation(c.id)}
                    className="ml-2 hidden text-xs text-slate-500 hover:text-red-400 group-hover:block"
                    aria-label="Delete conversation"
                  >
                    ✕
                  </button>
                </div>
              ))}
            </div>
          </Card>

          <Card className="flex min-h-0 flex-col">
            <div className="-mx-2 flex-1 space-y-5 overflow-auto px-2">
              {messages.length === 0 && (
                <div className="grid h-full place-items-center text-center">
                  <div>
                    <div className="mb-2 text-4xl">✦</div>
                    <p className="text-slate-300">Ask anything about this codebase</p>
                    <div className="mt-4 flex flex-wrap justify-center gap-2">
                      {["How does authentication work?", "Where are passwords hashed?", "Explain the cart total logic"].map((s) => (
                        <button key={s} onClick={() => setDraft(s)} className="rounded-full border border-slate-700 px-3 py-1.5 text-xs text-slate-300 hover:border-indigo-500">
                          {s}
                        </button>
                      ))}
                    </div>
                  </div>
                </div>
              )}
              {messages.map((m) => (
                <div key={m.id} className={`flex ${m.role === "user" ? "justify-end" : "justify-start"}`}>
                  <div
                    className={`max-w-[85%] rounded-2xl px-4 py-3 text-sm leading-relaxed ${
                      m.role === "user" ? "bg-indigo-600 text-white" : "bg-slate-800/80 text-slate-100"
                    }`}
                  >
                    <div className="whitespace-pre-wrap">
                      {m.content || (m.streaming ? "Thinking…" : "")}
                      {m.streaming && m.content && <span className="ml-0.5 animate-pulse">▍</span>}
                    </div>
                    {m.role === "assistant" && <Citations items={m.citations} />}
                  </div>
                </div>
              ))}
              <div ref={bottomRef} />
            </div>

            <form onSubmit={send} className="mt-4 flex gap-2 border-t border-slate-800 pt-4">
              <input
                value={draft}
                onChange={(e) => setDraft(e.target.value)}
                placeholder="Ask about the code…"
                maxLength={2000}
                className={`${inputClass} flex-1`}
              />
              <Button type="submit" disabled={busy || draft.trim().length < 2}>
                {busy ? "Answering…" : "Send"}
              </Button>
            </form>
          </Card>
        </div>
      )}
    </div>
  );
}
