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
  assignEnquiryItem, checkEnquiryProduct, createEnquiry, enquiryPricing, enquiryReport, listEnquiries,
  enquiryMessageHistory, notifyEnquiryCustomer, sendEnquiryMessage, setEnquiryItemStatus, updateEnquiry,
  enquiryTracking, orderEnquiry, orderEnquiryItem, otherStoreEnquiries, searchEnquiryCustomers,
} from '../../services/customerEnquiryService.js';
import { legacySuppliers } from '../../services/legacyOrderService.js';
import WebPanel from '../procurement-workspace/webPanel.jsx';
import { PlaceOrderDialog, SiteReport, useEnquirySites } from './enquirySites.jsx';
import { isSuperAdmin } from '../../navigation/access.js';
import {
  ClipboardList, Eraser, Globe, IndianRupee, Info, ListChecks, Package, PackageSearch, Phone,
  Plus, Save, Search, ShoppingCart, StickyNote, Store, Trash2, Truck, User, X, Zap,
} from 'lucide-react';
import './customerEnquiry.css';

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
  PENDING: 'Pending', AVAILABLE: 'Available', QUEUED: 'In order list', ORDERED: 'Ordered', RECEIVED: 'Received', CANCELLED: 'Cancelled',
  OPEN: 'Open', NOTIFIED: 'Customer told', CLOSED: 'Closed',
};
const Chip = ({ status }) => <span className={`ce-chip ce-chip--${String(status).toLowerCase()}`}>{STATUS_LABEL[status] || status}</span>;

// Where an enquiry line stands on the store's current order (Order Management).
const ORDER_STATE_LABEL = {
  QUEUED: 'On the current order', PLACED: 'Ordered from the supplier', REJECTED: 'Set to 0 on the order',
  NO_CODE: 'Not in this store’s product list', DONE: 'Received',
};
// The line can still be put on the order from here.
const canOrder = (i, enq) => !['RECEIVED', 'CANCELLED'].includes(i.status) && !['CLOSED', 'CANCELLED'].includes(enq.status)
  && !['QUEUED', 'PLACED', 'DONE'].includes(i.order_state);

// Minutes -> "2 d 5 h" / "5 h 20 m" / "12 m".
function duration(minutes) {
  if (minutes == null || Number.isNaN(Number(minutes))) return '–';
  const m = Math.max(Math.round(Number(minutes)), 0);
  const d = Math.floor(m / 1440);
  const h = Math.floor((m % 1440) / 60);
  if (d) return `${d} d ${h} h`;
  if (h) return `${h} h ${m % 60} m`;
  return `${m} m`;
}

// One message for a batch of order results; lines already ordered from a
// supplier come back separately so the screen can ask before linking them.
function orderSummary(results) {
  const n = (k) => results.filter((r) => r.result === k);
  const parts = [];
  const added = n('added').length + n('inserted').length;
  if (added) parts.push(`${added} line${added === 1 ? '' : 's'} put on the current order`);
  if (n('linked').length) parts.push(`${n('linked').length} linked to the order already placed`);
  if (n('already').length) parts.push(`${n('already').length} already on the order`);
  if (n('no_code').length) parts.push(`not in this store’s product list: ${n('no_code').map((r) => r.product_name).join(', ')}`);
  if (n('closed').length) parts.push(`${n('closed').length} closed`);
  return { text: parts.join(' · ') || 'Nothing to order.', confirm: n('needs_confirm'), bad: n('no_code').length > 0 };
}

// Asked when a product is already ordered from a supplier on the current order.
function OrderConfirmDialog({ lines, busy, onConfirm, onCancel }) {
  return (
    <div className="ce-modal" role="dialog" aria-modal="true" aria-label="Already ordered">
      <div className="ce-modal__box">
        <h3>Already ordered on the current order</h3>
        <p>These products are already ordered from a supplier on the store’s current order. Link the customer’s enquiry to that order?</p>
        <table className="ce-table">
          <thead><tr><th>Product</th><th>Supplier</th><th className="r">Ordered qty</th><th className="r">Customer needs</th></tr></thead>
          <tbody>
            {lines.map((l) => (
              <tr key={l.item_id}><td>{l.product_name}</td><td>{l.supplier || '–'}</td><td className="r">{l.or_qty ?? '–'}</td><td className="r">{l.packs} pack{l.packs === 1 ? '' : 's'}</td></tr>
            ))}
          </tbody>
        </table>
        <div className="ce-modal__actions">
          <button type="button" className="ce-btn" onClick={onCancel} disabled={busy}>Not now</button>
          <button type="button" className="ce-btn ce-btn--primary" onClick={onConfirm} disabled={busy}>{busy ? 'Linking…' : 'Yes, link to that order'}</button>
        </div>
      </div>
    </div>
  );
}

// ---- product search (from the product list) -----------------------------------

const qty = (v) => num(v).toLocaleString('en-IN', { maximumFractionDigits: 2 });

// One row per product name across the tenant's stores: own store first (its
// product code is the one that counts), with own stock, other-store stock and
// MRP rolled up. The search API returns one row per batch, so stock is summed.
function aggregateSearch(res, storeId) {
  const own = (card) => String(card.store_id) === String(storeId);
  const cards = [...(res?.stores || [])].sort((a, b) => own(b) - own(a));
  const map = new Map();
  cards.forEach((card) => {
    const isOwn = own(card);
    (card.products || []).forEach((p) => {
      const name = String(p.product_name || '').trim();
      if (!name) return;
      const key = name.toUpperCase();
      let row = map.get(key);
      if (!row) {
        row = { product_name: name, product_code: null, unit: '', mrp: 0, ownMrp: 0, own_stock: 0, other_stock: 0, stores: new Set(), in_own: false };
        map.set(key, row);
      }
      const stock = num(p.stock);
      if (isOwn) {
        row.in_own = true;
        row.product_code = row.product_code || p.product_code || null;
        row.own_stock += stock;
        if (!row.ownMrp && num(p.mrp) > 0) row.ownMrp = num(p.mrp);
      } else {
        row.other_stock += stock;
        if (stock > 0) row.stores.add(card.store_code || card.store_name || card.store_id);
      }
      if (!row.mrp && num(p.mrp) > 0) row.mrp = num(p.mrp);
      if (!row.unit && p.sale_unit) row.unit = p.sale_unit;
    });
  });
  return [...map.values()].slice(0, 40).map(({ ownMrp, stores, ...r }) => ({ ...r, mrp: ownMrp || r.mrp, other_stores: stores.size }));
}

