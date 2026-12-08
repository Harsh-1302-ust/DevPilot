import { useEffect } from "react";
import { Link } from "react-router-dom";
import { timeAgo } from "../api/client";
import { useAuth } from "../auth/AuthContext";
import { Badge, Card, Empty, Notice, PageHeader, Stat, toneFor } from "../components/ui";
import { invalidate, useResource } from "../store/useStore";

export default function Dashboard() {
  const { user } = useAuth();
  const { data, error } = useResource("dashboard", "/api/dashboard");

  // While a repository is being analysed, refresh the dashboard so the progress updates.
  const analysing = data?.repositories?.some((r) => r.status === "indexing" || r.rag_status === "indexing");
  useEffect(() => {
    if (!analysing) return undefined;
    const timer = setInterval(() => invalidate("dashboard"), 2000);
    return () => clearInterval(timer);
  }, [analysing]);

  const hour = new Date().getHours();
  const greeting = hour < 12 ? "Good morning" : hour < 18 ? "Good afternoon" : "Good evening";

  return (
    <div>
      <PageHeader
        title={`${greeting}, ${user?.name?.split(" ")[0] ?? "there"}`}
        subtitle="Your AI software engineering workspace at a glance."
        actions={
          <Link
            to="/repositories"
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium text-white hover:bg-indigo-500"
          >
            + Add repository
          </Link>
        }
      />

      {error && <Notice>{error}</Notice>}
      {data && !data.llm_configured && (
        <div className="mb-6">
          <Notice tone="amber">
            AI answers are off. Add <code>GROQ_API_KEY</code> to <code>backend/.env</code> and restart the backend.
          </Notice>
        </div>
      )}

      {data && (
        <>
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            <Stat label="Repositories" value={data.counts.repositories} hint={`${data.counts.ready_repositories} ready for AI`} tone="indigo" />
            <Stat label="Functions & classes" value={data.counts.functions + data.counts.classes} hint={`${data.counts.files} files analysed`} />
            <Stat label="Pending approvals" value={data.counts.pending_approvals} tone={data.counts.pending_approvals ? "amber" : "slate"} hint="Changes waiting for you" />
            <Stat label="AI calls today" value={data.today.llm_calls} hint={`${data.today.tokens.toLocaleString()} tokens`} tone="green" />
          </div>

          <div className="mt-6 grid gap-6 xl:grid-cols-3">
            <Card title="Repositories" className="xl:col-span-2" action={<Link to="/repositories" className="text-sm text-indigo-400 hover:underline">View all</Link>}>
              {data.repositories.length === 0 ? (
                <Empty>No repositories yet. Upload a ZIP or connect a public GitHub repo to start.</Empty>
              ) : (
                <div className="divide-y divide-slate-800">
                  {data.repositories.map((r) => (
                    <Link key={r.id} to={`/repositories/${r.id}`} className="flex items-center justify-between gap-4 py-3 hover:text-indigo-300">
                      <div className="min-w-0">
                        <div className="truncate font-medium">{r.name}</div>
                        <div className="text-xs text-slate-500">
                          {r.file_count} files · {r.source_type} · {timeAgo(r.created_at)}
                        </div>
                      </div>
                      <div className="flex shrink-0 items-center gap-2">
                        {r.rag_status === "indexing" && <span className="text-xs text-slate-400">{r.rag_progress}%</span>}
                        <Badge tone={toneFor(r.rag_status === "ready" ? "ready" : r.rag_status === "none" ? "queued" : r.rag_status)}>
                          {r.rag_status === "ready" ? "AI ready" : r.rag_status === "indexing" ? "analysing" : r.rag_status}
                        </Badge>
                      </div>
                    </Link>
                  ))}
                </div>
              )}
            </Card>

            <Card title="Recent agent runs" action={<Link to="/agents" className="text-sm text-indigo-400 hover:underline">Open agents</Link>}>
              {data.recent_runs.length === 0 ? (
                <Empty>No agent runs yet.</Empty>
              ) : (
                <ul className="space-y-3">
                  {data.recent_runs.map((run) => (
                    <li key={run.id}>
                      <Link to={`/agents?repo=${run.repo_id}&run=${run.id}`} className="block rounded-lg p-2 hover:bg-slate-800/60">
                        <div className="flex items-center justify-between gap-2">
                          <span className="truncate text-sm text-slate-200">{run.request}</span>
                          <Badge tone={toneFor(run.status)}>{run.status}</Badge>
                        </div>
                        <div className="text-xs text-slate-500">
                          {run.kind === "team" ? "Team" : "Single agent"} · {run.repo_name} · {timeAgo(run.created_at)}
                        </div>
                      </Link>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>

          <div className="mt-6">
            <Card title="Activity">
              {data.activity.length === 0 ? (
                <Empty>Actions you take will appear here.</Empty>
              ) : (
                <ul className="grid gap-2 md:grid-cols-2">
                  {data.activity.map((a) => (
                    <li key={a.id} className="flex items-center justify-between rounded-lg bg-slate-950/50 px-3 py-2 text-sm">
                      <span className="font-mono text-xs text-indigo-300">{a.action}</span>
                      <span className="truncate px-3 text-slate-400">{a.target}</span>
                      <span className="shrink-0 text-xs text-slate-500">{timeAgo(a.created_at)}</span>
                    </li>
                  ))}
                </ul>
              )}
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
