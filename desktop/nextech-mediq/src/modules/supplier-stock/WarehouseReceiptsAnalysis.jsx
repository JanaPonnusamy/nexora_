// RG (warehouse-purchase supplier) product detail — the stock client's
// Supplier Stock Analysis layout: an info bar, then ONE ROW PER STORE with
// product/stock, a 4-month trend chart, batches, purchase history and billing
// history. Data = /supplier-stock-analysis/products/{code}/dashboard (all
// stores, mapped), plus the warehouse "sent" figures from the RG analysis row.
import React, { useEffect, useId, useMemo, useRef, useState } from 'react';
import { createPortal } from 'react-dom';
import { apiGet } from '../../api/client.js';

const TIMEOUT = 240000;
const DETAIL_CACHE = new Map(); // key -> { d, at } or { p } while loading
const DETAIL_TTL_MS = 30 * 60 * 1000;
// Supplier names, product names and money each keep one colour, so a row
// reads as columns instead of a paragraph (owner 2026-12-22).
const SUP_INK = 'var(--sa-sup)';
const PROD_INK = 'var(--sa-prod)';
const COST_INK = 'var(--sa-text)';
// Colours follow the MediQ theme (owner 2026-12-22: on Mint Light the white
// text was unreadable): light values by default, dark ones under
// data-bs-theme="dark" (ThemeContext sets it on <html>).
export const SA_THEME_CSS = `
:root {
  --sa-panel: var(--nx-surface-raised, #ffffff); --sa-text: var(--nx-text, #0f172a); --sa-muted: var(--nx-text-soft, #475569);
  --sa-th: var(--nx-table-header, #e2e8f0); --sa-rule: var(--nx-rule, #cbd5e1); --sa-chip: var(--nx-surface-sunk, #e0f2fe);
  --sa-stripe: rgba(15, 23, 42, 0.05); --sa-grid: rgba(15, 23, 42, 0.12);
  --sa-sup: #b45309; --sa-prod: #0369a1; --sa-good: #15803d; --sa-bad: #b91c1c; --sa-mid: #c2410c;
  --sa-bar-p: #1d4ed8; --sa-bar-s: #15803d; --sa-bar-k: #b91c1c;
  --sa-qty: #15803d; --sa-total: #b45309; --sa-rate: #0369a1; --sa-mrp: #7e22ce; --sa-supplier: #a16207; --sa-stock: #0f766e;
}
[data-bs-theme="dark"] {
  --sa-panel: #0f2a3a; --sa-text: #e6f1f5; --sa-muted: #cbd5e1; --sa-th: #12384d; --sa-rule: #1e5570; --sa-chip: #164e63;
  --sa-stripe: rgba(255, 255, 255, 0.045); --sa-grid: rgba(255, 255, 255, 0.09);
  --sa-sup: #fbbf24; --sa-prod: #7dd3fc; --sa-good: #4ade80; --sa-bad: #f87171; --sa-mid: #fb923c;
  --sa-bar-p: #93c5fd; --sa-bar-s: #86efac; --sa-bar-k: #fca5a5;
  --sa-qty: #4ade80; --sa-total: #fbbf24; --sa-rate: #38bdf8; --sa-mrp: #c084fc; --sa-supplier: #facc15; --sa-stock: #2dd4bf;
}`;

// One product's all-store detail, cached for DETAIL_TTL_MS and shared by
// every caller: Stock Analysis prefetches its whole Excel list through this,
// so picking a row is instant.
export function loadProductDetail(tenantId, storeId, productCode, months = 4) {
  const key = `${tenantId}:${storeId}:${productCode}:${months}`;
  const hit = DETAIL_CACHE.get(key);
  if (hit?.p) return hit.p;
  if (hit && Date.now() - hit.at < DETAIL_TTL_MS) return Promise.resolve(hit.d);
  const p = apiGet(`/api/supplier-purchase-analysis/product-detail?tenant_id=${tenantId}&store_id=${storeId}&product_code=${productCode}&months=${months}`, { timeoutMs: TIMEOUT })
    .then((d) => { DETAIL_CACHE.set(key, { d, at: Date.now() }); return d; })
    .catch((e) => { DETAIL_CACHE.delete(key); throw e; });
  DETAIL_CACHE.set(key, { p });
  return p;
}

