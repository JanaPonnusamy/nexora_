// CommonJS entry point. Electron 22 (the last release supporting Windows 7/8)
// does not support ESM main-process entry points - that only arrived in
// Electron 28 - so the main and preload scripts are plain CommonJS. The
// renderer (dist/) is still an ES-module bundle loaded via file://, which is
// fine on Electron 22's Chromium.
const path = require('node:path');
const http = require('node:http');
const fs = require('node:fs');
const { app, BrowserWindow, shell, ipcMain, nativeTheme, Menu, dialog, screen, safeStorage } = require('electron');
const storeWhatsApp = require('./whatsapp.cjs');
const displayModes = require('./displayModes.cjs');
const webPanel = require('./webPanel.cjs');
// electron-updater's `autoUpdater` export is a lazy getter that constructs an
// NsisUpdater the first time it's touched -- requiring it (and destructuring
// autoUpdater out of it) at module load time can hang/throw before app is
// ready. Required lazily inside initAutoUpdates() instead, and wrapped so a
// broken updater never takes the whole app down with it (it's a background
// nicety, not core functionality).

if (!app.isPackaged) {
  app.setPath('userData', path.join(app.getPath('temp'), 'nexora-supplier-stock-client-dev'));
}

app.commandLine.appendSwitch('disable-gpu');
app.commandLine.appendSwitch('disable-gpu-compositing');
app.commandLine.appendSwitch('disable-software-rasterizer');
app.disableHardwareAcceleration();

const isDev = !app.isPackaged;

function canReachDevServer(port) {
  return new Promise((resolve) => {
    const req = http.get(
      {
        host: '127.0.0.1',
        port,
        path: '/',
        timeout: 1500,
      },
      (res) => {
        res.resume();
        resolve(res.statusCode >= 200 && res.statusCode < 500);
      }
    );
    req.on('timeout', () => {
      req.destroy();
      resolve(false);
    });
    req.on('error', () => resolve(false));
  });
}

ipcMain.handle('dev:isDev', () => isDev);

// --------------------------------------------------------------------------
// UI session persistence (Label Exporter, spec Parts 9-15).
// Exactly ONE file per named session, in the app's userData dir. UI state
// only — never product/review/business data (that lives in the backend DB).
// Every write overwrites the same file (no history). Reads tolerate a
// missing/corrupt file by returning null so the renderer falls back to
// clean defaults.
// --------------------------------------------------------------------------
function sessionFilePath(name) {
  const safe = String(name || '').replace(/[^a-z0-9._-]/gi, '');
  if (!safe) return null;
  return path.join(app.getPath('userData'), safe);
}

ipcMain.handle('session:path', (_event, name) => sessionFilePath(name));

ipcMain.handle('session:read', (_event, name) => {
  const file = sessionFilePath(name);
  if (!file) return null;
  try {
    const raw = fs.readFileSync(file, 'utf8');
    return JSON.parse(raw);
  } catch {
    return null; // missing or corrupt -> clean defaults
  }
});

ipcMain.handle('session:write', (_event, name, data) => {
  const file = sessionFilePath(name);
  if (!file) return false;
  try {
    fs.mkdirSync(path.dirname(file), { recursive: true });
    fs.writeFileSync(file, JSON.stringify(data, null, 2), 'utf8');
    return true;
  } catch {
    return false;
  }
});

// --------------------------------------------------------------------------
// Peer HO sign-in (orderNoticeSender.js): the user's credentials, sealed with
// Windows DPAPI (safeStorage) for this Windows user only, so the app can sign
// in to a peer HO (e.g. .32) again when its 12-hour token runs out overnight.
// Saved at sign-in, removed at sign-out.
// --------------------------------------------------------------------------
const peerCredentialsPath = () => path.join(app.getPath('userData'), 'peer-credentials.bin');

ipcMain.handle('peer:saveCredentials', (_event, credentials) => {
  try {
    if (!safeStorage.isEncryptionAvailable()) return false;
    const { username, password } = credentials || {};
    if (!username || !password) return false;
    fs.writeFileSync(peerCredentialsPath(), safeStorage.encryptString(JSON.stringify({ username, password })));
    return true;
  } catch {
    return false;
  }
});

ipcMain.handle('peer:loadCredentials', () => {
  try {
    return JSON.parse(safeStorage.decryptString(fs.readFileSync(peerCredentialsPath())));
  } catch {
    return null;
  }
});

ipcMain.handle('peer:clearCredentials', () => {
  try { fs.rmSync(peerCredentialsPath(), { force: true }); } catch { /* already gone */ }
  return true;
});

