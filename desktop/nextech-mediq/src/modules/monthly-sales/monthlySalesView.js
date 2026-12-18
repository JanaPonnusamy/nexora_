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

// ---- Control Report + Compare helpers --------------------------------------

// Period presets for the Control Report (store-wise totals over a range).
export const CONTROL_PRESETS = [
  { key: 'THIS_MONTH', label: 'This month' },
  { key: 'LAST_MONTH', label: 'Last month' },
  { key: 'LAST_3', label: 'Last 3 months' },
  ...PRESETS,
];

export function controlRange(preset, custom) {
  const now = new Date();
  const at = (back) => { const d = new Date(now.getFullYear(), now.getMonth() - back, 1); return mk(d.getFullYear(), d.getMonth()); };
  if (preset === 'THIS_MONTH') return { from: at(0), to: at(0) };
  if (preset === 'LAST_MONTH') return { from: at(1), to: at(1) };
  if (preset === 'LAST_3') return { from: at(2), to: at(0) };
  return presetRange(preset, custom);
}

// The warehouse sells to the stores at cost, so it is shown on its own and
// kept out of the network totals (same rule as the web Pharmacy Reports).
export const INTERNAL_STORE_CODES = new Set(['NMW']);

export function isInternalStore(row) {
  return INTERNAL_STORE_CODES.has(String(row?.StoreCode || '').trim().toUpperCase());
}

export function monthKeyOf(value) {
  return String(value || '').slice(0, 7);
}

// Days that count for a month's daily rate: elapsed days for the running
// month, the full month otherwise.
export function effectiveDays(monthKey) {
  const [y, m] = monthKeyOf(monthKey).split('-').map(Number);
  if (!y || !m) return 1;
  const now = new Date();
  if (y === now.getFullYear() && m === now.getMonth() + 1) return Math.max(now.getDate(), 1);
  return new Date(y, m, 0).getDate();
}

export function rangeDays(from, to) {
  if (!from || !to) return 1;
  let total = 0;
  let [y, m] = from.split('-').map(Number);
  const [ty, tm] = to.split('-').map(Number);
  while (y < ty || (y === ty && m <= tm)) {
    total += effectiveDays(mk(y, m - 1));
    m += 1;
    if (m > 12) { y += 1; m = 1; }
  }
  return Math.max(total, 1);
}

export function growth(a, b) {
  const x = Number(a) || 0;
  const y = Number(b) || 0;
  if (x === 0) return y === 0 ? 0 : 100;
  return ((y - x) / Math.abs(x)) * 100;
}

export function paidUpPct(stock, pending) {
  const s = Number(stock) || 0;
  return s === 0 ? 0 : ((s - (Number(pending) || 0)) / s) * 100;
}

const sum = (rows, key) => rows.reduce((t, r) => t + (Number(r[key]) || 0), 0);

// Control Report totals for a set of store rows (only connected stores).
export function controlTotals(rows, days) {
  const ok = rows.filter((r) => r.Status === 'Success');
  const sales = sum(ok, 'Sales');
  const purchase = sum(ok, 'Purchase');
  const stock = sum(ok, 'ClosingStock');
  const pending = sum(ok, 'PendingAmount');
  const gp = sum(ok, 'GP');
  return {
    Stores: ok.length,
    Sales: sales,
    Purchase: purchase,
    PurchaseReturn: sum(ok, 'PurchaseReturn'),
    ClosingStock: stock,
    PendingAmount: pending,
    PendingInvoices: sum(ok, 'PendingInvoices'),
    PendingNMW: sum(ok, 'PendingNMW'),
    TOInSales: sum(ok, 'TOInSales'),
    PendingExternal: pending - sum(ok, 'PendingNMW'),
    GP: gp,
    GPPercent: sales ? (gp / sales) * 100 : 0,
    PurchaseSalesRatio: sales ? purchase / sales : 0,
    StockPendingRatio: pending ? stock / pending : 0,
    PaidUpPercent: paidUpPct(stock, pending),
    AvgDailySales: sales / Math.max(days, 1),
  };
}

