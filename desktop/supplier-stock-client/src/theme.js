// Named palettes sit on top of the dark/light mode: data-theme stays "dark" or
// "light" (so every existing mode rule keeps working) and the palette only
// overrides the --nx-* colour tokens. Same colours as the NexTech MediQ themes.
const PALETTES = [
  { id: 'midnight-glass', label: 'Midnight Glass', mode: 'dark', bg: '#101D32', surface: '#162944', accent: '#2563EB', text: '#F8FAFC' },
  { id: 'ocean-blue', label: 'Ocean Blue', mode: 'dark', bg: '#06283A', surface: '#083848', accent: '#22C3D6', text: '#F8FAFC' },
  { id: 'graphite-pro', label: 'Graphite Pro', mode: 'dark', bg: '#1A1F27', surface: '#222831', accent: '#2563EB', text: '#F8FAFC' },
  { id: 'arctic-glass', label: 'Arctic Glass', mode: 'light', bg: '#F4F7FB', surface: '#FFFFFF', accent: '#2563EB', text: '#0B1730' },
  { id: 'aurora-light', label: 'Aurora Light', mode: 'light', bg: '#F4F7FB', surface: '#FFFFFF', accent: '#4F46E5', text: '#1A1744' },
  { id: 'emerald-night', label: 'Emerald Night', mode: 'dark', bg: '#0B1F1A', surface: '#11302A', accent: '#10B981', text: '#F0FDF4' },
  { id: 'royal-violet', label: 'Royal Violet', mode: 'dark', bg: '#17112B', surface: '#221A3F', accent: '#8B5CF6', text: '#F5F3FF' },
  { id: 'sunset-amber', label: 'Sunset Amber', mode: 'dark', bg: '#1F1611', surface: '#2B1F18', accent: '#F59E0B', text: '#FFF7ED' },
  { id: 'carbon-black', label: 'Carbon Black', mode: 'dark', bg: '#0A0A0B', surface: '#151518', accent: '#06B6D4', text: '#F4F4F5' },
  { id: 'crimson-night', label: 'Crimson Night', mode: 'dark', bg: '#1A0D12', surface: '#271420', accent: '#F43F5E', text: '#FFF1F2' },
  { id: 'forest-dark', label: 'Forest Dark', mode: 'dark', bg: '#0F1A12', surface: '#172619', accent: '#22C55E', text: '#F0FDF4' },
  { id: 'slate-steel', label: 'Slate Steel', mode: 'dark', bg: '#141A22', surface: '#1E2733', accent: '#60A5FA', text: '#F1F5F9' },
  { id: 'teal-deep', label: 'Deep Teal', mode: 'dark', bg: '#071E22', surface: '#0E2F35', accent: '#2DD4BF', text: '#ECFEFF' },
  { id: 'rose-light', label: 'Rose Light', mode: 'light', bg: '#FFF5F7', surface: '#FFFFFF', accent: '#DB2777', text: '#3B0A24' },
  { id: 'mint-light', label: 'Mint Light', mode: 'light', bg: '#F0FBF7', surface: '#FFFFFF', accent: '#0D9488', text: '#0B2A26' },
  { id: 'ivory-light', label: 'Warm Ivory', mode: 'light', bg: '#FBF7EF', surface: '#FFFDF8', accent: '#B45309', text: '#2B1D0E' },
  { id: 'lavender-light', label: 'Lavender Light', mode: 'light', bg: '#F5F3FF', surface: '#FFFFFF', accent: '#7C3AED', text: '#1E1B4B' },
  { id: 'sky-light', label: 'Sky Light', mode: 'light', bg: '#EFF8FF', surface: '#FFFFFF', accent: '#0369A1', text: '#0C2340' },
  { id: 'peach-light', label: 'Peach Light', mode: 'light', bg: '#FFF4EC', surface: '#FFFFFF', accent: '#EA580C', text: '#3A1A0A' },
  { id: 'sand-light', label: 'Sand Light', mode: 'light', bg: '#F4F1EA', surface: '#FFFFFF', accent: '#4D7C0F', text: '#26231A' },
];

export const PALETTE_LIST = Object.freeze(PALETTES.map(({ id, label, mode, accent }) => ({ id, label, mode, accent })));
const PALETTE_BY_ID = Object.fromEntries(PALETTES.map((p) => [p.id, p]));

