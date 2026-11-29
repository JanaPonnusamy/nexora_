import React, { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from 'react';
import {
  normalizeThemePreference,
  resolveTheme,
  DEFAULT_THEME_PREFERENCE,
  themeById,
  variablesForTheme,
  nativeThemeSource,
  setCustomThemes,
  allThemeIds,
  normalizeCustomSpec,
  normalizeAppearance,
  fontById,
  normalizeSnapshot,
  CUSTOM_THEME_LIMIT,
} from './themeLogic.js';
import './fonts.js';
import './appearance.css';

const STORAGE_KEY = 'nextech.theme.preference';
const CUSTOM_KEY = 'nextech.theme.custom';
const APPEARANCE_KEY = 'nextech.appearance';

const ThemeContext = createContext(null);

function readJson(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch {
    return fallback;
  }
}

function writeJson(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Best-effort persistence only.
  }
}

// Custom themes must be registered before the stored preference is read,
// or a saved custom-theme id would normalise back to the default.
const initialCustoms = typeof window === 'undefined' ? [] : setCustomThemes(readJson(CUSTOM_KEY, []));

function readStoredPreference() {
  try {
    return normalizeThemePreference(window.localStorage.getItem(STORAGE_KEY));
  } catch {
    return DEFAULT_THEME_PREFERENCE;
  }
}

function prefersLight() {
  return window.matchMedia?.('(prefers-color-scheme: light)').matches ?? false;
}

// Variables set by the previous theme; cleared first so nothing leaks across.
let paintedKeys = [];

function paint(preference) {
  const themeId = resolveTheme(preference, prefersLight());
  const theme = themeById(themeId);
  const root = document.documentElement;
  const vars = variablesForTheme(themeId);
  paintedKeys.forEach((key) => { if (!(key in vars)) root.style.removeProperty(key); });
  Object.entries(vars).forEach(([key, value]) => {
    root.style.setProperty(key, value);
  });
  paintedKeys = Object.keys(vars);
  root.setAttribute('data-theme', themeId);
  root.setAttribute('data-theme-preference', preference);
  root.setAttribute('data-bs-theme', theme.mode);
  root.toggleAttribute('data-theme-custom', Boolean(theme.custom));
  root.style.colorScheme = theme.mode;
  return themeId;
}

function paintAppearance(appearance) {
  const root = document.documentElement;
  const stack = fontById(appearance.font).stack;
  root.style.setProperty('--ntm-font-sans', stack);
  root.style.setProperty('--bs-body-font-family', stack);
  root.setAttribute('data-font', appearance.font);
  root.setAttribute('data-watermark', appearance.watermark);
  root.setAttribute('data-wm-strength', String(appearance.watermarkStrength));
  root.setAttribute('data-backdrop', appearance.backdrop);
  root.setAttribute('data-depth', appearance.depth ? 'on' : 'off');
}

