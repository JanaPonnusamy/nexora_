// Pure helpers for the Monthly Sales Analysis page.

export const METRICS = [
  { key: 'Sales', label: 'Sales', kind: 'money', good: 1 },
  { key: 'AvgDailySales', label: 'Avg daily sales', kind: 'money', good: 1 },
  { key: 'GP', label: 'Gross profit', kind: 'money', good: 1 },
  { key: 'GPPercent', label: 'GP %', kind: 'pct', good: 1 },
  { key: 'Purchase', label: 'Purchase', kind: 'money', good: 0 },
  { key: 'ClosingStock', label: 'Closing stock', kind: 'money', good: -1 },
  { key: 'PendingAmount', label: 'Supplier pending', kind: 'money', good: -1 },
];

export const PRESETS = [
  { key: 'LAST_6', label: 'Last 6 months' },
  { key: 'LAST_12', label: 'Last 12 months' },
  { key: 'FY', label: 'Financial year (Apr-Mar)' },
  { key: 'LAST_FY', label: 'Previous financial year' },
  { key: 'CUSTOM', label: 'Custom range' },
];

const mk = (y, m) => `${y}-${String(m + 1).padStart(2, '0')}`;

export function presetRange(preset, custom) {
  const now = new Date();
  const y = now.getFullYear();
  const m = now.getMonth();
  const at = (back) => { const d = new Date(y, m - back, 1); return mk(d.getFullYear(), d.getMonth()); };
  if (preset === 'LAST_6') return { from: at(5), to: at(0) };
  if (preset === 'LAST_12') return { from: at(11), to: at(0) };
  const fy = m < 3 ? y - 1 : y;
  if (preset === 'FY') return { from: `${fy}-04`, to: at(0) };
  if (preset === 'LAST_FY') return { from: `${fy - 1}-04`, to: `${fy}-03` };
  const ok = custom.from && custom.to && custom.from <= custom.to;
  return ok ? { from: custom.from, to: custom.to } : { from: '', to: '' };
}

export function monthLabel(key, short = false) {
  if (!key) return '';
  const [y, m] = key.split('-').map(Number);
  const d = new Date(y, m - 1, 1);
  return d.toLocaleString('en-US', short ? { month: 'short', year: '2-digit' } : { month: 'short', year: 'numeric' });
}

const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });

export function fmtMoney(value, compact = false) {
  const n = Number(value);
  if (value === null || value === undefined || Number.isNaN(n)) return '-';
  if (compact) {
    if (Math.abs(n) >= 1e7) return `${(n / 1e7).toFixed(1)}Cr`;
    if (Math.abs(n) >= 1e5) return `${(n / 1e5).toFixed(1)}L`;
    if (Math.abs(n) >= 1e3) return `${(n / 1e3).toFixed(0)}K`;
  }
  return inr.format(Math.round(n));
}

export function fmtPct(value) {
  const n = Number(value);
  return value === null || value === undefined || Number.isNaN(n) ? '-' : `${n.toFixed(1)}%`;
}

export function fmtMetric(value, def) {
  return def.kind === 'pct' ? fmtPct(value) : fmtMoney(value);
}

// Row-relative heat shade. good: 1 = higher is better, -1 = lower is better,
// 0 = neutral (blue intensity only).
export function heat(values, value, good) {
  const nums = values.filter((v) => Number.isFinite(v));
  const max = Math.max(...nums);
  const min = Math.min(...nums);
  if (!nums.length || max === min) return undefined;
  const t = (value - min) / (max - min);
  const strong = good === -1 ? 1 - t : t;
  const hue = good === 0 ? '210 80% 50%' : strong >= 0.5 ? '145 60% 40%' : '0 70% 52%';
  const alpha = good === 0 ? 0.06 + t * 0.2 : Math.abs(strong - 0.5) * 0.36;
  return { backgroundColor: `hsl(${hue} / ${alpha.toFixed(2)})` };
}

export function sortStores(stores, sort) {
  const val = (s) => {
    if (sort.key === 'Store') return s.Store.toLowerCase();
    if (sort.key.startsWith('m:')) return s.Months[Number(sort.key.slice(2))]?.Sales ?? 0;
    return s[sort.key] ?? 0;
  };
  const dir = sort.key === 'Store' ? -sort.dir : sort.dir;
  return [...stores].sort((a, b) => {
    const x = val(a);
    const y = val(b);
    return x < y ? -dir : x > y ? dir : 0;
  });
}

export function compareDelta(a, b) {
  return (Number(b) || 0) - (Number(a) || 0);
}
