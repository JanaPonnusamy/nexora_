// Ported verbatim from desktop/supplier-stock-client/src/suggestionPanel.jsx
// (owner instruction: copy logic unchanged, only adapt API plumbing/theme).
// Only change: api.procurementProductSuggestions(…, session) -> a direct
// service import with session dropped.
import { useEffect, useRef, useState } from 'react';
import { procurementNetworkStock, procurementProductSuggestions } from '../../services/legacyOrderService.js';
import { pwIsWarehouseCard } from './procurementWorkspaceView.js';
import { DETAIL_GET, detailFetch } from './detailQueue.js';

const TAG_LABEL = { best: 'Best', frequent: 'Frequent', latest: 'Latest', live: 'Live', warehouse: 'Warehouse' };
const TAG_TITLE = {
  best: 'Top recommendation — recent purchase, frequency, price and live stock combined',
  frequent: 'Bought from most often',
  latest: 'Most recent purchase',
  live: 'Has this product in its live stock list',
  warehouse: 'Our warehouse stock (stock transfer)',
};

const cache = new Map();
const CACHE_MS = 4 * 60 * 60 * 1000; // safety net: useDetailChanges drops what moved

// What a hook shows for `key` right now: its own state once it belongs to this
// key, else a fresh cached answer (preloaded rows render on the first frame,
// never the previous row's cards), else loading.
function current(state, key, map) {
  if (state.key === key) return state;
  const hit = key ? map.get(key) : null;
  if (hit && Date.now() - hit.at < CACHE_MS) return { key, loading: false, error: '', data: hit.data };
  return { key, loading: Boolean(key), error: '', data: null };
}

export function useProductSuggestions({ tenantId, storeId, productCode }) {
  const [state, setState] = useState({ loading: false, error: '', data: null });
  const key = tenantId && storeId && productCode != null ? `${tenantId}|${storeId}|${productCode}` : '';
  useEffect(() => {
    if (!key) { setState({ key, loading: false, error: '', data: null }); return undefined; }
    const hit = cache.get(key);
    if (hit && Date.now() - hit.at < CACHE_MS) { setState({ key, loading: false, error: '', data: hit.data }); return undefined; }
    let cancelled = false;
    setState({ key, loading: true, error: '', data: null });
    const t = setTimeout(() => {
      loadSuggestions(tenantId, storeId, productCode, 'now')
        .then((data) => { if (!cancelled) setState({ key, loading: false, error: '', data }); })
        .catch((e) => { if (!cancelled) setState({ key, loading: false, error: e.message || 'Could not load suggestions.', data: null }); });
    }, 120);
    return () => { cancelled = true; clearTimeout(t); };
  }, [key, tenantId, storeId, productCode]);
  const shown = current(state, key, cache);
  return { ...shown, suppliers: shown.data?.suppliers || [], otherStores: shown.data?.other_stores || [] };
}

export function invalidateProductSuggestions() { cache.clear(); netCache.clear(); }

// Drop cached details for some products (codes = Set of canonical product
// codes) or, codes = null, every product of the store (useDetailChanges).
export function forgetProductPanels(storeId, codes) {
  for (const key of [...cache.keys()]) {
    const [, sid, code] = key.split('|');
    if (sid === storeId && (!codes || codes.has(String(code).replace(/\.0$/, '')))) cache.delete(key);
  }
  for (const key of [...netCache.keys()]) {
    const [, sid, code] = key.split('|');
    if (sid === storeId && (!codes || codes.has(String(code).replace(/\.0$/, '')))) netCache.delete(key);
  }
}

// Through detailQueue.js: the selected row first, prefetch ('later') after it.
function loadSuggestions(tenantId, storeId, productCode, priority) {
  const key = `${tenantId}|${storeId}|${productCode}`;
  return detailFetch(`sg|${key}`, () => procurementProductSuggestions(tenantId, storeId, productCode, DETAIL_GET), priority)
    .then((data) => { cache.set(key, { at: Date.now(), data }); return data; });
}
function loadNetwork(tenantId, storeId, productCode, priority) {
  const key = `${tenantId}|${storeId}|${productCode}`;
  return detailFetch(`net|${key}`, () => procurementNetworkStock(tenantId, storeId, productCode, undefined, DETAIL_GET), priority)
    .then((data) => { netCache.set(key, { at: Date.now(), data }); return data; });
}

