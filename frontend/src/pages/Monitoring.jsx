import { useEffect, useState } from "react";
import api, { errMsg, timeAgo } from "../api/client";
import { Badge, Card, Empty, Notice, PageHeader, Stat, toneFor } from "../components/ui";

// A thin horizontal bar, scaled to the largest value in its table.
function Bar({ value, max, tone = "bg-indigo-500" }) {
  const width = max ? Math.max(3, Math.round((value / max) * 100)) : 0;
  return (
    <div className="h-2 w-full overflow-hidden rounded-full bg-slate-800">
      <div className={`h-full rounded-full ${tone}`} style={{ width: `${width}%` }} />
    </div>
  );
}

function Table({ headers, children }) {
  return (
    <div className="overflow-x-auto">
      <table className="w-full text-left text-sm">
        <thead className="text-xs uppercase tracking-wide text-slate-500">
          <tr>
            {headers.map((h) => (
              <th key={h} className="px-3 py-2 font-medium">{h}</th>
            ))}
          </tr>
        </thead>
        <tbody className="divide-y divide-slate-800">{children}</tbody>
      </table>
    </div>
  );
}

export default function Monitoring() {
  const [data, setData] = useState(null);
  const [calls, setCalls] = useState([]);
  const [error, setError] = useState("");
  const [days, setDays] = useState(14);

  useEffect(() => {
    api.get("/api/llmops/overview", { params: { days } }).then((r) => setData(r.data)).catch((e) => setError(errMsg(e)));
    api.get("/api/llmops/calls", { params: { limit: 15 } }).then((r) => setCalls(r.data)).catch(() => {});
  }, [days]);

  const totals = data?.totals;
  const maxModelCalls = Math.max(1, ...(data?.by_model ?? []).map((m) => m.calls));
  const maxToolCalls = Math.max(1, ...(data?.tools ?? []).map((t) => t.calls));
  const maxDay = Math.max(1, ...(data?.by_day ?? []).map((d) => d.calls));

  return (
    <div>
      <PageHeader
        title="Monitoring"
        subtitle="Every AI call, tool call and agent run is recorded. Use this to see cost, speed and failures."
        actions={
          <select value={days} onChange={(e) => setDays(Number(e.target.value))} className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm">
            <option value={1}>Last 24 hours</option>
            <option value={7}>Last 7 days</option>
            <option value={14}>Last 14 days</option>
            <option value={90}>Last 90 days</option>
          </select>
        }
      />
      {error && <div className="mb-4"><Notice>{error}</Notice></div>}

      {totals && (
        <>
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            <Stat label="AI calls" value={totals.calls.toLocaleString()} tone="indigo" />
            <Stat label="Tokens used" value={(totals.input_tokens + totals.output_tokens).toLocaleString()} hint={`${totals.input_tokens.toLocaleString()} in · ${totals.output_tokens.toLocaleString()} out`} />
            <Stat
              label="Error rate"
              value={`${(totals.error_rate * 100).toFixed(1)}%`}
              tone={totals.error_rate > 0.05 ? "red" : "green"}
              hint={`${totals.errors} failed calls`}
            />
            <Stat label="Latency (p50 / p95)" value={`${Math.round(totals.p50_latency_ms)} / ${Math.round(totals.p95_latency_ms)} ms`} />
          </div>

          <div className="mt-6 grid gap-6 xl:grid-cols-2">
            <Card title="Free-tier usage today" className="xl:col-span-1">
              {data.today_by_model.length === 0 ? (
                <Empty>No AI calls today.</Empty>
              ) : (
                <div className="space-y-4">
                  {data.today_by_model.map((m) => (
                    <div key={m.model}>
                      <div className="mb-1 flex justify-between text-xs text-slate-400">
                        <span className="font-mono">{m.model}</span>
                        <span>{m.calls} / {m.daily_limit} requests</span>
                      </div>
                      <Bar value={m.calls} max={m.daily_limit} tone={m.calls / m.daily_limit > 0.8 ? "bg-amber-500" : "bg-emerald-500"} />
                    </div>
                  ))}
                  <p className="text-xs text-slate-500">
                    Limit: {data.limits.requests_per_day} requests per day and {data.limits.tokens_per_minute.toLocaleString()} tokens per minute per model (Groq free tier).
                  </p>
                </div>
              )}
            </Card>

            <Card title="Calls per day">
              {data.by_day.length === 0 ? (
                <Empty>No activity in this period.</Empty>
              ) : (
                <div className="flex h-44 items-end gap-1.5">
                  {data.by_day.map((d) => (
                    <div key={d.day} className="group flex flex-1 flex-col items-center justify-end gap-1" title={`${d.day}: ${d.calls} calls`}>
                      <div className="w-full rounded-t bg-gradient-to-t from-indigo-600 to-violet-400 transition group-hover:opacity-80" style={{ height: `${(d.calls / maxDay) * 100}%`, minHeight: 4 }} />
                      <span className="text-[10px] text-slate-500">{d.day.slice(5)}</span>
                    </div>
                  ))}
                </div>
              )}
            </Card>

            <Card title="By model">
              <Table headers={["Model", "Calls", "Tokens", "Errors", "Avg ms"]}>
                {data.by_model.map((m) => (
                  <tr key={m.name}>
                    <td className="px-3 py-2 font-mono text-xs text-slate-300">
                      {m.name}
                      <Bar value={m.calls} max={maxModelCalls} />
                    </td>
                    <td className="px-3 py-2 tabular-nums">{m.calls}</td>
                    <td className="px-3 py-2 tabular-nums">{m.tokens.toLocaleString()}</td>
                    <td className="px-3 py-2 tabular-nums text-red-300">{m.errors}</td>
                    <td className="px-3 py-2 tabular-nums">{Math.round(m.avg_latency_ms)}</td>
                  </tr>
                ))}
              </Table>
            </Card>

            <Card title="By feature">
              <Table headers={["Feature", "Calls", "Tokens", "Errors"]}>
                {data.by_kind.map((k) => (
                  <tr key={k.name}>
                    <td className="px-3 py-2 text-slate-300">{k.name.replace(/_/g, " ")}</td>
                    <td className="px-3 py-2 tabular-nums">{k.calls}</td>
                    <td className="px-3 py-2 tabular-nums">{k.tokens.toLocaleString()}</td>
                    <td className="px-3 py-2 tabular-nums text-red-300">{k.errors}</td>
                  </tr>
                ))}
              </Table>
            </Card>

            <Card title="Agent tools">
              {data.tools.length === 0 ? (
                <Empty>No tool calls yet.</Empty>
              ) : (
                <Table headers={["Tool", "Calls", "Errors", "Avg ms"]}>
                  {data.tools.map((t) => (
                    <tr key={t.tool}>
                      <td className="px-3 py-2 font-mono text-xs text-indigo-300">
                        {t.tool}
                        <Bar value={t.calls} max={maxToolCalls} tone="bg-violet-500" />
                      </td>
                      <td className="px-3 py-2 tabular-nums">{t.calls}</td>
                      <td className="px-3 py-2 tabular-nums text-red-300">{t.errors}</td>
                      <td className="px-3 py-2 tabular-nums">{t.avg_latency_ms}</td>
                    </tr>
                  ))}
                </Table>
              )}
            </Card>

            <Card title="Agent runs and retrieval">
              <div className="grid grid-cols-2 gap-4">
                <Stat
                  label="Agent success rate"
                  value={data.agent_runs.success_rate === null ? "—" : `${Math.round(data.agent_runs.success_rate * 100)}%`}
                  hint={`${data.agent_runs.finished} finished runs`}
                  tone={data.agent_runs.success_rate === null || data.agent_runs.success_rate >= 0.8 ? "green" : "amber"}
                />
                <div className="space-y-2">
                  {data.retrieval.length === 0 && <Empty>No searches yet.</Empty>}
                  {data.retrieval.map((r) => (
                    <div key={r.mode} className="rounded-lg bg-slate-950/60 px-3 py-2 text-xs text-slate-400">
                      <span className="font-medium capitalize text-slate-200">{r.mode}</span> · {r.count} searches · {r.avg_retrieve_ms} ms
                      {r.avg_rerank_ms > 0 && ` · rerank ${Math.round(r.avg_rerank_ms)} ms`}
                    </div>
                  ))}
                </div>
              </div>
            </Card>
          </div>

          <div className="mt-6">
            <Card title="Recent AI calls">
              {calls.length === 0 ? (
                <Empty>Nothing recorded yet.</Empty>
              ) : (
                <Table headers={["When", "Feature", "Model", "Prompt", "Tokens", "Latency", "Status"]}>
                  {calls.map((c) => (
                    <tr key={c.id} title={c.error || c.output_preview}>
                      <td className="px-3 py-2 text-xs text-slate-500">{timeAgo(c.created_at)}</td>
                      <td className="px-3 py-2 text-slate-300">{(c.kind || "").replace(/_/g, " ")}</td>
                      <td className="px-3 py-2 font-mono text-xs text-slate-400">{c.model}</td>
                      <td className="px-3 py-2 font-mono text-xs text-slate-400">{c.prompt || "—"}</td>
                      <td className="px-3 py-2 tabular-nums">{(c.input_tokens + c.output_tokens).toLocaleString()}</td>
                      <td className="px-3 py-2 tabular-nums">{Math.round(c.latency_ms)} ms</td>
                      <td className="px-3 py-2"><Badge tone={toneFor(c.status === "ok" ? "ok" : "error")}>{c.status}</Badge></td>
                    </tr>
                  ))}
                </Table>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