// Per-store control row enriched with the derived columns the screen shows.
export function controlRow(row, days) {
  const avg = (Number(row.Sales) || 0) / Math.max(days, 1);
  return {
    ...row,
    AvgDailySales: avg,
    PaidUpPercent: paidUpPct(row.ClosingStock, row.PendingAmount),
    StockDays: avg > 0 ? (Number(row.ClosingStock) || 0) / avg : null,
  };
}

// Watch flags: things worth a second look on a store's control figures.
export function controlFlags(row, network) {
  const flags = [];
  if (row.Status !== 'Success') return flags;
  if ((Number(row.Sales) || 0) > 0 && row.PurchaseSalesRatio > 1.1) flags.push({ key: 'buy', label: 'Buying > sales', tone: 'warn' });
  if ((Number(row.PendingAmount) || 0) > (Number(row.ClosingStock) || 0) && row.PendingAmount > 0) flags.push({ key: 'pend', label: 'Pending > stock', tone: 'bad' });
  if (network && (Number(row.Sales) || 0) > 0 && row.GPPercent < network.GPPercent - 5) flags.push({ key: 'gp', label: 'Low GP', tone: 'warn' });
  if (row.StockDays != null && row.StockDays > 90) flags.push({ key: 'stock', label: 'Stock > 90d', tone: 'warn' });
  return flags;
}

// Compare rows with the daily rate re-based on elapsed days for a running
// month (the API divides by the full month length).
export function compareRow(row, monthA, monthB) {
  if (row.Status !== 'Success') return row;
  const avgA = (Number(row.SalesA) || 0) / effectiveDays(monthA);
  const avgB = (Number(row.SalesB) || 0) / effectiveDays(monthB);
  return {
    ...row,
    AvgDailySalesA: avgA,
    AvgDailySalesB: avgB,
    AvgDailySalesGrowthPercent: growth(avgA, avgB),
    SalesDelta: (Number(row.SalesB) || 0) - (Number(row.SalesA) || 0),
    StockDelta: (Number(row.StockB) || 0) - (Number(row.StockA) || 0),
    PendingDelta: (Number(row.PendingB) || 0) - (Number(row.PendingA) || 0),
    PaidUpDelta: (Number(row.PaidUpStockPercentB) || 0) - (Number(row.PaidUpStockPercentA) || 0),
  };
}

export function compareTotals(rows, monthA, monthB) {
  const ok = rows.filter((r) => r.Status === 'Success');
  const salesA = sum(ok, 'SalesA');
  const salesB = sum(ok, 'SalesB');
  const stockA = sum(ok, 'StockA');
  const stockB = sum(ok, 'StockB');
  const pendingA = sum(ok, 'PendingA');
  const pendingB = sum(ok, 'PendingB');
  const nmwA = sum(ok, 'PendingNMWA');
  const nmwB = sum(ok, 'PendingNMWB');
  const avgA = salesA / effectiveDays(monthA);
  const avgB = salesB / effectiveDays(monthB);
  return {
    StoresIncluded: ok.length,
    SalesA: salesA,
    SalesB: salesB,
    SalesDelta: salesB - salesA,
    SalesGrowthPercent: growth(salesA, salesB),
    AvgDailySalesA: avgA,
    AvgDailySalesB: avgB,
    AvgDailySalesGrowthPercent: growth(avgA, avgB),
    StockA: stockA,
    StockB: stockB,
    StockDelta: stockB - stockA,
    StockGrowthPercent: growth(stockA, stockB),
    PendingA: pendingA,
    PendingB: pendingB,
    PendingDelta: pendingB - pendingA,
    PendingNMWA: nmwA,
    PendingNMWB: nmwB,
    PaidUpStockPercentA: paidUpPct(stockA, pendingA),
    PaidUpStockPercentB: paidUpPct(stockB, pendingB),
    PaidUpDelta: paidUpPct(stockB, pendingB) - paidUpPct(stockA, pendingA),
    WorkingCapitalImpact: (stockB - stockA) + (pendingA - pendingB),
  };
}

