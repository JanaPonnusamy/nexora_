import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './App.jsx';
import './styles.css';
import './mediqLook.css';
import { loadSettings } from './state/session.js';
import { applyTheme } from './theme.js';
import { startViewFit } from './viewFit.js';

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

// Apply the saved/resolved theme before React mounts so the Electron window
// never flashes light while starting in dark mode.
applyTheme(loadSettings().themePreference);
// Compact layout on short screens (Procurement ⚙ > Screen).
startViewFit();

createRoot(document.getElementById('root')).render(
  <React.StrictMode>
    <App />
  </React.StrictMode>
);