export function productDetailCached(tenantId, storeId, productCode, months = 4) {
  const hit = DETAIL_CACHE.get(`${tenantId}:${storeId}:${productCode}:${months}`);
  return Boolean(hit && !hit.p && Date.now() - hit.at < DETAIL_TTL_MS);
}
const MATCH_LABEL = { mapped: 'Mapped', name: 'Same name', fuzzy: 'Similar name' };
const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 1 });
const n = (v) => (v === null || v === undefined || v === '' ? '-' : inr.format(Number(v)));
const dmy = (v) => {
  if (!v) return '-';
  const [y, m, d] = String(v).slice(0, 10).split('-');
  return `${d}/${m}/${y.slice(2)}`;
};
const mon = (v) => {
  if (!v) return '-';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? '-' : `${d.toLocaleString('en-US', { month: 'short' })}-${String(d.getFullYear()).slice(-2)}`;
};
// Landed cost of one purchase line: rate less product discount, spread over
// the free quantity. The figure compared across stores and suppliers.
const netCost = (p) => {
  const q = Number(p.qty) || 0;
  const r = Number(p.ptr) || 0;
  if (!q || !r) return null;
  return (r * (1 - (Number(p.discount) || 0) / 100) * q) / (q + (Number(p.free) || 0));
};
// The words every store name starts with ("NATHAN MEDICALS"): a supplier
// named so is the chain's own warehouse or branch, not a rate to compare.
function internalPrefix(stores) {
  const words = (stores || []).map((s) => String(s.store_name || '').toUpperCase().split(/\s+/).filter(Boolean)).filter((w) => w.length);
  if (!words.length) return '';
  const common = [];
  for (let i = 0; i < Math.min(...words.map((w) => w.length)); i += 1) {
    if (new Set(words.map((w) => w[i])).size !== 1) break;
    common.push(words[0][i]);
  }
  return common.join(' ');
}
// At least half of a supplier's name, never under 12 characters.
const supShort = (name) => {
  const s = String(name || '').trim();
  return s.slice(0, Math.max(18, Math.ceil(s.length * 0.6)));
};
const money = (v) => (v === null || v === undefined ? '-' : Number(v).toFixed(2));
const ageDays = (v) => {
  if (!v) return null;
  const t = new Date(v).getTime();
  return Number.isNaN(t) ? null : Math.max(0, Math.round((Date.now() - t) / 86400000));
};

// Store | product | trend | purchase | billing | batches (batches last, owner
// 2026-12-22). With billing and batches hidden (Stock Analysis default) the
// sales trend takes their space.
const gridOf = (show) => ['26px', 'minmax(170px,0.9fr)',
  show.bills || show.batches ? 'minmax(150px,0.7fr)' : 'minmax(330px,2fr)',
  show.bills || show.batches ? 'minmax(430px,1.9fr)' : 'minmax(400px,1.7fr)',
  show.bills ? 'minmax(210px,1fr)' : null,
  show.batches ? 'minmax(165px,0.7fr)' : null].filter(Boolean).join(' ');
const SHOW_KEY = 'mediq.storeDetail.show';
const ALL_SECTIONS = { bills: true, batches: true };
function savedShow() {
  try { return { bills: false, batches: false, ...JSON.parse(localStorage.getItem(SHOW_KEY) || '{}') }; } catch { return { bills: false, batches: false }; }
}
const SECTION = {
  product: '#334155', trend: '#334155', batches: '#a16207', purchase: '#0e7490', billing: '#b91c1c',
};
const STORE_COLORS = ['#3b82f6', '#22c55e', '#f59e0b', '#a855f7', '#06b6d4', '#ef4444'];

const panel = { background: 'var(--sa-panel)', color: 'var(--sa-text)', borderRadius: 8, fontSize: 11, border: '1px solid var(--sa-rule)' };
const cellTable = { width: '100%', borderCollapse: 'collapse', fontVariantNumeric: 'tabular-nums' };
const th = { fontSize: 10, textAlign: 'right', color: 'var(--sa-text)', background: 'var(--sa-th)', padding: '2px 4px', fontWeight: 700, textTransform: 'uppercase', position: 'static', cursor: 'default', borderBottom: '1px solid var(--sa-rule)' };
const td = { textAlign: 'right', padding: '2px 4px', whiteSpace: 'nowrap' };

function lastMonths(count = 4) {
  const out = [];
  const d = new Date();
  for (let i = count - 1; i >= 0; i -= 1) {
    const x = new Date(d.getFullYear(), d.getMonth() - i, 1);
    out.push(`${x.getFullYear()}-${String(x.getMonth() + 1).padStart(2, '0')}`);
  }
  return out;
}

