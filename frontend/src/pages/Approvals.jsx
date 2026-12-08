import { useEffect, useState } from "react";
import { useSearchParams } from "react-router-dom";
import api, { errMsg, timeAgo } from "../api/client";
import { invalidate, useResource } from "../store/useStore";
import RepoPicker, { useRepoId } from "../components/RepoPicker";
import { Badge, Button, Card, Empty, Notice, PageHeader, inputClass, toneFor } from "../components/ui";

const FILTERS = ["pending", "approved", "applied", "rejected", "rolled_back", "all"];

function DiffView({ diff }) {
  if (!diff) return <Empty>No differences.</Empty>;
  return (
    <div className="max-h-[28rem] overflow-auto rounded-xl border border-slate-800 bg-slate-950 font-mono text-xs leading-relaxed">
      {diff.split("\n").map((line, i) => {
        let style = "text-slate-400";
        if (line.startsWith("+") && !line.startsWith("+++")) style = "bg-emerald-500/10 text-emerald-300";
        else if (line.startsWith("-") && !line.startsWith("---")) style = "bg-red-500/10 text-red-300";
        else if (line.startsWith("@@")) style = "text-indigo-300";
        return (
          <div key={i} className={`whitespace-pre px-4 ${style}`}>
            {line || " "}
          </div>
        );
      })}
    </div>
  );
}