// Consolidated position: store stock + warehouse stock, less supplier pending.
// What a store owes the warehouse (PendingNMW) is internal and counts as paid,
// so only the stores' external pending plus the warehouse's own supplier
// pending is a real liability.
export function compareSummary(network, internal) {
  const stores = network.filter((r) => r.Status === 'Success');
  const wh = internal.filter((r) => r.Status === 'Success');
  const side = (k) => {
    const stockStores = sum(stores, `Stock${k}`);
    const stockWh = sum(wh, `Stock${k}`);
    const owedNmw = sum(stores, `PendingNMW${k}`);
    const pendStores = sum(stores, `Pending${k}`) - owedNmw;
    const pendWh = sum(wh, `Pending${k}`);
    const stock = stockStores + stockWh;
    const pending = pendStores + pendWh;
    return { stockStores, stockWh, stock, owedNmw, pendStores, pendWh, pending, net: stock - pending, sales: sum(stores, `Sales${k}`) };
  };
  const a = side('A');
  const b = side('B');
  return { a, b, profit: b.net - a.net, profitPercent: growth(a.net, b.net) };
}

// Custom range pre-filled with the last 12 months so the pickers never start empty.
export function defaultCustomRange() {
  const now = new Date();
  return { from: mk(now.getFullYear() - 1, now.getMonth()), to: mk(now.getFullYear(), now.getMonth()) };
}

// Renders the consolidated summary as a PNG (canvas, no extra dependency).
export function summaryToPng(summary, rows, labels) {
  const W = 1100;
  const rowH = 44;
  const H = 150 + (rows.length + 2) * rowH + 50;
  const scale = 2;
  const c = document.createElement('canvas');
  c.width = W * scale;
  c.height = H * scale;
  const g = c.getContext('2d');
  g.scale(scale, scale);
  g.fillStyle = '#ffffff';
  g.fillRect(0, 0, W, H);
  const font = (w, s) => { g.font = `${w} ${s}px "Segoe UI", Arial, sans-serif`; };
  const text = (t, x, y, align = 'left', color = '#1f2937') => { g.fillStyle = color; g.textAlign = align; g.fillText(t, x, y); };
  const sgn = (n) => `${n > 0 ? '+' : n < 0 ? '-' : ''}${fmtMoney(Math.abs(n))}`;
  const pct = (n) => `${n > 0 ? '▲' : n < 0 ? '▼' : ''} ${Math.abs(n).toFixed(1)}%`;

  font('700', 24);
  text('Stock less supplier pending — warehouse included', 30, 44);
  font('400', 14);
  text(`${labels.a} → ${labels.b}  ·  NMW dues from stores counted as paid`, 30, 70, 'left', '#6b7280');

  const cols = [30, 520, 680, 860, 1070];
  let y = 90;
  g.fillStyle = '#f1f5f9';
  g.fillRect(20, y, W - 40, rowH);
  font('600', 14);
  ['Position', `${labels.a} (opening)`, labels.b, 'Change', 'Growth'].forEach((h, i) => text(h, cols[i], y + 28, i ? 'right' : 'left', '#475569'));
  const line = (label, a, b, bold, bad) => {
    y += rowH;
    if (bold) { g.fillStyle = '#f8fafc'; g.fillRect(20, y, W - 40, rowH); }
    g.fillStyle = '#e5e7eb';
    g.fillRect(20, y + rowH - 1, W - 40, 1);
    font(bold ? '700' : '400', 15);
    const d = b - a;
    const good = bad ? d <= 0 : d >= 0;
    const col = d === 0 ? '#1f2937' : good ? '#15803d' : '#b91c1c';
    text(label, cols[0], y + 28);
    text(fmtMoney(a), cols[1], y + 28, 'right');
    text(fmtMoney(b), cols[2], y + 28, 'right');
    text(sgn(d), cols[3], y + 28, 'right', col);
    text(pct(growth(a, b)), cols[4], y + 28, 'right', col);
  };
  rows.forEach(([label, k, bold, bad]) => line(label, summary.a[k], summary.b[k], bold, bad));
  line('Profit / growth in net position', summary.a.net, summary.b.net, true, false);
  return new Promise((resolve) => c.toBlob(resolve, 'image/png'));
}