/** Preloaded cards for a row (detailPreload.js). */
export function seedProductPanels({ tenantId, storeId, productCode }, { suggestions, network }) {
  const key = `${tenantId}|${storeId}|${productCode}`;
  if (suggestions) cache.set(key, { at: Date.now(), data: suggestions });
  if (network) netCache.set(key, { at: Date.now(), data: network });
}

/** Warm the next row's Supplier Recommendation + other-stores cards. */
export function prefetchProductPanels({ tenantId, storeId, productCode }) {
  if (!tenantId || !storeId || productCode == null) return;
  const key = `${tenantId}|${storeId}|${productCode}`;
  const fresh = (m) => { const hit = m.get(key); return hit && Date.now() - hit.at < CACHE_MS; };
  if (!fresh(cache)) loadSuggestions(tenantId, storeId, productCode, 'later').catch(() => {});
  if (!fresh(netCache)) loadNetwork(tenantId, storeId, productCode, 'later').catch(() => {});
}

// Deep non-moving check of the product at every other store of the tenant
// (procurement/nonmoving_network.py): class, expiry, value, free qty.
const netCache = new Map();
export function useNetworkStock({ tenantId, storeId, productCode }) {
  const [state, setState] = useState({ loading: false, error: '', data: null });
  const [tick, setTick] = useState(0);
  const key = tenantId && storeId && productCode != null ? `${tenantId}|${storeId}|${productCode}` : '';
  useEffect(() => {
    if (!key) { setState({ key, loading: false, error: '', data: null }); return undefined; }
    const hit = netCache.get(key);
    if (hit && Date.now() - hit.at < CACHE_MS) { setState({ key, loading: false, error: '', data: hit.data }); return undefined; }
    let cancelled = false;
    setState({ key, loading: true, error: '', data: null });
    const t = setTimeout(() => {
      loadNetwork(tenantId, storeId, productCode, 'now')
        .then((data) => { if (!cancelled) setState({ key, loading: false, error: '', data }); })
        .catch((e) => { if (!cancelled) setState({ key, loading: false, error: e.message || 'Could not check the other stores.', data: null }); });
    }, 150);
    return () => { cancelled = true; clearTimeout(t); };
  }, [key, tenantId, storeId, productCode, tick]);
  const refresh = () => { netCache.delete(key); setTick((n) => n + 1); };
  const shown = current(state, key, netCache);
  return { ...shown, stores: shown.data?.stores || [], refresh };
}

const NET_CLASS_TONE = {
  DEAD: 'dead', NON_MOVING: 'dead', NO_SALES: 'dead', NM_RISK: 'risk', OVERSTOCK: 'over',
  VERY_SLOW: 'slow', SLOW: 'slow', NEW: 'new', ACTIVE: 'ok',
};

