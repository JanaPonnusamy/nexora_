// Ported verbatim from desktop/supplier-stock-client/src/storeTrends.jsx
// (owner instruction: copy logic unchanged, only adapt API plumbing/theme).
// Only change: api.procurementStoreTrends(…, session) -> direct service
// import with session dropped.
import { useEffect, useState } from 'react';
import { procurementStoreTrends } from '../../services/legacyOrderService.js';
import { DETAIL_GET, detailFetch } from './detailQueue.js';
import { TrendBars, TrendTip, fmtMonthLabel, trendMax } from './trendChart.jsx';

const cache = new Map();
const CACHE_MS = 4 * 60 * 60 * 1000; // safety net: useDetailChanges drops what moved
const SERIES = [{ key: 'in', label: 'In', cls: 'in' }, { key: 'out', label: 'Out', cls: 'out' }, { key: 'stock', label: 'Stock', cls: 'stock' }];

function loadTrends(tenantId, storeId, productCode, priority) {
  const key = `${tenantId}|${storeId}|${productCode}`;
  return detailFetch(`trend|${key}`, () => procurementStoreTrends(tenantId, storeId, productCode, DETAIL_GET), priority)
    .then((data) => { cache.set(key, { at: Date.now(), data }); return data; });
}

// Drop cached details for some products (codes = Set of canonical product
// codes) or, codes = null, every product of the store (useDetailChanges).
export function forgetStoreTrends(storeId, codes) {
  for (const key of [...cache.keys()]) {
    const [, sid, code] = key.split('|');
    if (sid === storeId && (!codes || codes.has(String(code).replace(/\.0$/, '')))) cache.delete(key);
  }
}

/** Preloaded All Stores chart for a row (detailPreload.js). */
export function seedStoreTrends({ tenantId, storeId, productCode }, data) {
  cache.set(`${tenantId}|${storeId}|${productCode}`, { at: Date.now(), data });
}

/** Warm the next row's All Stores chart (detailQueue.js prefetch). */
export function prefetchStoreTrends({ tenantId, storeId, productCode }) {
  if (!tenantId || !storeId || productCode == null) return;
  const hit = cache.get(`${tenantId}|${storeId}|${productCode}`);
  if (hit && Date.now() - hit.at < CACHE_MS) return;
  loadTrends(tenantId, storeId, productCode, 'later').catch(() => {});
}

function useStoreTrends({ tenantId, storeId, productCode }) {
  const [state, setState] = useState({ loading: false, error: '', data: null });
  const key = tenantId && storeId && productCode != null ? `${tenantId}|${storeId}|${productCode}` : '';
  useEffect(() => {
    if (!key) { setState({ key, loading: false, error: '', data: null }); return undefined; }
    const hit = cache.get(key);
    if (hit && Date.now() - hit.at < CACHE_MS) { setState({ key, loading: false, error: '', data: hit.data }); return undefined; }
    let cancelled = false;
    setState({ key, loading: true, error: '', data: null });
    const t = setTimeout(() => {
      loadTrends(tenantId, storeId, productCode, 'now')
        .then((data) => { if (!cancelled) setState({ key, loading: false, error: '', data }); })
        .catch((e) => { if (!cancelled) setState({ key, loading: false, error: e.message || 'Could not load store trends.', data: null }); });
    }, 150);
    return () => { cancelled = true; clearTimeout(t); };
  }, [key, tenantId, storeId, productCode]);
  // A preloaded row's chart shows on the first frame, never the previous row's.
  if (state.key === key) return state;
  const hit = key ? cache.get(key) : null;
  if (hit && Date.now() - hit.at < CACHE_MS) return { key, loading: false, error: '', data: hit.data };
  return { key, loading: Boolean(key), error: '', data: null };
}

function qty(v) {
  const n = Number(v);
  return v == null || !Number.isFinite(n) ? '—' : n.toLocaleString(undefined, { maximumFractionDigits: 2 });
}

function barQty(v) {
  const n = Number(v) || 0;
  const a = Math.abs(n);
  if (a < 1000) return n.toLocaleString(undefined, { maximumFractionDigits: a < 10 ? 1 : 0 });
  const [d, unit] = a < 1e6 ? [1e3, 'k'] : [1e6, 'M'];
  const x = n / d;
  return `${Math.abs(x) < 10 ? x.toFixed(1).replace(/\.0$/, '') : Math.round(x)}${unit}`;
}

function shortMonth(ym) {
  const [mon, y] = fmtMonthLabel(ym).split(' ');
  return y ? `${mon} '${y.slice(2)}` : mon;
}

function storeTitle(store) {
  return `${store.store_name || store.store_code}${store.product_name ? ` · ${store.product_name}` : ''} (#${store.product_code})`;
}

function hasRow(month) {
  return month.in != null || month.out != null || month.stock != null;
}

function MonthCell({ store, month, max, onTip }) {
  const show = (e) => onTip({ store, month, rect: e.currentTarget.getBoundingClientRect() });
  const hide = () => onTip(null);
  return (
    <div className="st-cell" onMouseEnter={show} onMouseLeave={hide}>
      {hasRow(month)
        ? <TrendBars series={SERIES} row={month} max={max} fmt={barQty} />
        : <div className="st-nodata">no data</div>}
    </div>
  );
}

