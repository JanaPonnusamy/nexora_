// Check in portal (owner 2026-12-23): sign in to every saved supplier portal and
// look ONE product up right now -- stock or availability, rate, MRP and offer
// per supplier. Backend: legacy_order/portal_live_check.py (HO does the HTTP; a
// RetailOrders portal encrypts its data and is answered "open in the browser").
// Used from the Procurement product panel, Qty Check and the Not-Supplied Watch.
//
// Ordering (same day): in Qty Check the PM adds a portal product to that
// supplier's portal cart (legacy_order/portal_order.py). A cart is ordered on
// the portal by itself at the supplier's line count (default 10) or before its
// cutoff time; the PM can also "Submit now". The HO really sends only when
// PORTAL_ORDER_SUBMIT=1 -- until then every submit is a dry run (shown).
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import {
  portalCart, portalCartAdd, portalCartQty, portalCartRemove, portalCartSubmit, portalCheck,
  portalOrderSettings, portalOrderSettingsSave,
} from '../../services/legacyOrderService.js';
import './portalCheck.css';

const num = (v) => (v == null || !Number.isFinite(Number(v)) ? null : Number(v));
const money = (v) => (num(v) ? num(v).toFixed(2) : '');
const clean = (s) => String(s || '').replace(/\s+/g, ' ').trim();
const ORDERABLE = new Set(['pms', 'saradha', 'easysol', 'varthagam', 'shalimar']);
const hhmm = (v) => (v ? String(v).replace('T', ' ').slice(11, 16) : '');

const STATUS_TEXT = {
  failed: 'Could not read', timeout: 'No answer', no_login: 'No login saved', browser: 'Browser only',
};
const MATCH = {
  exact: ['Same', 'is-exact', 'Same product (brand, strength, form)'],
  close: ['Close', 'is-close', 'Close name -- check the pack / strength before ordering'],
  other: ['Other', 'is-other', 'Same brand, another strength or variant -- this product itself is not listed'],
};
const SUBMIT_TEXT = { SENT: 'Ordered', DRYRUN: 'Dry run (not sent)', FAILED: 'Failed', RUNNING: 'Sending…', BUSY: 'Already sending', EMPTY: 'Empty' };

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

// The "Add to cart" cell of one portal line (Qty Check only).
function OrderCell({ store, order, portal, m, onCart }) {
  const [qty, setQty] = useState(() => Math.max(1, Math.round(num(order.qty) || 1)));
  const [state, setState] = useState({ busy: false, text: '', error: '' });
  if (!m.available || m.match === 'other' || !ORDERABLE.has(portal.family)) return null;
  const add = async () => {
    setState({ busy: true, text: '', error: '' });
    try {
      const res = await portalCartAdd(store, {
        product_code: order.productCode, product_name: order.productName, host: portal.host,
        supplier_code: m.supplier_codes?.[0], supplier_name: m.supplier_names?.[0], qty, ref: m.ref,
      });
      const c = (res?.carts || [])[0];
      const n = c?.cart?.length || 0;
      const at = c?.setting?.submit_at_lines;
      const auto = c?.setting?.auto_submit;
      const last = c?.last_submit;
      let text = `In cart (${n}${auto ? `/${at}` : ''})`;
      if (last && last.status && Date.now() - new Date(last.started_at).getTime() < 60000) text += ` · ${SUBMIT_TEXT[last.status] || last.status}`;
      setState({ busy: false, text, error: '' });
      onCart?.();
    } catch (e) {
      setState({ busy: false, text: '', error: e?.message || 'Could not add' });
    }
  };
  return (
    <span className="pchk-order">
      <input type="number" min={1} max={9999} value={qty} onChange={(e) => setQty(Math.max(1, Number(e.target.value) || 1))}
        aria-label="Quantity" disabled={state.busy} />
      <button type="button" className="ntm-button ntm-button--primary pchk-add" disabled={state.busy} onClick={add}
        title="Put this portal product in the supplier's portal cart">
        {state.busy ? '…' : state.text ? 'Update' : 'Add to cart'}
      </button>
      {state.text && <small className="pchk-ok">{state.text}</small>}
      {state.error && <small className="pchk-err" title={state.error}>{state.error}</small>}
    </span>
  );
}

