// Screen fit (Procurement ⚙ > Screen): layout density for low-resolution PCs.
// 'auto' turns compact on when the window is short (headers, toolbars, grid
// rows and panel titles shrink so more rows show); 'compact' / 'normal' are
// the operator's fixed choice. Sets <html data-density="compact|normal"> for
// the CSS and tells hooks through a window event. Saved per PC.
// Same module in desktop/supplier-stock-client/src/viewFit.js.
import { useEffect, useState } from 'react';

const DENSITY_KEY = 'nexora.desktop.uiDensity';
const EVENT = 'nexora:viewfit';
// Below this many CSS px of window height (after app zoom) auto = compact.
export const COMPACT_BELOW_HEIGHT = 900;

export function readDensity() {
  try {
    const v = localStorage.getItem(DENSITY_KEY);
    return v === 'compact' || v === 'normal' ? v : 'auto';
  } catch {
    return 'auto';
  }
}

export function isCompactView(density = readDensity()) {
  if (density !== 'auto') return density === 'compact';
  return typeof window !== 'undefined' && window.innerHeight < COMPACT_BELOW_HEIGHT;
}

export function applyViewFit() {
  if (typeof document === 'undefined') return;
  document.documentElement.dataset.density = isCompactView() ? 'compact' : 'normal';
  window.dispatchEvent(new Event(EVENT));
}

export function saveDensity(density) {
  try { localStorage.setItem(DENSITY_KEY, density); } catch { /* per-PC nicety */ }
  applyViewFit();
}

let started = false;
export function startViewFit() {
  if (started || typeof window === 'undefined') return;
  started = true;
  applyViewFit();
  window.addEventListener('resize', applyViewFit);
}

// True while the compact layout is on (re-renders on resize / setting change).
export function useCompactView() {
  const [compact, setCompact] = useState(() => isCompactView());
  useEffect(() => {
    const update = () => setCompact(isCompactView());
    window.addEventListener(EVENT, update);
    window.addEventListener('resize', update);
    return () => {
      window.removeEventListener(EVENT, update);
      window.removeEventListener('resize', update);
    };
  }, []);
  return compact;
}
