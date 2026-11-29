// Last-loaded grid rows per store + process (+ supplier), so reopening the
// workspace, switching store or process, or restarting the app shows the
// previous rows at once while the live read refreshes them in the background
// (stale-while-revalidate). Memory first; localStorage keeps the last few
// across restarts. Rows are the grid's normalised rows including any saves
// made on screen, so the cached copy matches what the operator last saw.

const PREFIX = 'nexora.pwGrid.v1.';
const INDEX_KEY = 'nexora.pwGrid.v1.index';
const MAX_PERSISTED = 6;
const MAX_AGE_MS = 24 * 60 * 60 * 1000;

const memory = new Map(); // key -> { at, rows }

export function gridCacheKey(store, view, supplierCode = '', mode = '') {
  return [store, view, supplierCode ?? '', mode ?? ''].map((part) => String(part)).join('|');
}

function storage() {
  try { return typeof window !== 'undefined' ? window.localStorage : null; } catch { return null; }
}

function readIndex(ls) {
  try {
    const list = JSON.parse(ls.getItem(INDEX_KEY) || '[]');
    return Array.isArray(list) ? list.filter((k) => typeof k === 'string') : [];
  } catch {
    return [];
  }
}

/** Cached rows for a key, or null when there are none (or they are over a day old). */
export function readGridCache(key) {
  return readGridCacheEntry(key)?.rows ?? null;
}

/** { rows, at } for a key (at = when the rows were saved), or null. */
export function readGridCacheEntry(key) {
  let hit = memory.get(key);
  if (!hit) {
    const ls = storage();
    if (ls) {
      try {
        const parsed = JSON.parse(ls.getItem(PREFIX + key) || 'null');
        if (parsed && Array.isArray(parsed.rows)) hit = parsed;
      } catch {
        hit = null;
      }
    }
    if (hit) memory.set(key, hit);
  }
  if (!hit || !hit.rows.length) return null;
  if (Date.now() - Number(hit.at || 0) > MAX_AGE_MS) { dropGridCache(key); return null; }
  return { rows: hit.rows, at: Number(hit.at) };
}

/** Remember rows for a key (memory now, localStorage best-effort). */
export function writeGridCache(key, rows) {
  if (!key || !Array.isArray(rows) || !rows.length) return;
  const entry = { at: Date.now(), rows };
  memory.set(key, entry);
  const ls = storage();
  if (!ls) return;
  const index = [key, ...readIndex(ls).filter((k) => k !== key)];
  // Oldest entries go first; on a full store, shed more and retry once.
  for (let keep = MAX_PERSISTED; keep >= 1; keep = keep > 2 ? 2 : keep - 1) {
    index.slice(keep).forEach((k) => { try { ls.removeItem(PREFIX + k); } catch { /* ignore */ } });
    try {
      ls.setItem(PREFIX + key, JSON.stringify(entry));
      ls.setItem(INDEX_KEY, JSON.stringify(index.slice(0, keep)));
      return;
    } catch {
      // Quota: try again with fewer entries kept.
    }
  }
}

export function dropGridCache(key) {
  memory.delete(key);
  const ls = storage();
  if (!ls) return;
  try {
    ls.removeItem(PREFIX + key);
    ls.setItem(INDEX_KEY, JSON.stringify(readIndex(ls).filter((k) => k !== key)));
  } catch {
    // ignore
  }
}

/** Forget every cached grid of a store (a new order was generated). */
export function clearStoreGridCache(store) {
  const prefix = `${String(store)}|`;
  const keys = new Set([...memory.keys()].filter((k) => k.startsWith(prefix)));
  const ls = storage();
  if (ls) readIndex(ls).filter((k) => k.startsWith(prefix)).forEach((k) => keys.add(k));
  keys.forEach(dropGridCache);
}
