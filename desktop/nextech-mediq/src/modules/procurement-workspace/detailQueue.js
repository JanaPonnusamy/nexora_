// Per-row detail reads (Purchase / Sales / Trend, suggestions, other stores,
// store trends, why) for the product under the cursor. Chromium opens only 6
// connections to HO, and every row move used to fire the selected row's ~7
// calls PLUS 15 neighbour prefetches at once: the selected row waited behind
// rows nobody was looking at, and on a busy HO SQL Server those waits ran into
// the API client's 8 s first-attempt abort, so the same query ran again.
//
// Here the selected row ('now') always goes first. Prefetch ('later') runs two
// calls at a time, nearest row first (rank = rows away from the cursor), only
// while nothing 'now' is waiting, and dropPrefetch()
// forgets whatever prefetch has not started when the cursor moves on. Calls
// are de-duplicated by key while pending: asking 'now' for a key that is
// queued as prefetch moves it to the front and returns the same promise.

const MAX_ACTIVE = 4;
const MAX_ACTIVE_LATER = 2;

const now = [];
const later = [];
const pending = new Map(); // key -> task
let active = 0;
let activeLater = 0;

function pump() {
  while (active < MAX_ACTIVE && now.length) start(now.shift());
  while (!now.length && active < MAX_ACTIVE && activeLater < MAX_ACTIVE_LATER && later.length) start(later.shift());
}

function start(task) {
  active += 1;
  if (task.later) activeLater += 1;
  task.started = true;
  let p;
  try { p = Promise.resolve(task.fn()); } catch (err) { p = Promise.reject(err); }
  // One retry, 1 s later, when HO dropped the call or failed (status 0 / 5xx):
  // a backend restart or a busy moment must not leave the panel on an error.
  p = p.catch((err) => {
    const status = Number(err?.status);
    if (task.retried || !(status === 0 || status >= 500)) throw err;
    task.retried = true;
    return new Promise((r) => setTimeout(r, 1000)).then(() => task.fn());
  });
  p.then(task.resolve, task.reject).finally(() => {
    active -= 1;
    if (task.later) activeLater -= 1;
    pending.delete(task.key);
    pump();
  });
}

/** A queued prefetch for `key` (if any) moves to the front. */
export function promote(key) {
  const hit = pending.get(key);
  if (hit && hit.later && !hit.started) {
    later.splice(later.indexOf(hit), 1);
    hit.later = false;
    now.push(hit);
    pump();
  }
}

/** Run fn() through the queue. priority: 'now' (the selected row) or 'later'
 * (prefetch); a prefetch's rank is how many rows it is from the cursor. */
export function detailFetch(key, fn, priority = 'now', rank = 1) {
  const hit = pending.get(key);
  if (hit) {
    if (priority === 'now') promote(key);
    return hit.promise;
  }
  const task = { key, fn, later: priority === 'later', rank, started: false };
  task.promise = new Promise((resolve, reject) => { task.resolve = resolve; task.reject = reject; });
  pending.set(key, task);
  if (!task.later) now.push(task);
  else {
    const at = later.findIndex((t) => t.rank > rank);
    later.splice(at < 0 ? later.length : at, 0, task);
  }
  pump();
  return task.promise;
}

/** A prefetch dropped before it started rejects with this; callers forget it. */
export function isSkipped(err) {
  return Boolean(err && err.skipped);
}

/** Forget every prefetch that has not started (the cursor moved on). */
export function dropPrefetch() {
  const dropped = later.splice(0);
  dropped.forEach((task) => {
    pending.delete(task.key);
    task.reject(Object.assign(new Error('prefetch skipped'), { skipped: true }));
  });
}

// Detail GETs: one attempt with a long timeout. A slow (not dead) HO query is
// answered instead of being aborted at 8 s and run again from scratch.
export const DETAIL_GET = { transientRetries: 0, timeoutMs: 45000 };
