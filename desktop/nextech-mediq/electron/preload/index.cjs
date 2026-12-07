'use strict';

const { contextBridge, ipcRenderer, webFrame } = require('electron');

// Fit-to-width: on a window narrower (or shorter) than the design size the
// whole UI is scaled down proportionally, so a small window shows the same
// layout as a large one (same columns, same panels) instead of reflowing or
// scrolling. Larger windows stay at 100%. webFrame is allowed in the sandboxed
// preload. Procurement ⚙ > Screen can pin a fixed zoom instead ('auto' = fit),
// saved per PC in localStorage (same origin as the page).
const DESIGN_WIDTH = 1536;
const DESIGN_HEIGHT = 760;
const MIN_ZOOM = 0.75;
const ZOOM_KEY = 'nexora.desktop.uiZoom';

function savedZoom() {
  try {
    const v = window.localStorage.getItem(ZOOM_KEY);
    const n = Number(v);
    return v && v !== 'auto' && n >= 0.5 && n <= 1.5 ? n : 'auto';
  } catch {
    return 'auto';
  }
}

function fitToWidth() {
  try {
    const mode = savedZoom();
    const zoom = webFrame.getZoomFactor();
    const fit = Math.min((window.innerWidth * zoom) / DESIGN_WIDTH, (window.innerHeight * zoom) / DESIGN_HEIGHT);
    const next = mode === 'auto' ? Math.min(1, Math.max(MIN_ZOOM, fit)) : mode;
    if (Math.abs(next - zoom) > 0.005) webFrame.setZoomFactor(next);
  } catch {
    // Zoom is cosmetic; never let it break the preload.
  }
}
window.addEventListener('DOMContentLoaded', fitToWidth);
window.addEventListener('resize', fitToWidth);

// Inlined, not required from ../ipc/channels.cjs: a sandboxed preload
// (webPreferences.sandbox: true) runs in Electron's restricted preload
// context, which cannot resolve a relative require() to a sibling project
// file outside its own directory. Keep this list identical to
// electron/ipc/channels.cjs — the main process's registerHandlers.cjs is
// the source of truth; this is a literal copy for the sandboxed context.
const IPC_CHANNELS = Object.freeze({
  APP_GET_VERSION: 'app:getVersion',
  APP_GET_PLATFORM_INFO: 'app:getPlatformInfo',
  THEME_GET_NATIVE: 'theme:getNative',
  THEME_SET_PREFERENCE: 'theme:setPreference',
  HEALTH_CHECK: 'app:healthCheck',
  SESSION_GET: 'session:get',
  SESSION_SET: 'session:set',
  SESSION_CLEAR: 'session:clear',
  UI_SESSION_PATH: 'session:path',
  UI_SESSION_READ: 'session:read',
  UI_SESSION_WRITE: 'session:write',
  EXPORT_WRITE_FILE: 'export:writeFile',
  EXPORT_OPEN_PATH: 'export:openPath',
  EXPORT_CHOOSE_FOLDER: 'export:chooseFolder',
  ORDER_CACHE_READ: 'orderCache:read',
  ORDER_CACHE_WRITE: 'orderCache:write',
  WINDOW_ATTENTION: 'window:attention',
  WINDOW_REFOCUS: 'window:refocus',
  DISPLAY_MODES: 'display:modes',
  DISPLAY_SET_MODE: 'display:setMode',
});

// Only these specific, named functions are exposed to the renderer.
// No generic ipcRenderer.invoke passthrough is exposed — every call here
// is a fixed channel from the allowlist, with no caller-supplied channel
// string, so the renderer cannot invoke an arbitrary IPC channel.
contextBridge.exposeInMainWorld('nextechMediq', {
  app: {
    getVersion: () => ipcRenderer.invoke(IPC_CHANNELS.APP_GET_VERSION),
    getPlatformInfo: () => ipcRenderer.invoke(IPC_CHANNELS.APP_GET_PLATFORM_INFO),
    healthCheck: () => ipcRenderer.invoke(IPC_CHANNELS.HEALTH_CHECK),
  },
  theme: {
    getNative: () => ipcRenderer.invoke(IPC_CHANNELS.THEME_GET_NATIVE),
    setPreference: (preference) => ipcRenderer.invoke(IPC_CHANNELS.THEME_SET_PREFERENCE, preference),
  },
  session: {
    get: () => ipcRenderer.invoke(IPC_CHANNELS.SESSION_GET),
    set: (session) => ipcRenderer.invoke(IPC_CHANNELS.SESSION_SET, session),
    clear: () => ipcRenderer.invoke(IPC_CHANNELS.SESSION_CLEAR),
  },
});

