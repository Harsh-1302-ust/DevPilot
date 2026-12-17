import { useEffect, useRef, useState } from "react";
import api, { errMsg, streamSSE } from "../api/client";

export default function RagPanel({ repoId }) {
  const [status, setStatus] = useState(null); // { status, chunk_count, embedded_at }
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState(null); // { answer, citations }
  const [error, setError] = useState("");
  const [asking, setAsking] = useState(false);
  const pollRef = useRef(null);

  const loadStatus = async () => {
    const r = await api.get(`/api/repositories/${repoId}/rag/status`);
    setStatus(r.data);
    return r.data;
  };

  useEffect(() => {
    loadStatus().catch((e) => setError(errMsg(e)));
    return () => clearInterval(pollRef.current);
  }, [repoId]);

  const buildIndex = async () => {
    setError("");
    try {
      await api.post(`/api/repositories/${repoId}/rag/index`);
      setStatus((s) => ({ ...(s || {}), status: "indexing" }));
      pollRef.current = setInterval(async () => {
        const data = await loadStatus();
        if (data.status === "ready" || data.status === "error") {
          clearInterval(pollRef.current);
        }
      }, 2000);
    } catch (e) {
      setError(errMsg(e));
    }
  };

  const ask = async (e) => {
    e.preventDefault();
    setError("");
    // Start with an empty, streaming answer so tokens appear as they arrive.
    setAnswer({ answer: "", citations: [], streaming: true });
    setAsking(true);
    try {
      await streamSSE(
        `/api/repositories/${repoId}/rag/ask/stream`,
        { question, top_k: 5 },
        (event, data) => {
          if (event === "citations") {
            setAnswer((a) => ({ ...a, citations: data.citations }));
          } else if (event === "token") {
            setAnswer((a) => ({ ...a, answer: a.answer + data.text }));
          } else if (event === "done") {
            setAnswer((a) => ({ ...a, answer: data.content, streaming: false }));
          } else if (event === "error") {
            throw new Error(data.detail);
          }
        }
      );
    } catch (err) {
      setError(errMsg(err));
      setAnswer(null);
    } finally {
      setAsking(false);
    }
  };

  const ready = status?.status === "ready";

  return (
    <div className="mt-4 rounded-2xl border border-slate-800 bg-slate-900 p-4">
      <div className="mb-3 flex items-center justify-between">
        <h2 className="font-semibold">Ask the codebase (RAG)</h2>
        <button
          onClick={buildIndex}
          disabled={status?.status === "indexing"}
          className="rounded-lg bg-indigo-600 px-3 py-1.5 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
        >
          {status?.status === "indexing"
            ? "Building…"
            : ready
              ? `Re-build index (${status.chunk_count} chunks)`
              : "Build AI index"}
        </button>
      </div>

      {error && (
        <div className="mb-3 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">
          {error}
        </div>
      )}

      {status?.status === "error" && (
        <p className="text-sm text-red-400">
          Indexing failed. Check that GEMINI_API_KEY is valid, then re-build.
        </p>
      )}
      {!ready && status?.status !== "indexing" && status?.status !== "error" && (
        <p className="text-sm text-slate-400">
          Build the AI index first (it embeds the code so you can ask questions).
          Requires the repo to be ingested.
        </p>
      )}

      {ready && (
        <form onSubmit={ask}>
          <textarea
            value={question}
            onChange={(e) => setQuestion(e.target.value)}
            placeholder="e.g. How does authentication work in this project?"
            rows={2}
            className="w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm outline-none focus:border-indigo-500"
          />
          <button
            disabled={asking || question.trim().length < 3}
            className="mt-2 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
          >
            {asking ? "Thinking…" : "Ask"}
          </button>
        </form>
      )}

      {answer && (
        <div className="mt-4">
          <div className="whitespace-pre-wrap rounded-lg bg-slate-950 p-3 text-sm text-slate-100">
            {answer.answer || (answer.streaming ? "Thinking…" : "")}
            {answer.streaming && answer.answer && <span className="ml-0.5 animate-pulse">▍</span>}
          </div>
          {answer.citations.length > 0 && (
            <div className="mt-3">
              <div className="mb-1 text-xs font-semibold text-slate-400">
                Sources
              </div>
              <div className="flex flex-col gap-1">
                {answer.citations.map((c, i) => (
                  <div key={i} className="font-mono text-xs text-slate-400">
                    [{i + 1}] {c.path} · {c.kind} {c.name} · L{c.start_line}–
                    {c.end_line} · {c.score}
                  </div>
                ))}
              </div>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