// The whole Compare Months report as one print-ready image: A4 landscape at
// 300 dpi (3508 x 2480 px; taller only when there are many stores). KPI
// cards, the store table with every metric group, the warehouse row and the
// stock-less-pending summary. Each metric group has its own colour band; the
// difference columns are tinted and their values green (good) / red (bad).
//   spec = { title, subtitle, footer, kpis: [{ label, value, sub, growth }],
//            groups: [{ label, colors: [band, tint, diffTint],
//                       cols: [{ h, kind, raw, bad, d }] }],
//            network, total, internal,
//            summary: { head: [..5], rows: [{ label, a, b, bold, bad }] },
//            labels: { a, b } }
// Room left on the A4 page goes to two charts: sales A vs B per store, and
// month-B closing stock vs supplier pending per store.
// kind: money | delta | growth | pct | pts.
export function compareReportToPng(spec) {
  const W = 1754;
  const M = 40;
  const scale = 2;
  const rowH = 30;
  const headH = 30;
  const storeW = 230;
  const INK = '#1f2937';
  const MUTED = '#64748b';
  const RULE = '#334155';
  const GRID = '#e2e8f0';
  const UP = '#15803d';
  const DOWN = '#b91c1c';
  const nCols = spec.groups.reduce((n, gr) => n + gr.cols.length, 0);
  const colW = (W - 2 * M - storeW) / nCols;
  const tableH = (n) => headH * 2 + n * rowH;
  const nNet = spec.network.length + (spec.total ? 1 : 0);
  const sumH = spec.summary ? 28 + headH + spec.summary.rows.length * rowH : 0;
  const need = M + 78 + 100 + 22 + 28 + tableH(nNet)
    + (spec.internal.length ? 22 + 28 + tableH(spec.internal.length) : 0)
    + (spec.summary ? 22 + sumH : 0) + 50 + M;
  const H = Math.max(1240, Math.ceil(need));

  const c = document.createElement('canvas');
  c.width = W * scale;
  c.height = H * scale;
  const g = c.getContext('2d');
  g.scale(scale, scale);
  g.fillStyle = '#ffffff';
  g.fillRect(0, 0, W, H);
  g.textBaseline = 'middle';

  const font = (w, s) => { g.font = `${w} ${s}px "Segoe UI", Arial, sans-serif`; };
  // Text shrinks (down to 70%) rather than spill out of its cell.
  const text = (t, x, y, { align = 'left', color = INK, weight = '400', size = 13, max = 0 } = {}) => {
    let s = size;
    font(weight, s);
    while (max && s > size * 0.7 && g.measureText(t).width > max) { s -= 0.5; font(weight, s); }
    g.fillStyle = color;
    g.textAlign = align;
    g.fillText(t, x, y);
  };
  const box = (x, y, w, h, fill) => { g.fillStyle = fill; g.fillRect(x, y, w, h); };
  const hline = (x, y, w, color = GRID, t = 1) => box(x, y - t / 2, w, t, color);
  const vline = (x, y, h, color = GRID, t = 1) => box(x - t / 2, y, t, h, color);
  const tone = (n, bad) => (!n ? INK : (n > 0) !== Boolean(bad) ? UP : DOWN);

  const fmt = (col, s) => {
    const n = Number(col.raw(s));
    if (col.raw(s) === null || col.raw(s) === undefined || Number.isNaN(n)) return ['-', MUTED];
    if (col.kind === 'money') return [fmtMoney(n), INK];
    if (col.kind === 'pct') return [fmtPct(n), INK];
    if (col.kind === 'delta') return [n === 0 ? '0' : `${n > 0 ? '+' : '−'}${fmtMoney(Math.abs(n))}`, tone(n, col.bad)];
    const arrow = n > 0 ? '▲ ' : n < 0 ? '▼ ' : '';
    return [`${arrow}${Math.abs(n).toFixed(1)}${col.kind === 'pts' ? ' pts' : '%'}`, tone(n, col.bad)];
  };

  // Title.
  let y = M;
  text(spec.title, M, y + 16, { weight: '700', size: 26, color: '#0f2a4a' });
  text(spec.subtitle, M, y + 48, { size: 14, color: MUTED });
  y += 78;

  // KPI cards.
  const gap = 12;
  const kw = (W - 2 * M - gap * (spec.kpis.length - 1)) / spec.kpis.length;
  const accents = ['#1d4ed8', '#0f766e', '#6d28d9', '#b45309', '#be123c', '#15803d'];
  spec.kpis.forEach((k, i) => {
    const x = M + i * (kw + gap);
    box(x, y, kw, 92, '#f8fafc');
    g.strokeStyle = '#cbd5e1';
    g.lineWidth = 1;
    g.strokeRect(x + 0.5, y + 0.5, kw - 1, 91);
    box(x, y, 5, 92, accents[i % accents.length]);
    text(k.label.toUpperCase(), x + 16, y + 18, { weight: '600', size: 11, color: MUTED, max: kw - 24 });
    text(k.value, x + 16, y + 46, { weight: '700', size: 22, max: kw - 24 });
    const sub = k.sub || '';
    text(sub, x + 16, y + 74, { size: 12, color: '#475569', max: kw - 24 - (k.growth !== undefined && k.growth !== null ? 70 : 0) });
    if (k.growth !== undefined && k.growth !== null) {
      font('400', 12);
      const sw = Math.min(g.measureText(sub).width, kw - 94);
      text(`${k.growth > 0 ? '▲' : k.growth < 0 ? '▼' : ''} ${Math.abs(k.growth).toFixed(1)}%`, x + 22 + sw, y + 74,
        { weight: '700', size: 12, color: tone(k.growth) });
    }
  });
  y += 100 + 22;

  const section = (label) => {
    text(label, M, y + 12, { weight: '700', size: 15, color: '#0f2a4a' });
    y += 28;
  };

  const storeTable = (list, total) => {
    const top = y;
    const x0 = M + storeW;
    // Group bands + sub headers.
    box(M, y, storeW, headH * 2, '#334155');
    text('STORE', M + 12, y + headH, { weight: '700', size: 13, color: '#ffffff' });
    let x = x0;
    spec.groups.forEach((gr) => {
      const w = gr.cols.length * colW;
      box(x, y, w, headH, gr.colors[0]);
      text(gr.label.toUpperCase(), x + w / 2, y + headH / 2, { align: 'center', weight: '700', size: 13, color: '#ffffff', max: w - 8 });
      gr.cols.forEach((col, i) => {
        const cx = x + i * colW;
        box(cx, y + headH, colW, headH, col.d ? gr.colors[2] : gr.colors[1]);
        text(col.h.toUpperCase(), cx + colW - 8, y + headH * 1.5, { align: 'right', weight: '700', size: 11.5, color: '#1e293b', max: colW - 12 });
      });
      x += w;
    });
    y += headH * 2;
    const rowsOut = total ? [...list, { ...total, __total: true }] : list;
    rowsOut.forEach((s, r) => {
      const isTotal = Boolean(s.__total);
      box(M, y, W - 2 * M, rowH, isTotal ? '#e2e8f0' : r % 2 ? '#f8fafc' : '#ffffff');
      text(isTotal ? s.Store : `${s.Store}  ${s.StoreCode || ''}`.trim(), M + 12, y + rowH / 2,
        { weight: isTotal ? '700' : '600', size: 13, max: storeW - 20 });
      let cx = x0;
      spec.groups.forEach((gr) => {
        gr.cols.forEach((col) => {
          if (col.d && !isTotal) box(cx, y, colW, rowH, gr.colors[1]);
          const [t, color] = fmt(col, s);
          text(t, cx + colW - 8, y + rowH / 2, { align: 'right', color, weight: isTotal || col.d ? '700' : '400', size: 12.5, max: colW - 12 });
          cx += colW;
        });
      });
      if (isTotal) hline(M, y, W - 2 * M, RULE, 2);
      hline(M, y + rowH, W - 2 * M);
      y += rowH;
    });
    // Group separators + outer frame.
    let sx = x0;
    vline(sx, top, y - top, RULE, 2);
    spec.groups.forEach((gr) => { sx += gr.cols.length * colW; vline(sx, top, y - top, RULE, 2); });
    g.strokeStyle = RULE;
    g.lineWidth = 2.5;
    g.strokeRect(M, top, W - 2 * M, y - top);
  };

  section('Stores — network total excludes the warehouse');
  storeTable(spec.network, spec.total);
  y += 22;
  if (spec.internal.length) {
    section('Warehouse (internal) — sells to the stores at cost, kept out of the network total');
    storeTable(spec.internal, null);
    y += 22;
  }

  if (spec.summary) {
    section('Summary — stock less supplier pending, warehouse included');
    const top = y;
    const lw = 700;
    const vw = (W - 2 * M - lw) / 4;
    box(M, y, W - 2 * M, headH, '#334155');
    spec.summary.head.forEach((h, i) => {
      if (i === 0) text(h.toUpperCase(), M + 12, y + headH / 2, { weight: '700', size: 12, color: '#ffffff' });
      else text(h.toUpperCase(), M + lw + i * vw - 10, y + headH / 2, { align: 'right', weight: '700', size: 12, color: '#ffffff' });
    });
    y += headH;
    spec.summary.rows.forEach((row, r) => {
      box(M, y, W - 2 * M, rowH, row.bold ? '#eef2f7' : r % 2 ? '#f8fafc' : '#ffffff');
      box(M + lw + 2 * vw, y, 2 * vw, rowH, '#e0f2fe');
      const d = row.b - row.a;
      const gp = growth(row.a, row.b);
      const color = tone(d, row.bad);
      const w = row.bold ? '700' : '400';
      text(row.label, M + 12, y + rowH / 2, { weight: w, size: 13, max: lw - 20 });
      text(fmtMoney(row.a), M + lw + vw - 10, y + rowH / 2, { align: 'right', weight: w, size: 13 });
      text(fmtMoney(row.b), M + lw + 2 * vw - 10, y + rowH / 2, { align: 'right', weight: w, size: 13 });
      text(d === 0 ? '0' : `${d > 0 ? '+' : '−'}${fmtMoney(Math.abs(d))}`, M + lw + 3 * vw - 10, y + rowH / 2,
        { align: 'right', weight: '700', size: 13, color });
      text(gp === null || gp === undefined ? '-' : `${gp > 0 ? '▲' : gp < 0 ? '▼' : ''} ${Math.abs(gp).toFixed(1)}%`,
        M + lw + 4 * vw - 10, y + rowH / 2, { align: 'right', weight: '700', size: 13, color });
      if (row.bold) hline(M, y, W - 2 * M, '#94a3b8', 1.5);
      hline(M, y + rowH, W - 2 * M);
      y += rowH;
    });
    vline(M + lw, top, y - top, RULE, 2);
    vline(M + lw + 2 * vw, top, y - top, RULE, 2);
    g.strokeStyle = RULE;
    g.lineWidth = 2.5;
    g.strokeRect(M, top, W - 2 * M, y - top);
  }

  // Charts fill the rest of the page (only when there is real room: a long
  // store list makes the page taller instead).
  const chartTop = y + 22;
  const chartBottom = H - M - 24;
  const stores = [...spec.network, ...spec.internal];
  if (spec.labels && stores.length && chartBottom - chartTop >= 150) {
    const cw = (W - 2 * M - 20) / 2;
    const bars = (x0, title, legend, colors, values, note) => {
      const top = chartTop;
      const h = chartBottom - top;
      g.strokeStyle = '#cbd5e1';
      g.lineWidth = 1;
      g.strokeRect(x0 + 0.5, top + 0.5, cw - 1, h - 1);
      text(title, x0 + 14, top + 18, { weight: '700', size: 15, color: '#0f2a4a' });
      let lx = x0 + cw - 14;
      [...legend].reverse().forEach((l, i) => {
        const ci = legend.length - 1 - i;
        font('600', 12);
        const tw = g.measureText(l).width;
        text(l, lx, top + 18, { align: 'right', weight: '600', size: 12, color: '#334155' });
        box(lx - tw - 18, top + 12, 12, 12, colors[ci]);
        lx -= tw + 34;
      });
      const px = x0 + 70;
      const pw = cw - 70 - 16;
      const py = top + 36;
      const ph = h - 36 - 42;
      const max = Math.max(1, ...stores.flatMap((st) => values(st).map((v) => Number(v) || 0)));
      for (let i = 0; i <= 4; i += 1) {
        const gy = py + ph - (ph * i) / 4;
        hline(px, gy, pw, i ? '#eef2f6' : '#94a3b8', 1);
        text(fmtMoney((max * i) / 4, true), px - 8, gy, { align: 'right', size: 11, color: MUTED });
      }
      const slot = pw / stores.length;
      const n = colors.length;
      const bw = Math.min(46, (slot * 0.72) / n);
      stores.forEach((st, si) => {
        const vals = values(st);
        const gx = px + si * slot + (slot - bw * n) / 2;
        vals.forEach((v, vi) => {
          const val = Math.max(0, Number(v) || 0);
          const bh = (val / max) * ph;
          box(gx + vi * bw + 2, py + ph - bh, bw - 4, bh, colors[vi]);
          text(fmtMoney(val, true), gx + vi * bw + bw / 2, py + ph - bh - 9, { align: 'center', size: 10.5, color: '#334155', weight: '600', max: bw + 6 });
        });
        const cx = px + si * slot + slot / 2;
        text(st.StoreCode || st.Store, cx, py + ph + 13, { align: 'center', weight: '700', size: 12.5 });
        const [t, color] = note(st);
        text(t, cx, py + ph + 30, { align: 'center', weight: '700', size: 12, color });
      });
    };
    const pctNote = (n, unit = '%') => (n === null || n === undefined || Number.isNaN(Number(n))
      ? ['-', MUTED]
      : [`${n > 0 ? '▲' : n < 0 ? '▼' : ''} ${Math.abs(n).toFixed(1)}${unit}`, tone(n)]);
    bars(M, `Sales by store — ${spec.labels.a} vs ${spec.labels.b}`, [spec.labels.a, spec.labels.b], ['#94a3b8', '#1d4ed8'],
      (st) => [st.SalesA, st.SalesB], (st) => pctNote(st.SalesGrowthPercent));
    bars(M + cw + 20, `Closing stock vs supplier pending — ${spec.labels.b}`, ['Closing stock', 'Supplier pending'], ['#6d28d9', '#d97706'],
      (st) => [st.StockB, st.PendingB],
      (st) => [st.PaidUpStockPercentB === null || st.PaidUpStockPercentB === undefined ? '-' : `paid-up ${fmtPct(st.PaidUpStockPercentB)}`,
        Number(st.PaidUpStockPercentB) >= 40 ? UP : Number(st.PaidUpStockPercentB) >= 25 ? '#b45309' : DOWN]);
  }

  text(spec.footer, M, H - M + 10, { size: 12, color: MUTED });
  return new Promise((resolve) => c.toBlob(resolve, 'image/png'));
}