// fit: fill the cell's height exactly (Stock Analysis store rows), so the
// month names at the bottom are never cut off.
function Trend({ rows, count = 4, wide = false, fit = false }) {
  // The monthly roll-up has no row for a month with no movement: show every
  // one of the last 4 months, carrying the previous month's stock forward.
  const sorted = [...rows].sort((a, b) => String(a.month).localeCompare(String(b.month)));
  let carry = 0;
  const months = lastMonths(count);
  sorted.filter((r) => r.month < months[0]).forEach((r) => { carry = Number(r.stock) || 0; });
  const filled = months.map((m) => {
    const hit = sorted.find((r) => r.month === m);
    if (hit) { carry = Number(hit.stock) || 0; return hit; }
    return { month: m, stock: carry, purchase_qty: 0, transfer_in_qty: 0, sale_qty: 0, transfer_out_qty: 0 };
  });
  rows = filled;
  const bars = (r) => [
    { v: (r.purchase_qty || 0) + (r.transfer_in_qty || 0), c: '#3b82f6', hi: '#93c5fd', k: 'p', t: 'Purchase' },
    { v: (r.sale_qty || 0) + (r.transfer_out_qty || 0), c: '#16a34a', hi: '#86efac', k: 's', t: 'Sale + transfer out' },
    { v: r.stock || 0, c: '#dc2626', hi: '#fca5a5', k: 'k', t: 'Stock' },
  ];
  const data = months.map((m) => ({ m, b: bars(rows.find((r) => r.month === m) || {}) }));
  const max = Math.max(1, ...data.flatMap((d) => d.b.map((x) => x.v)));
  // Glossy bars (owner 2026-12-22: "more modern, shine"): a light-to-deep
  // gradient, a soft glow, rounded tops, faint guide lines and month names.
  const uid = useId().replace(/:/g, '');
  // Drawn at the box's real pixel size (owner 2026-12-22: values were not
  // clear -- a fixed viewBox shrank 8-unit text to ~5px), so text is 10px.
  const boxRef = useRef(null);
  const [box, setBox] = useState({ w: wide ? 520 : 250, h: 108 });
  useEffect(() => {
    const el = boxRef.current;
    if (!el || typeof ResizeObserver === 'undefined') return undefined;
    const ro = new ResizeObserver(([e]) => {
      const w = Math.round(e.contentRect.width);
      const h = Math.round(e.contentRect.height);
      if (w > 40 && h > 40) setBox((b) => (b.w === w && b.h === h ? b : { w, h }));
    });
    ro.observe(el);
    return () => ro.disconnect();
  }, []);
  const W = box.w; const H = box.h - 16; const gw = W / data.length;
  const bw = Math.max(6, Math.min(wide ? 30 : 16, (gw - 12) / 3));
  // Values stay readable on a narrow panel too (owner 2026-12-23: "sales trend
  // values not view properly"): smaller text, more headroom, and a label that
  // would sit on its neighbour's is lifted above it.
  const narrow = bw < 13;
  const labels = bw >= 8;
  const fs = narrow ? 9 : 10;
  const top = narrow ? 28 : 16;
  const monthName = (m) => {
    const [y, mm] = String(m).split('-');
    return `${new Date(Number(y), Number(mm) - 1, 1).toLocaleString('en-US', { month: 'short' })} ${String(y).slice(2)}`;
  };
  return (
    <div ref={boxRef} style={{ width: '100%', height: wide || fit ? '100%' : 108, minHeight: fit ? 0 : 90, overflow: 'hidden' }}>
    <svg width={W} height={H + 16} viewBox={`0 0 ${W} ${H + 16}`} role="img" aria-label={`${count}-month stock, purchase and sale`} style={{ display: 'block' }}>
      <defs>
        {data[0]?.b.map((x) => (
          <linearGradient key={x.k} id={`${uid}${x.k}`} x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor={x.hi} />
            <stop offset="55%" stopColor={x.c} />
            <stop offset="100%" stopColor={x.c} stopOpacity="0.55" />
          </linearGradient>
        ))}
        <filter id={`${uid}glow`} x="-30%" y="-30%" width="160%" height="160%">
          <feGaussianBlur stdDeviation="1.6" result="b" />
          <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
        </filter>
      </defs>
      {[0.25, 0.5, 0.75, 1].map((f) => (
        <line key={f} x1="0" x2={W} y1={H - f * (H - top)} y2={H - f * (H - top)} style={{ stroke: 'var(--sa-grid)' }} strokeDasharray="2 3" />
      ))}
      <line x1="0" x2={W} y1={H} y2={H} style={{ stroke: 'var(--sa-muted)' }} strokeOpacity="0.45" />
      {data.map((d, i) => {
        let prevY = null;
        return (
        <g key={d.m} transform={`translate(${i * gw + (gw - bw * 3) / 2},0)`}>
          {d.b.map((x, j) => {
            const h = Math.max(x.v ? 2 : 0, (x.v / max) * (H - top));
            let ly = H - h - 3;
            if (x.v && prevY !== null && Math.abs(ly - prevY) < fs + 1) ly = Math.min(ly, prevY) - (fs + 1);
            ly = Math.max(fs, ly);
            if (x.v) prevY = ly;
            return (
              <g key={x.t}>
                <rect x={j * bw + 0.5} y={H - h} width={bw - 2} height={h} rx={Math.min(3, (bw - 2) / 2)}
                  fill={`url(#${uid}${x.k})`} filter={`url(#${uid}glow)`}>
                  <title>{`${monthName(d.m)} ${x.t}: ${n(x.v)}`}</title>
                </rect>
                {x.v && labels ? <text x={j * bw + bw / 2} y={ly} fontSize={fs} fontWeight="700" textAnchor="middle"
                  style={{ fill: `var(--sa-bar-${x.k})`, stroke: 'var(--sa-panel)' }} strokeWidth="2.5" paintOrder="stroke">{n(x.v)}</text> : null}
              </g>
            );
          })}
          <text x={(bw * 3) / 2} y={H + 12} fontSize="10" fontWeight="600" textAnchor="middle" style={{ fill: 'var(--sa-muted)' }}>{monthName(d.m)}</text>
        </g>
        );
      })}
    </svg>
    </div>
  );
}

