const SETTINGS_KEY = 'nexora.desktop.settings';
const SESSION_KEY = 'nexora.desktop.session';
const PEER_SESSIONS_KEY = 'nexora.desktop.peerSessions';

const defaultSettings = {
  serverMode: 'LAN',
  // Default to the HO server on the LAN so a fresh install connects with no
  // manual Settings step. Override per-PC in Settings for remote/static-IP stores.
  apiBaseUrl: 'http://192.168.10.73:8000',
  bootstrapUrl: '',
  tenantId: '',
  storeId: '',
  storeName: '',
  storeOrder: [],
  // Device-activation id (from POST /api/desktop-client/activate/request). The
  // app polls /config by this id until HO approves and assigns the store.
  clientId: '',
  similarSearchChars: 6,
  themePreference: 'dark',
  // Default GET timeout for api/client.js requests, in seconds. Exposed in
  // Settings so a store whose link to the HO is slow/flaky can raise it
  // without waiting on an app rebuild - see client.js's FAST_RETRY_TIMEOUT_MS
  // for why a dead connection still fails fast regardless of this value.
  requestTimeoutSec: 120,
  // Super admin: other HOs whose order images + morning alerts this app's
  // WhatsApp also sends: an HO URL (e.g. http://192.168.10.32:8000, signed in
  // to with the same credentials) or, on the platform HO, an HO code (HO32).
  whatsappPeerHos: ''
};

function todayKey() {
  return new Date().toISOString().slice(0, 10);
}

// Dev-only override: when set, always wins over both the default and
// whatever's saved in localStorage, so `npm run dev` can point at a specific
// backend (e.g. the one actively being tested) without touching Settings or
// leaving a stray override in the built/installed app, which never reads
// import.meta.env.DEV as true.
// Vite defines import.meta.env. Plain Node (node --test) does not, so a missing
// env means "no dev override" — the same result as a production build.
const viteEnv = import.meta.env ?? {};
const DEV_API_BASE_URL = viteEnv.DEV ? (viteEnv.VITE_DEV_API_BASE_URL || '') : '';

export function loadSettings() {
  try {
    const stored = { ...defaultSettings, ...JSON.parse(localStorage.getItem(SETTINGS_KEY) || '{}') };
    return DEV_API_BASE_URL ? { ...stored, apiBaseUrl: DEV_API_BASE_URL } : stored;
  } catch {
    return DEV_API_BASE_URL ? { ...defaultSettings, apiBaseUrl: DEV_API_BASE_URL } : defaultSettings;
  }
}

export function saveSettings(settings) {
  const next = { ...defaultSettings, ...settings };
  localStorage.setItem(SETTINGS_KEY, JSON.stringify(next));
  return next;
}

export function loadSession() {
  try {
    const session = JSON.parse(localStorage.getItem(SESSION_KEY) || 'null');
    if (!session || session.loginDate !== todayKey()) {
      localStorage.removeItem(SESSION_KEY);
      return null;
    }
    return session;
  } catch {
    localStorage.removeItem(SESSION_KEY);
    return null;
  }
}

export function saveSession(payload) {
  const session = { ...payload, loginDate: todayKey() };
  localStorage.setItem(SESSION_KEY, JSON.stringify(session));
  return session;
}

export function clearSession() {
  localStorage.removeItem(SESSION_KEY);
  localStorage.removeItem(PEER_SESSIONS_KEY);
  window.nexoraDesktop?.peerCredentials?.clear?.().catch(() => {});
}

// Sessions on the peer HOs in Settings (keyed by URL). Not tied to the day:
// the sender keeps sending overnight while this app stays signed in, and signs
// in to a peer again when its session is old (orderNoticeSender.js). Dropped
// at sign-out.
export function loadPeerSessions() {
  try {
    const all = JSON.parse(localStorage.getItem(PEER_SESSIONS_KEY) || 'null');
    return (all && all.sessions) || {};
  } catch {
    return {};
  }
}

export function savePeerSession(baseUrl, session) {
  const sessions = { ...loadPeerSessions() };
  if (session) sessions[baseUrl] = { ...session, savedAt: Date.now() };
  else delete sessions[baseUrl];
  localStorage.setItem(PEER_SESSIONS_KEY, JSON.stringify({ sessions }));
}