export default function Approvals() {
  const [repoId, setRepoId] = useRepoId();
  const [params, setParams] = useSearchParams();
  const selectedId = params.get("proposal") || "";
  const runFilter = params.get("run") || "";
  const [filter, setFilter] = useState("pending");
  const proposalQuery = {};
  if (repoId) proposalQuery.repo_id = repoId;
  if (runFilter) proposalQuery.run_id = runFilter;
  if (filter !== "all") proposalQuery.status = filter;
  const { data: proposalData, error: listError } = useResource(
    `proposals:${JSON.stringify(proposalQuery)}`,
    "/api/proposals",
    proposalQuery
  );
  const proposals = proposalData ?? [];
  const [detail, setDetail] = useState(null);
  const [comment, setComment] = useState("");
  const [showRevise, setShowRevise] = useState(false);
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    api.get(`/api/proposals/${selectedId}`).then((r) => setDetail(r.data)).catch((e) => setError(errMsg(e)));
  }, [selectedId]);

  const select = (id) => {
    setComment("");
    setShowRevise(false);
    setNotice("");
    setParams({ ...(repoId ? { repo: repoId } : {}), ...(runFilter ? { run: runFilter } : {}), proposal: id });
  };

  // Run a decision (approve, reject, apply, rollback, revise) and refresh.
  const decide = async (action, body = {}) => {
    setError("");
    setNotice("");
    setBusy(true);
    try {
      await api.post(`/api/proposals/${detail.id}/${action}`, body);
      const full = await api.get(`/api/proposals/${detail.id}`);
      setDetail(full.data);
      setNotice(
        {
          approve: "Approved. You can now apply it to the working branch.",
          reject: "Rejected.",
          apply: "Applied to the working branch. Your original files are unchanged.",
          rollback: "Rolled back. The working branch is restored.",
          revise: "Revision ready for review.",
        }[action]
      );
      if (action === "revise") {
        setShowRevise(false);
        setComment("");
      }
      invalidate("proposals:");
    } catch (e) {
      setError(errMsg(e));
    } finally {
      setBusy(false);
    }
  };

  const status = detail?.status;
  const actions = {
    approve: status === "pending",
    reject: status === "pending" || status === "approved",
    revise: status === "pending",
    apply: status === "approved",
    rollback: status === "applied",
  };

  return (
    <div>
      <PageHeader
        title="Approvals"
        subtitle="Review every change before it touches your working branch. Originals are never edited directly."
        actions={
          <RepoPicker
            repoId={repoId}
            onChange={(id) => {
              setRepoId(id);
              setParams(id ? { repo: id } : {});
            }}
          />
        }
      />
      {(error || listError) && <div className="mb-4"><Notice>{error || listError}</Notice></div>}

      <div className="mb-4 flex flex-wrap gap-2">
        {FILTERS.map((f) => (
          <button
            key={f}
            onClick={() => setFilter(f)}
            className={`rounded-full px-3 py-1.5 text-xs font-medium capitalize transition ${
              filter === f ? "bg-indigo-600 text-white" : "bg-slate-800 text-slate-400 hover:text-slate-200"
            }`}
          >
            {f.replace("_", " ")}
          </button>
        ))}
        {runFilter && (
          <button onClick={() => setParams(repoId ? { repo: repoId } : {})} className="rounded-full bg-amber-500/15 px-3 py-1.5 text-xs text-amber-300">
            Only this run ✕
          </button>
        )}
      </div>

      <div className="grid gap-6 xl:grid-cols-[22rem_1fr]">
        <Card title={`${proposals.length} proposal${proposals.length === 1 ? "" : "s"}`} className="max-h-[calc(100vh-16rem)] overflow-auto">
          {proposals.length === 0 ? (
            <Empty>{repoId ? "Nothing here. Run the agents to get proposals." : "Choose a repository to see its proposals."}</Empty>
          ) : (
            <ul className="space-y-2">
              {proposals.map((p) => (
                <li key={p.id}>
                  <button
                    onClick={() => select(p.id)}
                    className={`w-full rounded-xl border p-3 text-left transition ${
                      p.id === selectedId ? "border-indigo-500 bg-indigo-500/10" : "border-slate-800 hover:border-slate-600"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate font-mono text-xs text-slate-200">{p.path}</span>
                      <Badge tone={toneFor(p.status)}>{p.status.replace("_", " ")}</Badge>
                    </div>
                    <div className="mt-1 flex items-center gap-2 text-xs text-slate-500">
                      <span className="text-emerald-400">+{p.additions}</span>
                      <span className="text-red-400">−{p.deletions}</span>
                      <span>· {p.kind === "test" ? "test" : "fix"} by {p.agent}</span>
                      <span className="ml-auto">{timeAgo(p.created_at)}</span>
                    </div>
                    {p.checks?.length > 0 && <div className="mt-1 text-xs text-amber-300">⚠ {p.checks[0]}</div>}
                  </button>
                </li>
              ))}
            </ul>
          )}
        </Card>

        <div className="min-w-0 space-y-6">
          {!detail && <Empty>Select a proposal to see the exact change.</Empty>}
          {detail && (
            <>
              <Card
                title={<span className="font-mono text-base">{detail.path}</span>}
                action={<Badge tone={toneFor(detail.status)}>{detail.status.replace("_", " ")}</Badge>}
              >
                <p className="text-sm text-slate-300">{detail.rationale}</p>
                <div className="mt-2 flex flex-wrap gap-3 text-xs text-slate-500">
                  <span>by {detail.agent}</span>
                  <span>version {detail.version}</span>
                  <span className="text-emerald-400">+{detail.additions}</span>
                  <span className="text-red-400">−{detail.deletions}</span>
                  {detail.is_new_file && <span className="text-indigo-300">new file</span>}
                </div>
                {detail.checks?.length > 0 && (
                  <div className="mt-4 space-y-2">
                    {detail.checks.map((c) => (
                      <Notice key={c} tone="amber">⚠ {c}</Notice>
                    ))}
                  </div>
                )}
                {notice && <div className="mt-4"><Notice tone="green">{notice}</Notice></div>}
              </Card>

              <Card title="Change">
                <DiffView diff={detail.diff} />
              </Card>

              <Card>
                <div className="flex flex-wrap items-center gap-2">
                  {actions.approve && <Button variant="success" disabled={busy} onClick={() => decide("approve", { comment })}>Approve</Button>}
                  {actions.apply && <Button disabled={busy} onClick={() => decide("apply")}>Apply to working branch</Button>}
                  {actions.revise && (
                    <Button variant="subtle" disabled={busy} onClick={() => setShowRevise((v) => !v)}>
                      Request changes
                    </Button>
                  )}
                  {actions.reject && <Button variant="danger" disabled={busy} onClick={() => decide("reject", { comment })}>Reject</Button>}
                  {actions.rollback && <Button variant="subtle" disabled={busy} onClick={() => decide("rollback")}>Roll back</Button>}
                  {!Object.values(actions).some(Boolean) && <span className="text-sm text-slate-500">No actions for this status.</span>}
                </div>

                {(actions.approve || actions.reject) && (
                  <input
                    value={comment}
                    onChange={(e) => setComment(e.target.value)}
                    placeholder="Optional note for the record"
                    className={`${inputClass} mt-3`}
                  />
                )}

                {showRevise && (
                  <div className="mt-3 space-y-2">
                    <textarea
                      value={comment}
                      onChange={(e) => setComment(e.target.value)}
                      rows={3}
                      placeholder="Tell the developer agent what to change, e.g. keep the public function name"
                      className={inputClass}
                    />
                    <Button disabled={busy || comment.trim().length < 3} onClick={() => decide("revise", { comment })}>
                      {busy ? "Asking the agent…" : "Send feedback and regenerate"}
                    </Button>
                  </div>
                )}

                <details className="mt-5 text-sm">
                  <summary className="cursor-pointer text-slate-400">History</summary>
                  <ol className="mt-3 space-y-2 border-l border-slate-800 pl-4">
                    {detail.history.map((h, i) => (
                      <li key={i} className="text-xs text-slate-400">
                        <span className="font-medium text-slate-200">{h.action}</span> by {h.by}
                        {h.comment && <span className="text-slate-500"> — {h.comment}</span>}
                      </li>
                    ))}
                  </ol>
                </details>
              </Card>
            </>
          )}
        </div>
      </div>
    </div>
  );
}
