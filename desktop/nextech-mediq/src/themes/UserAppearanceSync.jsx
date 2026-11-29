import { useEffect, useRef, useState } from 'react';
import { useAuth } from '../contexts/AuthContext.jsx';
import { useTheme } from './ThemeContext.jsx';
import { normalizeSnapshot } from './themeLogic.js';
import { myAppearance, saveMyAppearance } from '../services/appearanceService.js';

const SAVE_DELAY_MS = 800;

/**
 * Keeps the signed-in user's look on their login, not just this PC:
 * - on sign-in, loads the look saved for the user and paints it;
 * - a user with nothing saved yet keeps the look on screen, which is then
 *   saved as theirs;
 * - every later change (theme, custom themes, background, font, watermark)
 *   is saved back, debounced.
 * If the saved look can't be loaded (backend down), nothing is saved this
 * session, so a network blip never overwrites the user's look with this PC's.
 */
export function UserAppearanceSync() {
  const { user } = useAuth();
  const { snapshot, applySnapshot } = useTheme();
  const userKey = user ? String(user.user_id || user.username || '') : '';
  const [loadedFor, setLoadedFor] = useState('');
  const lastSaved = useRef('');

  useEffect(() => {
    setLoadedFor('');
    lastSaved.current = '';
    if (!userKey) return undefined;
    let cancelled = false;
    myAppearance()
      .then((res) => {
        if (cancelled) return;
        if (res?.settings) {
          const saved = normalizeSnapshot(res.settings);
          applySnapshot(saved);
          lastSaved.current = JSON.stringify(saved);
        }
        setLoadedFor(userKey);
      })
      .catch(() => {});
    return () => {
      cancelled = true;
    };
  }, [userKey, applySnapshot]);

  const json = JSON.stringify(snapshot);
  useEffect(() => {
    if (!userKey || loadedFor !== userKey || json === lastSaved.current) return undefined;
    const timer = setTimeout(() => {
      saveMyAppearance(JSON.parse(json))
        .then(() => { lastSaved.current = json; })
        .catch(() => {});
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [json, loadedFor, userKey]);

  return null;
}