export function PortalCheckDialog({ store, name, code, supplier, order, onCart, onClose }) {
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
  const ordering = Boolean(order);
  return (
    <div className="pchk-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pchk-dialog" role="dialog" aria-modal="true" aria-labelledby="pchk-title" tabIndex={-1} ref={boxRef}>
        <div className="pchk-head">
          <div>
            <div className="pchk-eyebrow">Check in portal · live from the supplier websites{ordering ? ' · add to a portal cart to order' : ''}</div>
            <h2 id="pchk-title">{clean(data?.product || name) || `#${code}`}</h2>
            <div className="pchk-sub">
              {[code ? `#${code}` : null, data?.mrp ? `MRP ₹${money(data.mrp)}` : null, ordering ? `Order qty ${order.qty ?? '—'}` : null,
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
                    {ordering && <th>Order</th>}
                  </tr>
                </thead>
                <tbody>
                  {data.portals.map((p) => {
                    if (p.status !== 'ok' || !p.matches.length) {
                      return (
                        <tr key={p.host} className="pchk-row-muted">
                          <td><b>{clean(p.supplier_name)}</b></td>
                          <td colSpan={ordering ? 8 : 7}>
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
                          {ordering && <td><OrderCell store={store} order={order} portal={p} m={m} onCart={onCart} /></td>}
                        </tr>
                      );
                    });
                  })}
                </tbody>
              </table>
            </div>
            <p className="pchk-note">
              {ordering
                ? 'Add to cart puts the product in that supplier\'s portal cart; the cart is ordered on the portal at the supplier\'s line count or before its cutoff time (Portal carts), or by Submit now.'
                : 'Read only — nothing is added to any cart.'} Stock shown as Available / Not available where the portal gives no quantity.
            </p>
          </>
        )}
      </div>
    </div>
  );
}

// A small button that opens the dialog. `compact` fits a panel header; `order`
// ({productCode, productName, qty}) turns on Add to cart (Qty Check).
export function PortalCheckButton({ store, name, code, supplier, order, onCart, compact = false, disabled = false }) {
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
      {open && <PortalCheckDialog store={store} name={name} code={code} supplier={supplier} order={order} onCart={onCart}
        onClose={() => setOpen(false)} />}
    </>
  );
}

// ---- Qty Check: check many rows in the background -----------------------------

const summarize = (data) => {
  let suppliers = 0;
  let best = null;
  (data?.portals || []).forEach((p) => {
    const ok = p.matches.filter((m) => m.available && m.match !== 'other');
    if (ok.length) suppliers += 1;
    ok.forEach((m) => {
      if (num(m.rate) && (!best || num(m.rate) < best.rate)) best = { rate: num(m.rate), supplier: m.supplier_names?.[0] || p.supplier_name };
    });
  });
  return { suppliers, best };
};

// rows: [{key, name}] -- checked two at a time, at most `limit` per run.
export function usePortalBulkCheck(store, rows, enabled, limit = 40) {
  const [byCode, setByCode] = useState({});
  const [running, setRunning] = useState(false);
  const runRef = useRef(0);
  const wanted = useMemo(() => (enabled ? rows.slice(0, limit) : []), [enabled, rows, limit]);
  const wantedKey = wanted.map((r) => r.key).join(',');

  useEffect(() => { setByCode({}); }, [store]);
  useEffect(() => {
    if (!enabled || !store || !wanted.length) return undefined;
    const run = ++runRef.current;
    const queue = wanted.filter((r) => !byCode[r.key]);
    if (!queue.length) return undefined;
    setRunning(true);
    let active = 0;
    const next = () => {
      if (run !== runRef.current) return;
      if (!queue.length && !active) { setRunning(false); return; }
      while (active < 2 && queue.length) {
        const r = queue.shift();
        active += 1;
        setByCode((cur) => ({ ...cur, [r.key]: { loading: true } }));
        portalCheck(store, { name: r.name, code: r.key })
          .then((data) => setByCode((cur) => ({ ...cur, [r.key]: { loading: false, ...summarize(data) } })))
          .catch((e) => setByCode((cur) => ({ ...cur, [r.key]: { loading: false, error: e?.message || 'failed' } })))
          .finally(() => { active -= 1; next(); });
      }
    };
    next();
    return () => { runRef.current += 1; setRunning(false); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [enabled, store, wantedKey]);

  return { byCode, running, checked: Object.values(byCode).filter((v) => !v.loading).length, total: wanted.length };
}

export function PortalAvailChip({ result, onOpen }) {
  if (!result) return null;
  const open = (e) => { e.stopPropagation(); onOpen?.(); };
  if (result.loading) return <span className="pchk-chip is-wait" title="Checking the supplier portals…">🌐 …</span>;
  if (result.error) return <button type="button" className="pchk-chip is-err" title={result.error} onClick={open}>🌐 ?</button>;
  const ok = result.suppliers > 0;
  const tip = ok
    ? `In stock at ${result.suppliers} supplier portal${result.suppliers === 1 ? '' : 's'}${result.best ? `\nLowest rate ₹${result.best.rate.toFixed(2)} (${result.best.supplier})` : ''}\nClick to see them and add to a portal cart`
    : 'No supplier portal has it in stock — click for details';
  return (
    <button type="button" className={`pchk-chip ${ok ? 'is-ok' : 'is-nil'}`} title={tip} onClick={open}>
      🌐 {ok ? result.suppliers : '0'}{ok && result.best ? ` · ₹${result.best.rate.toFixed(2)}` : ''}
    </button>
  );
}

// ---- carts -----------------------------------------------------------------------

export function usePortalCart(store, tick) {
  const [data, setData] = useState(null);
  const load = useCallback(() => {
    if (!store) { setData(null); return; }
    portalCart(store).then(setData).catch(() => {});
  }, [store]);
  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load, tick]);
  const lines = (data?.carts || []).reduce((n, c) => n + (c.cart?.length || 0), 0);
  return { data, lines, reload: load };
}

