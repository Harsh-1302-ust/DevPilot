import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import api, { errMsg } from "../api/client";
import { useAuth } from "../auth/AuthContext";

function StatCard({ label, value }) {
  return (
    <div className="rounded-2xl border border-slate-800 bg-slate-900 p-5">
      <div className="text-3xl font-bold">{value}</div>
      <div className="mt-1 text-sm text-slate-400">{label}</div>
    </div>
  );
}

export default function Dashboard() {
  const { user } = useAuth();
  const [repos, setRepos] = useState([]);
  const [error, setError] = useState("");

  useEffect(() => {
    api
      .get("/api/repositories")
      .then((r) => setRepos(r.data))
      .catch((e) => setError(errMsg(e)));
  }, []);

  const totalFiles = repos.reduce((sum, r) => sum + r.file_count, 0);

  return (
    <div>
      <h1 className="text-2xl font-bold">Welcome back, {user?.name}</h1>
      <p className="mt-1 text-slate-400">Here is an overview of your workspace.</p>

      {error && (
        <div className="mt-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">
          {error}
        </div>
      )}

      <div className="mt-6 grid grid-cols-1 gap-4 sm:grid-cols-3">
        <StatCard label="Connected repositories" value={repos.length} />
        <StatCard label="Total indexed files" value={totalFiles} />
        <StatCard
          label="Ready repositories"
          value={repos.filter((r) => r.status === "ready").length}
        />
      </div>

      <div className="mt-8">
        <div className="mb-3 flex items-center justify-between">
          <h2 className="text-lg font-semibold">Recent repositories</h2>
          <Link
            to="/repositories"
            className="text-sm text-indigo-400 hover:underline"
          >
            View all
          </Link>
        </div>
        {repos.length === 0 ? (
          <p className="text-slate-400">
            No repositories yet.{" "}
            <Link to="/repositories" className="text-indigo-400 hover:underline">
              Add one
            </Link>
            .
          </p>
        ) : (
          <div className="divide-y divide-slate-800 rounded-2xl border border-slate-800 bg-slate-900">
            {repos.slice(0, 5).map((r) => (
              <Link
                key={r.id}
                to={`/repositories/${r.id}`}
                className="flex items-center justify-between px-5 py-3 hover:bg-slate-800/50"
              >
                <span className="font-medium">{r.name}</span>
                <span className="text-sm text-slate-400">
                  {r.file_count} files · {r.source_type}
                </span>
              </Link>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
