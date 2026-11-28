// Order ready (owner request 2026-11-27): a purchase-manager login watches its
// stores' current order; when a new one is generated the app comes to the
// front on Procurement > Qty Check (the alert rides in the route state, read
// by ProcurementWorkspacePage). Same rule as supplier-stock-client App.jsx.
// HO also opens the app on the store PC when it is closed
// (backend order_notice.open_store_clients).
import { useEffect } from 'react';
import { useNavigate } from 'react-router-dom';
import { legacyOrderHeader } from '../../services/legacyOrderService.js';
import { canViewPurchase, isSuperAdmin } from '../../navigation/access.js';

const POLL_MS = 30 * 1000;
const FIRST_RUN_RECENT_MINUTES = 30;

// Legacy OrderId is the generation time, yyyyMMddHHmmss.
function orderIdIsRecent(orderId, minutes) {
  const m = /^(\d{4})(\d{2})(\d{2})(\d{2})(\d{2})(\d{2})/.exec(String(orderId || ''));
  if (!m) return false;
  const at = new Date(+m[1], +m[2] - 1, +m[3], +m[4], +m[5], +m[6]);
  return Date.now() - at.getTime() < minutes * 60 * 1000;
}

function pmStoreCodes(user) {
  if (!user || isSuperAdmin(user) || !canViewPurchase(user)) return [];
  const codes = (user.roles || [])
    .filter((role) => String(role?.role_name || role?.role || '').toLowerCase().includes('purchase'))
    .map((role) => String(role?.store_code || '').trim().toUpperCase())
    .filter(Boolean);
  return [...new Set(codes)].slice(0, 4);
}

export function useOrderReadyWatch(user) {
  const navigate = useNavigate();
  const key = pmStoreCodes(user).join(',');

  useEffect(() => {
    const codes = key ? key.split(',') : [];
    if (!codes.length) return undefined;
    let stopped = false;
    const check = async () => {
      for (const code of codes) {
        let header;
        try { header = await legacyOrderHeader(code); } catch { continue; }
        const id = header?.order_id ? String(header.order_id) : '';
        if (!id || stopped) continue;
        const seenKey = `nextech.mediq.orderSeen.${code}`;
        let seen = '';
        try { seen = localStorage.getItem(seenKey) || ''; } catch { /* storage blocked */ }
        if (id === seen) continue;
        try { localStorage.setItem(seenKey, id); } catch { /* storage blocked */ }
        if (!seen && !orderIdIsRecent(id, FIRST_RUN_RECENT_MINUTES)) continue;
        navigate('/procurement', { state: { orderAlert: { store: code, orderId: id, orderNo: header.order_no, nonce: Date.now() } } });
        window.nexoraDesktop?.requestAttention?.();
        return;
      }
    };
    check();
    const timer = setInterval(check, POLL_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [key, navigate]);
}
