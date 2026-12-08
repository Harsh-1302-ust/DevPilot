import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import api, { API_BASE, authHeaders, errMsg, timeAgo } from "../api/client";
import RepoPicker, { useRepoId } from "../components/RepoPicker";
import { Badge, Button, Card, Empty, Notice, PageHeader, inputClass, toneFor } from "../components/ui";
import { invalidate, useResource } from "../store/useStore";

const ACTIVE = ["queued", "running"];

const STEP_STYLE = {
  tool_call: { icon: "⌕", label: "Tool", tone: "indigo" },
  tool_result: { icon: "↳", label: "Result", tone: "slate" },
  thought: { icon: "…", label: "Thinking", tone: "slate" },
  message: { icon: "✦", label: "Agent", tone: "green" },
};

function StepRow({ step }) {
  const style = STEP_STYLE[step.type] || STEP_STYLE.message;
  return (
    <li className="flex gap-3 text-sm">
      <div className="mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full bg-slate-800 text-xs">{style.icon}</div>
      <div className="min-w-0 flex-1">
        <div className="flex flex-wrap items-center gap-2 text-xs text-slate-500">
          <span className="font-medium text-slate-300">{step.agent}</span>
          <Badge tone={style.tone}>{style.label}</Badge>
          {step.name && <span className="font-mono text-indigo-300">{step.name}</span>}
        </div>
        {step.type === "tool_call" && (
          <div className="mt-1 truncate font-mono text-xs text-slate-400">{JSON.stringify(step.args)}</div>
        )}
        {(step.type === "tool_result" || step.type === "message" || step.type === "thought") && (
          <pre className="mt-1 max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-950/70 p-2 font-sans text-xs leading-relaxed text-slate-300">
            {step.text}
          </pre>
        )}
      </div>
    </li>
  );
}

function StageList({ stages }) {
  if (!stages?.length) return null;
  return (
    <ol className="grid gap-2 md:grid-cols-2">
      {stages.map((s, i) => (
        <li key={s.name} className="flex items-center justify-between gap-3 rounded-xl border border-slate-800 bg-slate-950/50 px-3 py-2">
          <div className="flex items-center gap-3">
            <span className="grid h-6 w-6 place-items-center rounded-full bg-slate-800 text-xs text-slate-400">{i + 1}</span>
            <span className="text-sm text-slate-200">{s.title}</span>
          </div>
          <Badge tone={toneFor(s.status)}>{s.status}</Badge>
        </li>
      ))}
    </ol>
  );
}

