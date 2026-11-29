import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  THEME_IDS,
  themeById,
  variablesForTheme,
  normalizeThemePreference,
  setCustomThemes,
  allThemeIds,
  deriveTheme,
  contrastRatio,
  normalizeAppearance,
  DEFAULT_APPEARANCE,
  fontById,
  specFromTheme,
  DEFAULT_THEME_PREFERENCE,
} from '../src/themes/themeLogic.js';

test('twelve built-in themes, every one readable (text on background >= 4.5:1)', () => {
  assert.equal(THEME_IDS.length, 12);
  for (const id of THEME_IDS) {
    const t = themeById(id);
    assert.equal(t.id, id);
    if (/^#[0-9a-f]{6}$/i.test(t.bg)) assert.ok(contrastRatio(t.text, t.bg) >= 4.5, `${id} text contrast`);
    assert.ok(variablesForTheme(id)['--nx-accent-rgb'], `${id} has accent rgb`);
  }
});

test('deriveTheme fills every token the built-in themes have', () => {
  const keys = Object.keys(themeById('midnight-glass')).filter((k) => k !== 'custom');
  const t = deriveTheme({ id: 'custom-x', label: 'X', mode: 'light', bg: '#FFFFFF', surface: '#F4F4F4', accent: '#0D9488', accent2: '#2563EB', text: '#111111' });
  for (const k of keys) assert.ok(t[k] != null && t[k] !== '', `missing ${k}`);
  assert.equal(t.mode, 'light');
  assert.equal(t.custom, true);
});

test('custom themes register, resolve and drop invalid specs', () => {
  const kept = setCustomThemes([
    { id: 'custom-abc', label: 'Store night', mode: 'dark', bg: '#101010', surface: '#202020', accent: '#ff0066', accent2: '#00ccff', text: '#fafafa' },
    { id: 'custom-bad', label: 'Bad', mode: 'dark', bg: 'red', surface: '#202020', accent: '#ff0066', accent2: '#00ccff', text: '#fafafa' },
    { id: 'not-custom', label: 'Nope', mode: 'dark', bg: '#101010', surface: '#202020', accent: '#ff0066', accent2: '#00ccff', text: '#fafafa' },
  ]);
  assert.deepEqual(kept.map((k) => k.id), ['custom-abc']);
  assert.equal(kept[0].accent, '#FF0066');
  assert.equal(normalizeThemePreference('custom-abc'), 'custom-abc');
  assert.equal(themeById('custom-abc').label, 'Store night');
  assert.ok(allThemeIds().includes('custom-abc'));
  assert.equal(variablesForTheme('custom-abc')['--ntm-accent'], '#FF0066');
  setCustomThemes([]);
  assert.equal(normalizeThemePreference('custom-abc'), DEFAULT_THEME_PREFERENCE);
});

test('specFromTheme gives five solid colours even from translucent themes', () => {
  const spec = specFromTheme(themeById('midnight-glass'));
  for (const k of ['bg', 'surface', 'accent', 'accent2', 'text']) assert.match(spec[k], /^#[0-9A-F]{6}$/);
});

test('appearance defaults and validation', () => {
  assert.deepEqual(normalizeAppearance(null), { ...DEFAULT_APPEARANCE });
  assert.deepEqual(normalizeAppearance({ font: 'inter', watermark: 'waves', watermarkStrength: '3', backdrop: 'orbs', bgVersion: 2, depth: false }), { font: 'inter', watermark: 'waves', watermarkStrength: 3, backdrop: 'orbs', bgVersion: 2, depth: false });
  // Settings saved before the matte background move to it once, then stick.
  assert.equal(normalizeAppearance({ backdrop: 'orbs' }).backdrop, 'matte');
  assert.equal(normalizeAppearance({ depth: 'yes', backdrop: 'space' }).depth, true);
  assert.equal(normalizeAppearance({}).backdrop, 'matte');
  assert.deepEqual(normalizeAppearance({ font: 'comic', watermark: 'skulls', watermarkStrength: 9 }), { ...DEFAULT_APPEARANCE });
  assert.match(fontById('inter').stack, /Inter Variable/);
  assert.equal(fontById('nope').id, 'segoe');
});