export function PortalCartChip({ cart, onOpen }) {
  const n = cart.lines;
  return (
    <button type="button" className={`pchk-cartchip${n ? ' has-lines' : ''}`} onClick={onOpen}
      title="Portal carts: what is waiting to be ordered on each supplier's portal, the auto-submit settings and Submit now">
      🛒 Portal carts{n ? ` · ${n}` : ''}
    </button>
  );
}

function SettingRow({ store, s, onSaved }) {
  const [form, setForm] = useState({ auto_submit: s.auto_submit, submit_at_lines: s.submit_at_lines, cutoff_time: s.cutoff_time || '' });
  const [msg, setMsg] = useState('');
  const dirty = form.auto_submit !== s.auto_submit || Number(form.submit_at_lines) !== Number(s.submit_at_lines)
    || (form.cutoff_time || '') !== (s.cutoff_time || '');
  const save = async () => {
    setMsg('');
    try {
      await portalOrderSettingsSave(store, { supplier_code: s.supplier_code, ...form });
      setMsg('Saved');
      onSaved?.();
    } catch (e) { setMsg(e?.message || 'Not saved'); }
  };
  return (
    <tr className={s.can_order ? undefined : 'pchk-row-muted'}>
      <td><b>{clean(s.supplier_name)}</b><br /><small className="pchk-dim">{s.host}</small></td>
      {s.can_order ? (
        <>
          <td><label className="pchk-switch"><input type="checkbox" checked={form.auto_submit}
            onChange={(e) => setForm({ ...form, auto_submit: e.target.checked })} /> Auto submit</label></td>
          <td><input type="number" min={1} max={200} className="pchk-num" value={form.submit_at_lines}
            onChange={(e) => setForm({ ...form, submit_at_lines: e.target.value })} /> products</td>
          <td><input type="time" className="pchk-time" value={form.cutoff_time}
            onChange={(e) => setForm({ ...form, cutoff_time: e.target.value })} /></td>
          <td>
            <button type="button" className="ntm-button ntm-button--secondary pchk-add" disabled={!dirty} onClick={save}>Save</button>
            {msg && <small className="pchk-dim"> {msg}</small>}
          </td>
        </>
      ) : <td colSpan={4}>Ordered in the browser (this portal encrypts its data)</td>}
    </tr>
  );
}

