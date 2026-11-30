import React from 'react';
import { createRoot } from 'react-dom/client';
import { App } from './App.jsx';
import { hydrateSession } from '../services/sessionStore.js';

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

const root = createRoot(document.getElementById('root'));
hydrateSession().finally(() => {
  root.render(<App />);
});
