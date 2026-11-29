import { test } from 'node:test';
import assert from 'node:assert/strict';
import {
  normalizeSnapshot,
  themeForSnapshot,
  customThemeIds,
  setCustomThemes,
  DEFAULT_APPEARANCE,
  DEFAULT_THEME_PREFERENCE,
} from '../src/themes/themeLogic.js';

const SPEC = { id: 'custom-abc', label: 'Store Night', mode: 'dark', bg: '#101010', surface: '#202020', accent: '#2563eb', accent2: '#22c3d6', text: '#f8fafc' };

test('a user snapshot keeps a custom theme it carries as the preference', () => {
  setCustomThemes([]);
  const s = normalizeSnapshot({ preference: 'custom-abc', customThemes: [SPEC], appearance: { font: 'inter' } });
  assert.equal(s.preference, 'custom-abc');
  assert.equal(s.customThemes.length, 1);
  assert.equal(s.customThemes[0].accent, '#2563EB');
  assert.equal(s.appearance.font, 'inter');
  // Checking another user's snapshot never registers their themes on this screen.
  assert.deepEqual(customThemeIds(), []);
  assert.equal(themeForSnapshot(s).label, 'Store Night');
});

test('junk or missing snapshot falls back to defaults', () => {
  const s = normalizeSnapshot(null);
  assert.equal(s.preference, DEFAULT_THEME_PREFERENCE);
  assert.deepEqual(s.customThemes, []);
  assert.equal(s.appearance.font, DEFAULT_APPEARANCE.font);
  const bad = normalizeSnapshot({ preference: 'custom-gone', customThemes: [{ id: 'x' }, 'nope'] });
  assert.equal(bad.preference, DEFAULT_THEME_PREFERENCE);
  assert.deepEqual(bad.customThemes, []);
});

test('legacy and system preferences survive; system shows as Follow Windows', () => {
  assert.equal(normalizeSnapshot({ preference: 'light' }).preference, 'arctic-glass');
  assert.equal(normalizeSnapshot({ preference: 'system' }).preference, 'system');
  assert.equal(themeForSnapshot({ preference: 'system' }).label, 'Follow Windows');
  assert.equal(themeForSnapshot({ preference: 'ocean-blue' }).label, 'Ocean Blue');
});

test('a normalised snapshot is stable (same JSON after a round trip)', () => {
  const once = normalizeSnapshot({ preference: 'custom-abc', customThemes: [SPEC], appearance: { backdrop: 'wave', bgVersion: 2 } });
  const twice = normalizeSnapshot(JSON.parse(JSON.stringify(once)));
  assert.equal(JSON.stringify(twice), JSON.stringify(once));
  assert.equal(twice.appearance.backdrop, 'wave');
});