// --------------------------------------------------------------------------
// Store-side copy of this store's HO order cache (backend legacy_order/
// order_cache). ONE file per store in userData\order_cache, replaced whole
// each time HO builds a new order's cache -- never accumulates. Written to a
// temp file then renamed so a crash mid-write never leaves a half file.
// --------------------------------------------------------------------------
function orderCacheFilePath(store) {
  const safe = String(store || '').trim().toUpperCase().replace(/[^A-Z0-9_-]/g, '_');
  if (!safe) return null;
  return path.join(app.getPath('userData'), 'order_cache', `order_cache_${safe}.json`);
}

ipcMain.handle('orderCache:read', (_event, store) => {
  const file = orderCacheFilePath(store);
  if (!file) return null;
  try {
    return JSON.parse(fs.readFileSync(file, 'utf8'));
  } catch {
    return null;
  }
});

ipcMain.handle('orderCache:write', (_event, store, data) => {
  const file = orderCacheFilePath(store);
  if (!file) throw new Error('No store given.');
  fs.mkdirSync(path.dirname(file), { recursive: true });
  const tmp = `${file}.tmp`;
  fs.writeFileSync(tmp, JSON.stringify(data), 'utf8');
  fs.renameSync(tmp, file);
  return file;
});

// --------------------------------------------------------------------------
// Order Workspace export-to-disk (Excel/CSV written straight to a chosen
// folder, not a browser-style "Downloads" prompt — the operator wants the
// same file landing in a predictable D:\Export Order\ddmmyy\<order no>\
// structure every time, like the legacy VB.NET app did).
// --------------------------------------------------------------------------

// --------------------------------------------------------------------------
// Device Controller enrollment. The installer sets up the SYSTEM-level
// NexoraDeviceController service; it cannot register itself with HO (it has
// no login), so after a user signs in here we register the controller's
// PUBLIC key with HO using that user's session and drop the resulting
// device_id in the controller's inbox. The controller only adopts it after
// HO accepts a challenge signed with its own private key.
// --------------------------------------------------------------------------
const CONTROLLER_DIR = path.join(process.env.ProgramData || 'C:\\ProgramData', 'Nexora', 'DeviceController');
const { enrollmentPlan } = require('./enrollmentGuard.cjs');

function postJson(urlString, body, token) {
  return new Promise((resolve, reject) => {
    const url = new URL(urlString);
    const lib = url.protocol === 'https:' ? require('node:https') : http;
    const payload = JSON.stringify(body);
    const req = lib.request(url, {
      method: 'POST',
      timeout: 20000,
      headers: {
        'Content-Type': 'application/json',
        'Content-Length': Buffer.byteLength(payload),
        Authorization: `Bearer ${token}`
      }
    }, (res) => {
      let data = '';
      res.on('data', (chunk) => { data += chunk; });
      res.on('end', () => {
        if (res.statusCode >= 400) return reject(new Error(`HTTP ${res.statusCode}: ${data.slice(0, 200)}`));
        try { resolve(JSON.parse(data)); } catch { reject(new Error('invalid JSON from HO')); }
      });
    });
    req.on('timeout', () => req.destroy(new Error('timeout')));
    req.on('error', reject);
    req.end(payload);
  });
}

ipcMain.handle('controller:enroll', async (_event, { apiBaseUrl, token }) => {
  try {
    const signedOut = enrollmentPlan({ apiBaseUrl, token });
    if (signedOut.action === 'skip') return { ok: signedOut.ok, reason: signedOut.reason };
    const publicKey = fs.readFileSync(path.join(CONTROLLER_DIR, 'device_public_key.pem'), 'utf8');
    const fingerprint = fs.readFileSync(path.join(CONTROLLER_DIR, 'device_fingerprint.txt'), 'utf8').trim();
    const base = String(apiBaseUrl).replace(/\/+$/, '');
    const markerFile = path.join(app.getPath('userData'), 'device-controller-enrolled.json');
    const marker = `${base}|${fingerprint}|${publicKey.length}|${publicKey.slice(-40)}`;
    let storedMarker = '';
    try { storedMarker = fs.readFileSync(markerFile, 'utf8'); } catch { /* not enrolled from this profile yet */ }
    const plan = enrollmentPlan({ apiBaseUrl, token, storedMarker, nextMarker: marker });
    if (plan.action === 'skip') return { ok: true, skipped: true };
    const result = await postJson(`${base}/api/auth/device/register`, {
      device_fingerprint: fingerprint,
      public_key: publicKey,
      key_algo: 'ED25519',
      machine_name: require('node:os').hostname(),
      app_type: 'device_controller',
      app_version: app.getVersion()
    }, token);
    fs.mkdirSync(path.join(CONTROLLER_DIR, 'inbox'), { recursive: true });
    fs.writeFileSync(path.join(CONTROLLER_DIR, 'inbox', 'enrollment.json'),
      JSON.stringify({ device_id: result.device_id, ho_urls: [base] }), 'utf8');
    fs.writeFileSync(markerFile, marker, 'utf8');
    return { ok: true, device_id: result.device_id };
  } catch (error) {
    // Controller not installed on this PC, or HO unreachable: never block the app.
    return { ok: false, reason: error.message };
  }
});

