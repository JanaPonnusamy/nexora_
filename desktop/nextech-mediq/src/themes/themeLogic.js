// Theme ids are the persisted preference. `system` follows the OS and
// resolves to a concrete glass theme. Legacy `dark` / `light` values from
// the earlier toggle still load.

export const THEME_IDS = Object.freeze([
  'midnight-glass',
  'arctic-glass',
  'ocean-blue',
  'graphite-pro',
  'aurora-light',
  'emerald-night',
  'royal-violet',
  'sunset-amber',
  'carbon-black',
  'rose-light',
  'mint-light',
  'ivory-light',
  'crimson-night',
  'forest-dark',
  'slate-steel',
  'teal-deep',
  'lavender-light',
  'sky-light',
  'peach-light',
  'sand-light',
]);

export const DEFAULT_THEME_PREFERENCE = 'midnight-glass';

const LEGACY = Object.freeze({
  dark: 'midnight-glass',
  light: 'arctic-glass',
});

// ---- Colour helpers (pure; Electron 22 has no color-mix()) -----------------

const HEX_RE = /^#([0-9a-f]{6})$/i;

export function isHexColor(value) {
  return HEX_RE.test(String(value || '').trim());
}

function toRgb(hex) {
  const m = HEX_RE.exec(String(hex).trim());
  if (!m) return [0, 0, 0];
  const n = parseInt(m[1], 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}

function toHex([r, g, b]) {
  return `#${[r, g, b].map((v) => Math.round(Math.max(0, Math.min(255, v))).toString(16).padStart(2, '0')).join('').toUpperCase()}`;
}

/** `a` blended toward `b` by `t` (0 = a, 1 = b). */
export function mixHex(a, b, t) {
  const x = toRgb(a);
  const y = toRgb(b);
  return toHex(x.map((v, i) => v + (y[i] - v) * t));
}

function alpha(hex, a) {
  const [r, g, b] = toRgb(hex);
  return `rgba(${r}, ${g}, ${b}, ${a})`;
}

function channel(v) {
  const c = v / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

export function luminance(hex) {
  const [r, g, b] = toRgb(hex);
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

/** WCAG contrast ratio between two hex colours (1 to 21). */
export function contrastRatio(a, b) {
  const [hi, lo] = [luminance(a), luminance(b)].sort((x, y) => y - x);
  return (hi + 0.05) / (lo + 0.05);
}

/**
 * A complete theme from the five colours a person picks in the theme maker.
 * Every other token (hover, sunk, borders, muted text, accent tints, status
 * colours) is derived, so a custom theme styles every screen like a built-in one.
 */
export function deriveTheme({ id, label, mode, bg, surface, accent, accent2, text }) {
  const dark = mode !== 'light';
  const white = '#FFFFFF';
  const black = '#000000';
  return {
    id,
    label: String(label || 'Custom theme').slice(0, 40),
    mode: dark ? 'dark' : 'light',
    custom: String(id).startsWith('custom-'),
    bg,
    panel: dark ? alpha(surface, 0.82) : surface,
    elevated: dark ? mixHex(surface, text, 0.08) : mixHex(bg, accent, 0.06),
    border: dark ? alpha(text, 0.14) : mixHex(surface, text, 0.35),
    text,
    textSecondary: mixHex(text, bg, dark ? 0.18 : 0.12),
    muted: mixHex(text, bg, dark ? 0.4 : 0.3),
    accent,
    accentHover: dark ? mixHex(accent, white, 0.12) : mixHex(accent, black, 0.12),
    cyan: accent2,
    navy: bg,
    navyDeep: mixHex(bg, black, dark ? 0.25 : 0.05),
    glassBg: dark ? alpha(surface, 0.74) : surface,
    glassBorder: dark ? alpha(text, 0.16) : mixHex(surface, text, 0.35),
    tableBg: surface,
    surface,
    surfaceRaised: dark ? mixHex(surface, text, 0.05) : surface,
    surfaceSunk: dark ? mixHex(bg, black, 0.12) : mixHex(bg, text, 0.03),
    surfaceHover: dark ? mixHex(surface, text, 0.09) : mixHex(surface, accent, 0.08),
    rule: dark ? alpha(text, 0.2) : mixHex(surface, text, 0.16),
    textOn: luminance(accent) > 0.45 ? mixHex(bg, black, 0.4) : white,
    accentSunk: dark ? alpha(accent, 0.22) : mixHex(accent, white, 0.86),
    accentInk: dark ? mixHex(accent, white, 0.45) : mixHex(accent, black, 0.2),
    success: dark ? '#34D399' : '#059669',
    warning: dark ? '#FBBF24' : '#D97706',
    danger: dark ? '#F87171' : '#DC2626',
    info: accent2,
    shadow: dark ? '0 12px 32px rgba(0, 0, 0, 0.38)' : `0 10px 28px ${alpha(text, 0.1)}`,
  };
}

const BASE_THEMES = {
  'midnight-glass': {
    id: 'midnight-glass',
    label: 'Midnight Glass',
    mode: 'dark',
    bg: '#101D32',
    panel: 'rgba(22, 41, 68, 0.78)',
    elevated: '#1B3354',
    border: 'rgba(255, 255, 255, 0.14)',
    text: '#F8FAFC',
    textSecondary: '#C5D0E0',
    muted: '#94A3B8',
    accent: '#2563EB',
    accentHover: '#1D4ED8',
    cyan: '#22C3D6',
    navy: '#101D32',
    navyDeep: '#0C1728',
    glassBg: 'rgba(22, 41, 68, 0.72)',
    glassBorder: 'rgba(255, 255, 255, 0.16)',
    tableBg: '#162944',
    surface: '#162944',
    surfaceRaised: '#1C3352',
    surfaceSunk: '#101D32',
    surfaceHover: '#1E3A5C',
    rule: 'rgba(148, 163, 184, 0.28)',
    textOn: '#F8FAFC',
    accentSunk: 'rgba(37, 99, 235, 0.22)',
    accentInk: '#93C5FD',
    success: '#34D399',
    warning: '#FBBF24',
    danger: '#F87171',
    info: '#22C3D6',
    shadow: '0 12px 32px rgba(8, 15, 28, 0.38)',
  },
  'arctic-glass': {
    id: 'arctic-glass',
    label: 'Arctic Glass',
    mode: 'light',
    bg: '#F4F7FB',
    panel: '#FFFFFF',
    elevated: '#E7EEF8',
    border: '#8FA6C2',
    text: '#0B1730',
    textSecondary: '#1B3354',
    muted: '#3E5573',
    accent: '#2563EB',
    accentHover: '#1D4ED8',
    cyan: '#0E7490',
    navy: '#0B1730',
    navyDeep: '#101D32',
    glassBg: '#FFFFFF',
    glassBorder: '#8FA6C2',
    tableBg: '#FFFFFF',
    surface: '#FFFFFF',
    surfaceRaised: '#FFFFFF',
    surfaceSunk: '#EEF3F9',
    surfaceHover: '#E3EDF8',
    rule: '#C5D2E2',
    textOn: '#FFFFFF',
    accentSunk: '#DBE7FB',
    accentInk: '#1D4ED8',
    success: '#059669',
    warning: '#D97706',
    danger: '#DC2626',
    info: '#0891B2',
    shadow: '0 10px 28px rgba(16, 29, 50, 0.08)',
  },
  'ocean-blue': {
    id: 'ocean-blue',
    label: 'Ocean Blue',
    mode: 'dark',
    bg: '#06283A',
    panel: 'rgba(8, 61, 82, 0.78)',
    elevated: '#0C4A62',
    border: 'rgba(34, 195, 214, 0.22)',
    text: '#F8FAFC',
    textSecondary: '#D3E7EE',
    muted: '#94C4D1',
    accent: '#22C3D6',
    accentHover: '#06B6D4',
    cyan: '#67E8F9',
    navy: '#06283A',
    navyDeep: '#041E2C',
    glassBg: 'rgba(8, 61, 82, 0.7)',
    glassBorder: 'rgba(255, 255, 255, 0.14)',
    tableBg: '#083848',
    surface: '#083848',
    surfaceRaised: '#0C4A62',
    surfaceSunk: '#06283A',
    surfaceHover: '#0E5670',
    rule: 'rgba(148, 196, 209, 0.28)',
    textOn: '#06283A',
    accentSunk: 'rgba(34, 195, 214, 0.18)',
    accentInk: '#A5F3FC',
    success: '#34D399',
    warning: '#FBBF24',
    danger: '#F87171',
    info: '#67E8F9',
    shadow: '0 12px 32px rgba(4, 20, 32, 0.4)',
  },
  'graphite-pro': {
    id: 'graphite-pro',
    label: 'Graphite Pro',
    mode: 'dark',
    bg: '#1A1F27',
    panel: 'rgba(36, 42, 51, 0.88)',
    elevated: '#2C3440',
    border: 'rgba(203, 213, 225, 0.16)',
    text: '#F8FAFC',
    textSecondary: '#CBD5E1',
    muted: '#94A3B8',
    accent: '#2563EB',
    accentHover: '#3B82F6',
    cyan: '#7DD3FC',
    navy: '#1A1F27',
    navyDeep: '#12161C',
    glassBg: 'rgba(36, 42, 51, 0.82)',
    glassBorder: 'rgba(255, 255, 255, 0.12)',
    tableBg: '#222831',
    surface: '#222831',
    surfaceRaised: '#2C3440',
    surfaceSunk: '#161B22',
    surfaceHover: '#323A46',
    rule: 'rgba(148, 163, 184, 0.24)',
    textOn: '#F8FAFC',
    accentSunk: 'rgba(37, 99, 235, 0.22)',
    accentInk: '#BFDBFE',
    success: '#34D399',
    warning: '#FBBF24',
    danger: '#F87171',
    info: '#7DD3FC',
    shadow: '0 12px 28px rgba(0, 0, 0, 0.35)',
  },
  'aurora-light': {
    id: 'aurora-light',
    label: 'Aurora Light',
    mode: 'light',
    bg: '#F4F7FB',
    panel: '#FFFFFF',
    elevated: '#EEF2FF',
    border: '#A8B0D8',
    text: '#1A1744',
    textSecondary: '#2A3358',
    muted: '#4A5578',
    accent: '#4F46E5',
    accentHover: '#4338CA',
    cyan: '#2563EB',
    navy: '#1A1744',
    navyDeep: '#312E81',
    glassBg: '#FFFFFF',
    glassBorder: '#A8B0D8',
    tableBg: '#FFFFFF',
    surface: '#FFFFFF',
    surfaceRaised: '#FFFFFF',
    surfaceSunk: '#F8FAFC',
    surfaceHover: '#EEF2FF',
    rule: '#E2E8F0',
    textOn: '#FFFFFF',
    accentSunk: '#EEF2FF',
    accentInk: '#4338CA',
    success: '#059669',
    warning: '#D97706',
    danger: '#DC2626',
    info: '#2563EB',
    shadow: '0 10px 28px rgba(49, 46, 129, 0.08)',
  },
};

// Added 2026-11-29: more built-in looks, all built by the same derivation the
// theme maker uses.
const EXTRA_THEMES = [
  { id: 'emerald-night', label: 'Emerald Night', mode: 'dark', bg: '#0B1F1A', surface: '#11302A', accent: '#10B981', accent2: '#A3E635', text: '#F0FDF4' },
  { id: 'royal-violet', label: 'Royal Violet', mode: 'dark', bg: '#17112B', surface: '#221A3F', accent: '#8B5CF6', accent2: '#F472B6', text: '#F5F3FF' },
  { id: 'sunset-amber', label: 'Sunset Amber', mode: 'dark', bg: '#1F1611', surface: '#2B1F18', accent: '#F59E0B', accent2: '#FB7185', text: '#FFF7ED' },
  { id: 'carbon-black', label: 'Carbon Black', mode: 'dark', bg: '#0A0A0B', surface: '#151518', accent: '#06B6D4', accent2: '#A78BFA', text: '#F4F4F5' },
  { id: 'rose-light', label: 'Rose Light', mode: 'light', bg: '#FFF5F7', surface: '#FFFFFF', accent: '#DB2777', accent2: '#7C3AED', text: '#3B0A24' },
  { id: 'mint-light', label: 'Mint Light', mode: 'light', bg: '#F0FBF7', surface: '#FFFFFF', accent: '#0D9488', accent2: '#2563EB', text: '#0B2A26' },
  { id: 'ivory-light', label: 'Warm Ivory', mode: 'light', bg: '#FBF7EF', surface: '#FFFDF8', accent: '#B45309', accent2: '#0F766E', text: '#2B1D0E' },
  { id: 'crimson-night', label: 'Crimson Night', mode: 'dark', bg: '#1A0D12', surface: '#271420', accent: '#F43F5E', accent2: '#FBBF24', text: '#FFF1F2' },
  { id: 'forest-dark', label: 'Forest Dark', mode: 'dark', bg: '#0F1A12', surface: '#172619', accent: '#22C55E', accent2: '#FACC15', text: '#F0FDF4' },
  { id: 'slate-steel', label: 'Slate Steel', mode: 'dark', bg: '#141A22', surface: '#1E2733', accent: '#60A5FA', accent2: '#34D399', text: '#F1F5F9' },
  { id: 'teal-deep', label: 'Deep Teal', mode: 'dark', bg: '#071E22', surface: '#0E2F35', accent: '#2DD4BF', accent2: '#F59E0B', text: '#ECFEFF' },
  { id: 'lavender-light', label: 'Lavender Light', mode: 'light', bg: '#F5F3FF', surface: '#FFFFFF', accent: '#7C3AED', accent2: '#DB2777', text: '#1E1B4B' },
  { id: 'sky-light', label: 'Sky Light', mode: 'light', bg: '#EFF8FF', surface: '#FFFFFF', accent: '#0369A1', accent2: '#EA580C', text: '#0C2340' },
  { id: 'peach-light', label: 'Peach Light', mode: 'light', bg: '#FFF4EC', surface: '#FFFFFF', accent: '#EA580C', accent2: '#0D9488', text: '#3A1A0A' },
  { id: 'sand-light', label: 'Sand Light', mode: 'light', bg: '#F4F1EA', surface: '#FFFFFF', accent: '#4D7C0F', accent2: '#B45309', text: '#26231A' },
];

export const THEMES = Object.freeze({
  ...BASE_THEMES,
  ...Object.fromEntries(EXTRA_THEMES.map((spec) => [spec.id, deriveTheme(spec)])),
});

// ---- Custom themes (made in Settings > Appearance; stored per PC) ----------

export const CUSTOM_THEME_LIMIT = 20;
const CUSTOM_COLOR_KEYS = ['bg', 'surface', 'accent', 'accent2', 'text'];
let customThemes = {};

/** A stored custom-theme spec, cleaned; null when it is not usable. */
export function normalizeCustomSpec(spec) {
  if (!spec || typeof spec !== 'object') return null;
  if (!/^custom-[a-z0-9-]{1,40}$/.test(String(spec.id || ''))) return null;
  if (!CUSTOM_COLOR_KEYS.every((k) => isHexColor(spec[k]))) return null;
  const clean = { id: spec.id, label: String(spec.label || '').trim().slice(0, 40) || 'Custom theme', mode: spec.mode === 'light' ? 'light' : 'dark' };
  CUSTOM_COLOR_KEYS.forEach((k) => { clean[k] = String(spec[k]).trim().toUpperCase(); });
  return clean;
}

/** Replace the registered custom themes; returns the cleaned specs kept. */
export function setCustomThemes(specs) {
  const kept = (Array.isArray(specs) ? specs : []).map(normalizeCustomSpec).filter(Boolean).slice(0, CUSTOM_THEME_LIMIT);
  customThemes = Object.fromEntries(kept.map((spec) => [spec.id, deriveTheme(spec)]));
  return kept;
}

export function customThemeIds() {
  return Object.keys(customThemes);
}

export function allThemeIds() {
  return [...THEME_IDS, ...customThemeIds()];
}

export function newCustomThemeId(now = Date.now()) {
  return `custom-${now.toString(36)}`;
}

/** The five editable colours of any theme, to start a custom theme from it. */
export function specFromTheme(theme) {
  const solid = (v, fallback) => (isHexColor(v) ? String(v).toUpperCase() : fallback);
  return {
    mode: theme.mode,
    bg: solid(theme.bg, '#101D32'),
    surface: solid(theme.surface, solid(theme.tableBg, '#162944')),
    accent: solid(theme.accent, '#2563EB'),
    accent2: solid(theme.cyan, '#22C3D6'),
    text: solid(theme.text, '#F8FAFC'),
  };
}

// ---- Fonts and watermark ----------------------------------------------------

export const FONT_OPTIONS = Object.freeze([
  { id: 'segoe', label: 'Segoe UI', note: 'Windows default', stack: "'Segoe UI', system-ui, sans-serif" },
  { id: 'inter', label: 'Inter', note: 'Crisp, made for screens', stack: "'Inter Variable', 'Segoe UI', sans-serif" },
  { id: 'jakarta', label: 'Plus Jakarta Sans', note: 'Modern, friendly', stack: "'Plus Jakarta Sans Variable', 'Segoe UI', sans-serif" },
  { id: 'manrope', label: 'Manrope', note: 'Clean geometric', stack: "'Manrope Variable', 'Segoe UI', sans-serif" },
  { id: 'dm-sans', label: 'DM Sans', note: 'Compact, low contrast', stack: "'DM Sans Variable', 'Segoe UI', sans-serif" },
  { id: 'nunito', label: 'Nunito', note: 'Rounded, soft', stack: "'Nunito Variable', 'Segoe UI', sans-serif" },
  { id: 'roboto', label: 'Roboto', note: 'Familiar, neutral', stack: "'Roboto Variable', 'Segoe UI', sans-serif" },
  { id: 'source-sans', label: 'Source Sans 3', note: 'Narrow, fits more', stack: "'Source Sans 3 Variable', 'Segoe UI', sans-serif" },
  { id: 'bahnschrift', label: 'Bahnschrift', note: 'Windows, condensed', stack: "Bahnschrift, 'Segoe UI', sans-serif" },
  { id: 'calibri', label: 'Calibri', note: 'Windows, Office look', stack: "Calibri, 'Segoe UI', sans-serif" },
  { id: 'verdana', label: 'Verdana', note: 'Windows, extra legible', stack: "Verdana, 'Segoe UI', sans-serif" },
]);

// Watermark artwork: OpenAI gpt-image-1.5 line art (2026-11-29), stored as
// alpha masks and tinted with the active theme's accents in appearance.css.
export const WATERMARKS = Object.freeze([
  { id: 'none', label: 'None' },
  { id: 'pharmacy', label: 'Pharmacy' },
  { id: 'molecular', label: 'Molecules' },
  { id: 'botanical', label: 'Botanical' },
  { id: 'waves', label: 'Flowing lines' },
]);

export const WATERMARK_STRENGTHS = Object.freeze([
  { id: 1, label: 'Subtle' },
  { id: 2, label: 'Medium' },
  { id: 3, label: 'Strong' },
]);

// Window backdrop: real-photo style glass stills (OpenAI gpt-image-1.5,
// 2026-11-29), grayscale and tinted with the theme accents in appearance.css.
export const BACKDROPS = Object.freeze([
  // Matte 3D layers (rendered locally, 2026-11-29): diffuse light only, no
  // gloss, kept dark so text always wins over the background.
  { id: 'matte', label: 'Matte 3D' },
  { id: 'wave', label: 'Glass wave' },
  { id: 'sheets', label: 'Glass sheets' },
  { id: 'orbs', label: 'Glass orbs' },
  { id: 'none', label: 'Plain' },
]);

// Bumped when the default background changes, so saved settings move to it once.
const BACKDROP_VERSION = 2;

export const DEFAULT_APPEARANCE = Object.freeze({ font: 'segoe', watermark: 'pharmacy', watermarkStrength: 1, backdrop: 'matte', bgVersion: BACKDROP_VERSION, depth: true });

export function normalizeAppearance(value) {
  const v = value && typeof value === 'object' ? value : {};
  return {
    font: FONT_OPTIONS.some((f) => f.id === v.font) ? v.font : DEFAULT_APPEARANCE.font,
    watermark: WATERMARKS.some((w) => w.id === v.watermark) ? v.watermark : DEFAULT_APPEARANCE.watermark,
    watermarkStrength: WATERMARK_STRENGTHS.some((s) => s.id === Number(v.watermarkStrength)) ? Number(v.watermarkStrength) : DEFAULT_APPEARANCE.watermarkStrength,
    backdrop: v.bgVersion === BACKDROP_VERSION && BACKDROPS.some((b) => b.id === v.backdrop) ? v.backdrop : DEFAULT_APPEARANCE.backdrop,
    bgVersion: BACKDROP_VERSION,
    depth: typeof v.depth === 'boolean' ? v.depth : DEFAULT_APPEARANCE.depth,
  };
}

export function fontById(id) {
  return FONT_OPTIONS.find((f) => f.id === id) || FONT_OPTIONS[0];
}

export function normalizeThemePreference(value) {
  if (value === 'system') return 'system';
  if (LEGACY[value]) return LEGACY[value];
  return THEME_IDS.includes(value) || customThemes[value] ? value : DEFAULT_THEME_PREFERENCE;
}

// ---- Per-user snapshot (saved to the login on the server) ------------------

/**
 * A user's whole look as one object: theme preference, their custom themes and
 * the appearance options. Cleaned without touching the custom-theme registry,
 * so another user's snapshot can be checked before it is shown.
 */
export function normalizeSnapshot(value) {
  const v = value && typeof value === 'object' ? value : {};
  const customThemes = (Array.isArray(v.customThemes) ? v.customThemes : [])
    .map(normalizeCustomSpec).filter(Boolean).slice(0, CUSTOM_THEME_LIMIT);
  const raw = LEGACY[v.preference] || v.preference;
  const preference = raw === 'system' || THEME_IDS.includes(raw) || customThemes.some((c) => c.id === raw)
    ? raw
    : DEFAULT_THEME_PREFERENCE;
  return { preference, customThemes, appearance: normalizeAppearance(v.appearance) };
}

/** The theme a snapshot shows (light OS assumed for `system`), for swatches and labels. */
export function themeForSnapshot(snapshot) {
  const s = normalizeSnapshot(snapshot);
  if (s.preference === 'system') return { ...THEMES['midnight-glass'], label: 'Follow Windows' };
  const spec = s.customThemes.find((c) => c.id === s.preference);
  return spec ? deriveTheme(spec) : THEMES[s.preference];
}

export function resolveTheme(preference, prefersLight) {
  const normalized = normalizeThemePreference(preference);
  if (normalized === 'system') return prefersLight ? 'arctic-glass' : 'midnight-glass';
  return normalized;
}

export function themeById(id) {
  return THEMES[id] || customThemes[id] || THEMES[DEFAULT_THEME_PREFERENCE];
}

export function nativeThemeSource(preference) {
  const normalized = normalizeThemePreference(preference);
  if (normalized === 'system') return 'system';
  return themeById(resolveTheme(normalized, false)).mode === 'light' ? 'light' : 'dark';
}

function rgbTriplet(color) {
  const text = String(color).trim();
  const rgba = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(text);
  if (rgba) return `${rgba[1]}, ${rgba[2]}, ${rgba[3]}`;
  const match = /^#([0-9a-f]{6})$/i.exec(text);
  if (!match) return null;
  const int = parseInt(match[1], 16);
  return `${(int >> 16) & 255}, ${(int >> 8) & 255}, ${int & 255}`;
}

/** CSS variables for one resolved theme. Shell and embedded web pages both read these. */
export function variablesForTheme(themeId) {
  const t = themeById(themeId);
  const vars = {
    '--ntm-bg': t.bg,
    '--ntm-panel': t.panel,
    '--ntm-elevated': t.elevated,
    '--ntm-border': t.border,
    '--ntm-text-primary': t.text,
    '--ntm-text-secondary': t.textSecondary,
    '--ntm-text-muted': t.muted,
    '--ntm-accent': t.accent,
    '--ntm-accent-2': t.cyan,
    '--ntm-teal': t.cyan,
    '--ntm-bright-teal': t.cyan,
    '--ntm-primary-navy': t.navy,
    '--ntm-deep-navy': t.navyDeep,
    '--ntm-glass-bg': t.glassBg,
    '--ntm-glass-border': t.glassBorder,
    '--ntm-table-bg': t.tableBg,
    '--ntm-shadow': t.shadow,
    '--ntm-success': t.success,
    '--ntm-warning': t.warning,
    '--ntm-error': t.danger,
    '--nx-canvas': t.bg,
    '--nx-surface': t.surface,
    '--nx-surface-raised': t.surfaceRaised,
    '--nx-surface-sunk': t.surfaceSunk,
    '--nx-surface-hover': t.surfaceHover,
    '--nx-rule': t.rule,
    '--nx-rule-strong': t.border,
    '--nx-text': t.text,
    '--nx-text-soft': t.textSecondary,
    '--nx-text-muted': t.muted,
    '--nx-text-on': t.textOn,
    '--nx-accent': t.accent,
    '--nx-accent-hover': t.accentHover,
    '--nx-accent-sunk': t.accentSunk,
    '--nx-accent-ink': t.accentInk,
    '--nx-success': t.success,
    '--nx-warning': t.warning,
    '--nx-danger': t.danger,
    '--nx-info': t.info,
    '--nx-focus': t.accent,
    '--nx-glass-canvas': t.bg,
    '--nx-glass-bg': t.glassBg,
    '--nx-glass-bg-raised': t.panel,
    '--nx-glass-bg-sunk': t.surfaceSunk,
    '--nx-glass-border': t.glassBorder,
    '--nx-glass-border-soft': t.rule,
    '--nx-glass-blur': '16px',
    '--nx-glass-shadow': t.shadow,
    '--nx-shadow-sm': t.shadow,
    '--nx-shadow-md': t.shadow,
    '--nx-shadow-lg': t.shadow,
    '--bs-body-bg': t.bg,
    '--bs-body-color': t.text,
    '--bs-emphasis-color': t.text,
    '--bs-secondary-color': t.muted,
    '--bs-secondary-bg': t.surfaceSunk,
    '--bs-tertiary-bg': t.surfaceHover,
    '--bs-tertiary-color': t.muted,
    '--bs-border-color': t.rule,
    '--bs-primary': t.accent,
    '--bs-link-color': t.accent,
    '--bs-link-hover-color': t.accentHover,
    '--bs-success': t.success,
    '--bs-warning': t.warning,
    '--bs-danger': t.danger,
    '--bs-info': t.info,
    '--bs-primary-bg-subtle': t.accentSunk,
    '--bs-card-bg': t.tableBg,
    '--bs-card-border-color': t.rule,
    '--bs-modal-bg': t.surfaceRaised,
    '--bs-dropdown-bg': t.surfaceRaised,
    '--bs-dropdown-link-color': t.textSecondary,
    '--bs-dropdown-link-hover-bg': t.surfaceHover,
    '--bs-form-control-bg': t.tableBg,
    '--bs-table-bg': t.tableBg,
    '--bs-table-color': t.text,
    '--bs-table-border-color': t.rule,
    '--bs-table-striped-bg': t.surfaceSunk,
    '--bs-table-hover-bg': t.surfaceHover,
  };
  // r, g, b triplets beside every hex colour, so CSS can tint with rgba(var(--x-rgb), .1)
  // (Electron 22 has no color-mix()).
  Object.entries(vars).forEach(([key, value]) => {
    const m = /^#([0-9a-f]{6})$/i.exec(String(value));
    if (m) vars[`${key}-rgb`] = [0, 2, 4].map((i) => parseInt(m[1].slice(i, i + 2), 16)).join(', ');
  });
  const textRgb = rgbTriplet(t.text);
  const accentRgb = rgbTriplet(t.accent);
  if (textRgb) vars['--bs-body-color-rgb'] = textRgb;
  if (accentRgb) vars['--bs-primary-rgb'] = accentRgb;
  // A `<name>-rgb` triplet beside every hex colour, so CSS can tint with
  // rgba(var(--x-rgb), .1): Electron 22 has no color-mix() (vite.config.js lowers it to this).
  Object.entries({ ...vars }).forEach(([key, value]) => {
    const triplet = rgbTriplet(value);
    if (triplet && !vars[`${key}-rgb`]) vars[`${key}-rgb`] = triplet;
  });
  return vars;
}