function Tbl({ head, rows, empty }) {
  if (!rows.length) return <div style={{ opacity: 0.6, padding: 8 }}>{empty}</div>;
  return (
    <table style={cellTable}>
      <thead><tr>{head.map((h) => <th key={h} style={th}>{h}</th>)}</tr></thead>
      <tbody>{rows.map((r, i) => <tr key={i} style={{ background: i % 2 ? 'var(--sa-stripe)' : undefined }}>{r.map((c, j) => <td key={j} style={td}>{c}</td>)}</tr>)}</tbody>
    </table>
  );
}

function StoreRow({ store, color, sent, dash, rows = 6, best, fill = false, show = ALL_SECTIONS, months = 4 }) {
  const by = (list) => (list || []).filter((r) => r.store_id === store.store_id);
  const mv = by(dash.movement);
  // Only batches that still hold stock; with none, just the most recent batch.
  const allBatches = by(dash.batches);
  const inStock = allBatches.filter((b) => Number(b.stock) > 0).sort((a, b) => String(a.expirydate).localeCompare(String(b.expirydate)));
  const lastBatch = [...allBatches].sort((a, b) => String(b.grndate).localeCompare(String(a.grndate)))[0];
  const batches = (inStock.length ? inStock : (lastBatch ? [lastBatch] : [])).slice(0, rows);
  // The latest month's stock bar is the live stock, so chart and batches agree.
  const liveMv = (() => {
    const cur = new Date().toISOString().slice(0, 7);
    const live = Number(store.total_stock) || 0;
    if (!mv.some((r) => r.month === cur)) return [...mv, { month: cur, stock: live, purchase_qty: 0, transfer_in_qty: 0, sale_qty: 0, transfer_out_qty: 0 }];
    return mv.map((r) => (r.month === cur ? { ...r, stock: live } : r));
  })();
  const purchases = by(dash.purchases).slice(0, rows);
  const sales = by(dash.sales).slice(0, rows);
  const lastBuy = by(dash.purchases).find((p) => netCost(p) !== null);
  const lastCost = lastBuy ? netCost(lastBuy) : undefined;
  // Against the best cost of every store (owner 2026-12-22): lowest green,
  // up to 2% dearer orange, more red -- the cost and its supplier alike.
  const costInk = (c) => {
    if (c === null || c === undefined || !best) return undefined;
    const over = (c - best.cost) / best.cost;
    return over <= 0.005 ? 'var(--sa-good)' : over > 0.02 ? 'var(--sa-bad)' : 'var(--sa-mid)';
  };
  const costCell = (c) => {
    if (c === null) return '-';
    const colour = costInk(c);
    return <b style={{ color: colour || COST_INK }} title={best ? `Best ${money(best.cost)} at ${best.store} (${best.supplier})` : undefined}>{money(c)}</b>;
  };
  const unit = store.unit_description || (store.sale_unit ? `${store.sale_unit}` : '-');
  return (
    <div style={{ ...panel, display: 'grid', gridTemplateColumns: gridOf(show), borderLeft: `3px solid ${color}`, marginBottom: fill ? 0 : 6, minHeight: fill ? 0 : 112, ...(fill ? { flex: '1 1 0', minHeight: 0, overflow: 'hidden', gridTemplateRows: 'minmax(0, 1fr)' } : null) }}>
      <div style={{ writingMode: 'vertical-rl', textOrientation: 'upright', letterSpacing: 2, fontWeight: 700, color, textAlign: 'center', padding: '4px 0' }}>
        {store.store_code}
      </div>
      <div style={{ padding: 6 }}>
        <div style={{ background: 'var(--sa-chip)', borderRadius: 4, padding: '4px 8px', display: 'flex', justifyContent: 'space-between', gap: 8 }}>
          <span>
            <span style={{ color: PROD_INK, fontWeight: 700 }}>{store.product_name || <i>not matched here</i>}</span>
            {store.store_match_status === 'fuzzy' ? (
              <b title={`${MATCH_LABEL.fuzzy}: matched by name similarity (not in Product Mapping) -- check it is the same product`}
                style={{ marginLeft: 6, fontSize: 10, color: 'var(--sa-sup)' }}>≈ fuzzy</b>
            ) : null}
          </span>
          <span style={{ whiteSpace: 'nowrap' }}>{unit} &nbsp; <b style={{ color: 'var(--sa-good)' }}>{n(store.total_stock)}</b></span>
        </div>
        {sent ? <div style={{ marginTop: 6, opacity: 0.85 }}>Sent from NMW <b>{n(sent.sent)}</b> · period sales <b>{n(sent.sales)}</b></div> : null}
        {lastCost !== undefined ? (
          <div style={{ marginTop: 6, lineHeight: 1.5 }}>
            Last cost {costCell(lastCost)}
            {best && lastCost > best.cost * 1.005 ? <span style={{ color: costInk(lastCost) }}> +{(((lastCost - best.cost) / best.cost) * 100).toFixed(1)}% vs {best.store}</span> : null}
            <div><span style={{ color: costInk(lastCost) || SUP_INK, fontWeight: 600 }}>{String(lastBuy.supplier || '').trim()}</span> <span style={{ opacity: 0.75 }}>· {dmy(lastBuy.grndate)}</span></div>
          </div>
        ) : null}
      </div>
      <div style={{ padding: 6, minHeight: 0, ...(fill ? { height: '100%', boxSizing: 'border-box', overflow: 'hidden' } : null) }}>
        <Trend rows={liveMv} count={months} wide={!show.bills && !show.batches} fit={fill} />
      </div>
      <div style={{ padding: 6, ...(fill ? { minHeight: 0, overflow: 'hidden' } : null) }}>
        <Tbl empty="No purchases." head={['Qty', 'Free', 'Dis%', 'Cost', 'PTR', 'GRN Date', 'Supplier']}
          rows={purchases.map((p) => [n(p.qty), n(p.free), n(p.discount), costCell(netCost(p)), money(p.ptr), dmy(p.grndate),
            <span title={String(p.supplier || '').trim()} style={{ display: 'block', textAlign: 'left', color: costInk(netCost(p)) || SUP_INK, fontWeight: 600 }}>{supShort(p.supplier)}</span>])} />
      </div>
      {show.bills ? (
        <div style={{ padding: 6 }}>
          <Tbl empty="No bills." head={['Qty', 'Dis%', 'Date', 'Bill No', 'MRP']}
            rows={sales.map((s) => [n(s.qty), n(s.discount), dmy(s.bill_date), s.bill_no, n(s.mrp)])} />
        </div>
      ) : null}
      {show.batches ? (
        <div style={{ padding: 6 }}>
          <Tbl empty="No batches." head={['Exp', 'Stk', 'MRP', 'P.Age', 'S.Age']}
            rows={batches.map((b) => [mon(b.expirydate), n(b.stock), n(b.mrp), n(ageDays(b.grndate)), n(ageDays(b.lastsaledate))])} />
        </div>
      ) : null}
    </div>
  );
}

