import React from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.jsx';
import { hydrateSession } from '../services/sessionStore.js';
import { startViewFit } from '../ui/viewFit.js';

// Electron can leave the page without keyboard focus after a native dialog,
// so inputs stop accepting typing until a restart. Hand focus back afterwards.
['confirm', 'alert'].forEach((name) => {
  const native = window[name];
  if (typeof native !== 'function') return;
  window[name] = (...args) => {
    const result = native.apply(window, args);
    window.nexoraDesktop?.refocus?.();
    return result;
  };
});

// A phone (or any browser) that cached an older index.html asks for page chunks
// a newer build deleted, so in-app links do nothing while a freshly typed
// address works. Reload once to pick up the current build.
window.addEventListener('vite:preloadError', () => {
  try {
    if (sessionStorage.getItem('nextechMediq.preloadReload')) return;
    sessionStorage.setItem('nextechMediq.preloadReload', '1');
  } catch { /* storage blocked: still reload once below */ }
  window.location.reload();
});

// Compact layout on short screens (Procurement ⚙ > Screen).
startViewFit();

const root = createRoot(document.getElementById('root'));
hydrateSession().finally(() => {
  root.render(<App />);
});