function StoreMonthTip({ tip }) {
  const { store, month, rect } = tip;
  return (
    <TrendTip anchorRect={rect} width={168}>
      <div className="ow-chart-tip-month">{store.store_code} · {fmtMonthLabel(month.ym)}</div>
      {hasRow(month) ? SERIES.map((s) => (
        <div key={s.key} className={`ow-chart-tip-section ow-chart-tip-section--${s.cls}`}>
          <div className="ow-chart-tip-row"><span className="ow-chart-tip-head">{s.label}</span><b>{qty(month[s.key])}</b></div>
        </div>
      )) : <div className="ow-chart-tip-note">No ProductTrans record for this month.</div>}
    </TrendTip>
  );
}

function pickProps(store, peeked, onPick) {
  if (!onPick) return {};
  return {
    role: 'button',
    tabIndex: 0,
    'aria-pressed': peeked,
    onClick: () => onPick(store),
    onKeyDown: (e) => { if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); onPick(store); } },
  };
}

function pickTitle(store, onPick) {
  return `${storeTitle(store)}${onPick ? (store.current ? '' : ' -- click to see its trend, purchase & sales') : ''}`;
}

function allStoresMax(stores) {
  return trendMax(stores.flatMap((s) => s.months), SERIES);
}

function StoreRow({ store, max, peeked, onPick, onTip }) {
  return (
    <div className={`st-row${store.current ? ' st-row--current' : ''}${peeked ? ' st-row--peek' : ''}${onPick ? ' st-pickable' : ''}`}
      {...pickProps(store, peeked, onPick)}>
      <div className="st-store" title={pickTitle(store, onPick)}>
        <b>{store.store_code}</b>
        <span className="st-code">{store.current ? 'this store' : `#${store.product_code}`}</span>
      </div>
      {store.months.map((m) => <MonthCell key={m.ym} store={store} month={m} max={max} onTip={onTip} />)}
    </div>
  );
}

function StoreCard({ store, max, peeked, onPick, onTip }) {
  return (
    <div className={`st-card${store.current ? ' st-card--current' : ''}${peeked ? ' st-card--peek' : ''}${onPick ? ' st-pickable' : ''}`}
      {...pickProps(store, peeked, onPick)}>
      <div className="st-card-head" title={pickTitle(store, onPick)}>
        <b>{store.store_code}</b>
        <span className="st-code">{store.current ? 'this store' : `#${store.product_code}`}</span>
      </div>
      <div className="st-card-plot">
        {store.months.map((m) => (
          <div className="st-card-month" key={m.ym}>
            <MonthCell store={store} month={m} max={max} onTip={onTip} />
            <span className="st-month" title={fmtMonthLabel(m.ym)}>{shortMonth(m.ym)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

export function StoreTrendsPanel({ tenantId, storeId, productCode, layout = 'rows', peekStore = null, onPick }) {
  const { loading, error, data } = useStoreTrends({ tenantId, storeId, productCode });
  const [tip, setTip] = useState(null);
  useEffect(() => setTip(null), [data]);
  const stores = data?.stores || [];
  const months = data?.months || [];
  const max = allStoresMax(stores);
  let body;
  if (productCode == null) body = <div className="ow-empty">Select a product.</div>;
  else if (!tenantId || !storeId) body = <div className="ow-empty">This store is not linked to the platform.</div>;
  else if (error) body = <div className="ow-empty">{error}</div>;
  else if (!stores.length) body = <div className="ow-empty">{loading ? 'Loading…' : 'No store data.'}</div>;
  else if (layout === 'cards') {
    body = <div className="st-cards">{stores.map((s) => <StoreCard key={s.store_id} store={s} max={max} peeked={peekStore === s.store_code} onPick={onPick} onTip={setTip} />)}</div>;
  } else {
    body = (
      <div className="st-table">
        <div className="st-row st-head">
          <div className="st-store">Store</div>
          {months.map((ym) => <div key={ym} className="st-month"><span className="st-m-long">{fmtMonthLabel(ym)}</span><span className="st-m-short">{shortMonth(ym)}</span></div>)}
        </div>
        {stores.map((s) => <StoreRow key={s.store_id} store={s} max={max} peeked={peekStore === s.store_code} onPick={onPick} onTip={setTip} />)}
      </div>
    );
  }
  return (
    <section className={`ow-panel ow-panel--stores st-layout-${layout}`} data-peek-zone="">
      <div className="ow-panel-title">
        All Stores<span className="ow-panel-subtitle">Last {months.length || 4} months per store</span>
        {loading && <span className="ow-intel-loading">…</span>}
        <span className="st-legend">{SERIES.map((s) => <span key={s.key}><i className={`ow-chart-dot ow-chart-dot--${s.cls}`} />{s.label}</span>)}</span>
      </div>
      <div className="ow-panel-scroll">{body}</div>
      {tip && <StoreMonthTip tip={tip} />}
    </section>
  );
}