function ProductSearch({ tenantId, storeId, onPick, inputRef }) {
  const [text, setText] = useState('');
  const [rows, setRows] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const seq = useRef(0);
  const listRef = useRef(null);

  useEffect(() => {
    const q = text.trim();
    setActive(0);
    if (q.length < 2 || !tenantId) { setRows([]); setError(''); setBusy(false); return undefined; }
    const mine = ++seq.current;
    setBusy(true);
    const timer = setTimeout(() => {
      searchProducts(tenantId, q)
        .then((res) => {
          if (mine !== seq.current) return;
          setRows(aggregateSearch(res, storeId));
          setError('');
        })
        .catch((e) => { if (mine === seq.current) setError(e?.message || 'Search failed.'); })
        .finally(() => { if (mine === seq.current) setBusy(false); });
    }, 250);
    return () => clearTimeout(timer);
  }, [text, tenantId, storeId]);

  const q = text.trim();
  const options = q.length >= 2 ? [...rows, { product_name: q.toUpperCase(), product_code: null, is_new_product: true, isNew: true }] : [];
  const showDrop = open && q.length >= 2;

  // Keep the highlighted option visible while arrowing through a long list.
  useEffect(() => {
    if (!showDrop) return;
    listRef.current?.querySelector(`[data-idx="${active}"]`)?.scrollIntoView({ block: 'nearest' });
  }, [active, showDrop]);

  const pick = (row) => { onPick(row); setText(''); setRows([]); setActive(0); setOpen(false); };
  const onKeyDown = (e) => {
    if (e.key === 'ArrowDown') {
      e.preventDefault();
      setOpen(true);
      setActive((a) => Math.min(a + 1, Math.max(options.length - 1, 0)));
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === 'Home' && showDrop) {
      e.preventDefault(); setActive(0);
    } else if (e.key === 'End' && showDrop) {
      e.preventDefault(); setActive(Math.max(options.length - 1, 0));
    } else if (e.key === 'Enter') {
      e.preventDefault();
      // While results are still loading, Enter must not silently add the
      // typed text as a brand-new product.
      if (busy && !rows.length) return;
      const row = options[active];
      if (row) pick(row);
    } else if (e.key === 'Escape') {
      if (showDrop) { e.preventDefault(); setOpen(false); } else if (text) setText('');
    }
  };

  return (
    <div className="ce-search">
      <div className={`ce-search__box${showDrop ? ' is-open' : ''}`}>
        <Search size={16} aria-hidden="true" />
        <input
          ref={inputRef}
          type="text"
          value={text}
          role="combobox"
          aria-expanded={showDrop}
          aria-controls="ce-search-list"
          aria-activedescendant={showDrop && options[active] ? `ce-opt-${active}` : undefined}
          aria-autocomplete="list"
          placeholder="Search product by name… (type 2+ letters, ↑ ↓ to move, Enter to add)"
          onChange={(e) => { setText(e.target.value); setOpen(true); }}
          onFocus={() => setOpen(true)}
          onBlur={() => setOpen(false)}
          onKeyDown={onKeyDown}
        />
        {busy && <span className="ce-spinner" aria-label="Searching" />}
        {text && !busy && (
          <button type="button" className="ce-icon-btn ce-icon-btn--plain" aria-label="Clear search" onMouseDown={(e) => e.preventDefault()} onClick={() => setText('')}>
            <X size={14} />
          </button>
        )}
      </div>

      {showDrop && (
        <div className="ce-search__drop" ref={listRef} id="ce-search-list" role="listbox">
          <div className="ce-search__grid ce-search__head" aria-hidden="true">
            <span>Product</span><span>Code</span><span>Unit</span>
            <span className="r">Our stock</span><span className="r">Other stores</span><span className="r">MRP</span>
          </div>
          <div className="ce-search__body">
            {error && <div className="ce-search__note ce-bad">{error}</div>}
            {busy && !rows.length && <div className="ce-search__note">Searching…</div>}
            {!busy && !rows.length && !error && <div className="ce-search__note">Not in the product list.</div>}
            {options.map((r, i) => (r.isNew ? (
              <div
                key="__new"
                id={`ce-opt-${i}`}
                data-idx={i}
                role="option"
                aria-selected={i === active}
                className={`ce-search__new${i === active ? ' is-active' : ''}`}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(r)}
              >
                <Plus size={15} aria-hidden="true" /> Add “{r.product_name}” as a new product <span className="ce-muted">(not in our list)</span>
              </div>
            ) : (
              <div
                key={`${r.product_code || ''}|${r.product_name}`}
                id={`ce-opt-${i}`}
                data-idx={i}
                role="option"
                aria-selected={i === active}
                className={`ce-search__grid ce-search__row${i === active ? ' is-active' : ''}`}
                onMouseDown={(e) => e.preventDefault()}
                onMouseEnter={() => setActive(i)}
                onClick={() => pick(r)}
              >
                <span className="ce-search__name" title={r.product_name}>{r.product_name}</span>
                <span className="ce-mono">{r.product_code || <span className="ce-tag">other store</span>}</span>
                <span className="ce-faint">{r.unit || '—'}</span>
                <span className={`r ce-num ${r.own_stock > 0 ? 'ce-good' : 'ce-faint'}`}>{r.in_own ? qty(r.own_stock) : '—'}</span>
                <span className={`r ce-num ${r.other_stock > 0 ? '' : 'ce-faint'}`}>
                  {r.other_stock > 0 ? <>{qty(r.other_stock)} <small>· {r.other_stores} st</small></> : '—'}
                </span>
                <span className="r ce-num">{r.mrp ? money(r.mrp) : '—'}</span>
              </div>
            )))}
          </div>
          <div className="ce-search__foot" aria-hidden="true">
            <span><kbd>↑</kbd><kbd>↓</kbd> move</span><span><kbd>Enter</kbd> add</span><span><kbd>Esc</kbd> close</span>
          </div>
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
                  <td>{s.supplier_name || s.supplier_code}<div className="ce-muted">{(s.stores && s.stores.length ? s.stores : [s.store_code]).join(', ')}</div></td>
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
        <h3>⚠ This customer already has entries</h3>
        <p>The same customer name, mobile number or product was entered today, or this customer has an open enquiry / order at another store. Check it is not the same request, then confirm this is a new entry.</p>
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

// ---- new enquiry --------------------------------------------------------------

// known: the customer picked from our list / the POS master (null = typed).
const EMPTY_CUSTOMER = { name: '', mobile: '', advance: '', advanceNote: '', posCode: '', known: null };
const mobile10 = (v) => { const d = String(v || '').replace(/\D/g, ''); return d.length === 12 && d.startsWith('91') ? d.slice(2) : d.replace(/^0(?=\d{10}$)/, ''); };

// Approximate value of a line: loose qty × MRP less the default discount %.
// null when it can't be priced (no qty or no MRP, e.g. a brand-new product).
function lineValue(l) {
  const q = num(l.loose_qty);
  const mrp = num(l.mrp);
  if (!(q > 0) || !(mrp > 0)) return null;
  const disc = Math.min(Math.max(num(l.disc_pct), 0), 100);
  return q * mrp * (1 - disc / 100);
}

// Asked after a supplier is assigned whose website is saved in the DB.
function WebOrderAsk({ ask, line, onYes, onNo }) {
  return (
    <div className="ce-modal" role="dialog" aria-modal="true" aria-label="Order on supplier website">
      <div className="ce-modal__box">
        <h3>Order on {ask.portal.name}’s website?</h3>
        <p>
          <strong>{line?.product_name}</strong> is assigned to {ask.portal.name}. Its web portal is saved
          {ask.portal.own ? '' : ` (under store ${ask.portal.store})`}. Put {Math.max(num(line?.loose_qty), 1)} in the site’s cart now?
          You confirm again before the order is placed.
        </p>
        <div className="ce-modal__actions">
          <button type="button" className="ce-btn" onClick={onNo}>No, just assign</button>
          <button type="button" className="ce-btn ce-btn--primary" onClick={onYes}><Globe size={15} aria-hidden="true" /> Add to site cart</button>
        </div>
      </div>
    </div>
  );
}

function NewEnquiry({ auth, canAssign, onSaved, onViewList }) {
  const { tenantId, storeId, storeName, stores } = auth;
  const store = stores.find((s) => String(s.store_id) === String(storeId));
  const storeCode = store?.store_code || '';
  const [lines, setLines] = useState([]);
  const [customer, setCustomer] = useState(EMPTY_CUSTOMER);
  const [touched, setTouched] = useState({});
  const [selected, setSelected] = useState(null);
  const [checking, setChecking] = useState(null);
  const [webOpen, setWebOpen] = useState(false);
  const [dups, setDups] = useState(null);
  const [saving, setSaving] = useState(false);
  const [message, setMessage] = useState(null);
  const [focusQty, setFocusQty] = useState(null);
  const [webAsk, setWebAsk] = useState(null);
  const [placeFor, setPlaceFor] = useState(null);
  const [orderAsk, setOrderAsk] = useState(null);
  const [custHits, setCustHits] = useState([]);
  const [custOpen, setCustOpen] = useState(false);
  const [custBusy, setCustBusy] = useState(false);
  const custSeq = useRef(0);
  const [custField, setCustField] = useState('mobile');
  const [custHistory, setCustHistory] = useState([]);
  const [custElsewhere, setCustElsewhere] = useState([]);
  // Save & process: the saved lines still needing a supplier, kept for the
  // website auto order while the form is already free for the next customer.
  const [processLines, setProcessLines] = useState(null);
  const placeQueueRef = useRef([]);
  const mobileRef = useRef(null);
  const nameRef = useRef(null);
  const orderNowRef = useRef(false);
  const sites = useEnquirySites({ store: storeCode, lines: processLines || lines });
  const searchRef = useRef(null);
  const qtyRefs = useRef({});

  const add = (row) => {
    const name = String(row.product_name);
    setLines((cur) => (cur.some((l) => l.product_name.toUpperCase() === name.toUpperCase())
      ? cur
      : [...cur, {
        product_code: row.product_code || null,
        product_name: name,
        is_new_product: Boolean(row.is_new_product),
        loose_qty: '',
        // Display-only details from the search result (not sent to the API).
        unit: row.unit || '',
        mrp: num(row.mrp),
        own_stock: num(row.own_stock),
        other_stock: num(row.other_stock),
        other_stores: num(row.other_stores),
        in_own: Boolean(row.in_own),
        // Default discount % comes from the product master (sync.Products
        // .DefaultDiscountPercentage); editable, and kept once the user edits it.
        disc_pct: '',
        disc_edited: false,
        pricing: 'loading',
      }]));
    const existing = lines.find((l) => l.product_name.toUpperCase() === name.toUpperCase());
    setSelected(existing ? existing.product_name : name);
    setFocusQty(existing ? existing.product_name : name);
    setMessage(null);
    if (existing) return;
    enquiryPricing(tenantId, storeId, [{ product_code: row.product_code || null, product_name: name }])
      .then(([p]) => setLines((cur) => cur.map((l) => (l.product_name !== name ? l : {
        ...l,
        disc_pct: l.disc_edited || p?.default_discount_pct == null ? l.disc_pct : String(p.default_discount_pct),
        mrp: l.mrp || num(p?.mrp),
        pricing: p?.source ? 'master' : 'none',
      }))))
      .catch(() => setLines((cur) => cur.map((l) => (l.product_name === name ? { ...l, pricing: 'none' } : l))));
  };

  // After adding a product, jump straight to its qty box; Enter there returns
  // to the search box, so a whole enquiry can be keyed without the mouse.
  useEffect(() => {
    if (!focusQty) return;
    const el = qtyRefs.current[focusQty];
    if (el) { el.focus(); el.select(); }
    setFocusQty(null);
  }, [focusQty, lines]);

  const setQty = (name, value) => setLines((cur) => cur.map((l) => (l.product_name === name ? { ...l, loose_qty: value } : l)));
  const setDisc = (name, value) => setLines((cur) => cur.map((l) => (l.product_name === name ? { ...l, disc_pct: value, disc_edited: true } : l)));
  const remove = (name) => {
    const idx = lines.findIndex((l) => l.product_name === name);
    const rest = lines.filter((l) => l.product_name !== name);
    setLines(rest);
    if (checking === name) setChecking(null);
    if (selected === name) setSelected(rest[Math.min(idx, rest.length - 1)]?.product_name ?? null);
  };
  const selectedLine = lines.find((l) => l.product_name === selected) || null;
  const checkedLine = lines.find((l) => l.product_name === checking) || null;

  // Assign a supplier to a line (from supplier live stock / websites). Saved
  // with the enquiry; if that supplier has a web portal, offer to order there.
  const assignLine = async (name, supplier) => {
    const assigned = { supplier_code: supplier.supplier_code || '', supplier_name: supplier.supplier_name || supplier.supplier_code || '' };
    setLines((cur) => cur.map((l) => (l.product_name === name ? { ...l, assigned } : l)));
    setMessage({ tone: 'ok', text: `${name} → ${assigned.supplier_name}. The order is assigned when you save the enquiry.` });
    const portal = await sites.findPortal(supplier).catch(() => null);
    if (portal) setWebAsk({ portal, name });
  };
  const tagOrdered = (p, order) => {
    if (!order || !['placed', 'unsure'].includes(order.state)) return;
    const names = new Set((order.items || []).map((i) => i.product_name));
    setLines((cur) => cur.map((l) => (names.has(l.product_name)
      ? { ...l, assigned: l.assigned || { supplier_code: p.code, supplier_name: p.name }, web_order: { supplier: p.name, state: order.state, orderNo: order.orderNo || '' } }
      : l)));
  };
  const webYes = async () => {
    const { portal: p, name } = webAsk;
    setWebAsk(null);
    setWebOpen(true);
    const line = lines.find((l) => l.product_name === name);
    if (!line) return;
    const inCart = await sites.addToCart(p, line);
    if (inCart) setPlaceFor(p);
    else setMessage({ tone: 'bad', text: `${name} could not be put in ${p.name}’s cart — see the websites report and the site on the right.` });
  };
  const nextPlace = () => {
    const head = placeQueueRef.current.shift();
    setPlaceFor(head || null);
    if (!head) setProcessLines(null);
  };
  const confirmPlace = async () => {
    const p = placeFor;
    const order = await sites.placeOrder(p);
    if (processLines) {
      // Saved enquiry lines ordered on the site: mark them ordered from this
      // supplier and take their packs off the store's order.
      let done = 0;
      if (order && ['placed', 'unsure'].includes(order.state)) {
        for (const it of order.items || []) {
          const l = processLines.find((x) => x.product_name === it.product_name);
          if (!l?.item_id) continue;
          try {
            // eslint-disable-next-line no-await-in-loop
            await assignEnquiryItem(l.item_id, {
              supplier_code: p.code, supplier_name: p.name, web_order: true,
              note: `Web order on ${p.name}${order.orderNo ? ` No. ${order.orderNo}` : ''}${order.state === 'unsure' ? ' (confirm on site)' : ''}`,
            });
            done += 1;
          } catch { /* stays on the store's order */ }
        }
      }
      if (order) setMessage({ tone: order.state === 'placed' ? 'ok' : 'bad', text: `${p.name}: ${order.text}${done ? ` — ${done} enquiry line${done === 1 ? '' : 's'} marked ordered` : ''}.` });
      onSaved?.();
      nextPlace();
      return;
    }
    setPlaceFor(null);
    tagOrdered(p, order);
    if (order) setMessage({ tone: order.state === 'placed' ? 'ok' : 'bad', text: `${p.name}: ${order.text}` });
  };

  // Customer lookup by mobile: our customer list + the store POS master
  // (Phone / CPPhone / WhatsApp). A full number that matches fills the name.
  const pickCustomer = useCallback((h, keepName = false) => {
    setCustomer((c) => ({
      ...c, name: keepName && c.name.trim() ? c.name : (h.customer_name || c.name), mobile: h.mobile || c.mobile, posCode: h.pos_customer_code || '',
      known: { source: h.source, store: h.store_name || '', mobile: h.mobile || mobile10(c.mobile) },
    }));
    setCustOpen(false);
    setCustHits([]);
    // Customer found: straight on to the products.
    setTimeout(() => searchRef.current?.focus(), 0);
  }, []);
  useEffect(() => {
    const d = mobile10(customer.mobile);
    if (d.length < 4 || (customer.known && customer.known.mobile === d)) { setCustHits([]); setCustBusy(false); return undefined; }
    const mine = ++custSeq.current;
    setCustBusy(true);
    const timer = setTimeout(() => {
      searchEnquiryCustomers(tenantId, d, storeId)
        .then((hits) => {
          if (mine !== custSeq.current) return;
          setCustHits(hits);
          const exact = d.length >= 10 ? hits.filter((h) => h.mobile === d) : [];
          if (exact.length === 1) pickCustomer(exact[0], true);
        })
        .catch(() => { if (mine === custSeq.current) setCustHits([]); })
        .finally(() => { if (mine === custSeq.current) setCustBusy(false); });
    }, 300);
    return () => clearTimeout(timer);
  }, [customer.mobile, customer.known, tenantId, storeId, pickCustomer]);

  // Customer lookup by name (3+ letters) while no mobile is typed.
  useEffect(() => {
    const n = customer.name.trim();
    if (custField !== 'name' || customer.known || n.length < 3 || mobile10(customer.mobile).length >= 4) return undefined;
    const mine = ++custSeq.current;
    setCustBusy(true);
    const timer = setTimeout(() => {
      searchEnquiryCustomers(tenantId, n, storeId)
        .then((hits) => { if (mine === custSeq.current) setCustHits(hits); })
        .catch(() => { if (mine === custSeq.current) setCustHits([]); })
        .finally(() => { if (mine === custSeq.current) setCustBusy(false); });
    }, 300);
    return () => clearTimeout(timer);
  }, [customer.name, customer.known, customer.mobile, custField, tenantId, storeId]);

  // A known customer: what they asked for before, one click to ask again.
  useEffect(() => {
    const d = customer.known ? mobile10(customer.mobile) : '';
    if (d.length < 10) { setCustHistory([]); return undefined; }
    let live = true;
    listEnquiries({ tenant_id: tenantId, store_id: storeId, q: d })
      .then((rows) => {
        if (!live) return;
        const seen = new Set();
        const out = [];
        rows.filter((e) => mobile10(e.mobile) === d).forEach((e) => (e.items || []).forEach((i) => {
          const k = String(i.product_name || '').toUpperCase();
          if (!k || seen.has(k) || out.length >= 8) return;
          seen.add(k);
          out.push({ product_name: i.product_name, product_code: i.product_code, loose_qty: i.loose_qty, at: e.created_at, status: i.status });
        }));
        setCustHistory(out);
      })
      .catch(() => { if (live) setCustHistory([]); });
    return () => { live = false; };
  }, [customer.known, customer.mobile, tenantId, storeId]);

  // Cross-check: the same customer's enquiries / orders at our other stores.
  useEffect(() => {
    const d = mobile10(customer.mobile);
    if (d.length < 10) { setCustElsewhere([]); return undefined; }
    let live = true;
    const timer = setTimeout(() => {
      otherStoreEnquiries(tenantId, d, storeId)
        .then((rows) => { if (live) setCustElsewhere(rows); })
        .catch(() => { if (live) setCustElsewhere([]); });
    }, 300);
    return () => { live = false; clearTimeout(timer); };
  }, [customer.mobile, tenantId, storeId]);

  // Ask again: the product's current stock comes from the product search.
  const addAgain = async (h) => {
    const res = await searchProducts(tenantId, h.product_name).catch(() => null);
    const row = aggregateSearch(res, storeId).find((r) => r.product_name.toUpperCase() === String(h.product_name).toUpperCase());
    add(row || { product_name: h.product_name, product_code: h.product_code || null, is_new_product: !h.product_code });
  };

  const mobileDigits = customer.mobile.replace(/\D/g, '');
  const mobileOk = mobileDigits.length >= 10;
  const qtyMissing = lines.filter((l) => !(num(l.loose_qty) > 0)).length;
  const totalQty = lines.reduce((sum, l) => sum + num(l.loose_qty), 0);
  const totalValue = lines.reduce((sum, l) => sum + (lineValue(l) || 0), 0);
  const unpriced = lines.filter((l) => num(l.loose_qty) > 0 && lineValue(l) == null).length;
  const missing = [
    !lines.length && 'Add at least one product',
    qtyMissing > 0 && `Enter loose qty for ${qtyMissing} product${qtyMissing === 1 ? '' : 's'}`,
    !customer.name.trim() && 'Customer name',
    !mobileOk && 'A 10-digit mobile number',
  ].filter(Boolean);
  const canSave = !missing.length && !saving;
  const dirty = lines.length > 0 || [customer.name, customer.mobile, customer.advance, customer.advanceNote].some((v) => String(v ?? '').trim());

  const resetForm = () => {
    setLines([]); setChecking(null); setSelected(null);
    setCustomer(EMPTY_CUSTOMER); setTouched({}); setCustHistory([]); setCustElsewhere([]);
  };
  const clearAll = () => {
    if (dirty && !window.confirm('Clear all products and customer details?')) return;
    resetForm(); setMessage(null);
    searchRef.current?.focus();
  };

  const save = async (confirmDuplicate, orderNow = orderNowRef.current) => {
    orderNowRef.current = orderNow;
    setSaving(true); setMessage(null);
    try {
      const res = await createEnquiry({
        tenant_id: tenantId, store_id: storeId, store_name: storeName || store?.store_name || '',
        customer_name: customer.name.trim(), mobile: customer.mobile.trim(), pos_customer_code: customer.posCode || undefined,
        advance_amount: num(customer.advance), advance_note: customer.advanceNote,
        items: lines.map((l) => ({
          product_code: l.product_code, product_name: l.product_name, is_new_product: l.is_new_product, loose_qty: num(l.loose_qty),
          // Save & process: enough in this store now -> ready for the customer, not ordered.
          in_stock: Boolean(orderNow && !l.assigned && l.in_own && num(l.own_stock) >= num(l.loose_qty)),
        })),
        confirm_duplicate: Boolean(confirmDuplicate),
        order_now: Boolean(orderNow),
      });
      if (res?.status === 'duplicate') { setDups(res.matches || []); return; }
      setDups(null);
      // Lines assigned on this screen: record the order on the saved items.
      let assignedOk = 0;
      const assignFailed = [];
      if (canAssign) {
        for (const l of lines.filter((x) => x.assigned)) {
          const item = (res.enquiry?.items || []).find((i) => i.product_name === l.product_name);
          if (!item) continue;
          const note = l.web_order
            ? `Web order on ${l.web_order.supplier}${l.web_order.orderNo ? ` No. ${l.web_order.orderNo}` : ''}${l.web_order.state === 'unsure' ? ' (confirm on site)' : ''}`
            : '';
          try {
            // eslint-disable-next-line no-await-in-loop
            await assignEnquiryItem(item.item_id, { ...l.assigned, note });
            assignedOk += 1;
          } catch {
            assignFailed.push(l.product_name);
          }
        }
      }
      // Lines put on the order that no sister store covers: try the supplier
      // websites (PM only; each order is confirmed on screen).
      const results = res.order_results || [];
      const webNames = orderNow && canAssign
        ? results.filter((r) => ['added', 'inserted'].includes(r.result) && !r.transfer?.length).map((r) => r.product_name)
        : [];
      const snap = lines.filter((l) => webNames.includes(l.product_name) && !l.assigned)
        .map((l) => ({ ...l, item_id: (res.enquiry?.items || []).find((i) => i.product_name === l.product_name)?.item_id }));
      const inStock = (res.enquiry?.items || []).filter((i) => i.status === 'AVAILABLE').length;
      const moved = results.filter((r) => r.transfer?.length);
      resetForm();
      const ordered = orderNow ? orderSummary(results) : null;
      if (ordered?.confirm.length) setOrderAsk({ enquiryId: res.enquiry?.enquiry_id, lines: ordered.confirm });
      setMessage({
        tone: assignFailed.length || res.order_error || ordered?.bad ? 'bad' : 'ok',
        text: `Enquiry #${res.enquiry?.enquiry_no} saved.${assignedOk ? ` ${assignedOk} line${assignedOk === 1 ? '' : 's'} assigned.` : ''}${assignFailed.length ? ` Could not assign: ${assignFailed.join(', ')} — assign from Enquiries.` : ''}`
          + (inStock ? ` ${inStock} in stock here — ready for the customer.` : '')
          + (moved.length ? ` From another store: ${moved.map((r) => `${r.product_name} (${r.transfer.map((t) => t.from_store_code).join(', ')})`).join(', ')}.` : '')
          + (res.order_error ? ` Order: ${res.order_error}` : '')
          + (ordered ? ` Order: ${ordered.text}.` : ''),
      });
      onSaved?.();
      mobileRef.current?.focus();
      if (snap.length) startWebProcess(snap);
    } catch (e) {
      setMessage({ tone: 'bad', text: e?.message || 'Could not save the enquiry.' });
    } finally {
      setSaving(false);
    }
  };

  // Save & process, website step: check the saved lines on every supplier
  // site, put each in the cart with the most stock, then confirm site by site.
  // Nothing on a site = stays on the store's order for the PM.
  const startWebProcess = async (snap) => {
    const portals = await sites.loadPortals().catch(() => []);
    if (!portals.length) return;
    setProcessLines(snap);
    setWebOpen(true);
    const filled = await sites.autoOrder(snap.map((l) => l.product_name), snap);
    if (filled?.length) {
      placeQueueRef.current = filled.slice(1);
      setPlaceFor(filled[0]);
    } else {
      setProcessLines(null);
    }
  };

  // Ctrl+S saves; Ctrl+Enter saves & processes -- from anywhere on the form.
  const saveRef = useRef(null);
  saveRef.current = (process) => { if (canSave) save(false, Boolean(process)); else setTouched({ name: true, mobile: true }); };
  useEffect(() => {
    const onKey = (e) => {
      if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 's') { e.preventDefault(); saveRef.current?.(false); }
      if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') { e.preventDefault(); saveRef.current?.(true); }
    };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, []);

  const openWeb = () => { setWebOpen(true); sites.run(); };

  const productsCard = (
    <section className="ce-card ce-card--products">
      <header className="ce-card__head">
        <h3><span className="ce-step">2</span>Products the customer needs</h3>
        <span className="ce-muted">{lines.length ? `${lines.length} product${lines.length === 1 ? '' : 's'}` : 'Store: ' + (storeName || store?.store_name || storeCode)}</span>
      </header>
      <ProductSearch tenantId={tenantId} storeId={storeId} onPick={add} inputRef={searchRef} />
      <div className="ce-lines-wrap">
        <table className="ce-table ce-lines">
          <thead>
            <tr>
              <th className="c">#</th><th>Product</th><th>Code</th><th className="r">MRP</th><th className="r">Disc %</th>
              <th className="r">Our stock</th><th className="r">Other stores</th><th className="r">Loose qty</th>
              <th className="r">Approx value</th><th className="r">Actions</th>
            </tr>
          </thead>
          <tbody>
            {lines.length === 0 && (
              <tr className="ce-empty-row">
                <td colSpan={10}>
                  <div className="ce-empty">
                    <PackageSearch size={30} aria-hidden="true" />
                    <strong>No products added yet</strong>
                    <span>Search above, use <kbd>↑</kbd> <kbd>↓</kbd> and <kbd>Enter</kbd> to add. A product that is not in our list can be added as new.</span>
                  </div>
                </td>
              </tr>
            )}
            {lines.map((l, i) => (
              <tr key={l.product_name} className={selected === l.product_name ? 'is-selected' : ''} onClick={() => setSelected(l.product_name)}>
                <td className="c ce-faint">{i + 1}</td>
                <td>
                  <span className="ce-line-name">{l.product_name}</span>
                  {l.is_new_product ? <span className="ce-chip ce-chip--new">New product</span> : null}
                  {l.assigned && (
                    <div className="ce-assigned">
                      <Truck size={12} aria-hidden="true" /> {l.assigned.supplier_name}
                      {l.web_order && <span className={`ce-chip ce-chip--${l.web_order.state === 'placed' ? 'received' : 'new'}`}>{l.web_order.state === 'placed' ? `Web order${l.web_order.orderNo ? ` #${l.web_order.orderNo}` : ' placed'}` : 'Web order — confirm on site'}</span>}
                      <button type="button" className="ce-icon-btn ce-icon-btn--plain" title="Remove assignment" aria-label={`Remove assignment of ${l.product_name}`}
                        onClick={(e) => { e.stopPropagation(); setLines((cur) => cur.map((x) => (x.product_name === l.product_name ? { ...x, assigned: null, web_order: null } : x))); }}>
                        <X size={12} />
                      </button>
                    </div>
                  )}
                </td>
                <td className="ce-mono">{l.product_code || (l.is_new_product ? '—' : <span className="ce-tag">other store</span>)}</td>
                <td className="r ce-num">{l.mrp ? money(l.mrp) : '—'}</td>
                <td className="r">
                  <input
                    className="ce-disc"
                    type="number" min="0" max="100" step="0.01" value={l.disc_pct}
                    placeholder={l.pricing === 'loading' ? '…' : '0'}
                    title={l.disc_edited ? 'Edited' : (l.pricing === 'master' ? 'Default discount from the product master' : 'No default discount in the product master')}
                    aria-label={`Discount % for ${l.product_name}`}
                    onClick={(e) => e.stopPropagation()}
                    onFocus={() => setSelected(l.product_name)}
                    onChange={(e) => setDisc(l.product_name, e.target.value)}
                  />
                </td>
                <td className={`r ce-num ${l.own_stock > 0 ? 'ce-good' : 'ce-faint'}`}>{l.in_own ? qty(l.own_stock) : '—'}</td>
                <td className={`r ce-num ${l.other_stock > 0 ? '' : 'ce-faint'}`}>{l.other_stock > 0 ? <>{qty(l.other_stock)} <small>· {l.other_stores} st</small></> : '—'}</td>
                <td className="r">
                  <input
                    ref={(el) => { if (el) qtyRefs.current[l.product_name] = el; else delete qtyRefs.current[l.product_name]; }}
                    className={`ce-qty${num(l.loose_qty) > 0 ? '' : ' is-missing'}`}
                    type="number" min="0" step="1" value={l.loose_qty} placeholder="qty"
                    aria-label={`Loose qty for ${l.product_name}`}
                    onFocus={() => setSelected(l.product_name)}
                    onChange={(e) => setQty(l.product_name, e.target.value)}
                    onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); searchRef.current?.focus(); } }}
                  />
                </td>
                <td className="r ce-num ce-value">
                  {lineValue(l) != null ? `₹${money(lineValue(l))}` : <span className="ce-faint" title={num(l.loose_qty) > 0 ? 'No MRP for this product' : 'Enter the loose qty'}>—</span>}
                </td>
                <td className="r">
                  <div className="ce-rowbtns">
                    <button type="button" className="ce-icon-btn" title="Check availability" aria-label={`Check availability of ${l.product_name}`} onClick={(e) => { e.stopPropagation(); setSelected(l.product_name); setChecking(l.product_name); }}>
                      <ListChecks size={15} />
                    </button>
                    <button type="button" className="ce-icon-btn ce-icon-btn--danger" title="Remove" aria-label={`Remove ${l.product_name}`} onClick={(e) => { e.stopPropagation(); remove(l.product_name); }}>
                      <Trash2 size={15} />
                    </button>
                  </div>
                </td>
              </tr>
            ))}
          </tbody>
          {lines.length > 0 && (
            <tfoot>
              <tr>
                <td colSpan={7}>{lines.length} product{lines.length === 1 ? '' : 's'}{qtyMissing ? <span className="ce-warn"> · {qtyMissing} without qty</span> : null}{unpriced ? <span className="ce-warn"> · {unpriced} not priced (no MRP)</span> : null}</td>
                <td className="r ce-num"><strong>{qty(totalQty)}</strong></td>
                <td className="r ce-num ce-value"><strong>₹{money(totalValue)}</strong></td>
                <td />
              </tr>
            </tfoot>
          )}
        </table>
      </div>
    </section>
  );

  const checkCard = checkedLine && (
    <section className="ce-card">
      <CheckPanel
        tenantId={tenantId}
        storeId={storeId}
        storeCode={storeCode}
        line={{ ...checkedLine, loose_qty: num(checkedLine.loose_qty) }}
        canAssign={canAssign}
        onAssign={(s) => assignLine(checkedLine.product_name, s)}
        webResults={sites.results}
        onWeb={openWeb}
        onClose={() => setChecking(null)}
      />
    </section>
  );

  const nameBad = touched.name && !customer.name.trim();
  const mobileBad = touched.mobile && !mobileOk;
  const customerCard = (
    <section className="ce-card ce-cust-card">
      <header className="ce-card__head">
        <h3><span className="ce-step">1</span>Customer</h3>
        <span className="ce-muted">Type the mobile or the name — our list and every store’s customer master are searched</span>
      </header>
      <div className="ce-form ce-form--stack">
        <div className={`ce-field ce-cust${mobileBad ? ' is-bad' : ''}`}>
          <span>Mobile / WhatsApp <em>*</em></span>
          <span className="ce-input"><Phone size={15} aria-hidden="true" />
            <input ref={mobileRef} autoFocus type="tel" inputMode="numeric" value={customer.mobile} placeholder="Type the number — customers are searched" maxLength={14} autoComplete="off"
              aria-label="Customer mobile"
              onChange={(e) => { setCustomer({ ...customer, mobile: e.target.value.replace(/[^\d+\s]/g, ''), known: null, posCode: '' }); setCustOpen(true); }}
              onFocus={() => { setCustField('mobile'); setCustOpen(true); }}
              onBlur={() => { setCustOpen(false); setTouched((t) => ({ ...t, mobile: true })); }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setCustOpen(false);
                if (e.key === 'Enter') {
                  e.preventDefault();
                  if (custHits.length) pickCustomer(custHits[0]);
                  else nameRef.current?.focus();
                }
              }} />
            {custBusy && <span className="ce-spinner" aria-label="Searching customers" />}
          </span>
          {custOpen && custField === 'mobile' && custHits.length > 0 && (
            <div className="ce-cust__drop" role="listbox" aria-label="Customers">
              {custHits.map((h) => (
                <div key={`${h.source}|${h.mobile}|${h.pos_customer_code || ''}`} role="option" aria-selected="false" className="ce-cust__row"
                  onMouseDown={(e) => e.preventDefault()} onClick={() => pickCustomer(h)}>
                  <span className="ce-cust__name">{h.customer_name}</span>
                  <span className="ce-mono">{h.mobile || '—'}</span>
                  <span className="ce-faint">{h.source === 'POS' ? `POS · ${h.store_name || ''}` : 'Our list'}</span>
                </div>
              ))}
            </div>
          )}
          {mobileBad ? <small className="ce-bad">Needs at least 10 digits.</small>
            : customer.known ? <small className="ce-good">Existing customer · {customer.known.source === 'POS' ? `store POS customer${customer.known.store ? ` (${customer.known.store})` : ''}` : 'in our customer list'}</small>
              : mobileOk && !custBusy ? <small className="ce-muted">New customer — saved to our customer list with this enquiry.</small>
                : <small className="ce-muted">Type 4+ digits to find a customer; used for the WhatsApp when the product arrives.</small>}
        </div>
        <div className={`ce-field ce-cust${nameBad ? ' is-bad' : ''}`}>
          <span>Customer name <em>*</em></span>
          <span className="ce-input"><User size={15} aria-hidden="true" />
            <input ref={nameRef} type="text" value={customer.name} placeholder="Full name — or type 3+ letters to find the customer" autoComplete="off"
              aria-label="Customer name"
              onChange={(e) => { setCustomer({ ...customer, name: e.target.value }); setCustOpen(true); }}
              onFocus={() => { setCustField('name'); setCustOpen(true); }}
              onBlur={() => { setCustOpen(false); setTouched((t) => ({ ...t, name: true })); }}
              onKeyDown={(e) => {
                if (e.key === 'Escape') setCustOpen(false);
                if (e.key === 'Enter') {
                  e.preventDefault();
                  if (custOpen && custHits.length && !customer.known) pickCustomer(custHits[0]);
                  else searchRef.current?.focus();
                }
              }} />
          </span>
          {custOpen && custField === 'name' && !customer.known && custHits.length > 0 && (
            <div className="ce-cust__drop" role="listbox" aria-label="Customers">
              {custHits.map((h) => (
                <div key={`${h.source}|${h.mobile}|${h.pos_customer_code || ''}`} role="option" aria-selected="false" className="ce-cust__row"
                  onMouseDown={(e) => e.preventDefault()} onClick={() => pickCustomer(h)}>
                  <span className="ce-cust__name">{h.customer_name}</span>
                  <span className="ce-mono">{h.mobile || '—'}</span>
                  <span className="ce-faint">{h.source === 'POS' ? `POS · ${h.store_name || ''}` : 'Our list'}</span>
                </div>
              ))}
            </div>
          )}
          {nameBad && <small className="ce-bad">Enter the customer’s name.</small>}
        </div>
        {custElsewhere.length > 0 && (
          <div className="ce-elsewhere" role="status" aria-label="At other stores">
            <strong>⚠ Also at other stores:</strong>
            {custElsewhere.slice(0, 6).map((e) => (
              <span key={e.enquiry_id} className="ce-elsewhere__row">
                {e.store_name || 'Another store'} · #{e.enquiry_no} · {when(e.created_at)} · {STATUS_LABEL[e.status] || e.status} —{' '}
                {(e.items || []).map((i) => `${i.product_name} (${num(i.loose_qty)}, ${STATUS_LABEL[i.status] || i.status})`).join(' · ')}
              </span>
            ))}
          </div>
        )}
        {custHistory.length > 0 && (
          <div className="ce-asked" aria-label="Asked before">
            <span className="ce-muted">Asked before — click to add:</span>
            {custHistory.map((h) => (
              <button type="button" key={h.product_name} className="ce-asked__chip" onClick={() => addAgain(h)}
                title={`${num(h.loose_qty)} loose · ${when(h.at)} · ${STATUS_LABEL[h.status] || h.status || ''}`}>
                <Plus size={12} aria-hidden="true" /> {h.product_name}
              </button>
            ))}
          </div>
        )}
        <div className="ce-form__row">
          <label className="ce-field">
            <span>Advance collected</span>
            <span className="ce-input"><IndianRupee size={15} aria-hidden="true" />
              <input type="number" min="0" step="1" value={customer.advance} placeholder="0"
                onChange={(e) => setCustomer({ ...customer, advance: e.target.value })} />
            </span>
          </label>
          <label className="ce-field">
            <span>Advance note</span>
            <span className="ce-input"><StickyNote size={15} aria-hidden="true" />
              <input type="text" value={customer.advanceNote} placeholder="Cash / UPI / receipt no."
                onChange={(e) => setCustomer({ ...customer, advanceNote: e.target.value })} />
            </span>
          </label>
        </div>
      </div>
    </section>
  );

  const detailsCard = (
    <section className="ce-card ce-card--detail">
      <header className="ce-card__head"><h3><Package size={15} aria-hidden="true" />Product details</h3></header>
      {!selectedLine ? (
        <div className="ce-empty ce-empty--sm">
          <Info size={20} aria-hidden="true" />
          <span>Add or click a product to see its code, MRP and stock here.</span>
        </div>
      ) : (
        <>
          <div className="ce-detail__name">
            {selectedLine.product_name}
            {selectedLine.is_new_product ? <span className="ce-chip ce-chip--new">New product</span> : null}
          </div>
          <dl className="ce-detail">
            <div><dt>Code</dt><dd className="ce-mono">{selectedLine.product_code || '—'}</dd></div>
            <div><dt>Unit</dt><dd>{selectedLine.unit || '—'}</dd></div>
            <div><dt>MRP</dt><dd className="ce-num">{selectedLine.mrp ? `₹${money(selectedLine.mrp)}` : '—'}</dd></div>
            <div><dt>Default disc %</dt><dd className="ce-num">{selectedLine.disc_pct !== '' ? `${num(selectedLine.disc_pct)}%` : (selectedLine.pricing === 'loading' ? '…' : '—')}</dd></div>
            <div><dt>Loose qty</dt><dd className="ce-num">{num(selectedLine.loose_qty) > 0 ? qty(selectedLine.loose_qty) : <span className="ce-warn">not set</span>}</dd></div>
            <div><dt>Approx value</dt><dd className="ce-num ce-value">{lineValue(selectedLine) != null ? `₹${money(lineValue(selectedLine))}` : '—'}</dd></div>
            <div><dt><Store size={13} aria-hidden="true" /> Our stock</dt><dd className={`ce-num ${selectedLine.own_stock > 0 ? 'ce-good' : ''}`}>{selectedLine.in_own ? qty(selectedLine.own_stock) : 'Not stocked'}</dd></div>
            <div><dt><Truck size={13} aria-hidden="true" /> Other stores</dt><dd className="ce-num">{selectedLine.other_stock > 0 ? `${qty(selectedLine.other_stock)} in ${selectedLine.other_stores} store${selectedLine.other_stores === 1 ? '' : 's'}` : 'None'}</dd></div>
          </dl>
          <div className="ce-detail__btns">
            <button type="button" className="ce-btn ce-btn--primary" onClick={() => setChecking(selectedLine.product_name)}>
              <ListChecks size={15} aria-hidden="true" /> Check availability
            </button>
            <button type="button" className="ce-btn" onClick={openWeb} disabled={sites.running}>
              <Globe size={15} aria-hidden="true" /> {sites.running ? 'Checking…' : 'Check websites'}
            </button>
            <button type="button" className="ce-btn ce-btn--danger" onClick={() => remove(selectedLine.product_name)}>
              <Trash2 size={15} aria-hidden="true" /> Remove
            </button>
          </div>
        </>
      )}
    </section>
  );

  const summaryCard = (
    <section className="ce-card ce-card--summary">
      <header className="ce-card__head"><h3><span className="ce-step">3</span>Review &amp; save</h3></header>
      <div className="ce-summary">
        <div className="ce-summary__value"><span>Approx value{unpriced ? ` · ${unpriced} not priced` : ''}</span><b>₹{money(totalValue)}</b></div>
        <div><span>Products</span><b>{lines.length}</b></div>
        <div><span>Loose qty</span><b>{qty(totalQty)}</b></div>
        <div><span>Advance</span><b>₹{money(customer.advance)}</b></div>
        <div><span>Balance</span><b>₹{money(Math.max(totalValue - num(customer.advance), 0))}</b></div>
      </div>
      {missing.length > 0 && (
        <ul className="ce-missing" aria-label="Still needed">
          {missing.map((m) => <li key={m}>{m}</li>)}
        </ul>
      )}
      <div className="ce-summary__btns">
        <button type="button" className="ce-btn ce-btn--primary ce-btn--lg" disabled={!canSave} onClick={() => save(false, true)}
          title="Ctrl+Enter. In stock here: ready for the customer. Unsold at another store: transfer request. The rest goes on the store’s order and, for a PM, to the supplier website with the stock (you confirm each order). Followed until received.">
          <Zap size={16} aria-hidden="true" /> {saving ? 'Saving…' : 'Save & process'}
        </button>
        <button type="button" className="ce-btn ce-btn--lg" disabled={!canSave} onClick={() => save(false, false)} title="Ctrl+S — save only, order later from Enquiries">
          <Save size={16} aria-hidden="true" /> Save only
        </button>
        <button type="button" className="ce-btn" onClick={clearAll} disabled={saving || !dirty}>
          <Eraser size={15} aria-hidden="true" /> Clear
        </button>
        <button type="button" className="ce-btn" onClick={onViewList}>
          <ClipboardList size={15} aria-hidden="true" /> Enquiries
        </button>
      </div>
      {message && <div className={`ce-note ce-note--${message.tone}`} role="status">{message.text}</div>}
    </section>
  );

  return (
    <div className={`ce-new${webOpen ? ' ce-new--web' : ''}`}>
      <div className="ce-new__main">
        {customerCard}
        {productsCard}
        {sites.started && <SiteReport sites={sites} lines={processLines || lines} canOrder={canAssign} onPlace={(p) => setPlaceFor(p)} />}
        {checkCard}
        {webOpen && <div className="ce-new__stack">{detailsCard}{summaryCard}</div>}
      </div>

      {!webOpen && <aside className="ce-new__side">{summaryCard}{detailsCard}</aside>}

      {webOpen && (
        <aside className="ce-web">
          <div className="ce-web__bar">
            <strong>Supplier websites</strong>
            <span className="ce-muted" title={sites.status}>{sites.status}</span>
            {sites.running ? <button type="button" className="ce-btn" onClick={sites.stop}>Stop</button>
              : <button type="button" className="ce-btn" onClick={sites.run} disabled={!lines.length}>Run again</button>}
            <button type="button" className="ce-btn" onClick={() => setWebOpen(false)}>Hide</button>
          </div>
          <div className="ce-web__view">
            <WebPanel key={storeCode} ref={sites.webRef} store={sites.current.store || storeCode} suppliers={sites.suppliers} supplierCode={sites.current.code} />
          </div>
        </aside>
      )}

      {dups && <DuplicateDialog matches={dups} busy={saving} onCancel={() => setDups(null)} onConfirm={() => save(true)} />}
      {orderAsk && (
        <OrderConfirmDialog
          lines={orderAsk.lines}
          busy={saving}
          onCancel={() => setOrderAsk(null)}
          onConfirm={async () => {
            const ask = orderAsk;
            setSaving(true);
            try {
              const r = await orderEnquiry(ask.enquiryId, { confirm: true, itemIds: ask.lines.map((l) => l.item_id) });
              setMessage({ tone: 'ok', text: `Order: ${orderSummary(r.results || []).text}.` });
              onSaved?.();
            } catch (e) {
              setMessage({ tone: 'bad', text: e?.message || 'Could not link to the order.' });
            } finally {
              setSaving(false); setOrderAsk(null);
            }
          }}
        />
      )}
      {webAsk && (
        <WebOrderAsk
          ask={webAsk}
          line={lines.find((l) => l.product_name === webAsk.name)}
          onNo={() => setWebAsk(null)}
          onYes={webYes}
        />
      )}
      {placeFor && (
        <PlaceOrderDialog
          portal={placeFor}
          items={sites.carts[placeFor.code] || []}
          busy={sites.running}
          onOpenCart={() => sites.openCart(placeFor)}
          onCancel={() => (processLines ? nextPlace() : setPlaceFor(null))}
          onConfirm={confirmPlace}
        />
      )}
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
  const [orderAsk, setOrderAsk] = useState(null);

  // Put lines on the store's current order; lines already ordered from a
  // supplier are asked about first, then linked.
  const order = (fn) => run(async () => {
    const r = await fn();
    const sum = orderSummary(r.results || []);
    if (sum.confirm.length) setOrderAsk(sum.confirm);
    setTimeout(() => setNote(`Order: ${sum.text}`), 0);
    return r.enquiry;
  });
  const orderable = enq.items.filter((i) => canOrder(i, enq));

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
              <td>
                <Chip status={i.status} />
                {i.supplier_name ? <div className="ce-muted">{i.supplier_name}{i.assigned_by ? ` · ${i.assigned_by}` : ''}</div> : null}
                {i.order_state && (
                  <div className={`ce-order-state ce-order-state--${String(i.order_state).toLowerCase()}`} title={i.order_note || ''}>
                    <ShoppingCart size={12} aria-hidden="true" /> {ORDER_STATE_LABEL[i.order_state] || i.order_state}
                    {i.order_packs ? ` · ${num(i.order_packs)} pack${num(i.order_packs) === 1 ? '' : 's'}` : ''}
                    {i.carry_count ? ` · carried ${i.carry_count}×` : ''}
                    {i.grn_no ? ` · GRN ${i.grn_no}` : ''}
                  </div>
                )}
              </td>
              <td className="r">
                <button type="button" className="ce-btn" onClick={() => setCheck(i)}>Check</button>
                {canOrder(i, enq) && (
                  <button type="button" className="ce-btn" disabled={busy} title="Put this product on the store’s current order (Remarks: Customer Enquiry)"
                    onClick={() => order(() => orderEnquiryItem(i.item_id))}>
                    <ShoppingCart size={13} aria-hidden="true" /> {i.order_state === 'REJECTED' ? 'Order again' : 'Add to order'}
                  </button>
                )}
                {canAssign && i.status !== 'RECEIVED' && <button type="button" className="ce-btn" disabled={busy} onClick={() => setAssign(i)}>Assign order</button>}
                {i.status !== 'RECEIVED' && i.status !== 'CANCELLED' && <button type="button" className="ce-btn ce-btn--primary" disabled={busy} onClick={() => run(() => setEnquiryItemStatus(i.item_id, 'RECEIVED'))}>Received</button>}
              </td>
            </tr>
          ))}
        </tbody>
      </table>
      <div className="ce-actions">
        {orderable.length > 1 && (
          <button type="button" className="ce-btn ce-btn--primary" disabled={busy} onClick={() => order(() => orderEnquiry(enq.enquiry_id))}>
            <ShoppingCart size={14} aria-hidden="true" /> Add all to order ({orderable.length})
          </button>
        )}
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
      {orderAsk && (
        <OrderConfirmDialog
          lines={orderAsk}
          busy={busy}
          onCancel={() => setOrderAsk(null)}
          onConfirm={() => { const ids = orderAsk.map((l) => l.item_id); setOrderAsk(null); order(() => orderEnquiry(enq.enquiry_id, { confirm: true, itemIds: ids })); }}
        />
      )}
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