export function PortalCartDialog({ store, cart, onClose, onChanged }) {
  const [settings, setSettings] = useState(null);
  const [busy, setBusy] = useState('');
  const [notice, setNotice] = useState('');
  const boxRef = useRef(null);
  const loadSettings = useCallback(() => { portalOrderSettings(store).then(setSettings).catch((e) => setNotice(e?.message || '')); }, [store]);
  useEffect(() => { loadSettings(); }, [loadSettings]);
  useEffect(() => {
    boxRef.current?.focus();
    const onKey = (e) => { if (e.key === 'Escape') { e.stopPropagation(); onClose(); } };
    window.addEventListener('keydown', onKey, true);
    return () => window.removeEventListener('keydown', onKey, true);
  }, [onClose]);

  const act = async (key, fn, ok) => {
    setBusy(key);
    setNotice('');
    try {
      const res = await fn();
      setNotice(typeof ok === 'function' ? ok(res) : ok);
      onChanged?.();
    } catch (e) {
      setNotice(e?.message || 'That did not work.');
    } finally { setBusy(''); }
  };
  const carts = cart.data?.carts || [];
  const submitOn = cart.data?.submit_enabled ?? settings?.submit_enabled;
  return (
    <div className="pchk-backdrop" role="presentation" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="pchk-dialog" role="dialog" aria-modal="true" aria-labelledby="pcart-title" tabIndex={-1} ref={boxRef}>
        <div className="pchk-head">
          <div>
            <div className="pchk-eyebrow">{store} · supplier portal carts</div>
            <h2 id="pcart-title">Portal carts</h2>
          </div>
          <div className="pchk-head-actions">
            <button type="button" className="pchk-close" onClick={onClose} aria-label="Close">✕</button>
          </div>
        </div>
        {submitOn === false && (
          <p className="pchk-summary is-nil">
            Ordering on supplier portals is <b>switched off</b> on this HO: a submit signs in and prepares the order but sends nothing,
            and the lines stay in the cart.
          </p>
        )}
        {notice && <p className="pchk-summary">{notice}</p>}
        <div className="pchk-scroll">
          {!carts.length && <p className="pchk-dim">No products in any portal cart. Add them from Qty Check (🌐 Web portal).</p>}
          {carts.map((c) => {
            const s = c.setting || {};
            const last = c.last_submit;
            return (
              <section key={c.host} className="pcart-supplier">
                <div className="pcart-head">
                  <b>{clean(c.supplier_name) || c.host}</b>
                  <span className="pchk-dim">
                    {c.cart.length} in cart
                    {s.auto_submit ? ` · auto submit at ${s.submit_at_lines}` : ' · auto submit off'}
                    {s.cutoff_time ? ` · cutoff ${s.cutoff_time}` : ''}
                  </span>
                  {last && (
                    <span className={`pchk-tag pcart-last is-${String(last.status).toLowerCase()}`} title={last.message || ''}>
                      {SUBMIT_TEXT[last.status] || last.status} {hhmm(last.started_at)}{last.order_no ? ` · #${last.order_no}` : ''}
                    </span>
                  )}
                  <button type="button" className="ntm-button ntm-button--primary pchk-add" disabled={!c.cart.length || busy === c.host}
                    onClick={() => act(c.host, () => portalCartSubmit(store, c.host),
                      (r) => `${clean(c.supplier_name)}: ${SUBMIT_TEXT[r?.status] || r?.status}${r?.order_no ? ` #${r.order_no}` : ''} — ${r?.message || ''}`)}>
                    {busy === c.host ? 'Sending…' : 'Submit now'}
                  </button>
                </div>
                {c.cart.length > 0 && (
                  <table className="pchk-table">
                    <thead><tr><th>Our product</th><th>Portal product</th><th>Supplier</th><th className="r">Qty</th><th className="r">Rate</th><th>Added</th><th /></tr></thead>
                    <tbody>
                      {c.cart.map((ln) => (
                        <tr key={ln.id}>
                          <td>{clean(ln.product_name) || `#${ln.product_code}`}</td>
                          <td>{clean(ln.portal_name)} <small className="pchk-dim">{clean(ln.packing)}</small></td>
                          <td>{clean(ln.supplier_name) || ln.supplier_code}</td>
                          <td className="r">
                            <input type="number" min={1} className="pchk-num" defaultValue={ln.qty}
                              onBlur={(e) => { const q = Number(e.target.value); if (q > 0 && q !== ln.qty) act(`q${ln.id}`, () => portalCartQty(store, ln.id, q), 'Qty saved'); }} />
                          </td>
                          <td className="r">{money(ln.rate)}</td>
                          <td><small className="pchk-dim">{ln.added_by} {hhmm(ln.added_at)}</small></td>
                          <td><button type="button" className="pchk-close" title="Remove from the cart" disabled={busy === `r${ln.id}`}
                            onClick={() => act(`r${ln.id}`, () => portalCartRemove(store, ln.id), 'Removed')}>✕</button></td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                )}
                {c.sent?.length > 0 && (
                  <p className="pchk-dim pcart-sent">Ordered today: {c.sent.map((ln) => `${clean(ln.product_name) || ln.product_code} ×${ln.qty}`).join(', ')}</p>
                )}
              </section>
            );
          })}
          <h3 className="pcart-settings-title">Supplier-wise auto submit</h3>
          <p className="pchk-dim">
            When a supplier's cart reaches the number of products, it is ordered on the portal by itself. Before the cutoff time,
            whatever is already in the cart is ordered. Sent lines are assigned to that supplier in the order.
          </p>
          <table className="pchk-table">
            <thead><tr><th>Supplier</th><th>Auto submit</th><th>Order at</th><th>Cutoff time</th><th /></tr></thead>
            <tbody>
              {(settings?.suppliers || []).map((s) => <SettingRow key={s.host} store={store} s={s} onSaved={() => { loadSettings(); onChanged?.(); }} />)}
            </tbody>
          </table>
        </div>
      </div>
    </div>
  );
}
