import { useEffect } from "react";
import { create } from "zustand";
import api, { errMsg } from "../api/client";

// How long cached data counts as fresh. Inside this window a page visit
// shows the cached data and makes no request at all.
const FRESH_MS = 30_000;

/*
 * One cache for every API result the UI reads.
 *
 * resources[key] = { url, params, data, fetchedAt, loading, error }
 *
 * - Visiting a page shows cached data at once and only fetches when the data
 *   is older than FRESH_MS.
 * - When something changes (a repo is added, a run starts or stops, a proposal
 *   is approved), invalidate("prefix") refreshes every cached key that starts
 *   with that prefix, so screens stay correct without extra calls.
 */
export const useStore = create((set, get) => ({
  resources: {},

  fetchResource: async (key, { url, params, force = false } = {}) => {
    const current = get().resources[key];
    if (current?.loading) return current.data;
    const fresh = current?.fetchedAt && Date.now() - current.fetchedAt < FRESH_MS;
    if (current && !force && fresh) return current.data;

    set((s) => ({
      resources: { ...s.resources, [key]: { ...(s.resources[key] ?? {}), url, params, loading: true } },
    }));
    try {
      const r = await api.get(url, { params });
      set((s) => ({
        resources: {
          ...s.resources,
          [key]: { url, params, data: r.data, fetchedAt: Date.now(), loading: false, error: "" },
        },
      }));
      return r.data;
    } catch (e) {
      set((s) => ({
        resources: { ...s.resources, [key]: { ...(s.resources[key] ?? {}), url, params, loading: false, error: errMsg(e) } },
      }));
      return get().resources[key]?.data;
    }
  },

  // Refresh every cached resource whose key starts with `prefix` (in the background).
  invalidate: (prefix) => {
    const { resources, fetchResource } = get();
    Object.entries(resources)
      .filter(([key]) => key.startsWith(prefix))
      .forEach(([key, entry]) => fetchResource(key, { url: entry.url, params: entry.params, force: true }));
  },

  // Put a value straight into the cache (for example, after a create call returns it).
  setResource: (key, data) =>
    set((s) => ({
      resources: { ...s.resources, [key]: { ...(s.resources[key] ?? {}), data, fetchedAt: Date.now(), loading: false, error: "" } },
    })),
}));

/*
 * Read a cached API resource from a component.
 *   const { data, loading, error, refresh } = useResource("repos", "/api/repositories");
 * `key` must include everything that changes the result (for example the repo id).
 */
export function useResource(key, url, params) {
  const entry = useStore((s) => s.resources[key]);
  const fetchResource = useStore((s) => s.fetchResource);

  useEffect(() => {
    if (url) fetchResource(key, { url, params });
  }, [key, url]); // eslint-disable-line react-hooks/exhaustive-deps

  return {
    data: entry?.data,
    loading: Boolean(entry?.loading),
    error: entry?.error ?? "",
    refresh: () => fetchResource(key, { url, params, force: true }),
  };
}

export const invalidate = (prefix) => useStore.getState().invalidate(prefix);
