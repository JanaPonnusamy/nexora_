import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { legacyPurchaseDetails, legacySalesDetails, legacyMonthlyStats } from '../../services/legacyOrderService.js';
import { TrendBars, TrendTip, fmtMonthLabel as fmtOwMonthLabel, trendMax } from './trendChart.jsx';
import { asArray, fmtOwDate, fmtOwMoney, fmtOwPct, fmtOwQty, fmtOwSigned, owLandingPct } from './OwFormatters.js';
import { DETAIL_GET, detailFetch, dropPrefetch, isSkipped, promote } from './detailQueue.js';

// Ported verbatim from desktop/supplier-stock-client/src/OwIntelligencePanel.jsx
// (owner instruction: copy logic/components unchanged, only adapt the API
// plumbing and the theme). The only change from the source: `api.legacy*(…,
// session)` calls became direct service imports with `session` dropped.

const owIntelCache = new Map();
// Kept for the whole order: useDetailChanges (detailPreload.js) drops a product
// as soon as its figures move. The time is only a safety net.
const OW_INTEL_TTL_MS = 4 * 60 * 60 * 1000;
function owIntelCacheGet(key) {
  const hit = owIntelCache.get(key);
  if (!hit) return null;
  if (Date.now() - hit.at > OW_INTEL_TTL_MS) { owIntelCache.delete(key); return null; }
  return hit.promise;
}
function owIntelCacheSet(key, promise) {
  owIntelCache.set(key, { promise, at: Date.now() });
  if (owIntelCache.size > 5000) owIntelCache.delete(owIntelCache.keys().next().value);
  promise.then((data) => {
    if (data && !data.failed && owIntelCache.get(key)?.promise === promise) owIntelReady.set(key, data);
  }, () => {});
}
// Answers already in hand, read synchronously: a preloaded row renders its
// figures on the first frame instead of flashing "Loading…" (detailPreload.js).
const owIntelReady = new Map();
function owIntelReadyGet(key) {
  return owIntelCacheGet(key) ? owIntelReady.get(key) || null : (owIntelReady.delete(key), null);
}

// Drop cached details for some products (codes = Set of canonical product
// codes) or, codes = null, every product of the store (useDetailChanges).
export function forgetOrderIntelligence(store, codes) {
  const prefix = `${store}|`;
  for (const key of [...owIntelCache.keys()]) {
    if (!key.startsWith(prefix)) continue;
    const code = String(key.split('|')[2] ?? '').replace(/\.0$/, '');
    if (!codes || codes.has(code)) { owIntelCache.delete(key); owIntelReady.delete(key); }
  }
}

/** Preloaded Purchase / Sales / Trend for a row (detailPreload.js). Same key as OrderIntelligence. */
export function seedOrderIntelligence(store, mode, months, code, { purchase, sales, monthly }) {
  owIntelCacheSet(`${store}|${mode}|${code}${months ? `|m${months}` : ''}`,
    Promise.resolve({ purchase: asArray(purchase), sales: asArray(sales), monthly: asArray(monthly), failed: false }));
}

function owLatestByDate(rows, field) {
  if (!Array.isArray(rows) || !rows.length) return null;
  return rows.reduce((best, row) => {
    const stamp = Date.parse(row?.[field] || '');
    const bestStamp = Date.parse(best?.[field] || '');
    if (Number.isFinite(stamp) && (!Number.isFinite(bestStamp) || stamp > bestStamp)) return row;
    return best;
  });
}