// ---- customer order tracking --------------------------------------------------

const STAGE_LABEL = {
  NOT_ORDERED: 'Not ordered', IN_ORDER: 'In order list', ORDERED: 'Ordered', REJECTED: 'Set to 0 on order',
  NO_CODE: 'Not in product list', RECEIVED: 'Received — not bought yet', SOLD: 'Bought by customer',
  CLOSED: 'Closed', CANCELLED: 'Cancelled',
};
const STAGE_TONE = {
  NOT_ORDERED: 'new', IN_ORDER: 'open', ORDERED: 'ordered', REJECTED: 'cancelled', NO_CODE: 'new',
  RECEIVED: 'available', SOLD: 'received', CLOSED: 'closed', CANCELLED: 'cancelled',
};
const daysAgo = (n) => { const d = new Date(); d.setDate(d.getDate() - n); return d.toISOString().slice(0, 10); };

function Tracking({ auth, admin }) {
  const { tenantId, storeId, stores } = auth;
  const tenantStores = stores.filter((s) => String(s.tenant_id) === String(tenantId));
  const [f, setF] = useState({ store_id: admin ? '' : storeId, stage: 'WAITING', date_from: daysAgo(30), date_to: today(), q: '' });
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { if (!admin) setF((cur) => ({ ...cur, store_id: storeId })); }, [admin, storeId]);

  const load = useCallback(() => {
    setBusy(true);
    enquiryTracking({ tenant_id: tenantId, ...f })
      .then((r) => { setData(r); setError(''); })
      .catch((e) => setError(e?.message || 'Could not load the tracking report.'))
      .finally(() => setBusy(false));
  }, [tenantId, f]);
  useEffect(() => { load(); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const exportCsv = () => {
    const head = ['Enquiry', 'Date', 'Store', 'Customer', 'Mobile', 'Product', 'Loose qty', 'Packs', 'Stage', 'Waiting (d h)', 'Waiting minutes',
      'Ordered at', 'To order', 'Supplier', 'Ordered from supplier', 'Received at', 'GRN', 'Supply time', 'Bought at', 'Bill', 'Received → bought', 'Carried', 'Advance', 'Note'];
    const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
    const body = (data?.lines || []).map((l) => [
      l.enquiry_no, l.created_at, l.store_name, l.customer_name, l.mobile, l.product_name, l.loose_qty, l.order_packs, STAGE_LABEL[l.stage] || l.stage,
      duration(l.wait_minutes), l.wait_minutes, l.order_requested_at, duration(l.to_order_minutes), l.supplier_name, l.order_placed_at,
      l.received_at, l.grn_no, duration(l.supply_minutes), l.sold_at, l.sale_bill, duration(l.to_sale_minutes), l.carry_count, l.advance_amount, l.order_note,
    ].map(esc).join(','));
    const url = URL.createObjectURL(new Blob([[head.map(esc).join(','), ...body].join('\r\n')], { type: 'text/csv' }));
    const a = document.createElement('a');
    a.href = url; a.download = `customer-order-tracking-${today()}.csv`; a.click();
    URL.revokeObjectURL(url);
  };

  const s = data?.summary;
  return (
    <div className="ce-report">
      <div className="ce-filters">
        {admin && (
          <select value={f.store_id} onChange={(e) => setF({ ...f, store_id: e.target.value })} aria-label="Store">
            <option value="">All stores</option>
            {tenantStores.map((st) => <option key={st.store_id} value={st.store_id}>{st.store_name}</option>)}
          </select>
        )}
        <select value={f.stage} onChange={(e) => setF({ ...f, stage: e.target.value })} aria-label="Stage">
          <option value="WAITING">Waiting for stock</option>
          <option value="">All stages</option>
          {Object.entries(STAGE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
        </select>
        <input type="date" value={f.date_from} onChange={(e) => setF({ ...f, date_from: e.target.value })} aria-label="From" />
        <input type="date" value={f.date_to} onChange={(e) => setF({ ...f, date_to: e.target.value })} aria-label="To" />
        <input type="text" value={f.q} placeholder="Customer / mobile / product" onChange={(e) => setF({ ...f, q: e.target.value })} />
        <button type="button" className="ce-btn ce-btn--primary" onClick={load} disabled={busy}>{busy ? 'Loading…' : 'Show'}</button>
        <button type="button" className="ce-btn" onClick={exportCsv} disabled={!data?.lines?.length}>Export CSV</button>
      </div>
      {error && <div className="ce-bad">{error}</div>}
      {s && (
        <>
          <div className="ce-tiles">
            <div className="ce-tile ce-tile--warn"><b>{s.waiting}</b><span>Waiting for stock</span></div>
            <div className="ce-tile"><b>{duration(s.oldest_wait_minutes)}</b><span>Longest wait</span></div>
            <div className="ce-tile"><b>{duration(s.avg_wait_minutes_open)}</b><span>Avg wait (still waiting)</span></div>
            <div className="ce-tile"><b>{duration(s.avg_receive_minutes)}</b><span>Avg enquiry → received</span></div>
            <div className="ce-tile"><b>{duration(s.avg_supply_minutes)}</b><span>Avg order → received</span></div>
            <div className="ce-tile"><b>{s.received}</b><span>Received</span></div>
            <div className="ce-tile"><b>{s.sold}{s.received ? <small> · {Math.round((s.sold / s.received) * 100)}%</small> : null}</b><span>Bought by customer</span></div>
            <div className="ce-tile"><b>{duration(s.avg_to_sale_minutes)}</b><span>Avg received → bought</span></div>
            <div className="ce-tile"><b>₹{money(s.advance_waiting)}</b><span>Advance on waiting</span></div>
          </div>
          <div className="ce-tiles">
            {s.waiting_buckets.map((b) => <div className="ce-tile ce-tile--sm" key={b.key}><b>{b.lines}</b><span>Waiting {b.label}</span></div>)}
            {Object.entries(s.by_stage).filter(([, v]) => v).map(([k, v]) => (
              <button type="button" key={k} className={`ce-tile ce-tile--sm ce-tile--btn${f.stage === k ? ' is-on' : ''}`} onClick={() => setF({ ...f, stage: f.stage === k ? '' : k })}>
                <b>{v}</b><span>{STAGE_LABEL[k] || k}</span>
              </button>
            ))}
          </div>
        </>
      )}
      {data && (
        <div className="ce-scroll">
          <table className="ce-table ce-track">
            <thead>
              <tr>
                <th>#</th><th>Enquiry date</th><th>Store</th><th>Customer</th><th>Product</th><th className="r">Loose</th><th className="r">Packs</th>
                <th>Stage</th><th className="r">Waiting</th><th>Order</th><th>Received</th><th>Customer bought</th>
              </tr>
            </thead>
            <tbody>
              {data.lines.map((l) => (
                <tr key={l.item_id}>
                  <td>{l.enquiry_no}</td>
                  <td>{when(l.created_at)}</td>
                  <td>{l.store_name}</td>
                  <td>{l.customer_name}<div className="ce-muted">{l.mobile}</div></td>
                  <td>{l.product_name}{l.is_new_product ? <span className="ce-chip ce-chip--new">New</span> : null}</td>
                  <td className="r ce-num">{num(l.loose_qty)}</td>
                  <td className="r ce-num">{l.order_packs ? num(l.order_packs) : '–'}</td>
                  <td><span className={`ce-chip ce-chip--${STAGE_TONE[l.stage] || 'open'}`} title={l.order_note || ''}>{STAGE_LABEL[l.stage] || l.stage}</span></td>
                  <td className={`r ce-num ${['NOT_ORDERED', 'IN_ORDER', 'ORDERED', 'REJECTED', 'NO_CODE'].includes(l.stage) && l.wait_minutes >= 2880 ? 'ce-bad' : ''}`}
                    title={`${num(l.wait_minutes)} minutes`}>
                    {duration(l.wait_minutes)}
                  </td>
                  <td>
                    {l.order_requested_at ? <>{when(l.order_requested_at)}<div className="ce-muted">after {duration(l.to_order_minutes)}{l.carry_count ? ` · carried ${l.carry_count}×` : ''}</div></> : <span className="ce-faint">–</span>}
                    {l.supplier_name ? <div className="ce-muted"><Truck size={11} aria-hidden="true" /> {l.supplier_name}{l.order_placed_at ? ` · ${when(l.order_placed_at)}` : ''}</div> : null}
                  </td>
                  <td>
                    {l.received_at ? <>{when(l.received_at)}<div className="ce-muted">{l.grn_no ? `GRN ${l.grn_no}` : (l.received_source === 'MANUAL' ? 'marked by hand' : '')}{l.supply_minutes != null ? ` · supply ${duration(l.supply_minutes)}` : ''}</div></> : <span className="ce-faint">–</span>}
                  </td>
                  <td>
                    {l.sold_at ? <>{when(l.sold_at)}<div className="ce-muted">bill {l.sale_bill}{l.sale_qty ? ` · ${num(l.sale_qty)}` : ''} · {duration(l.to_sale_minutes)} after</div></>
                      : l.received_at ? <span className="ce-warn">Not yet · {duration(l.since_received_minutes)}</span> : <span className="ce-faint">–</span>}
                  </td>
                </tr>
              ))}
              {!data.lines.length && <tr><td colSpan={12} className="ce-muted">No enquiry lines for this filter.</td></tr>}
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
  const tabs = useMemo(() => [['new', 'New enquiry'], ['list', 'Enquiries'], ['tracking', 'Order tracking'], ...(admin ? [['report', 'Report (admin)']] : [])], [admin]);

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
      {!auth.storeId && tab !== 'report' && !(tab === 'tracking' && admin) ? <div className="ce-muted">Select a store to take enquiries.</div> : null}
      {tab === 'new' && auth.storeId ? <NewEnquiry auth={auth} canAssign={canAssign} onSaved={() => setRefreshKey((k) => k + 1)} onViewList={() => setTab('list')} /> : null}
      {tab === 'list' && auth.storeId ? <EnquiryList auth={auth} canAssign={canAssign} refreshKey={refreshKey} /> : null}
      {tab === 'tracking' && (admin || auth.storeId) ? <Tracking auth={auth} admin={admin} /> : null}
      {tab === 'report' && admin ? <Report auth={auth} /> : null}
    </PageLayout>
  );
}