export const THEME_PREFERENCES = ['dark', 'light', 'system', ...PALETTES.map((p) => p.id)];

function rgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
function mix(a, b, t) {
  const x = rgb(a);
  const y = rgb(b);
  return `#${x.map((v, i) => Math.round(v + (y[i] - v) * t).toString(16).padStart(2, '0')).join('')}`;
}
function rgba(hex, a) {
  const [r, g, b] = rgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

/** The --nx-* tokens a palette overrides; every other token keeps the mode's value. */
export function paletteVars(p) {
  const dark = p.mode === 'dark';
  const toward = dark ? '#FFFFFF' : '#000000';
  const accentHover = mix(p.accent, toward, dark ? 0.18 : 0.14);
  return {
    '--nx-canvas': p.bg,
    '--nx-surface': p.surface,
    '--nx-surface-raised': dark ? mix(p.surface, '#FFFFFF', 0.05) : p.surface,
    '--nx-surface-sunk': dark ? mix(p.bg, '#000000', 0.25) : mix(p.bg, '#000000', 0.03),
    '--nx-surface-hover': mix(p.surface, toward, dark ? 0.08 : 0.05),
    '--nx-sidebar': dark ? mix(p.bg, '#000000', 0.2) : mix(p.bg, '#FFFFFF', 0.4),
    '--nx-rule': mix(p.surface, toward, dark ? 0.14 : 0.1),
    '--nx-rule-strong': mix(p.surface, toward, dark ? 0.26 : 0.2),
    '--nx-text': p.text,
    '--nx-text-soft': mix(p.text, p.bg, 0.25),
    '--nx-text-muted': mix(p.text, p.bg, 0.45),
    '--nx-accent': p.accent,
    '--nx-accent-rgb': rgb(p.accent).join(', '),
    '--nx-surface-rgb': rgb(p.surface).join(', '),
    '--nx-accent-hover': accentHover,
    '--nx-accent-on': dark ? p.bg : '#FFFFFF',
    '--nx-accent-sunk': mix(p.accent, p.surface, dark ? 0.78 : 0.86),
    '--nx-accent-selected': mix(p.accent, p.surface, dark ? 0.64 : 0.72),
    '--nx-accent-ink': dark ? accentHover : mix(p.accent, '#000000', 0.3),
    '--nx-header': dark ? mix(p.bg, '#000000', 0.2) : p.text,
    '--nx-editable': mix(p.accent, p.surface, dark ? 0.88 : 0.93),
    '--nx-focus': rgba(p.accent, 0.45),
    '--erp-nav-active-bg': mix(p.accent, p.surface, dark ? 0.72 : 0.86),
    '--erp-nav-active-indicator': p.accent,
  };
}

const PALETTE_KEYS = Object.keys(paletteVars(PALETTES[0]));

export function normalizeThemePreference(value) {
  return THEME_PREFERENCES.includes(value) ? value : 'dark';
}

export function resolveTheme(preference, prefersDark) {
  const normalized = normalizeThemePreference(preference);
  if (PALETTE_BY_ID[normalized]) return PALETTE_BY_ID[normalized].mode;
  if (normalized !== 'system') return normalized;
  if (typeof prefersDark === 'boolean') return prefersDark ? 'dark' : 'light';
  if (typeof window !== 'undefined' && typeof window.matchMedia === 'function') {
    return window.matchMedia('(prefers-color-scheme: dark)').matches ? 'dark' : 'light';
  }
  return 'dark';
}

export function applyTheme(preference) {
  const theme = resolveTheme(preference);
  const root = document.documentElement;
  root.dataset.theme = theme;
  root.dataset.themePreference = normalizeThemePreference(preference);
  root.style.colorScheme = theme;
  root.dataset.backdrop = 'matte';
  root.dataset.watermark = 'pharmacy';
  const palette = PALETTE_BY_ID[normalizeThemePreference(preference)];
  for (const key of PALETTE_KEYS) root.style.removeProperty(key);
  if (palette) {
    root.dataset.palette = palette.id;
    for (const [key, value] of Object.entries(paletteVars(palette))) root.style.setProperty(key, value);
  } else {
    delete root.dataset.palette;
  }
  window.nexoraDesktop?.setTheme?.(normalizeThemePreference(preference), theme, palette ? palette.bg : null);
  return theme;
}