// Writes base64 `content` to `absolutePath`, creating any missing parent
// folders (date/order-no subfolders) along the way. Returns the final path
// actually written, or throws so the renderer can show a real error instead
// of silently losing the export.
ipcMain.handle('export:writeFile', (_event, { absolutePath, contentBase64 }) => {
  if (!absolutePath) throw new Error('No destination path given.');
  fs.mkdirSync(path.dirname(absolutePath), { recursive: true });
  fs.writeFileSync(absolutePath, Buffer.from(contentBase64, 'base64'));
  return absolutePath;
});

// Opens an exported file in its default app (Excel for .xls/.xlsx/.csv) or an
// export folder in Explorer. Restricted to those so the renderer can't use it
// to launch arbitrary executables.
ipcMain.handle('export:openPath', async (_event, { absolutePath }) => {
  if (!absolutePath || !fs.existsSync(absolutePath)) return 'File not found.';
  const isDir = fs.statSync(absolutePath).isDirectory();
  if (!isDir && !/\.(xls|xlsx|csv)$/i.test(absolutePath)) return 'Unsupported file type.';
  return shell.openPath(absolutePath);
});

// Native "choose a folder" dialog, seeded at the operator's current default
// (or the D:\Export Order fallback) so changing it is a couple of clicks,
// not a typed path.
ipcMain.handle('export:chooseFolder', async (event, { defaultPath }) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  const result = await dialog.showOpenDialog(win, {
    title: 'Choose export folder',
    defaultPath: defaultPath || undefined,
    properties: ['openDirectory', 'createDirectory']
  });
  if (result.canceled || !result.filePaths.length) return null;
  return result.filePaths[0];
});

ipcMain.handle('dev:setViewport', (event, { width, height }) => {
  if (!isDev) return;
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win) return;
  if (win.isMaximized()) win.unmaximize();
  win.setContentSize(width, height);
});

ipcMain.handle('dev:maximizeViewport', (event) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (win) win.maximize();
});

// Procurement ⚙ > Screen: this monitor's Windows resolutions, and switching
// to one. The window is re-maximized after a switch so it fills the new size.
ipcMain.handle('display:modes', async (event) => {
  try {
    return await displayModes.listModes(BrowserWindow.fromWebContents(event.sender));
  } catch (error) {
    return { supported: false, modes: [], error: error.message };
  }
});

ipcMain.handle('display:setMode', async (event, { width, height } = {}) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  try {
    const result = await displayModes.setMode(win, { width, height });
    if (result.ok && win && !win.isDestroyed()) setTimeout(() => { if (!win.isDestroyed()) win.maximize(); }, 600);
    return result;
  } catch (error) {
    return { ok: false, error: error.message };
  }
});

// A new order is ready: bring the app to the front (restore if minimized)
// and flash the taskbar button until the PM looks at it.
ipcMain.handle('window:attention', (event) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win) return;
  if (win.isMinimized()) win.restore();
  // Full screen for the order (owner 2026-12-16): the progress card and the
  // order image open on a maximized window.
  if (!win.isMaximized()) win.maximize();
  win.show();
  win.setAlwaysOnTop(true);
  win.focus();
  win.setAlwaysOnTop(false);
  // The window is focused but the page is not, so typing did nothing (the
  // supplier box stayed dead after a new order came in) until a restart.
  win.webContents.focus();
  win.flashFrame(true);
  win.once('focus', () => win.flashFrame(false));
});

// Electron can leave the page without keyboard focus after a native dialog
// (window.confirm/alert) or a webview; blur + focus hands it back.
ipcMain.handle('window:refocus', (event) => {
  const win = BrowserWindow.fromWebContents(event.sender);
  if (!win || win.isDestroyed()) return;
  win.blur();
  win.focus();
  win.webContents.focus();
});

