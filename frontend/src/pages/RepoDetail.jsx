import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import api, { errMsg } from "../api/client";
import RagPanel from "../components/RagPanel";

function Tree({ nodes, depth = 0, onSelect }) {
  return (
    <ul>
      {nodes.map((node) => (
        <TreeItem key={node.path} node={node} depth={depth} onSelect={onSelect} />
      ))}
    </ul>
  );
}

function TreeItem({ node, depth, onSelect }) {
  const [open, setOpen] = useState(depth < 1);
  const pad = { paddingLeft: `${depth * 16 + 8}px` };

  if (node.type === "file") {
    return (
      <li
        style={pad}
        className="flex items-center justify-between py-1 pr-3 text-sm text-slate-300"
      >
        <button
          onClick={() => onSelect?.(node.path)}
          className="text-left hover:text-indigo-400"
        >
          📄 {node.name}
        </button>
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
      {open && node.children && (
        <Tree nodes={node.children} depth={depth + 1} onSelect={onSelect} />
      )}
    </li>
  );
}

function CodeFileCard({ file }) {
  const [open, setOpen] = useState(false);
  const hasStructure = file.functions.length > 0 || file.classes.length > 0;

  return (
    <div className="rounded-lg border border-slate-800">
      <button
        onClick={() => setOpen((o) => !o)}
        className="flex w-full items-center justify-between px-3 py-2 text-left text-sm hover:bg-slate-800/40"
      >
        <span className="font-mono text-slate-200">{file.path}</span>
        <span className="text-xs text-slate-400">
          {file.language} · {file.line_count} lines
          {file.functions.length > 0 && ` · ${file.functions.length} fn`}
          {file.classes.length > 0 && ` · ${file.classes.length} cls`}
          {file.parse_error && (
            <span className="ml-2 text-amber-400">parse error</span>
          )}
        </span>
      </button>
      {open && (
        <div className="border-t border-slate-800 px-4 py-2 text-sm">
          {file.parse_error && (
            <div className="mb-2 text-xs text-amber-400">{file.parse_error}</div>
          )}
          {file.classes.map((c) => (
            <div key={c.name} className="mb-1">
              <span className="text-indigo-300">class {c.name}</span>
              <span className="text-xs text-slate-500">
                {" "}
                (L{c.start_line}–{c.end_line})
              </span>
              {c.methods.length > 0 && (
                <span className="text-slate-400">
                  {" "}
                  · {c.methods.map((m) => m.name).join(", ")}
                </span>
              )}
            </div>
          ))}
          {file.functions.map((fn) => (
            <div key={fn.name} className="text-slate-300">
              <span className="text-emerald-300">
                {fn.is_async ? "async " : ""}def {fn.name}({fn.args.join(", ")})
              </span>
              <span className="text-xs text-slate-500">
                {" "}
                (L{fn.start_line}–{fn.end_line})
              </span>
            </div>
          ))}
          {!hasStructure && !file.parse_error && (
            <div className="text-xs text-slate-500">
              No functions or classes extracted.
            </div>
          )}
        </div>
      )}
    </div>
  );
}

export default function RepoDetail() {
  const { id } = useParams();
  const [repo, setRepo] = useState(null);
  const [tree, setTree] = useState([]);
  const [index, setIndex] = useState(null); // { status, index_stats, indexed_at }
  const [codeFiles, setCodeFiles] = useState([]);
  const [error, setError] = useState("");
  const pollRef = useRef(null);
  const [selected, setSelected] = useState(null); // path of the open file
  const [fileContent, setFileContent] = useState(null); // { is_text, content }

  const openFile = async (path) => {
    setError("");
    try {
      const r = await api.get(`/api/repositories/${id}/files/content`, {
        params: { path },
      });
      setSelected(path);
      setFileContent(r.data);
    } catch (e) {
      setError(errMsg(e));
    }
  };

  const loadIndex = async () => {
    const r = await api.get(`/api/repositories/${id}/index`);
    setIndex(r.data);
    return r.data;
  };

  const loadCodeFiles = async () => {
    const r = await api.get(`/api/repositories/${id}/code-files`);
    setCodeFiles(r.data);
  };

  useEffect(() => {
    if (!id) return;
    Promise.all([
      api.get(`/api/repositories/${id}`),
      api.get(`/api/repositories/${id}/files`),
      api.get(`/api/repositories/${id}/index`),
    ])
      .then(([repoRes, filesRes, indexRes]) => {
        setRepo(repoRes.data);
        setTree(filesRes.data);
        setIndex(indexRes.data);
        if (indexRes.data.status === "indexed") loadCodeFiles();
      })
      .catch((e) => setError(errMsg(e)));

    return () => clearInterval(pollRef.current);
  }, [id]);

  const startIndexing = async () => {
    setError("");
    try {
      await api.post(`/api/repositories/${id}/index`);
      setIndex((prev) => ({ ...prev, status: "indexing" }));
      // Poll until the background job finishes.
      pollRef.current = setInterval(async () => {
        const data = await loadIndex();
        if (data.status === "indexed") {
          clearInterval(pollRef.current);
          loadCodeFiles();
        } else if (data.status === "error") {
          clearInterval(pollRef.current);
        }
      }, 1500);
    } catch (e) {
      setError(errMsg(e));
    }
  };

  const stats = index?.index_stats;
  const status = index?.status;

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
        <div className="mt-3 flex items-start justify-between gap-4">
          <div>
            <h1 className="text-2xl font-bold">{repo.name}</h1>
            <p className="mt-1 text-sm text-slate-400">
              {repo.source_type}
              {repo.github_url ? ` · ${repo.github_url}` : ""}
              {repo.branch ? ` · ${repo.branch}` : ""} · {repo.file_count} files
            </p>
          </div>
          <button
            onClick={startIndexing}
            disabled={status === "indexing"}
            className="shrink-0 rounded-lg bg-indigo-600 px-4 py-2 text-sm font-medium hover:bg-indigo-500 disabled:opacity-50"
          >
            {status === "indexing"
              ? "Indexing…"
              : status === "indexed"
                ? "Re-index"
                : "Index repository"}
          </button>
        </div>
      )}

      {/* Index summary */}
      <div className="mt-4 rounded-2xl border border-slate-800 bg-slate-900 p-4">
        <h2 className="mb-2 font-semibold">Ingestion</h2>
        {status === "error" && (
          <p className="text-sm text-red-400">Indexing failed. Try re-indexing.</p>
        )}
        {status === "indexing" && (
          <p className="text-sm text-slate-400">Parsing files in the background…</p>
        )}
        {!stats && status !== "indexing" && status !== "error" && (
          <p className="text-sm text-slate-400">
            Not indexed yet. Click “Index repository” to parse the code.
          </p>
        )}
        {stats && (
          <div className="flex flex-wrap gap-6 text-sm">
            <div>
              <span className="text-2xl font-bold">{stats.files_parsed}</span>
              <div className="text-slate-400">files parsed</div>
            </div>
            <div>
              <span className="text-2xl font-bold">{stats.functions}</span>
              <div className="text-slate-400">functions</div>
            </div>
            <div>
              <span className="text-2xl font-bold">{stats.classes}</span>
              <div className="text-slate-400">classes</div>
            </div>
            <div>
              <span className="text-2xl font-bold">{stats.files_skipped}</span>
              <div className="text-slate-400">skipped</div>
            </div>
            <div className="text-slate-300">
              <div className="text-slate-400">languages</div>
              {Object.entries(stats.languages || {}).map(([lang, n]) => (
                <span key={lang} className="mr-2">
                  {lang}:{n}
                </span>
              ))}
            </div>
          </div>
        )}
      </div>

      {/* Ask the codebase (RAG) */}
      <RagPanel repoId={id} />

      {/* Code structure (parsed files) */}
      {codeFiles.length > 0 && (
        <div className="mt-4 rounded-2xl border border-slate-800 bg-slate-900 p-4">
          <h2 className="mb-3 font-semibold">Code structure</h2>
          <div className="flex flex-col gap-2">
            {codeFiles.map((f) => (
              <CodeFileCard key={f.id} file={f} />
            ))}
          </div>
        </div>
      )}

      {/* File explorer */}
      <div className="mt-4 rounded-2xl border border-slate-800 bg-slate-900 p-4">
        <h2 className="mb-3 px-1 font-semibold">File explorer</h2>
        {tree.length === 0 ? (
          <p className="px-1 text-sm text-slate-400">No files.</p>
        ) : (
          <Tree nodes={tree} onSelect={openFile} />
        )}

        {selected && fileContent && (
          <div className="mt-4 rounded-lg border border-slate-800 bg-slate-950 p-3">
            <div className="mb-2 font-mono text-xs text-slate-400">{selected}</div>
            {fileContent.is_text ? (
              <pre className="max-h-96 overflow-auto whitespace-pre text-xs text-slate-200">
                {fileContent.content}
              </pre>
            ) : (
              <p className="text-sm text-slate-400">
                Binary or too large to preview.
              </p>
            )}
          </div>
        )}
      </div>
    </div>
  );
}