export function ThemeProvider({ children }) {
  const [customs, setCustoms] = useState(initialCustoms);
  // Latest saved list for callbacks that outlive a render (preview restore on
  // the theme maker unmounting right after a save).
  const customsRef = useRef(initialCustoms);
  const [preference, setPreferenceState] = useState(readStoredPreference);
  const [themeId, setThemeId] = useState(() => resolveTheme(readStoredPreference(), prefersLight()));
  const [appearance, setAppearanceState] = useState(() => normalizeAppearance(readJson(APPEARANCE_KEY, null)));
  // Live preview from the theme maker: a counter while an unsaved spec is
  // painted (registered as `custom-preview`), null otherwise.
  const [previewId, setPreviewId] = useState(null);
  // Super admin viewing another user's saved look: painted on screen only,
  // never written to this PC or to the admin's own login. Null otherwise.
  const [viewing, setViewing] = useState(null);

  useEffect(() => {
    if (viewing) {
      setCustomThemes(viewing.snapshot.customThemes);
      setThemeId(paint(viewing.snapshot.preference));
      window.nextechMediq?.theme?.setPreference(nativeThemeSource(viewing.snapshot.preference)).catch(() => {});
      return;
    }
    if (!previewId) setCustomThemes(customsRef.current);
    const resolved = paint(previewId ? 'custom-preview' : preference);
    setThemeId(resolved);
    if (previewId) return;
    try {
      window.localStorage.setItem(STORAGE_KEY, preference);
    } catch {
      // Best-effort persistence only.
    }
    const native = nativeThemeSource(preference);
    window.nextechMediq?.theme?.setPreference(native).catch(() => {});
  }, [preference, customs, previewId, viewing]);

  useEffect(() => {
    if (preference !== 'system' || previewId || viewing) return undefined;
    const media = window.matchMedia?.('(prefers-color-scheme: light)');
    if (!media) return undefined;
    const handler = () => setThemeId(paint('system'));
    media.addEventListener('change', handler);
    return () => media.removeEventListener('change', handler);
  }, [preference, previewId, viewing]);

  useEffect(() => {
    if (viewing) {
      paintAppearance(viewing.snapshot.appearance);
      return;
    }
    paintAppearance(appearance);
    writeJson(APPEARANCE_KEY, appearance);
  }, [appearance, viewing]);

  const storeCustoms = useCallback((next) => {
    const kept = setCustomThemes(next);
    customsRef.current = kept;
    writeJson(CUSTOM_KEY, kept);
    setCustoms(kept);
    return kept;
  }, []);

  /** Add or replace a custom theme and switch to it. */
  const saveCustomTheme = useCallback((spec) => {
    const clean = normalizeCustomSpec(spec);
    if (!clean) return false;
    const others = customs.filter((c) => c.id !== clean.id);
    if (others.length >= CUSTOM_THEME_LIMIT) return false;
    storeCustoms([...others, clean]);
    setPreviewId(null);
    setPreferenceState(clean.id);
    return true;
  }, [customs, storeCustoms]);

  const deleteCustomTheme = useCallback((id) => {
    storeCustoms(customs.filter((c) => c.id !== id));
    setPreviewId(null);
    setPreferenceState((current) => (current === id ? DEFAULT_THEME_PREFERENCE : current));
  }, [customs, storeCustoms]);

  /** Paint an unsaved spec (theme maker preview); null restores the saved theme. */
  const previewCustomTheme = useCallback((spec) => {
    if (!spec) {
      setCustomThemes(customsRef.current);
      setPreviewId(null);
      return;
    }
    const clean = normalizeCustomSpec({ ...spec, id: 'custom-preview' });
    if (!clean) return;
    setCustomThemes([...customsRef.current, clean]);
    // A fresh token each call, so the paint effect re-runs for every colour change.
    setPreviewId((n) => (typeof n === 'number' ? n + 1 : 1));
  }, []);

  /** Replace this login's whole look (theme, custom themes, appearance). */
  const applySnapshot = useCallback((value) => {
    const s = normalizeSnapshot(value);
    storeCustoms(s.customThemes);
    setPreviewId(null);
    setViewing(null);
    setPreferenceState(s.preference);
    setAppearanceState(s.appearance);
  }, [storeCustoms]);

  /** Show another user's look on screen only; null goes back to your own. */
  const viewSnapshot = useCallback((value, label = '') => {
    setPreviewId(null);
    setViewing(value ? { snapshot: normalizeSnapshot(value), label } : null);
  }, []);

  // Key order matches normalizeSnapshot, so equal looks stringify equally.
  const snapshot = useMemo(() => ({ preference, customThemes: customs, appearance }), [preference, customs, appearance]);

  const value = useMemo(
    () => ({
      snapshot,
      applySnapshot,
      viewing: viewing ? viewing.label || 'another user' : null,
      viewSnapshot,
      preference,
      themeId,
      effectiveTheme: themeById(themeId).mode,
      theme: themeById(themeId),
      themeIds: allThemeIds().filter((id) => id !== 'custom-preview'),
      customThemes: customs,
      setPreference: (next) => {
        setPreviewId(null);
        setViewing(null);
        setCustomThemes(customsRef.current);
        setPreferenceState(normalizeThemePreference(next));
      },
      saveCustomTheme,
      deleteCustomTheme,
      previewCustomTheme,
      appearance,
      setAppearance: (patch) => {
        setViewing(null);
        setAppearanceState((current) => normalizeAppearance({ ...current, ...patch }));
      },
    }),
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [preference, themeId, customs, appearance, saveCustomTheme, deleteCustomTheme, previewCustomTheme,
      snapshot, applySnapshot, viewing, viewSnapshot]
  );

  return <ThemeContext.Provider value={value}>{children}</ThemeContext.Provider>;
}

export function useTheme() {
  const ctx = useContext(ThemeContext);
  if (!ctx) throw new Error('useTheme must be used within a ThemeProvider');
  return ctx;
}
