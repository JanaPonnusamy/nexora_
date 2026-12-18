import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const rootDir = path.dirname(fileURLToPath(import.meta.url));
const frontendSrc = path.resolve(rootDir, '../../frontend/src');
const frontendModules = path.resolve(rootDir, '../../frontend/node_modules');
const apiClient = path.normalize(path.resolve(frontendSrc, 'services/apiClient.ts'));
const authContext = path.normalize(path.resolve(frontendSrc, 'contexts/AuthContext.tsx'));
// Forward slashes on purpose: Vite ids its own imports of these files with '/', and a
// backslash id makes Rollup bundle the file TWICE, so the hosted web pages read a
// different React context (and api client) than the one MediQ provides.
const toViteId = (file) => file.replace(/\\/g, '/');
const webApiClient = toViteId(path.resolve(rootDir, 'src/bridge/webApiClient.js'));
const webAuthContext = toViteId(path.resolve(rootDir, 'src/bridge/webAuthContext.jsx'));

function sameFile(candidate, target) {
  return path.normalize(candidate).toLowerCase() === path.normalize(target).toLowerCase();
}

function bridgeFrontendModules() {
  return {
    name: 'nextech-web-bridge',
    enforce: 'pre',
    resolveId(source, importer) {
      if (!importer || !source.startsWith('.')) return null;
      const from = importer.split('?')[0];
      const base = path.normalize(path.resolve(path.dirname(from), source));
      const candidates = [base, `${base}.ts`, `${base}.tsx`, `${base}.js`, `${base}.jsx`];
      if (candidates.some((file) => sameFile(file, apiClient))) return webApiClient;
      if (candidates.some((file) => sameFile(file, authContext))) return webAuthContext;
      return null;
    },
  };
}


// Electron 22 is Chromium 108; color-mix() needs 111, so every tint written with
// it was silently dropped. Rewrite `color-mix(in srgb, <color> N%, <anything>)`
// to `rgba(<color rgb>, N/100)`: laid over the surface it was mixed with, the
// result is the same tint. Theme variables are read through the `<name>-rgb`
// triplets that themeLogic.variablesForTheme() publishes next to each hex colour.
function hexToTriplet(hex) {
  const h = hex.replace('#', '');
  const f = h.length === 3 ? h.split('').map((c) => c + c).join('') : h;
  return [0, 2, 4].map((i) => parseInt(f.slice(i, i + 2), 16)).join(', ');
}

function splitTopLevel(text) {
  const parts = [];
  let depth = 0;
  let start = 0;
  for (let i = 0; i < text.length; i += 1) {
    if (text[i] === '(') depth += 1;
    else if (text[i] === ')') depth -= 1;
    else if (text[i] === ',' && depth === 0) {
      parts.push(text.slice(start, i).trim());
      start = i + 1;
    }
  }
  parts.push(text.slice(start).trim());
  return parts;
}

function rgbTripletExpr(color) {
  const c = color.trim();
  if (/^#[0-9a-f]{3,6}$/i.test(c)) return hexToTriplet(c);
  const m = c.match(/^var\(\s*(--[\w-]+)\s*(?:,\s*([\s\S]+))?\)$/);
  if (!m) return null;
  const fallback = m[2] ? rgbTripletExpr(m[2]) : null;
  return `var(${m[1]}-rgb${fallback ? `, ${fallback}` : ''})`;
}

export function lowerColorMix(css) {
  let out = '';
  let i = 0;
  for (;;) {
    const at = css.indexOf('color-mix(', i);
    if (at === -1) return out + css.slice(i);
    let depth = 0;
    let end = -1;
    for (let j = at + 9; j < css.length; j += 1) {
      if (css[j] === '(') depth += 1;
      else if (css[j] === ')') { depth -= 1; if (depth === 0) { end = j; break; } }
    }
    if (end === -1) return out + css.slice(i);
    const args = splitTopLevel(css.slice(at + 10, end));
    const first = args[1] && args[1].match(/^([\s\S]+?)\s+(\d+(?:\.\d+)?)%$/);
    const triplet = first ? rgbTripletExpr(first[1]) : null;
    out += css.slice(i, at);
    out += triplet ? `rgba(${triplet}, ${Number(first[2]) / 100})` : css.slice(at, end + 1);
    i = end + 1;
  }
}

function lowerColorMixPlugin() {
  return {
    name: 'nextech-lower-color-mix',
    enforce: 'pre',
    transform(code, id) {
      if (!/\.css(\?|$)/.test(id) || !code.includes('color-mix(')) return null;
      return { code: lowerColorMix(code), map: null };
    },
  };
}

export default defineConfig({
  plugins: [lowerColorMixPlugin(), bridgeFrontendModules(), react()],
  base: './',
  resolve: {
    alias: {
      '@web': frontendSrc,
      react: path.resolve(rootDir, 'node_modules/react'),
      'react-dom': path.resolve(rootDir, 'node_modules/react-dom'),
      'react-router-dom': path.resolve(rootDir, 'node_modules/react-router-dom'),
      'bootstrap/dist/css/bootstrap.min.css': path.resolve(frontendModules, 'bootstrap/dist/css/bootstrap.min.css'),
      'bootstrap-icons/font/bootstrap-icons.css': path.resolve(frontendModules, 'bootstrap-icons/font/bootstrap-icons.css'),
    },
    dedupe: ['react', 'react-dom', 'react-router-dom'],
    modules: [
      path.resolve(rootDir, 'node_modules'),
      frontendModules,
    ],
  },
  server: {
    port: 5183,
    strictPort: true,
    fs: {
      allow: [path.resolve(rootDir, '../..')],
    },
  },
  build: {
    outDir: 'dist',
    emptyOutDir: true,
  },
});
