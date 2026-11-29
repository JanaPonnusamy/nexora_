import { useCallback, useEffect, useRef, useState } from 'react';

// Runs one dashboard loader and reports
//   { status, data, error, reload, updatedAt, refreshing }.
// A change of `deps` reloads; unmounting aborts the request. A 403 is reported
// as status "forbidden" so the panel can say it is not available for the role.
//
// With a `cacheKey`, the last good result is kept on this PC (localStorage) and
// shown the moment the dashboard opens, so the page is filled at once instead
// of showing skeletons for every slow report. It is then refreshed in the
// background when older than `freshMs` (or on reload()). A failed refresh keeps
// showing the cached data. `toCache` can slim the payload before it is stored.
const CACHE_PREFIX = 'ntm.dash.v2.';
const MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000;

function readCache(key) {
  if (!key) return null;
  try {
    const raw = window.localStorage.getItem(CACHE_PREFIX + key);
    if (!raw) return null;
    const entry = JSON.parse(raw);
    if (!entry || typeof entry.at !== 'number' || Date.now() - entry.at > MAX_AGE_MS) return null;
    return entry;
  } catch {
    return null;
  }
}

function writeCache(key, data, toCache) {
  if (!key) return Date.now();
  const entry = { at: Date.now(), data: toCache ? toCache(data) : data };
  try {
    window.localStorage.setItem(CACHE_PREFIX + key, JSON.stringify(entry));
  } catch {
    // Storage full or unavailable: the cache is a convenience only.
  }
  return entry.at;
}

function fromCache(key) {
  const hit = readCache(key);
  return hit
    ? { status: 'ready', data: hit.data, error: null, updatedAt: hit.at, refreshing: false }
    : null;
}

export function usePanel(loader, deps, { enabled = true, cacheKey = '', freshMs = 0, toCache } = {}) {
  const [state, setState] = useState(
    () => fromCache(cacheKey) || { status: enabled ? 'loading' : 'idle', data: null, error: null, updatedAt: null, refreshing: false },
  );
  const loaderRef = useRef(loader);
  loaderRef.current = loader;
  const toCacheRef = useRef(toCache);
  toCacheRef.current = toCache;
  const [nonce, setNonce] = useState(0);

  useEffect(() => {
    const cached = readCache(cacheKey);
    if (!enabled) {
      // Not allowed to fetch yet: still show what we had last time.
      setState(cached
        ? { status: 'ready', data: cached.data, error: null, updatedAt: cached.at, refreshing: false }
        : { status: 'idle', data: null, error: null, updatedAt: null, refreshing: false });
      return undefined;
    }
    if (cached && nonce === 0 && Date.now() - cached.at < freshMs) {
      setState({ status: 'ready', data: cached.data, error: null, updatedAt: cached.at, refreshing: false });
      return undefined;
    }
    const controller = new AbortController();
    setState(cached
      ? { status: 'ready', data: cached.data, error: null, updatedAt: cached.at, refreshing: true }
      : (prev) => ({ status: 'loading', data: prev.data, error: null, updatedAt: prev.updatedAt, refreshing: false }));
    Promise.resolve(loaderRef.current({ signal: controller.signal, force: nonce > 0 }))
      .then((data) => {
        if (controller.signal.aborted) return;
        const at = writeCache(cacheKey, data, toCacheRef.current);
        setState({ status: 'ready', data, error: null, updatedAt: at, refreshing: false });
      })
      .catch((error) => {
        if (controller.signal.aborted) return;
        const message = error?.message || 'Could not load';
        if (cached) {
          // Keep the last good result on screen; say the refresh failed.
          setState({ status: 'ready', data: cached.data, error: message, updatedAt: cached.at, refreshing: false });
          return;
        }
        const status = error?.status === 403 ? 'forbidden' : 'error';
        setState({ status, data: null, error: message, updatedAt: null, refreshing: false });
      });
    return () => controller.abort();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, nonce, cacheKey, ...deps]);

  const reload = useCallback(() => setNonce((n) => n + 1), []);
  return { ...state, reload };
}