// One RG product across every store. `item` is a /supplier-purchase-analysis row.
// compact (Stock Analysis): fewer history lines and no rows for stores the
// product was not matched in, so every store fits on one screen.
// headerTarget: a DOM node outside the panel for the product bar (Stock
// Analysis puts it above the list so the store rows need no scrolling).
export function ProductStoreDetails({ tenantId, item, compact = false, headerTarget = null }) {
  const [dash, setDash] = useState(null);
  // Stock Analysis hides billing and batches by default (owner 2026-12-22);
  // the choice is kept on this PC. Supplier Stock always shows everything.
  const [showState, setShowState] = useState(savedShow);
  const show = compact ? showState : ALL_SECTIONS;
  const months = compact ? 6 : 4;
  const toggle = (k) => setShowState((cur) => {
    const next = { ...cur, [k]: !cur[k] };
    try { localStorage.setItem(SHOW_KEY, JSON.stringify(next)); } catch { /* a convenience only */ }
    return next;
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    let live = true;
    const hit = DETAIL_CACHE.get(`${tenantId}:${item.wh_store_id}:${item.product_code}:${months}`);
    setError('');
    if (hit && !hit.p && Date.now() - hit.at < DETAIL_TTL_MS) { setDash(hit.d); setBusy(false); return undefined; }
    setDash(null);
    setBusy(true);
    loadProductDetail(tenantId, item.wh_store_id, item.product_code, months)
      .then((d) => { if (live) setDash(d); })
      .catch((e) => live && setError(e?.message || 'Could not load product detail'))
      .finally(() => live && setBusy(false));
    return () => { live = false; };
  }, [tenantId, item.product_code, item.wh_store_id, months]);

  const all = dash?.all_store_stock || [];
  const ordered = useMemo(() => [...all].sort((a, b) => (a.store_code === 'NMW' ? -1 : b.store_code === 'NMW' ? 1 : 0)), [all]);
  const shown = compact ? ordered.filter((s) => s.store_match_status !== 'unresolved') : ordered;
  const notMatched = compact ? ordered.filter((s) => s.store_match_status === 'unresolved').map((s) => s.store_code) : [];
  // Lowest landed cost of any purchase in the history shown (owner
  // 2026-12-22: "cross check the purchase history lowest rate"), the chain's
  // own warehouse/branches as supplier left out (their names share a prefix).
  const best = useMemo(() => {
    const own = internalPrefix(all);
    // the same 6 months as Stock Analysis's Hist Low, so the two agree
    const since = new Date(Date.now() - 180 * 86400000).toISOString().slice(0, 10);
    let b = null;
    for (const p of dash?.purchases || []) {
      const sup = String(p.supplier || '').trim();
      if (own && sup.toUpperCase().startsWith(own)) continue;
      if (String(p.grndate || '').slice(0, 10) < since) continue;
      const c = netCost(p);
      if (c !== null && (!b || c < b.cost)) {
        b = { cost: c, store: all.find((s) => s.store_id === p.store_id)?.store_code || p.store_code, supplier: sup, date: p.grndate };
      }
    }
    return b;
  }, [all, dash]);
  const matched = all.filter((s) => s.store_match_status !== 'unresolved' && s.store_code !== 'NMW').length;
  const fuzzy = all.filter((s) => s.store_match_status === 'fuzzy').length;
  const totalStock = all.reduce((t, s) => t + (Number(s.total_stock) || 0), 0);
  const lastGrn = (dash?.purchases || []).map((p) => String(p.grndate || '')).sort().pop();
  const soon = Date.now() + 180 * 86400000;
  const nearExpiry = (dash?.batches || []).filter((b) => b.expirydate && new Date(b.expirydate).getTime() < soon && Number(b.stock) > 0).length;

  const productBar = (
      <div style={{ ...panel, padding: '8px 12px', marginBottom: 6, display: 'flex', gap: 18, flexWrap: 'wrap', alignItems: 'baseline' }}>
        <b style={{ fontSize: 15, color: PROD_INK }}>{item.product}</b>
        <span style={{ opacity: 0.8 }}>Code: {item.product_code}</span>
        <span>Matched across {matched} stores{fuzzy ? <b style={{ color: 'var(--sa-sup)' }}> ({fuzzy} by similar name)</b> : null}</span>
        <span>Stock: <b>{n(totalStock)}</b></span>
        <span>Last purchase: {dmy(lastGrn)}</span>
        <span>Near expiry: {nearExpiry}</span>
        {best ? <span>Lowest bought (6 mo): <b style={{ color: 'var(--sa-good)' }}>{money(best.cost)}</b> at {best.store} · <span style={{ color: SUP_INK }}>{best.supplier}</span> · {dmy(best.date)}</span> : null}
        {notMatched.length ? <span style={{ opacity: 0.7 }}>Not in {notMatched.join(', ')}</span> : null}
        {item.received !== undefined ? (
          <span style={{ opacity: 0.8 }}>RG received <b>{n(item.received)}</b> · sent <b>{n(item.despatched)}</b> · cover <b>{item.cover_days ?? '-'}</b> d</span>
        ) : null}
        {item.flag ? <b style={{ color: 'var(--sa-sup)' }}>{item.flag}</b> : null}
        {compact ? (
          <span style={{ marginLeft: 'auto', display: 'flex', gap: 6 }}>
            {[['bills', 'Billing history'], ['batches', 'Batches']].map(([k, label]) => (
              <button key={k} type="button" onClick={() => toggle(k)}
                style={{ fontSize: 11, padding: '2px 8px', borderRadius: 4, cursor: 'pointer', border: '1px solid var(--sa-rule)',
                  background: show[k] ? 'var(--sa-th)' : 'transparent', color: show[k] ? 'var(--sa-text)' : 'var(--sa-muted)' }}>
                {show[k] ? 'Hide' : 'Show'} {label}
              </button>
            ))}
          </span>
        ) : null}
      </div>
  );

  return (
    <div style={{ padding: '6px 2px', color: 'var(--sa-text)', minWidth: compact && !show.bills && !show.batches ? 960 : 1150, ...(compact ? { height: '100%', display: 'flex', flexDirection: 'column', boxSizing: 'border-box' } : null) }}>
      <style>{SA_THEME_CSS}</style>
      {headerTarget ? createPortal(productBar, headerTarget) : productBar}
      <div style={{ display: 'grid', gridTemplateColumns: gridOf(show), marginBottom: 4, fontSize: 11, fontWeight: 700, color: '#fff' }}>
        <div />
        <div style={{ background: SECTION.product, padding: '3px 8px' }}>PRODUCT <span style={{ float: 'right' }}>Unit &nbsp; Stock</span></div>
        <div style={{ background: SECTION.trend, padding: '3px 8px' }}>SALES TREND · {months} MONTHS</div>
        <div style={{ background: SECTION.purchase, padding: '3px 8px' }}>PURCHASE HISTORY</div>
        {show.bills ? <div style={{ background: SECTION.billing, padding: '3px 8px' }}>BILLING HISTORY</div> : null}
        {show.batches ? <div style={{ background: SECTION.batches, padding: '3px 8px' }}>BATCHES</div> : null}
      </div>
      {busy ? <p>Loading product details…</p> : null}
      {error ? <div role="alert" style={{ color: 'var(--ntm-error)' }}>{error}</div> : null}
      {/* compact: the store rows share the panel's height, as tall as the list beside it */}
      <div style={compact ? { flex: '1 1 auto', minHeight: 0, display: 'flex', flexDirection: 'column', gap: 6, marginBottom: 6 } : undefined}>
        {dash ? shown.map((s, i) => (
          <StoreRow key={s.store_id} store={s} color={STORE_COLORS[i % STORE_COLORS.length]} sent={item.stores?.[s.store_code]} dash={dash}
            rows={compact ? (shown.length > 5 ? 4 : 5) : 6} best={best} fill={compact} show={show} months={months} />
        )) : null}
      </div>
      <div style={{ fontSize: 11, color: 'var(--sa-muted)' }}>
        Chart: <span style={{ color: '#3b82f6' }}>■</span> purchase <span style={{ color: '#22c55e' }}>■</span> sale + transfer out <span style={{ color: '#ef4444' }}>■</span> stock (month-end; this month live). P.Age / S.Age = days since purchase / last sale. Cost = PTR less discount, spread over free qty; green = the lowest bought (own warehouse/branches left out), orange = up to 2% dearer, red = more.
      </div>
    </div>
  );
}

export default ProductStoreDetails;
