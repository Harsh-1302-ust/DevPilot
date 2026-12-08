import { useSearchParams } from "react-router-dom";
import { useResource } from "../store/useStore";
import { inputClass } from "./ui";

// The selected repository lives in the URL (?repo=...), so pages can be shared
// and the choice survives a refresh.
export function useRepoId() {
  const [params, setParams] = useSearchParams();
  const repoId = params.get("repo") || "";
  const setRepoId = (id) => setParams(id ? { repo: id } : {}, { replace: true });
  return [repoId, setRepoId];
}

export default function RepoPicker({ repoId, onChange }) {
  const { data, error } = useResource("repos", "/api/repositories");
  const repos = data ?? [];

  return (
    <div className="flex flex-col gap-1">
      <select
        value={repoId}
        onChange={(e) => onChange(e.target.value)}
        className={`${inputClass} min-w-64`}
      >
        <option value="">Choose a repository…</option>
        {repos.map((r) => (
          <option key={r.id} value={r.id}>
            {r.name} {r.rag_status === "ready" ? "" : `(${r.rag_status === "indexing" ? "analysing" : "not ready"})`}
          </option>
        ))}
      </select>
      {error && <span className="text-xs text-red-400">{error}</span>}
    </div>
  );
}
