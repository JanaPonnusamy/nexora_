// Pure helpers for the dashboard: money/percent formatting and the small
// aggregations over the real report payloads. No data is invented here; every
// function only reshapes what the backend returned (or returns null/empty when
// the payload lacks a field).

function num(value) {
  if (value === null || value === undefined || value === '') return null;
  const n = Number(value);
  return Number.isFinite(n) ? n : null;
}

// Indian grouping: Cr (1e7), L (1e5), K (1e3).
export function formatCompactInr(value) {
  const n = num(value);
  if (n === null) return '—';
  const abs = Math.abs(n);
  const sign = n < 0 ? '-' : '';
  if (abs >= 1e7) return `${sign}₹${(abs / 1e7).toFixed(2)} Cr`;
  if (abs >= 1e5) return `${sign}₹${(abs / 1e5).toFixed(2)} L`;
  if (abs >= 1e3) return `${sign}₹${(abs / 1e3).toFixed(1)} K`;
  return `${sign}₹${abs.toFixed(0)}`;
}

export function formatPercent(value, digits = 1) {
  const n = num(value);
  return n === null ? '—' : `${n.toFixed(digits)}%`;
}

export function percentOf(part, whole) {
  const p = num(part);
  const w = num(whole);
  if (p === null || w === null || w === 0) return null;
  return (p / w) * 100;
}

// "YYYY-MM" for the month containing `date` (local time).
export function monthKey(date = new Date()) {
  const month = String(date.getMonth() + 1).padStart(2, '0');
  return `${date.getFullYear()}-${month}`;
}

export function sumBy(rows, key) {
  return (rows || []).reduce((total, row) => total + (num(row?.[key]) || 0), 0);
}

// Roll the per-store rows of the non-moving dashboard up to tenant totals.
export function summarizeStockStores(stores) {
  const rows = (stores || []).filter((row) => !row?.is_warehouse || num(row?.stock_value) !== null);
  const stockValue = sumBy(rows, 'stock_value');
  const nonMovingValue = sumBy(rows, 'non_moving_value');
  return {
    stockValue,
    products: sumBy(rows, 'products_analyzed'),
    nonMovingValue,
    nonMovingProducts: sumBy(rows, 'non_moving_products'),
    deadValue: sumBy(rows, 'dead_value'),
    expiryRiskValue: sumBy(rows, 'expiry_risk_value'),
    nonMovingShare: percentOf(nonMovingValue, stockValue),
  };
}

// Bar widths (0-100) relative to the largest value in the set.
export function barWidths(values) {
  const nums = values.map((v) => Math.max(0, num(v) || 0));
  const max = Math.max(0, ...nums);
  return nums.map((v) => (max > 0 ? (v / max) * 100 : 0));
}

// SVG polyline points for a small trend line inside width x height.
export function trendPoints(values, width, height, pad = 4) {
  const nums = values.map((v) => num(v)).filter((v) => v !== null);
  if (nums.length < 2) return '';
  const min = Math.min(...nums);
  const max = Math.max(...nums);
  const span = max - min || 1;
  return nums
    .map((v, i) => {
      const x = pad + (i * (width - pad * 2)) / (nums.length - 1);
      const y = height - pad - ((v - min) / span) * (height - pad * 2);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
}

export function topSuppliers(rows, limit = 8) {
  return [...(rows || [])]
    .filter((row) => row?.Supplier && !/^\(unknown/i.test(row.Supplier))
    .sort((a, b) => (num(b.StockValue) || 0) - (num(a.StockValue) || 0))
    .slice(0, limit);
}

// "5 min ago", "2 h ago", "3 d ago", else a short date. `now` is injectable for tests.
export function relativeTime(timestamp, now = Date.now()) {
  const t = new Date(timestamp).getTime();
  if (!Number.isFinite(t)) return '';
  const seconds = Math.max(0, Math.round((now - t) / 1000));
  if (seconds < 45) return 'just now';
  if (seconds < 3600) return `${Math.max(1, Math.round(seconds / 60))} min ago`;
  if (seconds < 86400) return `${Math.round(seconds / 3600)} h ago`;
  if (seconds < 7 * 86400) return `${Math.round(seconds / 86400)} d ago`;
  return new Date(t).toLocaleDateString('en-IN', { day: '2-digit', month: 'short' });
}

// Colour role for each non-moving classification (keys come from the API).
const CLASS_TONES = {
  ACTIVE: 'ok', SLOW: 'teal', VERY_SLOW: 'warn', NM_RISK: 'orange',
  NON_MOVING: 'bad', DEAD: 'dead', NEW: 'accent', NO_SALES: 'muted',
};

export function classTone(key) {
  return CLASS_TONES[key] || 'muted';
}

// Icon + tone for an audit entry, from its category / action / outcome.
export function activityKind(entry) {
  const action = String(entry?.action || '');
  const category = String(entry?.category || '').toLowerCase();
  if (entry?.status && entry.status !== 'success') return { icon: 'lock', tone: 'bad' };
  if (/login|logout|auth/.test(action) || category === 'auth') return { icon: 'key', tone: 'accent' };
  if (/user|role|permission/.test(action) || category === 'user') return { icon: 'identity', tone: 'teal' };
  if (/export|import/.test(action)) return { icon: 'archive', tone: 'warn' };
  if (/order|procure/.test(action)) return { icon: 'orders', tone: 'accent' };
  return { icon: 'bolt', tone: 'muted' };
}

// "auth.login.success" -> "Login success"
export function humanizeAction(action) {
  const parts = String(action || '').split('.').filter(Boolean);
  const words = (parts.length > 1 ? parts.slice(1) : parts).join(' ').replace(/[_-]/g, ' ');
  return words ? words.charAt(0).toUpperCase() + words.slice(1) : 'Activity';
}

// Share of each row's value in the total, as percent (rows keep their order).
export function withShares(rows, key = 'value') {
  const total = sumBy(rows, key);
  return (rows || []).map((row) => ({ ...row, pct: total > 0 ? ((num(row[key]) || 0) / total) * 100 : 0 }));
}

// Round axis: a "nice" top value and evenly spaced ticks (0 included) that
// cover `max`, e.g. 59.5 L -> 0, 20 L, 40 L, 60 L.
export function niceTicks(max, count = 4) {
  const m = num(max);
  if (m === null || m <= 0) return [0, 1];
  const raw = m / count;
  const mag = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 2.5, 5, 10].map((f) => f * mag).find((s) => s >= raw) || 10 * mag;
  const ticks = [];
  for (let i = 0; i * step < m + step * 0.001; i += 1) ticks.push(i * step);
  if (ticks[ticks.length - 1] < m) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

// How many days of sales the closing stock covers: stock (at cost) divided by
// the month-to-date cost of sales per day. Null when there were no sales.
export function stockCoverDays(stock, sales, gp, daysElapsed) {
  const s = num(stock);
  const cost = (num(sales) || 0) - (num(gp) || 0);
  const days = Math.max(1, num(daysElapsed) || 1);
  if (s === null || cost <= 0) return null;
  return s / (cost / days);
}