function owMoneyOrNull(value) {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

export function OrderIntelligence({ store, productCode, visibleCodes, product, mode, onError, sections = ['trend', 'purchase', 'sales'], onPurchaseSelect, onSalesSelect, onLatest, trendFit, exactRow = false, liveStock = null }) {
  const [purchase, setPurchase] = useState([]);
  const [sales, setSales] = useState([]);
  const [monthly, setMonthly] = useState([]);
  const [trendShown, setTrendShown] = useState(0);
  const trendMonths = trendFit?.fetch;
  const intelKey = (code) => `${store}|${mode}|${code}${trendMonths ? `|m${trendMonths}` : ''}`;
  const [loading, setLoading] = useState(false);

  const [settledCode, setSettledCode] = useState(productCode);
  useEffect(() => {
    if (productCode === settledCode) return undefined;
    const t = setTimeout(() => setSettledCode(productCode), 120);
    return () => clearTimeout(t);
  }, [productCode, settledCode]);

  // priority 'now' = the selected row; 'later' = neighbour prefetch, which
  // waits behind it and is dropped when the cursor moves on (detailQueue.js).
  const fetchDetails = useCallback((code, priority = 'now', rank = 1) => {
    if (!store || code == null) return Promise.resolve({ purchase: [], sales: [], monthly: [] });
    const key = intelKey(code);
    const hit = owIntelCacheGet(key);
    if (hit) {
      if (priority === 'now') ['p', 's', 'm'].forEach((part) => promote(`${key}|${part}`));
      return hit;
    }
    const one = (part, call) => detailFetch(`${key}|${part}`, () => call(DETAIL_GET), priority, rank)
      .catch((e) => { if (isSkipped(e)) throw e; return exactRow ? null : []; });
    const p = Promise.all([
      one('p', (o) => legacyPurchaseDetails(store, code, mode, o)),
      one('s', (o) => legacySalesDetails(store, code, mode, o)),
      one('m', (o) => legacyMonthlyStats(store, code, mode, trendMonths, o)),
    ]).then(([pp, ss, mm]) => {
      // Procurement (exactRow): a call that failed (HO unreachable) is not
      // cached as "no history" -- the next visit to the row asks again.
      if (pp === null || ss === null || mm === null) owIntelCache.delete(key);
      return { purchase: asArray(pp), sales: asArray(ss), monthly: asArray(mm), failed: pp === null && ss === null && mm === null };
    })
      .catch((e) => {
        owIntelCache.delete(key);
        if (isSkipped(e)) throw e;
        return { purchase: [], sales: [], monthly: [] };
      });
    owIntelCacheSet(key, p);
    return p;
  }, [store, mode, exactRow]);

  const [pricedCode, setPricedCode] = useState(null);
  const [failed, setFailed] = useState(false);
  const onLatestRef = useRef(onLatest);
  onLatestRef.current = onLatest;

  useEffect(() => {
    if (!store || settledCode == null) { setPurchase([]); setSales([]); setMonthly([]); setPricedCode(null); return undefined; }
    let cancelled = false;
    setPricedCode(null);
    const cached = Boolean(owIntelCacheGet(intelKey(settledCode)));
    if (!cached) setLoading(true);
    dropPrefetch();
    fetchDetails(settledCode)
      // A prefetch of this row dropped a moment ago: ask for it now instead.
      .catch((e) => (isSkipped(e) ? fetchDetails(settledCode) : Promise.reject(e)))
      .then((data) => {
        if (cancelled) return;
        setPurchase(data.purchase);
        setSales(data.sales);
        setMonthly(data.monthly);
        setFailed(Boolean(data.failed));
        setPricedCode(settledCode);
      })
      .catch((e) => { if (!cancelled) onError?.(e.message); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [store, settledCode, mode, fetchDetails]);

  // Neighbours are prefetched only once this row is on screen, one call at a
  // time, so they never hold up the row the operator is looking at.
  useEffect(() => {
    if (!store || settledCode == null || !visibleCodes?.length) return;
    if (pricedCode == null || String(pricedCode) !== String(settledCode)) return;
    const idx = visibleCodes.indexOf(settledCode);
    if (idx < 0) return;
    const near = [[visibleCodes[idx + 1], 1], [visibleCodes[idx + 2], 2], [idx > 0 ? visibleCodes[idx - 1] : null, 3]];
    near.forEach(([code, rank]) => { if (code != null) fetchDetails(code, 'later', rank).catch(() => {}); });
  }, [store, settledCode, pricedCode, mode, visibleCodes, fetchDetails]);

  useEffect(() => {
    const publish = onLatestRef.current;
    if (!publish || pricedCode == null || String(pricedCode) !== String(settledCode)) return;
    const latest = owLatestByDate(purchase, 'GRNDate');
    const sale = owLatestByDate(sales, 'Bill_Time');
    publish({
      code: pricedCode,
      cost: latest ? owMoneyOrNull(latest.ItemCost) : null,
      ptr: latest ? owMoneyOrNull(latest.PTR) : null,
      purchaseMrp: latest ? owMoneyOrNull(latest.MRP) : null,
      discount: latest && latest.DIS != null && latest.DIS !== '' ? latest.DIS : null,
      supplier: latest?.SupplierName || null,
      grnDate: latest?.GRNDate || null,
      freeQty: latest ? owMoneyOrNull(latest.FreeQty) : null,
      receivedQty: latest ? owMoneyOrNull(latest.RStock) : null,
      lastSaleDate: sale?.Bill_Time || null,
    });
  }, [purchase, sales, pricedCode, settledCode]);

  const empty = productCode == null;
  // Procurement (exactRow): show Purchase / Sales / Trend only once they
  // belong to the highlighted row. Until then the panels say Loading, never
  // the previous row's figures (a slow HO link used to hold them for rows).
  const ready = exactRow && !empty && String(pricedCode) !== String(productCode) ? owIntelReadyGet(intelKey(productCode)) : null;
  const stale = exactRow && !empty && !ready && (pricedCode == null || String(pricedCode) !== String(productCode));
  const loadFailed = exactRow && !stale && !ready && failed;
  const purchaseRows = ready ? ready.purchase : stale ? [] : purchase;
  const salesRows = ready ? ready.sales : stale ? [] : sales;
  const monthlySrc = ready ? ready.monthly : monthly;
  // The current month's ProductTrans.StockInHand is a rollup that lags the live
  // stock the grid shows, so the newest bar uses the grid's own stock.
  const monthlyRows = useMemo(() => {
    if (stale) return [];
    const live = liveStock == null || liveStock === '' ? NaN : Number(liveStock);
    if (!Number.isFinite(live) || !monthlySrc.length) return monthlySrc;
    const now = new Date();
    const ym = `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, '0')}`;
    const last = monthlySrc[monthlySrc.length - 1];
    return last.month === ym ? [...monthlySrc.slice(0, -1), { ...last, stock: live }] : monthlySrc;
  }, [stale, monthlySrc, liveStock]);
  const busy = (loading && !ready) || stale;
  const emptyText = (none) => (empty ? 'Select a product.' : busy ? 'Loading…' : loadFailed ? 'Could not load — HO not reachable. Move away and back to retry.' : none);

  const sectionMap = {
    trend: (
      <section className="ow-panel ow-panel--chart" key="trend">
        <div className="ow-panel-title">
          Monthly Trend<span className="ow-panel-subtitle">Stock movement — last {(trendFit ? trendShown : monthlyRows.length) || 4} months</span>
          {busy && <span className="ow-intel-loading">…</span>}
        </div>
        <div className="ow-panel-body">
          {empty ? <div className="ow-empty">Select a product.</div> : <OwTrendChart rows={monthlyRows} loading={busy} fit={trendFit} onShown={setTrendShown} />}
        </div>
      </section>
    ),
    purchase: (
      <section className="ow-panel ow-panel--purchase" key="purchase">
        <div className="ow-panel-title">Purchase / GRN</div>
        <div className="ow-panel-scroll">
          <table className="ow-intel-table">
            <thead><tr><th className="ow-num">Stock</th><th className="ow-num">Free</th><th className="ow-num ow-grp">Dis%</th><th className="ow-num">Land%</th><th className="ow-num ow-grp ow-col-cost">Cost</th><th className="ow-num ow-col-ptr">PTR</th><th className="ow-num ow-col-mrp">MRP</th><th className="ow-grp">GRN Date</th><th className="ow-intel-grow">Supplier</th></tr></thead>
            <tbody>
              {purchaseRows.map((row, i) => (
                <tr key={i} className={`ow-intel-clickable${Number(row.FreeQty) > 0 ? ' ow-freerow' : ''}`} title="Click to see the whole purchase invoice" onClick={() => onPurchaseSelect?.(row)}>
                  <td className="ow-num">{fmtOwQty(row.RStock)}</td>
                  <td className="ow-num ow-col-free">{fmtOwQty(row.FreeQty)}</td>
                  <td className="ow-num ow-grp">{fmtOwPct(row.DIS)}</td>
                  <td className="ow-num">{fmtOwPct(owLandingPct(row.PTR, row.ItemCost))}</td>
                  <td className="ow-num ow-grp ow-col-cost">{fmtOwMoney(row.ItemCost)}</td>
                  <td className="ow-num ow-col-ptr">{fmtOwMoney(row.PTR)}</td>
                  <td className="ow-num ow-col-mrp">{fmtOwMoney(row.MRP)}</td>
                  <td className="ow-grp">{fmtOwDate(row.GRNDate)}</td>
                  <td className="ow-intel-grow">{row.SupplierName ?? '—'}</td>
                </tr>
              ))}
              {!purchaseRows.length && <tr><td colSpan={9} className="ow-empty">{emptyText('No purchase history.')}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    ),
    sales: (
      <section className="ow-panel ow-panel--sales" key="sales">
        <div className="ow-panel-title">Bill / Sales</div>
        <div className="ow-panel-scroll">
          <table className="ow-intel-table">
            <thead><tr><th className="ow-num">Qty</th><th>Bill Time</th><th className="ow-intel-cust">Salesman</th><th className="ow-intel-cust">Customer</th><th className="ow-num">Dis%</th><th className="ow-num">MRP</th></tr></thead>
            <tbody>
              {salesRows.map((row, i) => (
                <tr key={i} className="ow-intel-clickable" title="Click to see the whole sales bill" onClick={() => onSalesSelect?.(row)}>
                  <td className="ow-num">{fmtOwQty(row.TotalQuantity)}</td>
                  <td>{fmtOwDate(row.Bill_Time)}</td>
                  <td className="ow-intel-cust" title={row.Salesmanname}>{row.Salesmanname ?? '—'}</td>
                  <td className="ow-intel-cust" title={row.CUSTOMERNAME}>{row.CUSTOMERNAME ?? '—'}</td>
                  <td className="ow-num">{fmtOwPct(row.dis)}</td>
                  <td className="ow-num">{fmtOwMoney(row.mrp)}</td>
                </tr>
              ))}
              {!salesRows.length && <tr><td colSpan={6} className="ow-empty">{emptyText('No sales history.')}</td></tr>}
            </tbody>
          </table>
        </div>
      </section>
    ),
  };
  return <>{sections.map((key) => sectionMap[key])}</>;
}

const OW_TREND_SERIES = [
  { key: 'total_in', label: 'In', cls: 'in' },
  { key: 'total_out', label: 'Out', cls: 'out' },
  { key: 'stock', label: 'Stock', cls: 'stock' },
];

const OW_TREND_GROUP_PX = 76;

function OwTrendChart({ rows: allRows, loading, fit, onShown }) {
  const [hover, setHover] = useState(null);
  const [width, setWidth] = useState(0);
  const rootRef = useRef(null);
  const hasRows = allRows.length > 0;
  useLayoutEffect(() => {
    const el = rootRef.current;
    if (!fit || !el) return undefined;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    setWidth(el.clientWidth);
    return () => ro.disconnect();
  }, [fit, hasRows]);
  const count = fit ? Math.max(fit.min, Math.min(fit.max, Math.floor((width - 10) / OW_TREND_GROUP_PX))) : allRows.length;
  const rows = fit ? allRows.slice(-count) : allRows;
  useEffect(() => { onShown?.(rows.length); }, [rows.length, onShown]);
  if (!rows.length) return <div className="ow-empty">{loading ? 'Loading…' : 'No monthly statistics.'}</div>;

  const maxLevel = trendMax(rows, OW_TREND_SERIES);
  const maxAdj = Math.max(1, ...rows.map((r) => Math.abs(Number(r.adjustment) || 0)));

  const showTip = (e, row) => setHover({ row, rect: e.currentTarget.getBoundingClientRect() });
  const hideTip = () => setHover(null);

  return (
    <div className="ow-chart" ref={rootRef}>
      <div className="ow-chart-plot">
        {rows.map((row, i) => {
          const adj = Number(row.adjustment) || 0;
          const adjPct = adj === 0 ? 0 : Math.min(100, (Math.abs(adj) / maxAdj) * 100);
          return (
            <div
              className="ow-chart-group"
              key={`${row.month}-${i}`}
              onMouseEnter={(e) => showTip(e, row)}
              onMouseLeave={hideTip}
              onFocus={(e) => showTip(e, row)}
              onBlur={hideTip}
              tabIndex={0}
            >
              <TrendBars series={OW_TREND_SERIES} row={row} max={maxLevel} fmt={fmtOwQty} />
              <div className="ow-chart-adjlane">
                <div className="ow-chart-adjtrack-pos">
                  {adj > 0 && (
                    <div className="ow-chart-adjbar is-pos" style={{ height: `${adjPct}%` }}>
                      <span className="ow-chart-adjval">{fmtOwSigned(adj)}</span>
                    </div>
                  )}
                </div>
                <div className="ow-chart-adjtrack-base" />
                <div className="ow-chart-adjtrack-neg">
                  {adj < 0 && (
                    <div className="ow-chart-adjbar is-neg" style={{ height: `${adjPct}%` }}>
                      <span className="ow-chart-adjval">{fmtOwSigned(adj)}</span>
                    </div>
                  )}
                  {adj === 0 && (
                    <div className="ow-chart-adjbar is-zero">
                      <span className="ow-chart-adjval">0</span>
                    </div>
                  )}
                </div>
              </div>
              <div className="ow-chart-month">{fmtOwMonthLabel(row.month)}</div>
            </div>
          );
        })}
      </div>
      <div className="ow-chart-legend">
        <span><i className="ow-chart-dot ow-chart-dot--in" />In</span>
        <span><i className="ow-chart-dot ow-chart-dot--out" />Out</span>
        <span><i className="ow-chart-dot ow-chart-dot--stock" />Stock</span>
        <span><i className="ow-chart-dot ow-chart-dot--adj" />Adjustment</span>
      </div>
      {hover && <OwChartTooltip row={hover.row} anchorRect={hover.rect} />}
    </div>
  );
}

function OwChartTooltip({ row, anchorRect }) {
  return (
    <TrendTip anchorRect={anchorRect}>
      <div className="ow-chart-tip-month">{fmtOwMonthLabel(row.month)}</div>
      <div className="ow-chart-tip-section ow-chart-tip-section--in">
        <div className="ow-chart-tip-head">IN</div>
        <div className="ow-chart-tip-row"><span>Purchase</span><b>{fmtOwQty(row.gross_purchase)}</b></div>
        <div className="ow-chart-tip-row"><span>Transfer In</span><b>{fmtOwQty(row.transfer_in)}</b></div>
        <div className="ow-chart-tip-row"><span>Sales Return</span><b>{fmtOwQty(row.sales_return)}</b></div>
        <div className="ow-chart-tip-row ow-chart-tip-total"><span>Total IN</span><b>{fmtOwQty(row.total_in)}</b></div>
      </div>
      <div className="ow-chart-tip-section ow-chart-tip-section--out">
        <div className="ow-chart-tip-head">OUT</div>
        <div className="ow-chart-tip-row"><span>Sales</span><b>{fmtOwQty(row.gross_sales)}</b></div>
        <div className="ow-chart-tip-row"><span>Transfer Out</span><b>{fmtOwQty(row.transfer_out)}</b></div>
        <div className="ow-chart-tip-row"><span>Purchase Return</span><b>{fmtOwQty(row.purchase_return)}</b></div>
        <div className="ow-chart-tip-row ow-chart-tip-total"><span>Total OUT</span><b>{fmtOwQty(row.total_out)}</b></div>
      </div>
      <div className="ow-chart-tip-section ow-chart-tip-section--stock">
        <div className="ow-chart-tip-head">STOCK</div>
        <div className="ow-chart-tip-row ow-chart-tip-single"><b>{fmtOwQty(row.stock)}</b></div>
      </div>
      <div className="ow-chart-tip-section ow-chart-tip-section--adj">
        <div className="ow-chart-tip-head">ADJUSTMENT</div>
        <div className="ow-chart-tip-row ow-chart-tip-single"><b>{fmtOwSigned(row.adjustment)}</b></div>
        <div className="ow-chart-tip-note">includes expiry returns</div>
      </div>
    </TrendTip>
  );
}
