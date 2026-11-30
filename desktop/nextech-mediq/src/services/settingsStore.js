// App settings persistence. Separate storage key/namespace from either
// existing client (`nexora.desktop.settings` in supplier-stock-client) so
// installing NexTech MediQ Workspace alongside the old clients on the same machine
// cannot collide with or corrupt their stored preferences.
const SETTINGS_KEY = 'nextechMediq.settings';

// Defaults: main HO, LAN first then the public port as a fallback for
// anywhere off the store LAN -- same LAN-first convention as the standalone
// Quick Stock kiosk app and store_agent/config.py's HO_API_URLS. Runtime-
// editable from Settings (owner decision 2026-11-24, reversing the earlier
// "never read a saved host" design): a build-time VITE_API_BASE_URL still
// overrides everything below, for a dev build pinned at one specific host.
// .80 is the platform HO (owner decision 2026-11-29): MediQ signs in there and
// the platform forwards each request to the HO that owns the selected tenant
// (.73 Nathan, .32 SMS/Success) -- see services/hoRouting.js.
// Opened in a normal browser (the multi-HO web portal served by .80 at /mediq/)
// there is no Electron bridge: call the same origin that served the page.
const WEB_ORIGIN = (() => {
  try {
    const w = globalThis.window;
    if (!w || w.nextechMediq || !/^https?:$/.test(w.location.protocol)) return '';
    if (import.meta.env?.DEV) return '';
    return w.location.origin;
  } catch {
    return '';
  }
})();
export const DEFAULT_LAN_URL = WEB_ORIGIN || 'http://192.168.10.80:8000';
export const DEFAULT_PUBLIC_URL = WEB_ORIGIN || 'http://122.252.246.181:8445';
export const DEFAULT_API_BASE_URL = DEFAULT_LAN_URL;

function sanitizeUrl(value) {
  const candidate = String(value || '').trim().replace(/\/+$/, '');
  if (!/^https?:\/\/[^\s]+$/i.test(candidate)) return '';
  if (candidate.includes('192.168.10.32')) return ''; // a different HO environment, never this app's backend
  return candidate;
}

export function defaultSettings() {
  return {
    apiBaseUrl: DEFAULT_API_BASE_URL,
    lanUrl: DEFAULT_LAN_URL,
    publicUrl: DEFAULT_PUBLIC_URL,
    tenantId: '',
    storeId: '',
    storeName: '',
    // HO that owns the selected tenant (platform HO routing) and the HO this
    // PC's last pinned tenant user signed in through (tried first next time).
    hoId: '',
    loginHoHint: '',
  };
}

export function loadSettings() {
  try {
    const raw = window.localStorage.getItem(SETTINGS_KEY);
    if (!raw) return defaultSettings();
    const parsed = JSON.parse(raw);
    return { ...defaultSettings(), ...parsed };
  } catch {
    return defaultSettings();
  }
}

export function saveSettings(partial) {
  const next = { ...loadSettings(), ...partial };
  try {
    window.localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
  } catch {
    // Best-effort only — a private/cleared profile must not crash Settings.
  }
  invalidateActiveUrlCache();
  return next;
}

/** The two candidate URLs, in LAN-first order, from saved Settings
 *  (falling back to the shipped defaults for any blank/invalid field). */
export function getHoUrlCandidates() {
  const stored = loadSettings();
  const lan = sanitizeUrl(stored.lanUrl) || DEFAULT_LAN_URL;
  const pub = sanitizeUrl(stored.publicUrl) || DEFAULT_PUBLIC_URL;
  return lan === pub ? [lan] : [lan, pub];
}

// Background LAN/public probing. resolveApiBaseUrl() must stay synchronous
// (every caller builds a fetch() URL immediately), so a probe can only ever
// update the cache for requests AFTER this one. Throttled -- this must never
// turn into "one extra /health fetch per API call", which would double
// network traffic and, in tests, pollute a mocked fetch's call count.
let cachedActiveUrl = null;
let probeInFlight = null;
let lastProbeAt = 0;
const PROBE_TIMEOUT_MS = 2500;
const PROBE_THROTTLE_MS = 60_000;

function probe(url) {
  return new Promise((resolve) => {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), PROBE_TIMEOUT_MS);
    fetch(`${url.replace(/\/+$/, '')}/health`, { signal: controller.signal })
      .then((res) => resolve(res.ok))
      .catch(() => resolve(false))
      .finally(() => clearTimeout(timer));
  });
}

function invalidateActiveUrlCache() {
  cachedActiveUrl = null;
  probeInFlight = null;
  lastProbeAt = 0;
}

/** Kicks off (at most once concurrently, at most once per PROBE_THROTTLE_MS)
 *  a background probe of every candidate in order, caching the first
 *  reachable one for subsequent resolveApiBaseUrl() calls. */
function refreshActiveUrlInBackground(candidates) {
  if (probeInFlight) return;
  if (Date.now() - lastProbeAt < PROBE_THROTTLE_MS) return;
  lastProbeAt = Date.now();
  probeInFlight = (async () => {
    for (const url of candidates) {
      // eslint-disable-next-line no-await-in-loop -- LAN must be tried before public, in order
      if (await probe(url)) {
        cachedActiveUrl = url;
        return;
      }
    }
    cachedActiveUrl = candidates[0]; // nothing reachable -- keep trying LAN, surfaces the real network error
  })().finally(() => {
    probeInFlight = null;
  });
}

function pinnedBuildUrl() {
  let raw = '';
  try {
    raw = import.meta.env?.VITE_API_BASE_URL || '';
  } catch {
    raw = '';
  }
  return sanitizeUrl(raw);
}

/** A request to `url` got no HTTP answer at all (network error / timeout).
 *  If that is the URL in use, re-probe the candidates now -- ignoring the
 *  throttle -- so a PC that left the store LAN (e.g. moved to another Wi-Fi)
 *  fails over to the public URL within one probe. Without this a cached LAN
 *  URL was never re-checked: resolveApiBaseUrl() only re-probes while on the
 *  public fallback, so the app sat on the dead LAN address until restarted. */
export function reportHoUnreachable(url) {
  if (pinnedBuildUrl()) return;
  const candidates = getHoUrlCandidates();
  if (candidates.length < 2) return;
  const failed = String(url || '').trim().replace(/\/+$/, '');
  if (cachedActiveUrl && failed && failed !== cachedActiveUrl) return; // already moved on
  lastProbeAt = 0;
  refreshActiveUrlInBackground(candidates);
}

/** Resolves once any in-flight LAN/public probe has finished (tests, and
 *  callers that want the post-failover URL). */
export function settleHoProbe() {
  return probeInFlight || Promise.resolve();
}

export function resolveApiBaseUrl() {
  const pinned = pinnedBuildUrl();
  if (pinned) return pinned;

  const candidates = getHoUrlCandidates();
  // Only one real address configured (LAN === public, or one field blank) --
  // nothing to fail over between, so skip probing/health-checking entirely.
  if (candidates.length < 2) return candidates[0];

  if (!cachedActiveUrl) refreshActiveUrlInBackground(candidates);
  else if (cachedActiveUrl !== candidates[0]) refreshActiveUrlInBackground(candidates); // on the fallback -- keep checking for LAN recovery
  return cachedActiveUrl || candidates[0];
}
