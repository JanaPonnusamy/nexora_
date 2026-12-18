import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { login as loginRequest, logout as logoutRequest, currentUser, devSkipLogin } from '../services/authService.js';
import { listStores, listTenants, platformDirectory } from '../services/directoryService.js';
import { isSuperAdmin } from '../navigation/access.js';
import {
  clearSession,
  consumeSessionEndReason,
  getSession,
  setSession,
  UNAUTHORIZED_EVENT,
} from '../services/sessionStore.js';
import { loadSettings, saveSettings } from '../services/settingsStore.js';
import { reconcileWorkspace, selectStore, selectTenant, workspaceFromLogin } from '../services/workspaceSelection.js';

const AuthContext = createContext(null);
const MAX_TIMER_MS = 2147483647;

export function AuthProvider({ children }) {
  const [user, setUser] = useState(() => currentUser() || devSkipLogin());
  const [notice, setNotice] = useState(() => consumeSessionEndReason());
  const [error, setError] = useState(null);
  const [isAuthenticating, setIsAuthenticating] = useState(false);
  const [workspace, setWorkspace] = useState(() => workspaceFromLogin(loadSettings(), currentUser()));
  const [tenants, setTenants] = useState([]);
  const [stores, setStores] = useState([]);
  const [directoryError, setDirectoryError] = useState(null);
  const [directoryLoading, setDirectoryLoading] = useState(false);
  // Platform HO (super admin): the registered HOs and any HO that could not
  // be reached while loading the directory.
  const [hos, setHos] = useState([]);
  const [directoryWarnings, setDirectoryWarnings] = useState([]);
  const [directoryVersion, setDirectoryVersion] = useState(0);

  useEffect(() => {
    const onUnauthorized = (event) => {
      clearSession();
      setUser(null);
      setTenants([]);
      setStores([]);
      setHos([]);
      setDirectoryWarnings([]);
      setDirectoryError(null);
      setNotice(event.detail?.message || 'Your session is no longer valid. Sign in again.');
    };
    window.addEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
    return () => window.removeEventListener(UNAUTHORIZED_EVENT, onUnauthorized);
  }, []);

  useEffect(() => {
    if (!user) return undefined;
    const session = getSession();
    if (!session) {
      setUser(null);
      setNotice(consumeSessionEndReason() || 'Token expired');
      return undefined;
    }
    if (session.expiresAt == null) return undefined;
    const delay = session.expiresAt - Date.now() - 1000;
    let cancelled = false;
    const timer = setTimeout(() => {
      logoutRequest().finally(() => {
        if (cancelled) return;
        setUser(null);
        setTenants([]);
        setStores([]);
        setNotice('Token expired');
      });
    }, Math.max(0, Math.min(delay, MAX_TIMER_MS)));
    return () => {
      cancelled = true;
      clearTimeout(timer);
    };
  }, [user]);

  useEffect(() => {
    if (!user) {
      setTenants([]);
      setStores([]);
      setDirectoryLoading(false);
      return undefined;
    }
    let cancelled = false;
    setDirectoryLoading(true);
    setDirectoryError(null);
    // A super admin signed in through the platform HO sees every HO's tenants
    // and stores; everyone else gets their own HO's (already tenant-scoped)
    // directory -- a pinned tenant user's calls are routed to their own HO.
    const session = getSession();
    const local = () => Promise.all([listTenants(), listStores()])
      .then(([t, s]) => ({ tenants: t, stores: s, hos: [], errors: [] }));
    // A remembered sign-in from before the platform login (or one that fell
    // back to the plain login) carries platform=false for good, which hid the
    // tenant/HO switch. So an unpinned super admin always asks for the platform
    // directory; if it answers, this is the platform HO and the session is
    // upgraded so HO routing works too. A plain HO refuses it -> local lists.
    const crossHo = Boolean(session && !session.pinnedHo && isSuperAdmin(user));
    const load = crossHo
      ? platformDirectory()
        .then((dir) => {
          if (!session.platform) setSession({ ...session, platform: true }, { remember: session.remember !== false });
          return dir;
        })
        .catch((err) => (session.platform ? Promise.reject(err) : local()))
      : local();
    load
      .then(({ tenants: tenantRows, stores: storeRows, hos: hoRows, errors }) => {
        if (cancelled) return;
        setTenants(tenantRows);
        setStores(storeRows);
        setHos(hoRows);
        setDirectoryWarnings(errors);
        setWorkspace((current) => {
          const next = reconcileWorkspace(current, user, tenantRows, storeRows);
          saveSettings({ onSelf: false, ...next });
          return next;
        });
      })
      .catch((err) => {
        if (cancelled) return;
        setDirectoryError(err?.message || 'Could not load tenants');
      })
      .finally(() => {
        if (!cancelled) setDirectoryLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [user, directoryVersion]);

  const refreshDirectory = useCallback(() => setDirectoryVersion((v) => v + 1), []);

  const login = useCallback(async (username, password) => {
    setIsAuthenticating(true);
    setError(null);
    setNotice(null);
    try {
      const loggedInUser = await loginRequest(username, password);
      const next = workspaceFromLogin(loadSettings(), loggedInUser);
      saveSettings({ onSelf: false, ...next });
      setWorkspace(next);
      setUser(loggedInUser);
      return loggedInUser;
    } catch (err) {
      setError(err.message || 'Login failed');
      throw err;
    } finally {
      setIsAuthenticating(false);
    }
  }, []);

  const logout = useCallback(async () => {
    await logoutRequest();
    setUser(null);
    setTenants([]);
    setStores([]);
    setDirectoryError(null);
    setNotice(null);
    setError(null);
  }, []);

  // "All tenants" view for cross-tenant screens (e.g. Legacy Order). The picked
  // tenant/store underneath is kept, so single-tenant screens keep working.
  const [allTenants, setAllTenantsState] = useState(() => {
    try { return localStorage.getItem('ntm.allTenants') === '1'; } catch { return false; }
  });
  const selectAllTenants = useCallback((on) => {
    setAllTenantsState(Boolean(on));
    try { localStorage.setItem('ntm.allTenants', on ? '1' : '0'); } catch { /* private mode */ }
  }, []);

  const changeTenant = useCallback((tenantId, onSelf = false) => {
    selectAllTenants(false);
    setWorkspace((current) => {
      const next = selectTenant(current, tenantId, stores, tenants, onSelf);
      saveSettings({ onSelf: false, ...next });
      return next;
    });
  }, [stores, tenants, selectAllTenants]);

  const changeStore = useCallback((storeId) => {
    setWorkspace((current) => {
      const store = stores.find((row) => String(row.store_id) === String(storeId)) || null;
      const next = selectStore(current, store, tenants);
      saveSettings({ onSelf: false, ...next });
      return next;
    });
  }, [stores, tenants]);

  const value = useMemo(
    () => ({
      user,
      isAuthenticated: Boolean(user),
      isAuthenticating,
      error,
      notice,
      login,
      logout,
      tenantId: workspace.tenantId || '',
      storeId: workspace.storeId || '',
      storeName: workspace.storeName || '',
      hoId: workspace.hoId || '',
      onSelf: Boolean(workspace.onSelf),
      tenants,
      stores,
      hos,
      directoryWarnings,
      directoryError,
      directoryLoading,
      refreshDirectory,
      changeTenant,
      changeStore,
      allTenants,
      selectAllTenants,
    }),
    [
      user,
      isAuthenticating,
      error,
      notice,
      login,
      logout,
      workspace,
      tenants,
      stores,
      hos,
      directoryWarnings,
      directoryError,
      directoryLoading,
      refreshDirectory,
      changeTenant,
      changeStore,
      allTenants,
      selectAllTenants,
    ]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error('useAuth must be used within an AuthProvider');
  return ctx;
}
