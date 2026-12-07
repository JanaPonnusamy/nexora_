// Windows display resolution: list the modes of the monitor the app window is
// on and switch to one (Procurement ⚙ > Screen). Same Win32 calls as the
// installer's tools/lock-display-resolution.ps1, run through an inline
// PowerShell so nothing extra ships. Output is plain "|" lines, not JSON:
// Windows 7 store PCs have PowerShell 2.0 (no ConvertTo-Json).
// Identical copy in desktop/supplier-stock-client/electron/displayModes.cjs.
const { execFile } = require('node:child_process');
const { screen } = require('electron');

const CSHARP = `
using System;
using System.Text;
using System.Runtime.InteropServices;
public class NexoraDispModes {
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Ansi)]
    public struct DEVMODE {
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmDeviceName;
        public short dmSpecVersion; public short dmDriverVersion; public short dmSize; public short dmDriverExtra;
        public int dmFields;
        public int dmPositionX; public int dmPositionY; public int dmDisplayOrientation; public int dmDisplayFixedOutput;
        public short dmColor; public short dmDuplex; public short dmYResolution; public short dmTTOption; public short dmCollate;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string dmFormName;
        public short dmLogPixels; public int dmBitsPerPel; public int dmPelsWidth; public int dmPelsHeight;
        public int dmDisplayFlags; public int dmDisplayFrequency;
        public int dmICMMethod; public int dmICMIntent; public int dmMediaType; public int dmDitherType;
        public int dmReserved1; public int dmReserved2; public int dmPanningWidth; public int dmPanningHeight;
    }
    [StructLayout(LayoutKind.Sequential, CharSet=CharSet.Ansi)]
    public struct DISPLAY_DEVICE {
        public int cb;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=32)] public string DeviceName;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceString;
        public int StateFlags;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceID;
        [MarshalAs(UnmanagedType.ByValTStr, SizeConst=128)] public string DeviceKey;
    }
    [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern bool EnumDisplayDevices(string dev, uint i, ref DISPLAY_DEVICE dd, uint flags);
    [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern int EnumDisplaySettings(string dev, int mode, ref DEVMODE dm);
    [DllImport("user32.dll", CharSet=CharSet.Ansi)] public static extern int ChangeDisplaySettingsEx(string dev, ref DEVMODE dm, IntPtr hwnd, int flags, IntPtr param);

    static DEVMODE NewMode() { DEVMODE m = new DEVMODE(); m.dmSize = (short)Marshal.SizeOf(typeof(DEVMODE)); return m; }

    public static string List() {
        StringBuilder sb = new StringBuilder();
        DISPLAY_DEVICE d = new DISPLAY_DEVICE(); d.cb = Marshal.SizeOf(d);
        for (uint i = 0; EnumDisplayDevices(null, i, ref d, 0); i++) {
            if ((d.StateFlags & 1) != 0) {
                DEVMODE c = NewMode();
                if (EnumDisplaySettings(d.DeviceName, -1, ref c) != 0) {
                    sb.AppendLine("D|" + d.DeviceName + "|" + c.dmPositionX + "|" + c.dmPositionY + "|" + c.dmPelsWidth + "|" + c.dmPelsHeight + "|" + c.dmDisplayFrequency + "|" + c.dmBitsPerPel + "|" + (((d.StateFlags & 4) != 0) ? 1 : 0));
                    DEVMODE m = NewMode();
                    for (int j = 0; EnumDisplaySettings(d.DeviceName, j, ref m) != 0; j++) {
                        sb.AppendLine("M|" + d.DeviceName + "|" + m.dmPelsWidth + "|" + m.dmPelsHeight + "|" + m.dmDisplayFrequency + "|" + m.dmBitsPerPel + "|" + m.dmDisplayOrientation);
                    }
                }
            }
            d = new DISPLAY_DEVICE(); d.cb = Marshal.SizeOf(d);
        }
        return sb.ToString();
    }

    // 0 = changed, 1 = restart needed, negative = refused (mode left as is).
    public static int Set(string dev, int w, int h, int freq, int bpp) {
        DEVMODE m = NewMode();
        for (int j = 0; EnumDisplaySettings(dev, j, ref m) != 0; j++) {
            if (m.dmPelsWidth == w && m.dmPelsHeight == h && m.dmDisplayFrequency == freq && m.dmBitsPerPel == bpp) {
                m.dmFields = 0x80000 | 0x100000 | 0x40000 | 0x400000;
                int test = ChangeDisplaySettingsEx(dev, ref m, IntPtr.Zero, 2, IntPtr.Zero);
                if (test != 0) return test;
                return ChangeDisplaySettingsEx(dev, ref m, IntPtr.Zero, 1, IntPtr.Zero);
            }
            m = NewMode();
        }
        return -100;
    }
}
`;

