// Customer Enquiry -- a store records what a customer wants (loose qty per
// product, products from the list or brand-new ones), checks where it can come
// from (other stores of the SAME tenant, supplier live stock, supplier web
// portals), a purchase manager assigns the order, and the customer is
// WhatsApped when the product is received. Admins also get the full report.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { searchProducts } from '../../services/stockEnquiryService.js';
import {
  assignEnquiryItem, checkEnquiryProduct, createEnquiry, enquiryReport, listEnquiries,
  enquiryMessageHistory, notifyEnquiryCustomer, sendEnquiryMessage, setEnquiryItemStatus, updateEnquiry,
} from '../../services/customerEnquiryService.js';
import { legacySuppliers, legacySupplierPortal } from '../../services/legacyOrderService.js';
import WebPanel from '../procurement-workspace/webPanel.jsx';
import { SITE_STATE_LABEL, siteCheckOne } from '../procurement-workspace/siteCheck.js';
import { isSuperAdmin } from '../../navigation/access.js';
import './customerEnquiry.css';

const sleep = (ms) => new Promise((resolve) => { setTimeout(resolve, ms); });
const num = (v) => { const n = Number(v); return Number.isFinite(n) ? n : 0; };
const money = (v) => num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
const pct = (v) => (v == null ? '–' : `${num(v).toFixed(1)}%`);
const when = (v) => { if (!v) return ''; const d = new Date(v); return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' }); };
const today = () => new Date().toISOString().slice(0, 10);

function roleNames(user) {
  return (user?.roles || []).map((r) => String(r?.role_name || r?.role || '').toLowerCase());
}
const isAdminUser = (user) => isSuperAdmin(user) || roleNames(user).some((n) => n.includes('admin'));
const isPmUser = (user) => isAdminUser(user) || roleNames(user).some((n) => n.includes('purchase'));

const STATUS_LABEL = {
  PENDING: 'Pending', AVAILABLE: 'Available', ORDERED: 'Ordered', RECEIVED: 'Received', CANCELLED: 'Cancelled',
  OPEN: 'Open', NOTIFIED: 'Customer told', CLOSED: 'Closed',
};
const Chip = ({ status }) => <span className={`ce-chip ce-chip--${String(status).toLowerCase()}`}>{STATUS_LABEL[status] || status}</span>;

// ---- product search (from the product list) -----------------------------------

function ProductSearch({ tenantId, storeId, onPick }) {
  const [text, setText] = useState('');
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const seq = useRef(0);

  useEffect(() => {
    const q = text.trim();
    if (q.length < 2 || !tenantId) { setRows([]); setError(''); return undefined; }
    const mine = ++seq.current;
    const timer = setTimeout(() => {
      setBusy(true);
      searchProducts(tenantId, q)
        .then((res) => {
          if (mine !== seq.current) return;
          // Own store's catalogue first (its product code is the one that
          // counts); a product only other stores carry still lists, by name.
          const seen = new Set();
          const out = [];
          const cards = [...(res?.stores || [])].sort((a, b) => (String(b.store_id) === String(storeId)) - (String(a.store_id) === String(storeId)));
          cards.forEach((card) => (card.products || []).forEach((p) => {
            const key = String(p.product_name || '').trim().toUpperCase();
            if (!key || seen.has(key)) return;
            seen.add(key);
            out.push({
              product_code: String(card.store_id) === String(storeId) ? p.product_code : null,
              product_name: p.product_name,
              mrp: p.mrp,
            });
          }));
          setRows(out.slice(0, 40));
          setError('');
        })
        .catch((e) => { if (mine === seq.current) setError(e?.message || 'Search failed.'); })
        .finally(() => { if (mine === seq.current) setBusy(false); });
    }, 300);
    return () => clearTimeout(timer);
  }, [text, tenantId, storeId]);

  const pick = (row) => { onPick(row); setText(''); setRows([]); };
  const q = text.trim();
  return (
    <div className="ce-search">
      <input
        type="text"
        value={text}
        placeholder="Search the product list… (type 2+ letters)"
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Enter' && rows[0]) pick(rows[0]); }}
      />
      {q.length >= 2 && (
        <div className="ce-search__drop">
          {busy && <div className="ce-search__note">Searching…</div>}
          {error && <div className="ce-search__note ce-bad">{error}</div>}
          {rows.map((r) => (
            <button type="button" key={`${r.product_code || ''}|${r.product_name}`} className="ce-search__row" onClick={() => pick(r)}>
              <span>{r.product_name}</span>
              <span className="ce-muted">{r.product_code ? `#${r.product_code}` : 'other store'}{r.mrp ? ` · MRP ${money(r.mrp)}` : ''}</span>
            </button>
          ))}
          {!busy && !rows.length && !error && <div className="ce-search__note">Not in the product list.</div>}
          <button type="button" className="ce-search__row ce-search__new" onClick={() => pick({ product_name: q.toUpperCase(), product_code: null, is_new_product: true })}>
            ＋ Add “{q.toUpperCase()}” as a new product (not in our list)
          </button>
        </div>
      )}
    </div>
  );
}

// ---- availability check (stores / suppliers / websites) -----------------------

function CheckPanel({ tenantId, storeId, storeCode, line, canAssign, onAssign, onWeb, webResults, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  useEffect(() => {
    let live = true;
    setData(null); setError('');
    checkEnquiryProduct(tenantId, { storeId, productName: line.product_name, productCode: line.product_code })
      .then((r) => { if (live) setData(r); })
      .catch((e) => { if (live) setError(e?.message || 'Check failed.'); });
    return () => { live = false; };
  }, [tenantId, storeId, line.product_name, line.product_code]);

  const web = webResults?.[line.product_name] || {};
  return (
    <div className="ce-check">
      <div className="ce-check__head">
        <div><strong>{line.product_name}</strong> <span className="ce-muted">· {line.loose_qty} loose</span></div>
        <button type="button" className="ce-btn" onClick={onClose}>Close</button>
      </div>
      {error && <div className="ce-bad">{error}</div>}
      {!data && !error && <div className="ce-muted">Checking stores and suppliers…</div>}
      {data && (
        <>
          {data.suggested && (
            <div className="ce-suggest">
              Suggested supplier: <strong>{data.suggested.supplier_name || data.suggested.supplier_code}</strong>
              {' '}· margin {pct(data.suggested.margin_pct)} · in stock at {data.suggested.store_name}
              {canAssign && onAssign && (
                <button type="button" className="ce-btn ce-btn--primary" onClick={() => onAssign({ supplier_code: data.suggested.supplier_code, supplier_name: data.suggested.supplier_name })}>Assign</button>
              )}
            </div>
          )}

          <h4>Our other stores <span className="ce-muted">(this tenant only)</span></h4>
          <table className="ce-table">
            <thead><tr><th>Store</th><th className="r">Stock</th><th>Product</th></tr></thead>
            <tbody>
              {data.stores.map((s) => (
                <tr key={s.store_id} className={num(s.stock) > 0 ? '' : 'ce-dim'}>
                  <td>{s.store_name}{s.own ? ' (this store)' : ''}</td>
                  <td className="r">{num(s.stock)}</td>
                  <td>{(s.products || []).slice(0, 2).map((p) => p.product_name).join(' · ')}</td>
                </tr>
              ))}
              {!data.stores.length && <tr><td colSpan={3} className="ce-muted">No store carries it.</td></tr>}
            </tbody>
          </table>

          <h4>Supplier live stock</h4>
          <table className="ce-table">
            <thead><tr><th>Supplier</th><th>Product</th><th className="r">Stock</th><th className="r">PTR</th><th className="r">MRP</th><th className="r">Margin</th><th className="r">Prev margin</th>{canAssign && <th />}</tr></thead>
            <tbody>
              {data.suppliers.map((s, i) => (
                <tr key={`${s.supplier_code}|${s.store_id}|${s.supplier_product_code}|${i}`} className={num(s.stock) > 0 ? '' : 'ce-dim'}>
                  <td>{s.supplier_name || s.supplier_code}<div className="ce-muted">{s.store_code}</div></td>
                  <td>{s.supplier_product_name}<div className="ce-muted">{s.packing}</div></td>
                  <td className="r">{num(s.stock)}</td>
                  <td className="r">{money(s.ptr)}</td>
                  <td className="r">{money(s.mrp)}</td>
                  <td className="r">{pct(s.margin_pct)}</td>
                  <td className="r" title={s.previous_purchase_date ? `last bought ${when(s.previous_purchase_date)}` : ''}>{pct(s.previous_margin_pct)}</td>
                  {canAssign && <td><button type="button" className="ce-btn" disabled={num(s.stock) <= 0} onClick={() => onAssign({ supplier_code: s.supplier_code, supplier_name: s.supplier_name })}>Assign</button></td>}
                </tr>
              ))}
              {!data.suppliers.length && <tr><td colSpan={canAssign ? 8 : 7} className="ce-muted">No supplier stock row matches.</td></tr>}
            </tbody>
          </table>

          <h4>Supplier websites <button type="button" className="ce-btn" onClick={onWeb}>🌐 Check websites</button></h4>
          {Object.keys(web).length ? (
            <table className="ce-table">
              <thead><tr><th>Website</th><th>Result</th><th>Stock</th><th>Offer</th>{canAssign && <th />}</tr></thead>
              <tbody>
                {Object.entries(web).map(([code, r]) => (
                  <tr key={code} className={r.available ? '' : 'ce-dim'}>
                    <td>{r.supplierName}</td>
                    <td>{r.label}{r.match ? <div className="ce-muted">{r.match}</div> : null}</td>
                    <td>{r.stock || '–'}</td>
                    <td>{r.offer || '–'}</td>
                    {canAssign && <td><button type="button" className="ce-btn" disabled={!r.available} onClick={() => onAssign({ supplier_code: code, supplier_name: r.supplierName })}>Assign</button></td>}
                  </tr>
                ))}
              </tbody>
            </table>
          ) : <div className="ce-muted">Not checked yet — opens each supplier’s site on the right and searches it.</div>}
        </>
      )}
    </div>
  );
}

// ---- duplicate confirmation ---------------------------------------------------

function DuplicateDialog({ matches, onConfirm, onCancel, busy }) {
  return (
    <div className="ce-modal" role="dialog" aria-modal="true">
      <div className="ce-modal__box">
        <h3>⚠ Multiple entries found today</h3>
        <p>The same customer name, mobile number or product was already entered today. Confirm this is a new entry for the customer.</p>
        <div className="ce-dups">
          {matches.map((m) => (
            <div key={m.enquiry_id} className="ce-dup">
              <div><strong>#{m.enquiry_no}</strong> · {m.customer_name} · {m.mobile} · {m.store_name} · {when(m.created_at)}</div>
              <div className="ce-muted">Matched on: {m.matched_on.join(', ')}</div>
              <div>{m.items.map((i) => `${i.product_name} (${num(i.loose_qty)})`).join(' · ')}</div>
            </div>
          ))}
        </div>
        <div className="ce-modal__actions">
          <button type="button" className="ce-btn" onClick={onCancel} disabled={busy}>Cancel</button>
          <button type="button" className="ce-btn ce-btn--primary" onClick={onConfirm} disabled={busy}>{busy ? 'Saving…' : 'Confirm & add to enquiry list'}</button>
        </div>
      </div>
    </div>
  );
}

// ---- web portal runner --------------------------------------------------------

function usePortalCheck({ store, lines }) {
  const webRef = useRef(null);
  const stopRef = useRef(false);
  const [supplierCode, setSupplierCode] = useState('');
  const [suppliers, setSuppliers] = useState([]);
  const [results, setResults] = useState({});
  const [running, setRunning] = useState(false);
  const [status, setStatus] = useState('');

  const run = useCallback(async () => {
    if (!store) { setStatus('Pick a store first.'); return; }
    if (!lines.length) return;
    stopRef.current = false;
    setRunning(true);
    setResults({});
    try {
      setStatus('Loading supplier portals…');
      const list = await legacySuppliers(store, '').then((r) => (Array.isArray(r) ? r : r?.items || [])).catch(() => []);
      const named = list.map((s) => ({
        code: String(s.UnifiedSupplierCODE ?? s.supplier_code ?? s.code ?? '').trim(),
        name: String(s.SupplierNAME ?? s.supplier_name ?? s.name ?? '').trim(),
      })).filter((s) => s.code);
      const portals = [];
      for (let i = 0; i < named.length; i += 6) {
        // eslint-disable-next-line no-await-in-loop
        const got = await Promise.all(named.slice(i, i + 6).map((s) => legacySupplierPortal(store, s.code).then((r) => ({ ...s, url: r?.portal?.url || '' })).catch(() => ({ ...s, url: '' }))));
        portals.push(...got.filter((p) => p.url));
      }
      setSuppliers(portals.map((p) => ({ supplier_code: p.code, supplier_name: p.name })));
      if (!portals.length) { setStatus('No supplier has a web portal saved for this store.'); return; }
      for (const portal of portals) {
        if (stopRef.current) break;
        setStatus(`Opening ${portal.name || portal.code}…`);
        setSupplierCode(portal.code);
        // WebPanel opens the supplier's saved portal (auto sign-in) when the code changes.
        await sleep(2500);
        for (let t = 0; t < 60 && !stopRef.current; t += 1) {
          if (webRef.current?.ready() && !(await webRef.current.loading())) break;
          // eslint-disable-next-line no-await-in-loop
          await sleep(500);
        }
        await sleep(2500);
        for (const line of lines) {
          if (stopRef.current) break;
          setStatus(`${portal.name || portal.code}: ${line.product_name}`);
          let res;
          try {
            // eslint-disable-next-line no-await-in-loop
            res = await siteCheckOne(webRef.current, line.product_name, 1, '');
          } catch (e) {
            res = { state: 'blocked', reason: e?.message };
          }
          const blocked = res.state === 'blocked';
          const available = ['cart', 'partial', 'check', 'available'].includes(res.state);
          setResults((cur) => ({
            ...cur,
            [line.product_name]: {
              ...(cur[line.product_name] || {}),
              [portal.code]: {
                supplierName: portal.name || portal.code,
                label: blocked ? `Not readable${res.reason ? ` (${res.reason})` : ' — sign in on the site'}` : (SITE_STATE_LABEL[res.state] || res.state),
                available, stock: res.stock, match: res.match, offer: res.offer,
              },
            },
          }));
        }
      }
      setStatus(stopRef.current ? 'Stopped.' : 'Website check finished.');
    } finally {
      setRunning(false);
    }
  }, [store, lines]);

  return { webRef, supplierCode, suppliers, results, running, status, run, stop: () => { stopRef.current = true; } };
}

// ---- new enquiry --------------------------------------------------------------

function NewEnquiry({ auth, canAssign, onSaved }) {
  const { tenantId, storeId, storeName, stores } = auth;
  const store = stores.find((s) => String(s.store_id) === String(storeId));
  const storeCode = store?.store_code || '';
  const [lines, setLines] = useState([]);
  const [customer, setCustomer] = useState({ name: '', mobile: '', advance: '', advanceNote: '' });
  const [checking, setChecking] = useState(null);
  const [webOpen, setWebOpen] = useState(false);
  const [dups, setDups] = useState(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState('');
  const portal = usePortalCheck({ store: storeCode, lines });

  const add = (row) => setLines((cur) => (cur.some((l) => l.product_name.toUpperCase() === String(row.product_name).toUpperCase())
    ? cur
    : [...cur, { product_code: row.product_code || null, product_name: row.product_name, is_new_product: Boolean(row.is_new_product), loose_qty: '' }]));
  const setQty = (name, qty) => setLines((cur) => cur.map((l) => (l.product_name === name ? { ...l, loose_qty: qty } : l)));
  const remove = (name) => { setLines((cur) => cur.filter((l) => l.product_name !== name)); if (checking === name) setChecking(null); };
  const checkedLine = lines.find((l) => l.product_name === checking) || null;

  const ready = lines.length > 0 && lines.every((l) => num(l.loose_qty) > 0);
  const mobileOk = customer.mobile.replace(/\D/g, '').length >= 10;

  const save = async (confirmDuplicate) => {
    setSaving(true); setMessage('');
    try {
      const res = await createEnquiry({
        tenant_id: tenantId, store_id: storeId, store_name: storeName || store?.store_name || '',
        customer_name: customer.name, mobile: customer.mobile,
        advance_amount: num(customer.advance), advance_note: customer.advanceNote,
        items: lines.map((l) => ({ product_code: l.product_code, product_name: l.product_name, is_new_product: l.is_new_product, loose_qty: num(l.loose_qty) })),
        confirm_duplicate: Boolean(confirmDuplicate),
      });
      if (res?.status === 'duplicate') { setDups(res.matches || []); return; }
      setDups(null);
      setLines([]); setChecking(null);
      setCustomer({ name: '', mobile: '', advance: '', advanceNote: '' });
      setMessage(`Enquiry #${res.enquiry?.enquiry_no} saved.`);
      onSaved?.();
    } catch (e) {
      setMessage(e?.message || 'Could not save the enquiry.');
    } finally {
      setSaving(false);
    }
  };

  return (
    <div className={`ce-new${webOpen ? ' ce-new--web' : ''}`}>
      <div className="ce-new__main">
        <section className="ce-card">
          <h3>1 · Products the customer needs</h3>
          <ProductSearch tenantId={tenantId} storeId={storeId} onPick={add} />
          {lines.length > 0 && (
            <table className="ce-table ce-lines">
              <thead><tr><th>Product</th><th className="r">Loose qty</th><th /></tr></thead>
              <tbody>
                {lines.map((l) => (
                  <tr key={l.product_name}>
                    <td>{l.product_name}{l.is_new_product ? <span className="ce-chip ce-chip--new">New product</span> : null}</td>
                    <td className="r"><input type="number" min="0" step="1" value={l.loose_qty} placeholder="qty" onChange={(e) => setQty(l.product_name, e.target.value)} /></td>
                    <td className="r">
                      <button type="button" className="ce-btn" onClick={() => setChecking(l.product_name)}>Check</button>
                      <button type="button" className="ce-btn" onClick={() => remove(l.product_name)} aria-label={`Remove ${l.product_name}`}>✕</button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {!lines.length && <div className="ce-muted">Search a product and add it, one or many. A product that is not in our list can be added as new.</div>}
        </section>

        {checkedLine && (
          <section className="ce-card">
            <CheckPanel
              tenantId={tenantId}
              storeId={storeId}
              storeCode={storeCode}
              line={{ ...checkedLine, loose_qty: num(checkedLine.loose_qty) }}
              canAssign={false}
              webResults={portal.results}
              onWeb={() => { setWebOpen(true); portal.run(); }}
              onClose={() => setChecking(null)}
            />
          </section>
        )}

        {lines.length > 0 && (
          <section className="ce-card">
            <h3>2 · Customer</h3>
            <div className="ce-form">
              <label>Name<input type="text" value={customer.name} onChange={(e) => setCustomer({ ...customer, name: e.target.value })} /></label>
              <label>Mobile / WhatsApp<input type="tel" inputMode="numeric" value={customer.mobile} placeholder="10-digit number" onChange={(e) => setCustomer({ ...customer, mobile: e.target.value })} /></label>
              <label>Advance collected (₹)<input type="number" min="0" step="1" value={customer.advance} onChange={(e) => setCustomer({ ...customer, advance: e.target.value })} /></label>
              <label>Advance note<input type="text" value={customer.advanceNote} placeholder="cash / UPI / receipt no." onChange={(e) => setCustomer({ ...customer, advanceNote: e.target.value })} /></label>
            </div>
            <div className="ce-actions">
              <button type="button" className="ce-btn ce-btn--primary" disabled={!ready || !customer.name.trim() || !mobileOk || saving} onClick={() => save(false)}>
                {saving ? 'Saving…' : 'Save enquiry'}
              </button>
              {!ready && <span className="ce-muted">Enter the loose qty for every product.</span>}
            </div>
          </section>
        )}
        {message && <div className="ce-note">{message}</div>}
      </div>

      {webOpen && (
        <aside className="ce-web">
          <div className="ce-web__bar">
            <strong>Supplier websites</strong>
            <span className="ce-muted">{portal.status}</span>
            {portal.running ? <button type="button" className="ce-btn" onClick={portal.stop}>Stop</button>
              : <button type="button" className="ce-btn" onClick={portal.run} disabled={!lines.length}>Run again</button>}
            <button type="button" className="ce-btn" onClick={() => setWebOpen(false)}>Hide</button>
          </div>
          <div className="ce-web__view">
            <WebPanel key={storeCode} ref={portal.webRef} store={storeCode} suppliers={portal.suppliers} supplierCode={portal.supplierCode} />
          </div>
        </aside>
      )}

      {dups && <DuplicateDialog matches={dups} busy={saving} onCancel={() => setDups(null)} onConfirm={() => save(true)} />}
    </div>
  );
}

// ---- enquiry list (own store) -------------------------------------------------

function AssignDialog({ item, suppliers, onSave, onCancel }) {
  const [code, setCode] = useState('');
  const [note, setNote] = useState('');
  const picked = suppliers.find((s) => s.code === code);
  return (
    <div className="ce-modal" role="dialog" aria-modal="true">
      <div className="ce-modal__box">
        <h3>Order “{item.product_name}”</h3>
        <label className="ce-field">Supplier
          <select value={code} onChange={(e) => setCode(e.target.value)}>
            <option value="">Select supplier…</option>
            {suppliers.map((s) => <option key={s.code} value={s.code}>{s.name || s.code}</option>)}
          </select>
        </label>
        <label className="ce-field">Note<input type="text" value={note} onChange={(e) => setNote(e.target.value)} /></label>
        <div className="ce-modal__actions">
          <button type="button" className="ce-btn" onClick={onCancel}>Cancel</button>
          <button type="button" className="ce-btn ce-btn--primary" disabled={!code} onClick={() => onSave({ supplier_code: code, supplier_name: picked?.name || '', note })}>Assign order</button>
        </div>
      </div>
    </div>
  );
}

// ---- WhatsApp history ---------------------------------------------------------

function MessageHistory({ tenantId, enq, refreshKey }) {
  const [items, setItems] = useState(null);
  const [error, setError] = useState('');
  const [text, setText] = useState('');
  const [sending, setSending] = useState(false);
  const load = useCallback(() => {
    enquiryMessageHistory(tenantId, enq.mobile)
      .then((r) => { setItems(r); setError(''); })
      .catch((e) => setError(e?.message || 'Could not load the history.'));
  }, [tenantId, enq.mobile]);
  useEffect(() => { load(); }, [load, refreshKey]);

  const send = async () => {
    if (!text.trim()) return;
    setSending(true); setError('');
    try {
      const r = await sendEnquiryMessage(enq.enquiry_id, text.trim());
      if (r?.result !== 'Sent') setError(`WhatsApp: ${r?.result}`);
      else setText('');
      load();
    } catch (e) { setError(e?.message || 'Could not send.'); } finally { setSending(false); }
  };

  return (
    <div className="ce-hist">
      <h4>WhatsApp history <span className="ce-muted">{enq.customer_name} · {enq.mobile}</span></h4>
      {error && <div className="ce-bad">{error}</div>}
      {items === null && !error && <div className="ce-muted">Loading…</div>}
      {items && !items.length && <div className="ce-muted">No message has been sent to this customer yet.</div>}
      <div className="ce-hist__list">
        {(items || []).map((m) => (
          <div key={m.msg_id} className={`ce-msg${m.status === 'FAILED' ? ' ce-msg--failed' : ''}`}>
            <div className="ce-msg__body">{m.body}</div>
            <div className="ce-muted">
              {when(m.sent_at)} · {m.status === 'SENT' ? 'Sent' : `Failed${m.detail ? ` — ${m.detail}` : ''}`}
              {m.enquiry_no ? ` · enquiry #${m.enquiry_no}` : ''}{m.sent_by ? ` · ${m.sent_by}` : ''}
            </div>
          </div>
        ))}
      </div>
      <div className="ce-hist__send">
        <input type="text" value={text} placeholder="Message the customer on WhatsApp…" onChange={(e) => setText(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') send(); }} />
        <button type="button" className="ce-btn ce-btn--primary" disabled={sending || !text.trim()} onClick={send}>{sending ? 'Sending…' : 'Send'}</button>
      </div>
    </div>
  );
}

function EnquiryCard({ enq, canAssign, onChange, storeCode, suppliers, tenantId, storeId }) {
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState('');
  const [assign, setAssign] = useState(null);
  const [check, setCheck] = useState(null);
  const [showHist, setShowHist] = useState(false);
  const [histKey, setHistKey] = useState(0);

  const run = async (fn) => {
    setBusy(true); setNote('');
    try { onChange(await fn()); setHistKey((k) => k + 1); } catch (e) { setNote(e?.message || 'Failed.'); } finally { setBusy(false); }
  };
  const received = enq.items.filter((i) => i.status === 'RECEIVED').length;
  const editAdvance = () => {
    const v = window.prompt('Advance collected (₹)', String(enq.advance_amount || 0));
    if (v == null) return;
    run(() => updateEnquiry(enq.enquiry_id, { advance_amount: num(v) }));
  };

  return (
    <article className="ce-card ce-enq">
      <header className="ce-enq__head">
        <div>
          <strong>#{enq.enquiry_no} · {enq.customer_name}</strong>
          <div className="ce-muted">{enq.mobile} · {enq.store_name} · {when(enq.created_at)} · by {enq.created_by}</div>
        </div>
        <div className="ce-enq__side">
          <Chip status={enq.status} />
          <button type="button" className="ce-link" onClick={editAdvance}>Advance ₹{money(enq.advance_amount)}</button>
        </div>
      </header>
      <table className="ce-table">
        <tbody>
          {enq.items.map((i) => (
            <tr key={i.item_id}>
              <td>{i.product_name}{i.is_new_product ? <span className="ce-chip ce-chip--new">New</span> : null}</td>
              <td className="r">{num(i.loose_qty)} loose</td>
              <td><Chip status={i.status} />{i.supplier_name ? <div className="ce-muted">{i.supplier_name}{i.assigned_by ? ` · ${i.assigned_by}` : ''}</div> : null}</td>
              <td className="r">
                <button type="button" className="ce-btn" onClick={() => setCheck(i)}>Check</button>
                {canAssign && i.status !== 'RECEIVED' && <button type="button" className="ce-btn" disabled={busy} onClick={() => setAssign(i)}>Assign order</button>}
                {i.status !== 'RECEIVED' && i.status !== 'CANCELLED' && <button type="button" className="ce-btn ce-btn--primary" disabled={busy} onClick={() => run(() => setEnquiryItemStatus(i.item_id, 'RECEIVED'))}>Received</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="ce-actions">
        {received > 0 && <button type="button" className="ce-btn" disabled={busy} onClick={() => run(() => notifyEnquiryCustomer(enq.enquiry_id).then((r) => { setNote(`WhatsApp: ${r.result}`); return r.enquiry; }))}>Send WhatsApp to customer</button>}
        {enq.status !== 'CLOSED' && enq.status !== 'CANCELLED' && (
          <>
            <button type="button" className="ce-btn" disabled={busy} onClick={() => run(() => updateEnquiry(enq.enquiry_id, { status: 'CLOSED' }))}>Close</button>
            <button type="button" className="ce-btn" disabled={busy} onClick={() => { if (window.confirm('Cancel this enquiry?')) run(() => updateEnquiry(enq.enquiry_id, { status: 'CANCELLED' })); }}>Cancel</button>
          </>
        )}
        <button type="button" className="ce-btn" onClick={() => setShowHist((v) => !v)}>💬 {showHist ? 'Hide' : 'WhatsApp'} history</button>
        {enq.notify_result && <span className="ce-muted">WhatsApp: {enq.notify_result}{enq.notified_at ? ` (${when(enq.notified_at)})` : ''}</span>}
        {note && <span className="ce-note">{note}</span>}
      </div>
      {showHist && <MessageHistory tenantId={tenantId} enq={enq} refreshKey={histKey} />}
      {check && (
        <CheckPanel
          tenantId={tenantId}
          storeId={storeId}
          storeCode={storeCode}
          line={{ ...check, loose_qty: num(check.loose_qty) }}
          canAssign={canAssign}
          onAssign={(s) => run(() => assignEnquiryItem(check.item_id, s)).then(() => setCheck(null))}
          onWeb={() => setNote('Open Check websites from the New enquiry tab.')}
          onClose={() => setCheck(null)}
        />
      )}
      {assign && (
        <AssignDialog
          item={assign}
          suppliers={suppliers}
          onCancel={() => setAssign(null)}
          onSave={(s) => { const item = assign; setAssign(null); run(() => assignEnquiryItem(item.item_id, s)); }}
        />
      )}
    </article>
  );
}

function EnquiryList({ auth, canAssign, refreshKey }) {
  const { tenantId, storeId, stores } = auth;
  const storeCode = stores.find((s) => String(s.store_id) === String(storeId))?.store_code || '';
  const [rows, setRows] = useState([]);
  const [q, setQ] = useState('');
  const [status, setStatus] = useState('');
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [suppliers, setSuppliers] = useState([]);

  const load = useCallback(() => {
    if (!tenantId || !storeId) return;
    setLoading(true);
    listEnquiries({ tenant_id: tenantId, store_id: storeId, status, q })
      .then((r) => { setRows(r); setError(''); })
      .catch((e) => setError(e?.message || 'Could not load enquiries.'))
      .finally(() => setLoading(false));
  }, [tenantId, storeId, status, q]);
  useEffect(() => { const t = setTimeout(load, 250); return () => clearTimeout(t); }, [load, refreshKey]);

  useEffect(() => {
    if (!canAssign || !storeCode) { setSuppliers([]); return; }
    legacySuppliers(storeCode, '').then((r) => (Array.isArray(r) ? r : r?.items || [])).then((list) => setSuppliers(list.map((s) => ({
      code: String(s.UnifiedSupplierCODE ?? s.supplier_code ?? s.code ?? '').trim(),
      name: String(s.SupplierNAME ?? s.supplier_name ?? s.name ?? '').trim(),
    })).filter((s) => s.code))).catch(() => setSuppliers([]));
  }, [canAssign, storeCode]);

  const replace = (next) => { if (next) setRows((cur) => cur.map((r) => (r.enquiry_id === next.enquiry_id ? next : r))); };
  return (
    <div className="ce-list">
      <div className="ce-filters">
        <input type="text" value={q} placeholder="Search customer, mobile or product" onChange={(e) => setQ(e.target.value)} />
        <select value={status} onChange={(e) => setStatus(e.target.value)}>
          <option value="">All status</option>
          {['OPEN', 'RECEIVED', 'NOTIFIED', 'CLOSED', 'CANCELLED'].map((s) => <option key={s} value={s}>{STATUS_LABEL[s]}</option>)}
        </select>
        <button type="button" className="ce-btn" onClick={load}>Refresh</button>
      </div>
      {error && <div className="ce-bad">{error}</div>}
      {loading && !rows.length && <div className="ce-muted">Loading…</div>}
      {!loading && !rows.length && !error && <div className="ce-muted">No enquiries.</div>}
      {rows.map((enq) => (
        <EnquiryCard key={enq.enquiry_id} enq={enq} canAssign={canAssign} onChange={replace} storeCode={storeCode} suppliers={suppliers} tenantId={tenantId} storeId={storeId} />
      ))}
    </div>
  );
}

// ---- admin report -------------------------------------------------------------

function Report({ auth }) {
  const { tenantId, stores } = auth;
  const tenantStores = stores.filter((s) => String(s.tenant_id) === String(tenantId));
  const [f, setF] = useState({ store_id: '', status: '', date_from: today(), date_to: today(), q: '' });
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => {
    setBusy(true);
    enquiryReport({ tenant_id: tenantId, ...f })
      .then((r) => { setData(r); setError(''); })
      .catch((e) => setError(e?.message || 'Could not load the report.'))
      .finally(() => setBusy(false));
  }, [tenantId, f]);
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const exportCsv = () => {
    const head = ['Enquiry', 'Date', 'Store', 'Customer', 'Mobile', 'Advance', 'Product', 'New', 'Loose qty', 'Item status', 'Supplier', 'Assigned by', 'Received', 'Enquiry status', 'Entered by'];
    const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
    const body = (data?.lines || []).map((l) => [l.enquiry_no, l.created_at, l.store_name, l.customer_name, l.mobile, l.advance_amount, l.product_name, l.is_new_product ? 'Y' : '', l.loose_qty, l.item_status, l.supplier_name, l.assigned_by, l.received_at, l.enquiry_status, l.created_by].map(esc).join(','));
    const url = URL.createObjectURL(new Blob([[head.map(esc).join(','), ...body].join('\r\n')], { type: 'text/csv' }));
    const a = document.createElement('a');
    a.href = url; a.download = `customer-enquiries-${today()}.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  const s = data?.summary;
  return (
    <div className="ce-report">
      <div className="ce-filters">
        <select value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })}>
          <option value="">All stores</option>
          {tenantStores.map((st) => <option key={st.store_id} value={st.store_id}>{st.store_name}</option>)}
        </select>
        <select value={f.status} onChange={(e) => setF({ ...f, status: e.target.value })}>
          <option value="">All status</option>
          {['OPEN', 'RECEIVED', 'NOTIFIED', 'CLOSED', 'CANCELLED'].map((x) => <option key={x} value={x}>{STATUS_LABEL[x]}</option>)}
        </select>
        <input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} />
        <input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} />
        <input type="text" value={f.q} placeholder="Customer / mobile / product" onChange={(e) => setF({ ...f, q: e.target.value })} />
        <button type="button" className="ce-btn ce-btn--primary" onClick={load} disabled={busy}>{busy ? 'Loading…' : 'Show'}</button>
        <button type="button" className="ce-btn" onClick={exportCsv} disabled={!data?.lines?.length}>Export CSV</button>
      </div>
      {error && <div className="ce-bad">{error}</div>}
      {s && (
        <div className="ce-tiles">
          <div className="ce-tile"><b>{s.enquiries}</b><span>Enquiries</span></div>
          <div className="ce-tile"><b>₹{money(s.advance_total)}</b><span>Advance held</span></div>
          {Object.entries(s.by_status).map(([k, v]) => <div className="ce-tile" key={k}><b>{v}</b><span>{STATUS_LABEL[k] || k}</span></div>)}
          {s.by_store.map((x) => <div className="ce-tile" key={x.store}><b>{x.enquiries}</b><span>{x.store}</span></div>)}
        </div>
      )}
      {data && (
        <div className="ce-scroll">
          <table className="ce-table">
            <thead><tr><th>#</th><th>Date</th><th>Store</th><th>Customer</th><th>Mobile</th><th>Product</th><th className="r">Loose</th><th>Item</th><th>Supplier</th><th className="r">Advance</th><th>Status</th><th>By</th></tr></thead>
            <tbody>
              {data.lines.map((l, i) => (
                <tr key={`${l.enquiry_id}|${l.product_name}|${i}`}>
                  <td>{l.enquiry_no}</td><td>{when(l.created_at)}</td><td>{l.store_name}</td><td>{l.customer_name}</td><td>{l.mobile}</td>
                  <td>{l.product_name}{l.is_new_product ? <span className="ce-chip ce-chip--new">New</span> : null}</td>
                  <td className="r">{num(l.loose_qty)}</td><td><Chip status={l.item_status} /></td><td>{l.supplier_name || ''}</td>
                  <td className="r">{money(l.advance_amount)}</td><td><Chip status={l.enquiry_status} /></td><td>{l.created_by}</td>
                </tr>
              ))}
              {!data.lines.length && <tr><td colSpan={12} className="ce-muted">No enquiries for this filter.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

// ---- page ---------------------------------------------------------------------

export function CustomerEnquiryPage() {
  const auth = useAuth();
  const admin = isAdminUser(auth.user);
  const canAssign = isPmUser(auth.user);
  const [tab, setTab] = useState('new');
  const [refreshKey, setRefreshKey] = useState(0);
  const tabs = useMemo(() => [['new', 'New enquiry'], ['list', 'Enquiries'], ...(admin ? [['report', 'Report (admin)']] : [])], [admin]);

  return (
    <PageLayout
      title="Customer Enquiry"
      description={auth.storeName ? `Store: ${auth.storeName}` : 'Pick a store in the header.'}
      dense
    >
      <div className="ce-tabs" role="tablist">
        {tabs.map(([id, label]) => (
          <button key={id} type="button" role="tab" aria-selected={tab === id} className={`ce-tab${tab === id ? ' is-on' : ''}`} onClick={() => setTab(id)}>{label}</button>
        ))}
      </div>
      {!auth.storeId && tab !== 'report' ? <div className="ce-muted">Select a store to take enquiries.</div> : null}
      {tab === 'new' && auth.storeId ? <NewEnquiry auth={auth} canAssign={canAssign} onSaved={() => setRefreshKey((k) => k + 1)} /> : null}
      {tab === 'list' && auth.storeId ? <EnquiryList auth={auth} canAssign={canAssign} refreshKey={refreshKey} /> : null}
      {tab === 'report' && admin ? <Report auth={auth} /> : null}
    </PageLayout>
  );
}