// Ported Order Workspace/Procurement code (OwExportKit.js etc., copied
// verbatim from supplier-stock-client) calls window.nexoraDesktop.* directly.
// Exposed as a second bridge, backed by the same main-process handlers
// registered above, so that code runs unmodified instead of silently
// no-op'ing into the browser-download/localStorage fallback paths.
contextBridge.exposeInMainWorld('nexoraDesktop', {
  readSession: (name) => ipcRenderer.invoke(IPC_CHANNELS.UI_SESSION_READ, name),
  writeSession: (name, data) => ipcRenderer.invoke(IPC_CHANNELS.UI_SESSION_WRITE, name, data),
  sessionPath: (name) => ipcRenderer.invoke(IPC_CHANNELS.UI_SESSION_PATH, name),
  writeExportFile: (absolutePath, contentBase64) =>
    ipcRenderer.invoke(IPC_CHANNELS.EXPORT_WRITE_FILE, { absolutePath, contentBase64 }),
  openExportPath: (absolutePath) => ipcRenderer.invoke(IPC_CHANNELS.EXPORT_OPEN_PATH, { absolutePath }),
  chooseExportFolder: (defaultPath) => ipcRenderer.invoke(IPC_CHANNELS.EXPORT_CHOOSE_FOLDER, { defaultPath }),
  requestAttention: () => ipcRenderer.invoke(IPC_CHANNELS.WINDOW_ATTENTION),
  refocus: () => ipcRenderer.invoke(IPC_CHANNELS.WINDOW_REFOCUS),
  // The signed-in user's own WhatsApp (electron/main/whatsapp.cjs), same bridge as the Stock Client.
  whatsapp: {
    setUser: (username) => ipcRenderer.invoke('wa:setUser', username),
    status: () => ipcRenderer.invoke('wa:status'),
    enable: () => ipcRenderer.invoke('wa:enable'),
    disable: () => ipcRenderer.invoke('wa:disable'),
    show: () => ipcRenderer.invoke('wa:show'),
    unlink: () => ipcRenderer.invoke('wa:unlink'),
    send: (payload) => ipcRenderer.invoke('wa:send', payload),
    log: () => ipcRenderer.invoke('wa:log'),
    chats: (opts) => ipcRenderer.invoke('wa:chats', opts),
    readFiles: (paths) => ipcRenderer.invoke('wa:readFiles', paths),
  },
  // Supplier-portal Web panel (electron/main/webPanel.cjs): per-store portal
  // sessions + saved logins (the password goes in, never comes back out).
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
    openExternal: (url) => ipcRenderer.invoke('web:openExternal', { url }),
  },
  orderCache: {
    read: (store) => ipcRenderer.invoke(IPC_CHANNELS.ORDER_CACHE_READ, store),
    write: (store, data) => ipcRenderer.invoke(IPC_CHANNELS.ORDER_CACHE_WRITE, store, data),
  },
  // Procurement ⚙ > Screen: Windows resolution of this monitor + app zoom.
  display: {
    modes: () => ipcRenderer.invoke(IPC_CHANNELS.DISPLAY_MODES),
    setMode: (width, height) => ipcRenderer.invoke(IPC_CHANNELS.DISPLAY_SET_MODE, { width, height }),
  },
  view: {
    getZoom: () => ({ mode: savedZoom(), factor: webFrame.getZoomFactor() }),
    setZoom: (mode) => {
      try { window.localStorage.setItem(ZOOM_KEY, mode === 'auto' ? 'auto' : String(Number(mode))); } catch { /* per-PC nicety */ }
      fitToWidth();
      return { mode: savedZoom(), factor: webFrame.getZoomFactor() };
    },
  },
});