function runPowerShell(script) {
  const encoded = Buffer.from(script, 'utf16le').toString('base64');
  return new Promise((resolve, reject) => {
    execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', encoded],
      { windowsHide: true, timeout: 30000, maxBuffer: 4 * 1024 * 1024 },
      (error, stdout, stderr) => (error ? reject(new Error(String(stderr || error.message).trim().slice(0, 300))) : resolve(String(stdout))));
  });
}

function psQuote(text) {
  return `'${String(text).replace(/'/g, "''")}'`;
}

// The monitor the window is on, as a Win32 desktop position (physical pixels).
function windowOrigin(win) {
  const display = win ? screen.getDisplayMatching(win.getBounds()) : screen.getPrimaryDisplay();
  let origin = { x: display.bounds.x, y: display.bounds.y };
  try { origin = screen.dipToScreenPoint(origin); } catch { /* not Windows */ }
  return { origin, scaleFactor: display.scaleFactor || 1 };
}

async function listModes(win) {
  if (process.platform !== 'win32') return { supported: false, modes: [] };
  const out = await runPowerShell(`Add-Type -TypeDefinition @"\n${CSHARP}\n"@\n[NexoraDispModes]::List()`);
  const devices = [];
  const modesByDevice = {};
  out.split(/\r?\n/).forEach((line) => {
    const p = line.trim().split('|');
    if (p[0] === 'D' && p.length >= 9) {
      devices.push({ device: p[1], x: +p[2], y: +p[3], width: +p[4], height: +p[5], frequency: +p[6], bpp: +p[7], primary: p[8] === '1' });
    } else if (p[0] === 'M' && p.length >= 7 && p[6] === '0') {
      (modesByDevice[p[1]] = modesByDevice[p[1]] || []).push({ width: +p[2], height: +p[3], frequency: +p[4], bpp: +p[5] });
    }
  });
  if (!devices.length) return { supported: false, modes: [] };
  const { origin, scaleFactor } = windowOrigin(win);
  const current = devices.find((d) => d.x === origin.x && d.y === origin.y) || devices.find((d) => d.primary) || devices[0];
  // One entry per resolution: the current refresh rate when the resolution
  // offers it, else its highest; full colour only.
  const all = modesByDevice[current.device] || [];
  const topBpp = all.reduce((max, m) => Math.max(max, m.bpp), 0);
  const byRes = new Map();
  all.filter((m) => m.bpp === topBpp && m.width >= 800 && m.height >= 600).forEach((m) => {
    const key = `${m.width}x${m.height}`;
    const have = byRes.get(key);
    const better = !have
      || (m.frequency === current.frequency && have.frequency !== current.frequency)
      || (have.frequency !== current.frequency && m.frequency > have.frequency);
    if (better) byRes.set(key, m);
  });
  const modes = [...byRes.values()].sort((a, b) => (b.width * b.height) - (a.width * a.height) || b.width - a.width);
  return {
    supported: true,
    device: current.device,
    scaleFactor,
    current: { width: current.width, height: current.height, frequency: current.frequency, bpp: current.bpp },
    // Largest = the panel's native resolution: the most rows on screen.
    recommended: modes[0] ? { width: modes[0].width, height: modes[0].height } : null,
    modes,
  };
}

async function setMode(win, { width, height }) {
  const info = await listModes(win);
  if (!info.supported) return { ok: false, error: 'Changing the resolution needs Windows.' };
  const mode = info.modes.find((m) => m.width === Number(width) && m.height === Number(height));
  if (!mode) return { ok: false, error: `${width} × ${height} is not offered by this display.` };
  const out = await runPowerShell(`Add-Type -TypeDefinition @"\n${CSHARP}\n"@\n[NexoraDispModes]::Set(${psQuote(info.device)}, ${mode.width}, ${mode.height}, ${mode.frequency}, ${mode.bpp})`);
  const code = parseInt(String(out).trim().split(/\r?\n/).pop(), 10);
  if (code === 0) return { ok: true };
  if (code === 1) return { ok: true, restart: true };
  return { ok: false, error: `Windows refused ${mode.width} × ${mode.height} (code ${Number.isNaN(code) ? '?' : code}).` };
}

module.exports = { listModes, setMode };
