// Not-supplied items now in stock at a supplier: MediQ pops up for the PM (and
// the super admin) once per item, with a link to the Not-Supplied Watch page.
// The same news goes to the store's WhatsApp group at 07:30 from HO.
import React, { useEffect, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { canViewPurchase, isSuperAdmin } from '../../navigation/access.js';
import { supplyWatchAlerts } from '../../services/legacyOrderService.js';
import '../legacy-order/legacyOrder.css';
import './supplyWatch.css';

const POLL_MS = 10 * 60 * 1000;
const SEEN_KEY = 'nextech.mediq.supplyWatchSeen';
const asArray = (v) => (Array.isArray(v) ? v : []);
const keyOf = (it) => `${it.id}@${it.available_since || ''}`;

function readSeen() {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || '[]')); } catch { return new Set(); }
}
function writeSeen(seen) {
  try { localStorage.setItem(SEEN_KEY, JSON.stringify([...seen].slice(-500))); } catch { /* storage blocked */ }
}

export function SupplyWatchAlert({ user }) {
  const enabled = isSuperAdmin(user) || canViewPurchase(user);
  const [items, setItems] = useState([]);
  const navigate = useNavigate();

  useEffect(() => {
    if (!enabled) return undefined;
    let stopped = false;
    const check = async () => {
      let list;
      try { list = await supplyWatchAlerts(); } catch { return; }
      const seen = readSeen();
      const fresh = asArray(list).filter((it) => !seen.has(keyOf(it)));
      if (stopped || !fresh.length) return;
      fresh.forEach((it) => seen.add(keyOf(it)));
      writeSeen(seen);
      setItems((old) => [...old, ...fresh.filter((f) => !old.some((o) => o.id === f.id))]);
      window.nexoraDesktop?.requestAttention?.();
    };
    const first = setTimeout(check, 20 * 1000);
    const timer = setInterval(check, POLL_MS);
    return () => { stopped = true; clearTimeout(first); clearInterval(timer); };
  }, [enabled]);

  if (!items.length) return null;
  const stores = [...new Set(items.map((i) => i.store_name))];
  const close = () => setItems([]);
  const open = () => { close(); navigate(`/procurement/supply-watch?store=${encodeURIComponent(stores[0])}`); };

  return (
    <div className="lgo-modal-backdrop">
      <div className="lgo-modal" style={{ width: 'min(640px, 94vw)' }} role="dialog" aria-modal="true" aria-labelledby="sw-alert-title">
        <header className="lgo-modal-head">
          <h3 id="sw-alert-title">Not-supplied items now in stock at suppliers · {stores.join(', ')}</h3>
          <button type="button" className="lgo-modal-x" aria-label="Close" onClick={close}>×</button>
        </header>
        <ul className="sw-alert-list">
          {items.map((it) => (
            <li key={it.id}>
              <b>{stores.length > 1 ? `${it.store_name} · ` : ''}{it.product_name}</b>
              <span>
                {asArray(it.found).slice(0, 3).map((f) => `${f.supplier_name || f.supplier_code} ${Number(f.stock) > 1 ? Number(f.stock) : 'available'}`).join(' · ')}
                {it.supplier_name ? ` — not supplied by ${it.supplier_name}` : ''}
              </span>
            </li>
          ))}
        </ul>
        <footer className="lgo-modal-foot">
          <button type="button" className="ntm-button ntm-button--primary" onClick={open}>Open Not-Supplied Watch</button>
          <button type="button" className="ntm-button" onClick={close}>Later</button>
        </footer>
      </div>
    </div>
  );
}
