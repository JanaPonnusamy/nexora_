// Check in portal (owner 2026-12-23): sign in to every saved supplier portal and
// look ONE product up right now -- stock or availability, rate, MRP and offer
// per supplier. Backend: legacy_order/portal_live_check.py (HO does the HTTP; a
// RetailOrders portal encrypts its data and is answered "open in the browser").
// Used from the Procurement product panel and the Not-Supplied Watch panel.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { portalCheck } from '../../services/legacyOrderService.js';
import './portalCheck.css';

const num = (v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v));
const money = (v) => (num(v) ? num(v).toFixed(2) : '');
const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();

const STATUS_TEXT = {
  failed: 'Could not read', timeout: 'No answer', no_login: 'No login saved', browser: 'Browser only',
};
const MATCH = {
  exact: ['Same', 'is-exact', 'Same product (brand, strength, form)'],
  close: ['Close', 'is-close', 'Close name -- check the pack / strength before ordering'],
  other: ['Other', 'is-other', 'Same brand, another strength or variant -- this product itself is not listed'],
};

function StockCell({ m, qtyShown }) {
  if (m.stock == null) return <span className="pchk-dim" title="Not read for this line">—</span>;
  if (!m.available) return <span className="pchk-stock is-nil">{qtyShown ? '0' : 'Not available'}</span>;
  return <span className="pchk-stock is-ok">{qtyShown ? num(m.stock).toLocaleString('en-IN') : 'Available'}</span>;
}

function Summary({ data }) {
  const ok = data.portals.filter((p) => p.status === 'ok');
  const have = new Set();
  data.portals.forEach((p) => p.matches.forEach((m) => {
    if (m.available && m.match !== 'other') (m.supplier_names?.length ? m.supplier_names : [p.supplier_name]).forEach((n) => have.add(n));
  }));
  return (
    <p className={`pchk-summary ${have.size ? 'is-ok' : 'is-nil'}`}>
      {have.size
        ? <>In stock at <b>{have.size}</b> supplier{have.size === 1 ? '' : 's'}: {[...have].join(', ')}</>
        : <>Not in stock at any of the {ok.length} portals that answered.</>}
    </p>
  );
}

export function PortalCheckDialog({ store, name, code, supplier, onClose }) {
  const [state, setState] = useState({ loading: true, error: '', data: null });
  const [started, setStarted] = useState(Date.now());
  const [elapsed, setElapsed] = useState(0);
  const boxRef = useRef(null);

  const run = useCallback(() => {
    let cancelled = false;
    setState({ loading: true, error: '', data: null });
    setStarted(Date.now());
    portalCheck(store, { name, code, supplier })
      .then((data) => { if (!cancelled) setState({ loading: false, error: '', data }); })
      .catch((e) => { if (!cancelled) setState({ loading: false, error: e?.message || 'Portal check failed', data: null }); });
    return () => { cancelled = true; };
  }, [store, name, code, supplier]);

  useEffect(() => run(), [run]);
  useEffect(() => {
    if (!state.loading) return undefined;
    const t = setInterval(() => setElapsed(Math.round((Date.now() - started) / 1000)), 500);
    return () => clearInterval(t);
  }, [state.loading, started]);
  useEffect(() => {
    boxRef.current?.focus();
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const data = state.data;
  return (
    <div className="pchk-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pchk-dialog" role="dialog" aria-modal="true" aria-labelledby="pchk-title" tabIndex={-1} ref={boxRef}>
        <div className="pchk-head">
          <div>
            <div className="pchk-eyebrow">Check in portal · live from the supplier websites</div>
            <h2 id="pchk-title">{clean(data?.product || name) || `#${code}`}</h2>
            <div className="pchk-sub">
              {[code ? `#${code}` : null, data?.mrp ? `MRP ₹${money(data.mrp)}` : null,
                data ? `searched "${data.term}" at ${String(data.checked_at).slice(11, 16)}` : null].filter(Boolean).join(' · ')}
            </div>
          </div>
          <div className="pchk-head-actions">
            <button type="button" className="ntm-button ntm-button--secondary" onClick={run} disabled={state.loading}>
              {state.loading ? 'Checking…' : 'Check again'}
            </button>
            <button type="button" className="pchk-close" onClick={onClose} aria-label="Close">✕</button>
          </div>
        </div>

        {state.loading && (
          <div className="pchk-loading">
            <span className="pchk-spinner" aria-hidden="true" />
            Signing in to the supplier portals and searching… {elapsed}s
            <small>The first check can take up to a minute; later checks reuse the sign-in.</small>
          </div>
        )}
        {state.error && <p className="pchk-error">{state.error}</p>}

        {data && (
          <>
            <Summary data={data} />
            <div className="pchk-scroll">
              <table className="pchk-table">
                <thead>
                  <tr>
                    <th>Supplier</th><th>Portal product</th><th>Pack</th><th className="r">Stock</th>
                    <th className="r">Rate</th><th className="r">MRP</th><th>Offer</th><th>Match</th>
                  </tr>
                </thead>
                <tbody>
                  {data.portals.map((p) => {
                    if (p.status !== 'ok' || !p.matches.length) {
                      return (
                        <tr key={p.host} className="pchk-row-muted">
                          <td><b>{clean(p.supplier_name)}</b></td>
                          <td colSpan={7}>
                            {p.status !== 'ok' && <span className="pchk-tag">{STATUS_TEXT[p.status] || p.status}</span>}
                            {p.message}
                          </td>
                        </tr>
                      );
                    }
                    return p.matches.map((m, i) => {
                      const [label, cls, tip] = MATCH[m.match] || [m.match, '', ''];
                      const who = m.supplier_names?.length ? m.supplier_names.join(' / ') : p.supplier_name;
                      return (
                        <tr key={`${p.host}-${i}`} className={m.match === 'other' ? 'pchk-row-other' : undefined}>
                          <td>{i === 0 || who !== (p.matches[i - 1].supplier_names || []).join(' / ')
                            ? <b>{clean(who)}</b> : <span className="pchk-dim">〃</span>}
                            {i === 0 && p.seconds != null && <small className="pchk-dim"> {p.seconds}s</small>}</td>
                          <td>{clean(m.name)}</td>
                          <td>{clean(m.packing)}</td>
                          <td className="r"><StockCell m={m} qtyShown={p.qty_shown} /></td>
                          <td className="r">{money(m.rate)}</td>
                          <td className="r">{money(m.mrp)}</td>
                          <td>{clean(m.offer)}</td>
                          <td><span className={`pchk-match ${cls}`} title={tip}>{label}</span></td>
                        </tr>
                      );
                    });
                  })}
                </tbody>
              </table>
            </div>
            <p className="pchk-note">
              Read only — nothing is added to any cart. Stock shown as Available / Not available where the portal gives no quantity.
            </p>
          </>
        )}
      </div>
    </div>
  );
}

// A small button that opens the dialog. `compact` fits a panel header.
export function PortalCheckButton({ store, name, code, supplier, compact = false, disabled = false }) {
  const [open, setOpen] = useState(false);
  if (!store || (!name && !code)) return null;
  return (
    <>
      <button
        type="button"
        className={`ntm-button ntm-button--secondary pchk-btn${compact ? ' is-compact' : ''}`}
        disabled={disabled}
        title="Sign in to the supplier portals and check this product's stock now"
        onClick={(e) => { e.stopPropagation(); setOpen(true); }}
      >
        🌐 Check in portal
      </button>
      {open && <PortalCheckDialog store={store} name={name} code={code} supplier={supplier} onClose={() => setOpen(false)} />}
    </>
  );
}
