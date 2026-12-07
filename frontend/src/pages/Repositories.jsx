import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import api, { errMsg } from "../api/client";

export default function Repositories() {
  const [repos, setRepos] = useState([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  // GitHub connect form
  const [ghName, setGhName] = useState("");
  const [ghUrl, setGhUrl] = useState("");
  const [ghBranch, setGhBranch] = useState("main");

  // ZIP upload form
  const [upName, setUpName] = useState("");
  const [upFile, setUpFile] = useState(null);

  const load = () => {
    api
      .get("/api/repositories")
      .then((r) => setRepos(r.data))
      .catch((e) => setError(errMsg(e)));
  };

  useEffect(load, []);

  const connectGithub = async (e) => {
    e.preventDefault();
    setError("");
    setBusy(true);
    try {
      await api.post("/api/repositories/github", {
        name: ghName,
        github_url: ghUrl,
        branch: ghBranch || "main",
      });
      setGhName("");
      setGhUrl("");
      setGhBranch("main");
      load();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const uploadZip = async (e) => {
    e.preventDefault();
    if (!upFile) return;
    setError("");
    setBusy(true);
    try {
      const form = new FormData();
      form.append("name", upName);
      form.append("file", upFile);
      await api.post("/api/repositories/upload", form);
      setUpName("");
      setUpFile(null);
      load();
    } catch (err) {
      setError(errMsg(err));
    } finally {
      setBusy(false);
    }
  };

  const remove = async (id) => {
    if (!confirm("Delete this repository?")) return;
    try {
      await api.delete(`/api/repositories/${id}`);
      load();
    } catch (err) {
      setError(errMsg(err));
    }
  };

  const inputCls =
    "w-full rounded-lg border border-slate-700 bg-slate-800 px-3 py-2 text-sm outline-none focus:border-indigo-500";

  return (
    <div>
      <h1 className="text-2xl font-bold">Repositories</h1>
      <p className="mt-1 text-slate-400">
        Connect a public GitHub repo or upload a ZIP.
      </p>

      {error && (
        <div className="mt-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">
          {error}
        </div>
      )}

      <div className="mt-6 grid grid-cols-1 gap-4 lg:grid-cols-2">
        <form
          onSubmit={connectGithub}
          className="rounded-2xl border border-slate-800 bg-slate-900 p-5"
        >
          <h2 className="mb-3 font-semibold">Connect GitHub repository</h2>
          <input
            className={`${inputCls} mb-3`}
            placeholder="Display name"
            value={ghName}
            onChange={(e) => setGhName(e.target.value)}
            required
          />
          <input
            className={`${inputCls} mb-3`}
            placeholder="https://github.com/owner/repo"
            value={ghUrl}
            onChange={(e) => setGhUrl(e.target.value)}
            required
          />
          <input
            className={`${inputCls} mb-4`}
            placeholder="branch (default: main)"
            value={ghBranch}
            onChange={(e) => setGhBranch(e.target.value)}
          />
          <button
            disabled={busy}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
          >
            {busy ? "Working…" : "Connect"}
          </button>
        </form>

        <form
          onSubmit={uploadZip}
          className="rounded-2xl border border-slate-800 bg-slate-900 p-5"
        >
          <h2 className="mb-3 font-semibold">Upload ZIP</h2>
          <input
            className={`${inputCls} mb-3`}
            placeholder="Display name"
            value={upName}
            onChange={(e) => setUpName(e.target.value)}
            required
          />
          <input
            type="file"
            accept=".zip"
            onChange={(e) => setUpFile(e.target.files?.[0] ?? null)}
            required
            className="mb-4 block w-full text-sm text-slate-300 file:mr-3 file:rounded-lg file:border-0 file:bg-slate-700 file:px-3 file:py-2 file:text-slate-100"
          />
          <button
            disabled={busy}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
          >
            {busy ? "Working…" : "Upload"}
          </button>
        </form>
      </div>

      <div className="mt-8">
        <h2 className="mb-3 text-lg font-semibold">Your repositories</h2>
        {repos.length === 0 ? (
          <p className="text-slate-400">Nothing here yet.</p>
        ) : (
          <div className="divide-y divide-slate-800 rounded-2xl border border-slate-800 bg-slate-900">
            {repos.map((r) => (
              <div
                key={r.id}
                className="flex items-center justify-between px-5 py-3"
              >
                <div>
                  <Link
                    to={`/repositories/${r.id}`}
                    className="font-medium hover:text-indigo-400"
                  >
                    {r.name}
                  </Link>
                  <div className="text-sm text-slate-400">
                    {r.file_count} files · {r.source_type}
                    {r.branch ? ` · ${r.branch}` : ""} ·{" "}
                    <span className="text-emerald-400">{r.status}</span>
                  </div>
                </div>
                <button
                  onClick={() => remove(r.id)}
                  className="rounded-lg px-3 py-1.5 text-sm text-red-400 hover:bg-red-500/10"
                >
                  Delete
                </button>
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
