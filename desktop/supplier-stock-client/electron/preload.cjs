// CommonJS preload (see main.cjs for why Electron 22 requires CJS here).
const { contextBridge, ipcRenderer, webFrame } = require('electron');
const { createHash } = require('node:crypto');
const os = require('node:os');

// App zoom (Procurement ⚙ > Screen). 'auto' scales the whole UI down on a
// window smaller than the 1366x700 design size, so a low-resolution PC shows
// the same panels instead of clipping them; a number is the operator's fixed
// choice. Saved per PC in localStorage (same origin as the page).
const ZOOM_KEY = 'nexora.desktop.uiZoom';
const DESIGN_WIDTH = 1366;
const DESIGN_HEIGHT = 700;
const AUTO_MIN_ZOOM = 0.8;

function savedZoom() {
  try {
    const v = localStorage.getItem(ZOOM_KEY);
    const n = Number(v);
    return v && v !== 'auto' && n >= 0.5 && n <= 1.5 ? n : 'auto';
  } catch {
    return 'auto';
  }
}

function applyZoom() {
  try {
    const mode = savedZoom();
    const zoom = webFrame.getZoomFactor();
    const fit = Math.min((window.innerWidth * zoom) / DESIGN_WIDTH, (window.innerHeight * zoom) / DESIGN_HEIGHT);
    const next = mode === 'auto' ? Math.min(1, Math.max(AUTO_MIN_ZOOM, fit)) : mode;
    if (Math.abs(next - zoom) > 0.005) webFrame.setZoomFactor(next);
  } catch {
    // Zoom is cosmetic; never let it break the preload.
  }
}
window.addEventListener('DOMContentLoaded', applyZoom);
window.addEventListener('resize', applyZoom);

const machineName = os.hostname();
const fingerprint = createHash('sha256')
  .update(`${machineName}|${os.platform()}|${os.arch()}|${os.userInfo().username}`)
  .digest('hex');

contextBridge.exposeInMainWorld('nexoraDesktop', {
  platform: process.platform,
  machineName,
  fingerprint,
  versions: {
    electron: process.versions.electron,
    chrome: process.versions.chrome,
    node: process.versions.node
  },
  isDev: () => ipcRenderer.invoke('dev:isDev'),
  setViewport: (width, height) => ipcRenderer.invoke('dev:setViewport', { width, height }),
  maximizeViewport: () => ipcRenderer.invoke('dev:maximizeViewport'),
  setTheme: (preference, resolvedTheme, background) => ipcRenderer.invoke('theme:setPreference', { preference, resolvedTheme, background }),
  requestAttention: () => ipcRenderer.invoke('window:attention'),
  refocus: () => ipcRenderer.invoke('window:refocus'),
  // Peer HO sign-in credentials, DPAPI-sealed in the main process.
  peerCredentials: {
    save: (credentials) => ipcRenderer.invoke('peer:saveCredentials', credentials),
    load: () => ipcRenderer.invoke('peer:loadCredentials'),
    clear: () => ipcRenderer.invoke('peer:clearCredentials')
  },
  // UI session persistence (one JSON file per name, in userData). UI state only.
  readSession: (name) => ipcRenderer.invoke('session:read', name),
  writeSession: (name, data) => ipcRenderer.invoke('session:write', name, data),
  sessionPath: (name) => ipcRenderer.invoke('session:path', name),
  // Store-side copy of this store's HO order cache (one file per store).
  orderCache: {
    read: (store) => ipcRenderer.invoke('orderCache:read', store),
    write: (store, data) => ipcRenderer.invoke('orderCache:write', store, data)
  },
  // Order Workspace export-to-disk.
  writeExportFile: (absolutePath, contentBase64) => ipcRenderer.invoke('export:writeFile', { absolutePath, contentBase64 }),
  openExportPath: (absolutePath) => ipcRenderer.invoke('export:openPath', { absolutePath }),
  chooseExportFolder: (defaultPath) => ipcRenderer.invoke('export:chooseFolder', { defaultPath }),
  // This store PC's own WhatsApp (electron/whatsapp.cjs).
  whatsapp: {
    setUser: (username) => ipcRenderer.invoke('wa:setUser', username),
    status: () => ipcRenderer.invoke('wa:status'),
    enable: () => ipcRenderer.invoke('wa:enable'),
    disable: () => ipcRenderer.invoke('wa:disable'),
    show: () => ipcRenderer.invoke('wa:show'),
    unlink: () => ipcRenderer.invoke('wa:unlink'),
    send: (payload) => ipcRenderer.invoke('wa:send', payload),
    log: () => ipcRenderer.invoke('wa:log'),
    // { query?, filter?: 'all'|'groups'|'contacts', refresh? } -> { chats: [{ name, kind }], error? }
    chats: (opts) => ipcRenderer.invoke('wa:chats', opts),
    readIncoming: (payload) => ipcRenderer.invoke('wa:readIncoming', payload),
    readFiles: (paths) => ipcRenderer.invoke('wa:readFiles', paths)
  },
  // Procurement's Web panel (electron/webPanel.cjs): per-store portal
  // sessions + saved logins (the password goes in, never comes back out) +
  // Chrome bookmarks import.
  web: {
    partitionFor: (store) => {
      const code = String(store || '').trim().toLowerCase().replace(/[^a-z0-9_-]/g, '_');
      return code ? `persist:web-panel-${code}` : 'persist:web-panel';
    },
    logins: (store) => ipcRenderer.invoke('web:logins', { store }),
    saveLogin: (payload) => ipcRenderer.invoke('web:saveLogin', payload),
    clearLogin: (store, url) => ipcRenderer.invoke('web:clearLogin', { store, url }),
  syncLogins: (store, items, fresh) => ipcRenderer.invoke('web:syncLogins', { store, items, fresh }),
    chromeBookmarks: () => ipcRenderer.invoke('web:chromeBookmarks'),
    openExternal: (url) => ipcRenderer.invoke('web:openExternal', { url })
  },
  // Register this PC's Device Controller with HO using the signed-in session.
  enrollController: (apiBaseUrl, token) => ipcRenderer.invoke('controller:enroll', { apiBaseUrl, token }),
  // Procurement ⚙ > Screen: Windows resolution of this monitor + app zoom.
  display: {
    modes: () => ipcRenderer.invoke('display:modes'),
    setMode: (width, height) => ipcRenderer.invoke('display:setMode', { width, height })
  },
  view: {
    getZoom: () => ({ mode: savedZoom(), factor: webFrame.getZoomFactor() }),
    setZoom: (mode) => {
      try { localStorage.setItem(ZOOM_KEY, mode === 'auto' ? 'auto' : String(Number(mode))); } catch { /* per-PC nicety */ }
      applyZoom();
      return { mode: savedZoom(), factor: webFrame.getZoomFactor() };
    }
  }
});
