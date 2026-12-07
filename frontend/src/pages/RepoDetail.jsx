import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import api, { errMsg } from "../api/client";

function Tree({ nodes, depth = 0 }) {
  return (
    <ul>
      {nodes.map((node) => (
        <TreeItem key={node.path} node={node} depth={depth} />
      ))}
    </ul>
  );
}

function TreeItem({ node, depth }) {
  const [open, setOpen] = useState(depth < 1);
  const pad = { paddingLeft: `${depth * 16 + 8}px` };

  if (node.type === "file") {
    return (
      <li
        style={pad}
        className="flex items-center justify-between py-1 pr-3 text-sm text-slate-300"
      >
        <span>📄 {node.name}</span>
        {node.size != null && (
          <span className="text-xs text-slate-500">{node.size} B</span>
        )}
      </li>
    );
  }

  return (
    <li>
      <button
        style={pad}
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center py-1 text-left text-sm font-medium text-slate-200 hover:text-indigo-400"
      >
        {open ? "📂" : "📁"} {node.name}
      </button>
      {open && node.children && <Tree nodes={node.children} depth={depth + 1} />}
    </li>
  );
}

export default function RepoDetail() {
  const { id } = useParams();
  const [repo, setRepo] = useState(null);
  const [tree, setTree] = useState([]);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!id) return;
    Promise.all([
      api.get(`/api/repositories/${id}`),
      api.get(`/api/repositories/${id}/files`),
    ])
      .then(([repoRes, filesRes]) => {
        setRepo(repoRes.data);
        setTree(filesRes.data);
      })
      .catch((e) => setError(errMsg(e)));
  }, [id]);

  return (
    <div>
      <Link to="/repositories" className="text-sm text-indigo-400 hover:underline">
        ← Back to repositories
      </Link>

      {error && (
        <div className="mt-4 rounded-lg bg-red-500/10 px-3 py-2 text-sm text-red-400">
          {error}
        </div>
      )}

      {repo && (
        <>
          <h1 className="mt-3 text-2xl font-bold">{repo.name}</h1>
          <p className="mt-1 text-sm text-slate-400">
            {repo.source_type}
            {repo.github_url ? ` · ${repo.github_url}` : ""}
            {repo.branch ? ` · ${repo.branch}` : ""} · {repo.file_count} files ·{" "}
            <span className="text-emerald-400">{repo.status}</span>
          </p>
        </>
      )}

      <div className="mt-6 rounded-2xl border border-slate-800 bg-slate-900 p-4">
        <h2 className="mb-3 px-1 font-semibold">File explorer</h2>
        {tree.length === 0 ? (
          <p className="px-1 text-sm text-slate-400">No files.</p>
        ) : (
          <Tree nodes={tree} />
        )}
      </div>
    </div>
  );
}