export default function Agents() {
  const [repoId, setRepoId] = useRepoId();
  const [params, setParams] = useSearchParams();
  const runId = params.get("run") || "";
  const [run, setRun] = useState(null);
  const [request, setRequest] = useState("");
  const [kind, setKind] = useState("single");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // The run list is cached. It refreshes only after a change, not on a timer.
  const runsKey = `runs:${repoId}`;
  const { data: runs = [] } = useResource(runsKey, "/api/agent-runs", { repo_id: repoId || undefined });

  // Poll only the selected run, and only while it is queued or running.
  useEffect(() => {
    if (!runId) {
      setRun(null);
      return;
    }
    let cancelled = false;
    let timer;
    const fetchRun = () =>
      api
        .get(`/api/agent-runs/${runId}`)
        .then((r) => {
          if (cancelled) return;
          setRun(r.data);
          if (ACTIVE.includes(r.data.status)) {
            timer = setTimeout(fetchRun, 2500);
          } else {
            invalidate("runs:");  // the run finished: refresh the list once
          }
        })
        .catch((e) => setError(errMsg(e)));
    fetchRun();
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [runId]);

  const start = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      const r = await api.post(`/api/repositories/${repoId}/agent-runs`, { request, kind });
      setRequest("");
      setParams({ repo: repoId, run: r.data.id });
      invalidate("runs:");
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  // Stop: the backend stops the run at its next step, and the poll above shows the result.
  const stop = async () => {
    setError("");
    try {
      const r = await api.post(`/api/agent-runs/${run.id}/cancel`);
      setRun(r.data);
      invalidate("runs:");
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const openReport = async () => {
    // The report needs the auth header, so fetch it and open it as a local file.
    const res = await fetch(`${API_BASE}/api/agent-runs/${runId}/report`, { headers: authHeaders() });
    const blob = await res.blob();
    window.open(URL.createObjectURL(blob), "_blank");
  };

  const isActive = run && ACTIVE.includes(run.status);
  const stopping = isActive && run.cancel_requested;
  const reportAvailable = run && !isActive;
  const proposalsUrl = run ? `/approvals?repo=${run.repo_id}&run=${run.id}` : "/approvals";

  return (
    <div>
      <PageHeader
        title="Agents"
        subtitle="Give a task. Agents investigate the code with tools and propose fixes. Nothing changes until you approve it."
        actions={<RepoPicker repoId={repoId} onChange={(id) => { setRepoId(id); setParams({ repo: id }); }} />}
      />
      {error && <div className="mb-4"><Notice>{error}</Notice></div>}

      <div className="grid gap-6 xl:grid-cols-[22rem_1fr]">
        <div className="space-y-6">
          <Card title="New task">
            <form onSubmit={start} className="space-y-3">
              <div className="grid grid-cols-2 gap-2">
                {[
                  { value: "single", title: "Single agent", text: "One agent, fast" },
                  { value: "team", title: "Full team", text: "Planner, analysts, developer, tester, reviewer" },
                ].map((opt) => (
                  <button
                    type="button"
                    key={opt.value}
                    onClick={() => setKind(opt.value)}
                    className={`rounded-xl border p-3 text-left transition ${
                      kind === opt.value ? "border-indigo-500 bg-indigo-500/10" : "border-slate-800 hover:border-slate-600"
                    }`}
                  >
                    <div className="text-sm font-medium">{opt.title}</div>
                    <div className="mt-1 text-xs text-slate-500">{opt.text}</div>
                  </button>
                ))}
              </div>
              <textarea
                value={request}
                onChange={(e) => setRequest(e.target.value)}
                rows={4}
                maxLength={2000}
                placeholder="e.g. Find security problems in auth and propose fixes with tests"
                className={inputClass}
              />
              <div className="flex flex-wrap gap-2">
                {["Find the most serious bugs", "Review security", "Propose fixes and tests"].map((s) => (
                  <button type="button" key={s} onClick={() => setRequest(s)} className="rounded-full border border-slate-700 px-2.5 py-1 text-xs text-slate-400 hover:border-indigo-500">
                    {s}
                  </button>
                ))}
              </div>
              <Button type="submit" disabled={busy || !repoId || request.trim().length < 5} className="w-full">
                {busy ? "Starting…" : "Run agents"}
              </Button>
              {!repoId && <p className="text-xs text-slate-500">Choose a repository first.</p>}
            </form>
          </Card>

          <Card title="Recent runs">
            {runs.length === 0 ? (
              <Empty>No runs yet.</Empty>
            ) : (
              <ul className="space-y-1">
                {runs.map((r) => (
                  <li key={r.id}>
                    <button
                      onClick={() => setParams({ repo: r.repo_id, run: r.id })}
                      className={`w-full rounded-lg px-3 py-2 text-left transition ${r.id === runId ? "bg-indigo-600/20" : "hover:bg-slate-800/70"}`}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <span className="truncate text-sm text-slate-200">{r.request}</span>
                        <Badge tone={toneFor(r.status)}>{r.status}</Badge>
                      </div>
                      <div className="mt-0.5 text-xs text-slate-500">
                        {r.kind === "team" ? "Team" : "Single"} · {r.proposal_count} proposals · {timeAgo(r.created_at)}
                      </div>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </Card>
        </div>

        <div className="min-w-0 space-y-6">
          {!run && <Empty>Pick a run on the left, or start a new one. Progress appears here live.</Empty>}
          {run && (
            <>
              <Card
                title={run.request}
                action={
                  <div className="flex items-center gap-2">
                    <Badge tone={stopping ? "amber" : toneFor(run.status)}>{stopping ? "stopping" : run.status}</Badge>
                    {isActive && (
                      <Button variant="danger" disabled={stopping} onClick={stop}>
                        {stopping ? "Stopping…" : "Stop"}
                      </Button>
                    )}
                    {reportAvailable && <Button variant="subtle" onClick={openReport}>Open report</Button>}
                    {run.proposal_count > 0 && (
                      <a href={proposalsUrl} className="rounded-lg bg-indigo-600 px-3 py-2 text-sm font-medium text-white hover:bg-indigo-500">
                        Review {run.proposal_count} proposal(s)
                      </a>
                    )}
                  </div>
                }
              >
                <div className="flex flex-wrap gap-x-6 gap-y-2 text-xs text-slate-400">
                  <span>{run.kind === "team" ? "Multi-agent team" : "Single agent"}</span>
                  <span>{run.usage?.llm_calls ?? 0} AI calls</span>
                  <span>{run.usage?.tool_calls ?? 0} tool calls</span>
                  <span>{(run.usage?.input_tokens ?? 0).toLocaleString()} input tokens</span>
                  {isActive && !stopping && <span className="animate-pulse text-amber-300">Working…</span>}
                  {stopping && <span className="text-amber-300">Stops after the current step</span>}
                </div>
                {run.error && <div className="mt-4"><Notice tone={run.status === "canceled" ? "amber" : "red"}>{run.error}</Notice></div>}
                {run.stages?.length > 0 && <div className="mt-4"><StageList stages={run.stages} /></div>}
              </Card>

              {run.final_answer && (
                <Card title="Result">
                  <div className="whitespace-pre-wrap text-sm leading-relaxed text-slate-200">{run.final_answer}</div>
                </Card>
              )}

              <Card title={`Activity (${run.steps.length} steps)`}>
                {run.steps.length === 0 ? (
                  <Empty>Waiting for the first step…</Empty>
                ) : (
                  <ol className="space-y-4">
                    {run.steps.map((step, i) => (
                      <StepRow key={i} step={step} />
                    ))}
                  </ol>
                )}
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
