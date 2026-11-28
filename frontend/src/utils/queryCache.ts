/**
 * Small stale-while-revalidate cache for read-only report queries.
 *
 *  - `peek(key)` returns the last value synchronously (memory first, then
 *    sessionStorage), so a revisited screen paints instantly.
 *  - `cached(key, fetcher)` dedupes concurrent calls for the same key and only
 *    hits the network when the entry is older than `ttlMs` (or `force`).
 *
 * sessionStorage keeps results across route changes and reloads within the
 * Electron window but never across sign-ins on a shared machine. Every
 * storage access is guarded: quota or privacy errors only cost the cache.
 */
interface Entry<T> {
  at: number
  value: T
}

const PREFIX = 'nx.qc.'
const memory = new Map<string, Entry<unknown>>()
const inflight = new Map<string, Promise<unknown>>()

function readStored<T>(key: string): Entry<T> | null {
  try {
    const raw = sessionStorage.getItem(PREFIX + key)
    return raw ? (JSON.parse(raw) as Entry<T>) : null
  } catch {
    return null
  }
}

function write<T>(key: string, value: T) {
  const entry: Entry<T> = { at: Date.now(), value }
  memory.set(key, entry)
  try {
    sessionStorage.setItem(PREFIX + key, JSON.stringify(entry))
  } catch {
    /* quota exceeded or storage blocked — memory cache still works */
  }
}

function entryOf<T>(key: string): Entry<T> | null {
  const hit = memory.get(key) as Entry<T> | undefined
  if (hit) return hit
  const stored = readStored<T>(key)
  if (stored) memory.set(key, stored)
  return stored
}

export function peek<T>(key: string): T | null {
  return entryOf<T>(key)?.value ?? null
}

export interface CachedOptions {
  ttlMs?: number
  force?: boolean
}

export function cached<T>(key: string, fetcher: () => Promise<T>, { ttlMs = 5 * 60_000, force = false }: CachedOptions = {}): Promise<T> {
  const entry = entryOf<T>(key)
  if (!force && entry && Date.now() - entry.at < ttlMs) return Promise.resolve(entry.value)
  const running = inflight.get(key) as Promise<T> | undefined
  if (running) return running
  const promise = fetcher()
    .then((value) => {
      write(key, value)
      return value
    })
    .finally(() => inflight.delete(key))
  inflight.set(key, promise)
  return promise
}

export function invalidate(prefix = '') {
  for (const k of [...memory.keys()]) if (k.startsWith(prefix)) memory.delete(k)
  try {
    for (let i = sessionStorage.length - 1; i >= 0; i -= 1) {
      const k = sessionStorage.key(i)
      if (k && k.startsWith(PREFIX + prefix)) sessionStorage.removeItem(k)
    }
  } catch {
    /* ignore */
  }
}