function NetworkStock({ network, pack, transferQty, canTransfer, transferBusy, onTransfer, fallback }) {
  if (network.loading) return <div className="sg-none">Checking every store for non-moving stock…</div>;
  if (network.error || !network.data) return fallback;
  const rows = network.stores;
  const giving = rows.filter((s) => s.can_give);
  const rest = rows.filter((s) => !s.can_give);
  const unit = Number(pack) > 0 ? Number(pack) : 1;
  return (
    <>
      <div className="sg-stores-title">
        All stores — non-moving / surplus
        {giving.length > 0 && <b className="sg-nm-total">{qty(network.data.total_free)} free in {giving.length} store{giving.length === 1 ? '' : 's'}</b>}
      </div>
      {giving.length > 0 ? (
        <table className="ow-intel-table sg-stores-table sg-net-table">
          <thead><tr><th>Store</th><th>Class</th><th className="ow-num">Stock</th><th className="ow-num">Free</th><th className="ow-num">Sale</th><th>Expiry</th><th /></tr></thead>
          <tbody>
            {giving.map((s) => {
              const packs = Math.min(Math.max(0, Math.floor(Number(transferQty) || 0)), Math.floor(Number(s.free_qty) / unit));
              const title = [
                `${s.store_name || s.store_code} · ${s.product_name || ''} (their #${s.product_code})`,
                `${s.class_label}${s.days_since_sale != null ? ` · last sale ${s.days_since_sale} days ago` : ' · never sold'}`,
                `Sold ${qty(s.window_sales_qty)} in 90 days${s.held_days != null ? ` · holds ${s.held_days} days of its own sales` : ''}`,
                `Own need ${qty(s.own_need)} (${network.data.cover_days} days)${s.reserved ? ` · ${qty(s.reserved)} already promised` : ''}${s.expired_qty ? ` · ${qty(s.expired_qty)} expired` : ''}`,
                `Value at cost ₹${qty(s.cost_value)} · MRP ₹${qty(s.mrp_value)}`,
                s.near_expiry_qty ? `${qty(s.near_expiry_qty)} expire within 90 days` : '',
                `Last purchase ${dmy(s.last_purchase_date)}`,
              ].filter(Boolean).join('\n');
              return (
                <tr key={s.store_id} title={title}>
                  <td><b>{s.store_code}</b></td>
                  <td><span className={`sg-net-class sg-net-class--${NET_CLASS_TONE[s.class] || 'ok'}`}>{s.class_label}</span></td>
                  <td className="ow-num">{qty(s.stock)}</td>
                  <td className="ow-num"><b>{qty(s.free_qty)}</b></td>
                  <td className="ow-num">{s.days_since_sale == null ? 'never' : `${s.days_since_sale}d`}</td>
                  <td className={s.near_expiry_qty ? 'sg-net-near' : undefined}>{s.earliest_expiry ? dmy(s.earliest_expiry) : '—'}</td>
                  <td>
                    <button type="button" className="sg-assign sg-net-assign"
                      disabled={!canTransfer || transferBusy || packs < 1}
                      title={!canTransfer ? 'Nothing left to order on this line (or it is already assigned)'
                        : packs < 1 ? `Less than one pack (${unit}) free` : `Ask ${s.store_code} for ${packs} pack(s); the line keeps the rest for suppliers`}
                      onClick={() => onTransfer(s, packs)}>
                      {transferBusy ? '…' : `⇄ ${packs >= 1 ? packs : ''}`.trim()}
                    </button>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <div className="sg-none">No other store has spare stock of this product.</div>}
      {rest.length > 0 && (
        <div className="sg-moving" title="Stores that hold this product and still need it (selling / no spare stock)">
          Holding, no spare: {rest.map((s) => `${s.store_code} ${qty(s.stock)} (${s.class_label.toLowerCase()})`).join(' · ')}
        </div>
      )}
    </>
  );
}

function qty(v) {
  const n = Number(v);
  return v == null || v === '' || !Number.isFinite(n) ? '—' : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}
function money(v) {
  const n = Number(v);
  return v == null || v === '' || !Number.isFinite(n) ? '—' : `₹${n.toLocaleString(undefined, { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`;
}
function dmy(v) {
  const p = String(v || '').slice(0, 10).split('-');
  return p.length === 3 ? `${p[2]}/${p[1]}/${p[0].slice(2)}` : '—';
}

function marginOf(ptr, cost, mrp) {
  const p = Number(ptr); const c = Number(cost); const m = Number(mrp);
  if (ptr == null || !Number.isFinite(p)) return null;
  if (cost != null && c > 0) return ((p - c) / c) * 100;
  if (mrp != null && m > 0) return ((m - p) / m) * 100;
  return null;
}

export function SuggestionPanel({
  suggestions, active, cursor, onCursor, onAssign, onExit, assignQty, assignedSupplier, canAssign, busy, panelRef,
  productMrp = null, hasProduct = true,
  network = null, pack = 1, canTransfer = false, transferBusy = false, onTransfer = null,
}) {
  const { loading, error, suppliers, otherStores } = suggestions;
  const rowRefs = useRef([]);
  useEffect(() => { if (active) rowRefs.current[cursor]?.scrollIntoView({ block: 'nearest' }); }, [active, cursor]);
  const nonMoving = otherStores.filter((s) => s.non_moving);
  const moving = otherStores.filter((s) => !s.non_moving && Number(s.stock) > 0);

  const onKeyDown = (e) => {
    if (!suppliers.length && (e.key === 'ArrowDown' || e.key === 'ArrowUp' || e.key === 'Enter')) {
      e.preventDefault();
      return;
    }
    if (e.key === 'ArrowDown') { e.preventDefault(); onCursor(Math.min(cursor + 1, suppliers.length - 1)); }
    else if (e.key === 'ArrowUp') { e.preventDefault(); onCursor(Math.max(cursor - 1, 0)); }
    else if (e.key === 'Enter') { e.preventDefault(); if (suppliers[cursor]) onAssign(suppliers[cursor]); }
    else if (e.key === 'ArrowLeft' || e.key === 'Escape') { e.preventDefault(); e.stopPropagation(); onExit(); }
  };

  return (
    <section className={`sg-panel${active ? ' sg-panel--active' : ''}`} ref={panelRef} tabIndex={-1} onKeyDown={onKeyDown}
      aria-label="Supplier recommendation">
      <div className="sg-head">
        <span className="sg-title">Supplier Recommendation</span>
        <span className="sg-sub">{active ? '↑↓ pick · Enter assign · ← back' : 'Ranked by recent purchase, frequency & price · → to pick'}</span>
      </div>
      <div className="sg-body">
        {!hasProduct && <div className="sg-none">Select a product.</div>}
        {hasProduct && loading && <div className="sg-none">Loading supplier recommendations…</div>}
        {hasProduct && error && <div className="sg-none">{error}</div>}
        {hasProduct && !loading && !error && (
          <>
            <div className="sg-list" role="listbox" aria-label="Suppliers">
              {suppliers.map((s, i) => {
                const sel = active && i === cursor;
                const isAssigned = Boolean(assignedSupplier) && assignedSupplier === s.supplier_code;
                const ownedElsewhere = Boolean(assignedSupplier) && !isAssigned;
                const warehouse = pwIsWarehouseCard(s);
                const mrp = s.last_mrp ?? s.live_mrp ?? productMrp ?? null;
                const margin = marginOf(s.ptr, s.last_item_cost, mrp);
                const discount = s.last_discount != null && s.last_discount !== '' ? s.last_discount : s.live_discount;
                const disabled = warehouse || !canAssign || ownedElsewhere || busy;
                return (
                  <div key={s.supplier_code} ref={(el) => { rowRefs.current[i] = el; }}
                    role="option" aria-selected={sel}
                    className={`sg-card${sel ? ' sg-card--sel' : ''}${isAssigned ? ' sg-card--assigned' : ''}${s.tags?.includes('best') ? ' sg-card--best' : ''}`}
                    onClick={() => onCursor(i)}
                    onDoubleClick={() => { if (!disabled) onAssign(s); }}
                    title={`${s.supplier_name || s.supplier_code} (${s.supplier_code})`}>
                    {(s.tags?.length > 0 || isAssigned) && (
                      <div className="sg-tags">
                        {(s.tags || []).map((t) => <span key={t} className={`sg-tag sg-tag--${t}`} title={TAG_TITLE[t]}>{TAG_LABEL[t] || t}</span>)}
                        {isAssigned && <span className="sg-tag sg-tag--assigned">Assigned</span>}
                      </div>
                    )}
                    <div className="sg-card-name">{s.supplier_name || s.supplier_code}</div>
                    <div className="sg-stats">
                      <span className="sg-stat"><b>{money(s.last_item_cost)}</b><label>Cost</label></span>
                      <span className="sg-stat"><b>{money(s.ptr)}</b><label>PTR</label></span>
                      <span className="sg-stat"><b className={margin != null ? 'sg-margin' : undefined}>{margin != null ? `${margin.toFixed(2)}%` : '—'}</b><label>Margin</label></span>
                      <span className="sg-stat"><b>{money(mrp)}</b><label>MRP</label></span>
                    </div>
                    <div className="sg-facts">
                      <span>Last Purchase: {s.last_grn_date ? dmy(s.last_grn_date) : 'No history'}</span>
                      {Number(s.live_stock) > 0 && <span className="sg-live">Stock {qty(s.live_stock)}{s.live_scheme ? ` · ${s.live_scheme}` : ''}</span>}
                      {discount != null && discount !== '' && <span>Disc {qty(discount)}%</span>}
                      <span>Freq {qty(s.purchase_frequency ?? 0)}</span>
                    </div>
                    <button type="button" className="sg-assign" disabled={disabled}
                      title={warehouse ? 'Warehouse stock (ST_*) cannot be assigned as a supplier'
                        : isAssigned ? 'Already assigned to this supplier'
                        : ownedElsewhere ? 'Already assigned to another supplier — remove it in Info › Suppliers to reassign'
                          : canAssign ? 'Assign the remaining quantity to this supplier (Enter)' : 'Nothing left to assign — set an order qty first'}
                      onClick={(e) => { e.stopPropagation(); if (!disabled) onAssign(s); }}>
                      {warehouse ? 'Warehouse stock' : isAssigned ? 'Assigned' : busy && sel ? 'Assigning…' : `Assign ${Number(assignQty) > 0 ? qty(assignQty) : ''}`.trim()}
                    </button>
                  </div>
                );
              })}
              {!suppliers.length && <div className="sg-none">No purchase history or live stock for this product.</div>}
            </div>

            <div className="sg-stores">
              {network && onTransfer ? (
                <NetworkStock network={network} pack={pack} transferQty={assignQty} canTransfer={canTransfer}
                  transferBusy={transferBusy} onTransfer={onTransfer}
                  fallback={<div className="sg-none">{network.error || 'Could not check the other stores.'}</div>} />
              ) : (
              <>
              <div className="sg-stores-title">
                Other stores — non-moving stock
                {nonMoving.length > 0 && <b className="sg-nm-total">{qty(nonMoving.reduce((t, s) => t + Number(s.stock || 0), 0))} available</b>}
              </div>
              {nonMoving.length > 0 ? (
                <table className="ow-intel-table sg-stores-table">
                  <colgroup><col style={{ width: '22%' }} /><col style={{ width: '20%' }} /><col style={{ width: '22%' }} /><col style={{ width: '36%' }} /></colgroup>
                  <thead><tr><th>Store</th><th className="ow-num">Stock</th><th className="ow-num">No sale</th><th>Last purchase</th></tr></thead>
                  <tbody>
                    {nonMoving.map((s) => (
                      <tr key={s.store_id} title={`${s.store_name || ''} · ${s.product_name || ''} (#${s.product_code})`}>
                        <td><b>{s.store_code}</b></td>
                        <td className="ow-num"><b>{qty(s.stock)}</b></td>
                        <td className="ow-num">{s.days_since_sale == null ? 'never' : `${s.days_since_sale}d`}</td>
                        <td>{dmy(s.last_purchase_date)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : <div className="sg-none">No other store holds this product without selling it.</div>}
              {moving.length > 0 && (
                <div className="sg-moving" title="Stores that hold this product and are still selling it">
                  Selling elsewhere: {moving.map((s) => `${s.store_code} ${qty(s.stock)}`).join(' · ')}
                </div>
              )}
              </>
              )}
            </div>
          </>
        )}
      </div>
    </section>
  );
}
