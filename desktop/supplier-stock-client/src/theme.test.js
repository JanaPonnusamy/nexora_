import assert from 'node:assert/strict';
import test from 'node:test';
import { normalizeThemePreference, resolveTheme, THEME_PREFERENCES } from './theme.js';

test('theme preferences are dark, light, system, then the named palettes', () => {
  assert.deepEqual(THEME_PREFERENCES.slice(0, 3), ['dark', 'light', 'system']);
  assert.equal(THEME_PREFERENCES.length, 23);
  assert.equal(resolveTheme('rose-light', true), 'light');
  assert.equal(resolveTheme('crimson-night', false), 'dark');
});

test('a missing preference defaults to dark and a saved choice is kept', () => {
  assert.equal(normalizeThemePreference(undefined), 'dark');
  assert.equal(normalizeThemePreference(''), 'dark');
  assert.equal(normalizeThemePreference('light'), 'light');
  assert.equal(normalizeThemePreference('dark'), 'dark');
  assert.equal(normalizeThemePreference('system'), 'system');
});

test('system follows the operating system and an explicit choice does not', () => {
  assert.equal(resolveTheme('system', true), 'dark');
  assert.equal(resolveTheme('system', false), 'light');
  assert.equal(resolveTheme('light', true), 'light');
  assert.equal(resolveTheme('dark', false), 'dark');
});
