import React, { useEffect, useState } from 'react';
import { Navigate, Outlet, useLocation } from 'react-router-dom';
import { Sidebar } from './Sidebar.jsx';
import { TopBar } from './TopBar.jsx';
import { ModuleErrorBoundary } from '../components/ErrorBoundary.jsx';
import { useAuth } from '../contexts/AuthContext.jsx';
import { resolvePathForUser } from '../navigation/access.js';
import { loadCollapsed, saveCollapsed } from './sidebarState.js';
import { isCompactView } from '../ui/viewFit.js';
import { useOrderCacheSync } from '../modules/procurement-workspace/orderCacheSync.js';
import { useOrderReadyWatch } from '../modules/procurement-workspace/orderReadyWatch.js';
import { useDailySummarySender } from '../modules/procurement-workspace/dailySummarySender.js';
import { useHoOutboxSender } from '../modules/procurement-workspace/hoOutboxSender.js';
import { userPrefsMe } from '../services/legacyOrderService.js';
import { canViewPurchase, isSuperAdmin } from '../navigation/access.js';
import { WarehouseOrderAlert } from '../modules/legacy-order/warehouseOrderWatch.jsx';
import { SupplyWatchAlert } from '../modules/supply-watch/supplyWatchAlert.jsx';

function GuardedOutlet() {
  const { user, hoId } = useAuth();
  const location = useLocation();
  const redirect = resolvePathForUser(user, location.pathname);
  if (redirect && redirect !== location.pathname) return <Navigate to={redirect} replace />;
  // A super admin switching to a tenant on another HO: remount the page so it
  // reloads everything from that HO instead of showing the previous HO's data.
  return <Outlet key={hoId || 'platform'} />;
}

// Phones: the sidebar becomes a slide-in menu instead of taking most of the width.
const PHONE_QUERY = '(max-width: 820px)';
function useIsPhone() {
  const query = typeof window !== 'undefined' && window.matchMedia ? window.matchMedia(PHONE_QUERY) : null;
  const [phone, setPhone] = useState(() => Boolean(query && query.matches));
  useEffect(() => {
    if (!query) return undefined;
    const onChange = (e) => setPhone(e.matches);
    if (query.addEventListener) query.addEventListener('change', onChange);
    else query.addListener(onChange);
    return () => {
      if (query.removeEventListener) query.removeEventListener('change', onChange);
      else query.removeListener(onChange);
    };
  }, [query]);
  return phone;
}

export function AppShell() {
  const [collapsed, setCollapsed] = useState(() => loadCollapsed(isCompactView()));
  const { user } = useAuth();
  const location = useLocation();
  const isPhone = useIsPhone();
  const [menuOpen, setMenuOpen] = useState(false);
  // Close the menu after every navigation (tapping a link) and when leaving phone width.
  useEffect(() => { setMenuOpen(false); }, [location.pathname, isPhone]);
  // Keep this PM's store order cache downloaded to this PC.
  useOrderCacheSync(user);
  // A new order for this PM's store opens Procurement > Qty Check.
  useOrderReadyWatch(user);
  // The user's own WhatsApp (live only while signed in) and, for the Pharma
  // (head) PM, the 8 PM whole-store day summary sent from it.
  const [prefs, setPrefs] = useState(null);
  useEffect(() => { userPrefsMe().then(setPrefs).catch(() => setPrefs(null)); }, [user]);
  const waUser = user?.username && prefs?.whatsapp_enabled !== false ? user.username : '';
  useEffect(() => { window.nexoraDesktop?.whatsapp?.setUser?.(waUser); }, [waUser]);
  const pmStores = (!user || isSuperAdmin(user) || !canViewPurchase(user)) ? [] : [...new Set((user.roles || [])
    .filter((r) => String(r?.role_name || r?.role || '').toLowerCase().includes('purchase'))
    .map((r) => String(r?.store_code || '').trim().toUpperCase()).filter(Boolean))].slice(0, 4);
  useDailySummarySender({ storeCodes: pmStores, enabled: Boolean(waUser) && prefs?.default_product_type === 'Pharma' });
  // Sends HO could not make with its own (logged-out) WhatsApp go out from the super admin's.
  useHoOutboxSender({ enabled: Boolean(waUser) && isSuperAdmin(user) });

  function toggleCollapsed() {
    setCollapsed((value) => {
      const next = !value;
      saveCollapsed(next);
      return next;
    });
  }

  return (
    <div className={`ntm-shell${collapsed && !isPhone ? ' ntm-shell--collapsed' : ''}${menuOpen ? ' ntm-shell--menu-open' : ''}`}>
      <Sidebar collapsed={collapsed && !isPhone} onToggle={toggleCollapsed} />
      <button type="button" className="ntm-mobile-menu" aria-label={menuOpen ? 'Close menu' : 'Open menu'}
        aria-expanded={menuOpen} onClick={() => setMenuOpen((open) => !open)}>
        <span aria-hidden="true">{menuOpen ? '✕' : '☰'}</span>
      </button>
      <div className="ntm-mobile-scrim" aria-hidden="true" onClick={() => setMenuOpen(false)} />
      {/* Photo glass backdrop behind everything (Settings > Appearance). */}
      <div className="ntm-backdrop" aria-hidden="true" />
      {/* Theme-tinted watermark over the whole window (Settings > Appearance). */}
      <div className="ntm-watermark" aria-hidden="true" />
      <div className="ntm-shell__main">
        <TopBar />
        <main className="ntm-shell__content">
          <ModuleErrorBoundary resetKey={location.pathname}>
            <GuardedOutlet />
          </ModuleErrorBoundary>
        </main>
      </div>
      {/* Super admin: where an NMW (warehouse) order run came from. */}
      <WarehouseOrderAlert user={user} />
      {/* PM: not-supplied items a supplier now has in stock. */}
      <SupplyWatchAlert user={user} />
    </div>
  );
}