ipcMain.handle('theme:setPreference', (event, { preference, resolvedTheme, background }) => {
  // Named palettes are a light or dark mode with their own colours.
  const nextPreference = ['light', 'dark', 'system'].includes(preference) ? preference : (resolvedTheme === 'light' ? 'light' : 'dark');
  nativeTheme.themeSource = nextPreference;

  const win = BrowserWindow.fromWebContents(event.sender);
  if (win) win.setBackgroundColor(/^#[0-9a-f]{6}$/i.test(background || '') ? background : (resolvedTheme === 'dark' ? '#0B1220' : '#F4F7FB'));
});

async function createWindow() {
  const win = new BrowserWindow({
    // Target display size: the app is designed for 1366x768. useContentSize
    // makes the WEB CONTENT exactly 1366x768 (the chrome/title bar is extra),
    // so the layout matches the design target on install. Resizable is left on
    // (default) so it still works on larger/smaller screens.
    width: 1366,
    height: 768,
    useContentSize: true,
    minWidth: 1024,
    minHeight: 700,
    center: true,
    title: 'NexTech Supplier Stock',
    backgroundColor: '#0B1220',
    webPreferences: {
      preload: path.join(__dirname, 'preload.cjs'),
      contextIsolation: true,
      nodeIntegration: false,
      sandbox: false,
      // Procurement's Web panel (supplier portals). Every <webview> is
      // locked down in webPanel.attach (no preload/Node, sandboxed, http(s)).
      webviewTag: true
    }
  });
  webPanel.attach(win);

  win.webContents.setWindowOpenHandler(({ url }) => {
    // window.open('', '_blank') (label-queue print sheet) resolves to
    // 'about:blank' — let that open as a real popup window instead of
    // routing it through shell.openExternal, which hands 'about:' off to
    // Windows and pops "Get an app to open this 'about' link". Only genuine
    // http(s) links should leave the app via the OS shell.
    if (/^https?:/i.test(url)) {
      shell.openExternal(url);
      return { action: 'deny' };
    }
    return { action: 'allow' };
  });

  // Open at the 1366x768 design size (centered) instead of maximizing, so the
  // installed app presents the intended layout. The user can still maximize.
  // A screen whose work area is smaller than that (1366x768 laptops,
  // 1280x720, 125-150% Windows scaling) opens maximized instead, so nothing
  // hangs off the bottom of the screen.
  win.once('ready-to-show', () => {
    const area = screen.getDisplayMatching(win.getBounds()).workAreaSize;
    const [outerW, outerH] = win.getSize();
    if (outerW > area.width || outerH > area.height) win.maximize();
    win.show();
  });
  // The hidden store-WhatsApp window would otherwise keep the app alive
  // (window-all-closed never fires) after the operator closes the app.
  win.on('closed', () => storeWhatsApp.shutdown());

  if (isDev) {
    const devPort = process.env.NEXORA_DEV_PORT || 5173;
    const useDevServer = await canReachDevServer(devPort);
    if (useDevServer) {
      win.webContents.session.clearCache().finally(() => {
        win.loadURL(`http://127.0.0.1:${devPort}`);
      });
      // Detached (own window) rather than docked right: a right-docked panel
      // steals ~1/3 of the renderer width, which compressed the store grid and
      // clipped the Billing History columns during development. Detached keeps
      // devtools available without distorting the 1366-wide layout.
      // Detached DevTools creates another Chromium renderer and was being
      // opened on every development launch, even when nobody needed it. Keep
      // F12/Ctrl+Shift+I available and allow explicit opt-in for diagnostics.
      if (process.env.NEXORA_OPEN_DEVTOOLS === '1') {
        win.webContents.openDevTools({ mode: 'detach' });
      }
    } else {
      win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
    }
  } else {
    win.loadFile(path.join(__dirname, '..', 'dist', 'index.html'));
  }
}

// Remote updates are now owned by the SYSTEM-level NexoraStockClientWatchdog
// service (store_agent_setup/stock_client_watchdog_service.py), NOT by the app
// updating itself. The watchdog polls HO for the version AUTHORIZED for this
// store, verifies the signed package (sha256 + Ed25519), closes this GUI, runs
// the installer, health-checks, and rolls back on failure -- a running app
// cannot safely replace itself, and self-install-on-quit gave HO no per-store
// authorization, no verification, and no rollback. electron-updater's
// self-install path is intentionally disabled; the dependency is kept only so
// older installs that still call this can no-op cleanly.
function initAutoUpdates() {
  // No-op by design. See the comment above: updates are handled out-of-process
  // by the watchdog service, with HO authorization + integrity + rollback.
}

app.whenReady().then(() => {
  // Drop the native menu bar (File/Edit/View/Window/Help). This is a
  // single-purpose kiosk-style app, and the menu bar ate ~20px of vertical
  // space at the top — enough that a maximized window on a 1366×768 laptop
  // clipped the last store row. DevTools stays reachable via F12/Ctrl+Shift+I.
  Menu.setApplicationMenu(null);
  storeWhatsApp.init();
  webPanel.init();
  createWindow();
  initAutoUpdates();

  app.on('activate', () => {
    if (BrowserWindow.getAllWindows().length === 0) {
      createWindow();
    }
  });
});

app.on('window-all-closed', () => {
  if (process.platform !== 'darwin') {
    app.quit();
  }
});
