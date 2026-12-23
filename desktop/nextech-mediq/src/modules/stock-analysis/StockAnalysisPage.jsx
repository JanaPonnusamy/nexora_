// Stock Analysis (Procurement) — the VB "Stock Enquiry With Non Moving"
// screen (D:\VBDOTNET\NMStock Analysis): load a product list from Excel,
// pick a product and see it in every store the way Supplier Stock shows a
// product (stock, trend, batches, purchase cost and billing history), with an
// Instant Order Qty column typed per row and exported with the list.
//
// Codes in the file are the chosen store's product codes; a row without a
// code is matched by exact product name. Every other column of the sheet is
// shown as it is, after the Product column, in this default order: Packing,
// Instant Order Qty (the edit box), the file's order qty, Low Rate, Supplier,
// then the rest; any of them can be dragged into another order or hidden. The list, typed quantities and column layout are kept per
// store in this PC's browser storage until Clear.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import ExcelJS from 'exceljs';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { apiPost } from '../../api/client.js';
import { EmptyState } from '../../components/states/EmptyState.jsx';
import { ProductStoreDetails, SA_THEME_CSS, loadProductDetail, productDetailCached } from '../supplier-stock/WarehouseReceiptsAnalysis.jsx';
import { EngineCard, EngineChip } from './EngineCard.jsx';
import { CHECK_MARK, SYNC_KEYS, canWriteBack, reopenWorkbook, writeBack } from './excelSync.js';
// The Procurement grid's look (.ow-screen / .ow-fixed / .ow-qty).
import '../procurement-workspace/procurementWorkspace.css';

const SAVE_KEY = 'mediq.stockAnalysis.v3';
const WIDTH_KEY = 'mediq.stockAnalysis.listWidth4';
const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const n = (v) => (v === null || v === undefined || v === '' ? '-' : inr.format(Number(v)));

const norm = (h) => String(h || '').toLowerCase().replace(/[^a-z]/g, '');
const CODE_HEADS = ['productcode', 'pcode', 'code', 'prodcode', 'itemcode'];
const NAME_HEADS = ['productname', 'pname', 'product', 'name', 'itemname', 'item', 'description'];
// Only our own exported column refills the edit box; the file's order qty
// stays a column of its own beside it.
const QTY_HEADS = ['mediqorderqty', 'instantorderqty', 'instantqty'];
const CHECK_HEADS = ['mediqchecked'];
const SAVE_DELAY_MS = 1500;
const BASE_COLS = [
  { key: 'qty', label: 'Instant Order Qty' },
  { key: 'engine', label: 'AI Qty' },
  { key: 'class', label: 'AI Label' },
  { key: 'hist', label: 'History Low' },
  { key: 'stock', label: 'Stock' },
  { key: 'mrp', label: 'MRP' },
];
const ENGINE_CHUNK = 300;
// Default layout after Product (owner 2026-12-22): Packing, the edit box,
// the file's (total) order qty, Low Rate, Supplier, then the rest. Each slot
// takes the first column matching its most specific word.
const LEAD = [
  ['pack'],
  'qty',
  ['totalorderqty', 'orderqty', 'order', 'qty'],
  'engine',
  'class',
  ['lowestrate', 'lowrate', 'rate'],
  'hist',
  'mrp',
  ['lowestsupplier', 'supplier'],
];
// One colour per kind of figure so the row reads across (owner 2026-12-22).
const INK = { engine: 'var(--sa-prod)', qty: 'var(--sa-qty)', total: 'var(--sa-total)', rate: 'var(--sa-rate)', mrp: 'var(--sa-mrp)', supplier: 'var(--sa-supplier)', stock: 'var(--sa-stock)' };
function inkOf(c) {
  if (c.key === 'qty') return INK.qty;
  if (c.key === 'engine') return INK.engine;
  if (c.key === 'mrp') return INK.mrp;
  if (c.key === 'hist') return INK.rate;
  if (c.key === 'stock') return INK.stock;
  const h = norm(c.label);
  if (h.includes('supplier')) return INK.supplier;
  if (h.includes('rate') || h.includes('ptr')) return INK.rate;
  if (h.includes('mrp')) return INK.mrp;
  if (h.includes('qty') || h.includes('order')) return INK.total;
  return undefined;
}
const pickHead = (labels, words) => {
  for (const w of words) {
    const hit = labels.find((l) => norm(l).includes(w));
    if (hit !== undefined) return hit;
  }
  return undefined;
};
// The edit box starts at the file's order qty when that is a plain number
// (owner: "input box default value = TOTAL ORDER QTY").
const qtyOf = (v) => (/^\d+(\.\d+)?$/.test(String(v ?? '').trim()) ? String(v).trim() : '');
// Narrow columns so Product, Pack, the box, Total qty, Low rate and Low
// supplier fit the list without scrolling (owner 2026-12-22).
const colWidth = (c) => {
  if (c.key === 'qty') return 58;
  if (c.key === 'engine') return 60;
  if (c.key === 'class') return 104;
  if (c.key === 'hist') return 66;
  if (c.key === 'stock' || c.key === 'mrp') return 52;
  const h = norm(c.label);
  if (h.includes('supplier')) return 170;
  if (h.includes('pack')) return 40;
  if (h.includes('rate')) return 62;
  if (h.includes('qty') || h.includes('order')) return 58;
  return Math.min(90, Math.max(52, shortLabel(c.label).length * 6.5));
};
const SNO_WIDTH = 40;
const TICK_WIDTH = 28;
// The list starts wide enough to show every column up to the supplier.
function defaultListWidth(cols) {
  let w = SNO_WIDTH + TICK_WIDTH + NAME_WIDTH + 24;
  for (const c of cols) {
    w += colWidth(c);
    if (norm(c.label).includes('supplier')) break;
  }
  return Math.round(w);
}
// Tighter cells than the Procurement grid's 8px, so more columns fit.
const GRID_CSS = '.ow-screen table.sa-grid > tbody > tr > td, .ow-screen table.sa-grid > thead > tr > th { padding: 1px 5px !important; }';
// Short header text; the full name is the header's tooltip.
function shortLabel(label) {
  const h = norm(label);
  if (h.startsWith('totalorderqty')) return 'Total';
  if (h === 'aiqty') return 'AI Qty';
  if (h === 'ailabel') return 'AI Label';
  if (h === 'lowestrate') return 'Low Rate';
  if (h === 'lowestsupplier') return 'Low Supplier';
  if (h === 'historylow') return 'Hist Low';
  return String(label).replace(/\s*\(.*\)\s*$/, '').trim() || label;
}
const NAME_WIDTH = 170;
const PREFETCH_WORKERS = 3;
// List filters beside Search, like the Procurement grid's (owner 2026-12-22).
const LABEL_FILTERS = [
  ['all', 'AI label: all'], ['FAST', 'Fast mover'], ['REGULAR', 'Regular'], ['SLOW', 'Slow mover'],
  ['NIL', 'Nil risk'], ['NEW', 'New · no sale yet'], ['NON_MOVING', 'Non-moving'], ['NO_SALE', 'No sale'],
];
const SHOW_FILTERS = [
  ['all', 'Show: all rows'], ['unchecked', 'Not checked'], ['checked', 'Checked'], ['ordered', 'Order > 0'],
  ['rate_high', 'Low Rate above history'], ['rate_doubt', 'Low Rate far below history'], ['ai_more', 'AI qty above Order'], ['ai_less', 'AI qty below Order'], ['ai_zero', 'AI 0, Order > 0'],
];
const supplierHead = (list) => pickHead(list?.heads || [], ['lowestsupplier', 'supplier']);
const rateHead = (list) => pickHead(list?.heads || [], ['lowestrate', 'lowrate']);
// The file's low rate against the lowest rate bought in 6 months (owner
// 2026-12-22: "cross check the purchase history lowest rate"): at or under it
// green, up to 2% over orange, more red; over 10% under it is a rate no bill
// supports (owner 2026-12-23, KETOFLY SOAP 31.5 vs 47.25) -- check it.
const RATE_DOUBT = -0.10;
function rateCheck(rate, hist) {
  const v = Number(String(rate ?? '').replace(/,/g, ''));
  if (!hist || !(v > 0) || !(hist.cost > 0)) return null;
  const over = (v - hist.cost) / hist.cost;
  if (over < RATE_DOUBT) return { over, doubt: true, ink: 'var(--sa-mrp)' };
  return { over, ink: over <= 0.005 ? 'var(--sa-good)' : over > 0.02 ? 'var(--sa-bad)' : 'var(--sa-mid)' };
}
const dmyOf = (d) => (d ? String(d).slice(0, 10).split('-').reverse().join('/') : '-');
const histText = (h) => (h
  ? `Lowest bought in 45 days at MRP ${h.mrp}: ${h.cost} (PTR ${h.ptr}${h.disc ? `, ${h.disc}% off` : ''}${h.free ? `, ${h.qty}+${h.free} free` : ''})\n${h.supplier} · ${h.store_code} · GRN ${h.grn_no ?? '-'} · ${dmyOf(h.date)}\nClick for quotes and bills.`
  : 'No supplier purchase in 45 days at the current MRP. Click for quotes and bills.');

// Where a rate comes from (owner 2026-12-22/23: "who supplied it, show the
// bill"; "current Low Rate, how can we derive it -- our quote or supply --
// also show the history"): the file's Low Rate and supplier, Hist Low (45
// days, current MRP), the suppliers' stock-list quotes and the supply bills.
const POP_TH = { padding: '3px 6px', textAlign: 'right', color: 'var(--sa-muted)', fontWeight: 700, whiteSpace: 'nowrap' };
const POP_TD = { padding: '3px 6px', textAlign: 'right', whiteSpace: 'nowrap' };
function RatePopup({ pop, tenantId, storeId, onClose }) {
  const { plan, name, code, rate, supplier, x, y } = pop;
  const [ev, setEv] = useState({ loading: true });
  useEffect(() => {
    let stop = false;
    apiPost('/api/supplier-purchase-analysis/rate-evidence', {
      tenant_id: tenantId, store_id: storeId, product_code: code, supplier: supplier || null,
      rate: Number(String(rate ?? '').replace(/,/g, '')) || null,
    }, { timeoutMs: 60000 })
      .then((d) => { if (!stop) setEv({ data: d }); })
      .catch((e) => { if (!stop) setEv({ error: e?.message || 'Could not load the rate history' }); });
    return () => { stop = true; };
  }, [tenantId, storeId, code, rate, supplier]);
  const d = ev.data;
  const h = d?.hist_low || plan?.hist_low;
  const mrp = d?.current_mrp ?? plan?.current_mrp;
  const quotes = d?.quotes || [];
  const bills = d?.bills || [];
  const head = { color: 'var(--sa-prod)', fontWeight: 800, margin: '8px 0 4px' };
  return (
    <div role="dialog" aria-label={`Rate history for ${name}`} onClick={(e) => e.stopPropagation()}
      style={{ position: 'fixed', left: Math.max(8, Math.min(x, window.innerWidth - 760)), top: Math.max(8, Math.min(y + 6, window.innerHeight - 520)), zIndex: 50,
        background: 'var(--sa-panel)', color: 'var(--sa-text)', border: '1px solid var(--sa-rule)', borderRadius: 8,
        boxShadow: '0 10px 28px rgba(0,0,0,0.35)', padding: 10, fontSize: 12, width: 740, maxHeight: 500, overflow: 'auto' }}>
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'baseline', gap: 12 }}>
        <b style={{ color: 'var(--sa-prod)', fontSize: 13 }}>{name}</b>
        <button type="button" className="ntm-button" style={{ padding: '0 8px' }} onClick={onClose}>Close</button>
      </div>
      <div style={{ display: 'flex', gap: 18, flexWrap: 'wrap', marginTop: 4 }}>
        <span>File Low Rate <b style={{ color: 'var(--sa-rate)' }}>{rate || '-'}</b>{supplier ? <> · <span style={{ color: 'var(--sa-supplier)' }}>{supplier}</span></> : null}</span>
        <span>Current MRP <b style={{ color: 'var(--sa-mrp)' }}>{mrp ? n(mrp) : '-'}</b></span>
        <span>Hist Low (45 d, this MRP) {h ? <><b style={{ color: 'var(--sa-good)' }}>{n(h.cost)}</b> · {h.supplier} · {h.store_code} · {dmyOf(h.date)}</> : '-'}</span>
      </div>

      <div style={head}>Supplier quotes (stock lists)</div>
      {ev.loading ? <div style={{ color: 'var(--sa-muted)' }}>Loading…</div> : ev.error ? <div role="alert">{ev.error}</div> : quotes.length ? (
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead><tr>
            <th style={{ ...POP_TH, textAlign: 'left' }}>Supplier</th><th style={POP_TH}>Store</th><th style={POP_TH}>Rate</th><th style={POP_TH}>PTR</th>
            <th style={POP_TH}>Dis%</th><th style={POP_TH}>Sch / Free</th><th style={POP_TH}>MRP</th><th style={POP_TH}>Stock</th><th style={POP_TH}>Updated</th>
          </tr></thead>
          <tbody>
            {quotes.map((x2, k) => (
              <tr key={k} style={{ background: k % 2 ? 'var(--sa-stripe)' : undefined }}>
                <td style={{ ...POP_TD, textAlign: 'left', color: 'var(--sa-supplier)', fontWeight: 600 }}>{x2.supplier}</td>
                <td style={POP_TD}>{x2.store_code}</td>
                <td style={{ ...POP_TD, fontWeight: 800 }}>{x2.cost > 0 ? n(x2.cost) : '-'}</td>
                <td style={POP_TD}>{x2.ptr > 0 ? n(x2.ptr) : '-'}</td><td style={POP_TD}>{x2.disc ? n(x2.disc) : '-'}</td>
                <td style={POP_TD}>{[x2.sch, x2.free].filter((v) => v && v !== '0' && v !== 0).join(' / ') || '-'}</td>
                <td style={POP_TD}>{x2.mrp || '-'}</td><td style={POP_TD}>{x2.stock ?? '-'}</td><td style={POP_TD}>{dmyOf(x2.date)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <div style={{ color: 'var(--sa-muted)' }}>No supplier stock list carries this product.</div>}

      <div style={head}>Supply history ({d?.bill_days || 180} days, newest first)</div>
      {ev.loading ? null : bills.length ? (
        <table style={{ borderCollapse: 'collapse', width: '100%' }}>
          <thead><tr>
            <th style={POP_TH}>Date</th><th style={{ ...POP_TH, textAlign: 'left' }}>Supplier</th><th style={POP_TH}>Store</th><th style={POP_TH}>GRN</th>
            <th style={POP_TH}>Qty</th><th style={POP_TH}>Free</th><th style={POP_TH}>Dis%</th><th style={POP_TH}>PTR</th><th style={POP_TH}>Cost</th><th style={POP_TH}>MRP</th>
          </tr></thead>
          <tbody>
            {bills.map((b, k) => {
              const oldMrp = mrp && b.mrp && Math.abs(b.mrp - mrp) > 0.01 * mrp;
              const low = h && b.grn_no === h.grn_no && b.store_code === h.store_code;
              return (
                <tr key={k} style={{ background: b.at_rate ? 'rgba(34,197,94,0.16)' : k % 2 ? 'var(--sa-stripe)' : undefined, opacity: oldMrp ? 0.6 : 1 }}
                  title={`${b.at_rate ? 'At the file Low Rate. ' : ''}${low ? 'This is Hist Low. ' : ''}${oldMrp ? 'Other MRP: not compared.' : ''}`}>
                  <td style={POP_TD}>{dmyOf(b.date)}</td>
                  <td style={{ ...POP_TD, textAlign: 'left', color: 'var(--sa-supplier)', fontWeight: b.by_supplier ? 800 : 500 }}>{b.supplier}{b.by_supplier ? ' ★' : ''}</td>
                  <td style={POP_TD}>{b.store_code}</td><td style={POP_TD}>{b.grn_no ?? '-'}</td>
                  <td style={POP_TD}>{n(b.qty)}</td><td style={POP_TD}>{n(b.free)}</td><td style={POP_TD}>{n(b.disc)}</td>
                  <td style={POP_TD}>{n(b.ptr)}</td>
                  <td style={{ ...POP_TD, fontWeight: 800, color: low ? 'var(--sa-good)' : undefined }}>{n(b.cost)}</td>
                  <td style={{ ...POP_TD, color: oldMrp ? 'var(--sa-bad)' : undefined }}>{n(b.mrp)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : <div style={{ color: 'var(--sa-muted)' }}>No supplier purchase in {d?.bill_days || 180} days (own warehouse/branches left out).</div>}
      <div style={{ color: 'var(--sa-muted)', marginTop: 6 }}>
        ★ the file's Low Supplier · green row = at the file Low Rate · faded row = other MRP (not used for Hist Low) · cost = PTR less discount, spread over free qty.
      </div>
    </div>
  );
}

function cellText(v) {
  if (v === null || v === undefined) return '';
  if (v instanceof Date) return v.toISOString().slice(0, 10);
  if (typeof v === 'object') {
    if (v.richText) return v.richText.map((t) => t.text).join('');
    if (v.result !== undefined) return cellText(v.result);
    if (v.text !== undefined) return String(v.text);
    return '';
  }
  return String(v).trim();
}

function parseCsv(text) {
  const rows = [];
  let row = [];
  let cur = '';
  let quoted = false;
  for (let i = 0; i < text.length; i += 1) {
    const c = text[i];
    if (quoted) {
      if (c === '"' && text[i + 1] === '"') { cur += '"'; i += 1; } else if (c === '"') quoted = false; else cur += c;
    } else if (c === '"') quoted = true;
    else if (c === ',') { row.push(cur.trim()); cur = ''; } else if (c === '\n' || c === '\r') {
      if (c === '\r' && text[i + 1] === '\n') i += 1;
      row.push(cur.trim()); rows.push(row); row = []; cur = '';
    } else cur += c;
  }
  if (cur || row.length) { row.push(cur.trim()); rows.push(row); }
  return rows;
}

// { sheets: [names], rowsOf(name) } for an .xlsx/.xlsm/.csv file.
async function openWorkbook(file) {
  if (/\.csv$/i.test(file.name)) {
    const rows = parseCsv(await file.text());
    return { sheets: ['CSV'], rowsOf: () => rows };
  }
  if (!/\.xlsx$|\.xlsm$/i.test(file.name)) throw new Error('Open an .xlsx or .csv file (save an old .xls as .xlsx first).');
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(await file.arrayBuffer());
  return {
    sheets: wb.worksheets.map((w) => w.name),
    rowsOf: (name) => {
      const ws = wb.getWorksheet(name);
      const rows = [];
      ws?.eachRow({ includeEmpty: false }, (r) => {
        const out = [];
        for (let c = 1; c <= r.cellCount; c += 1) out.push(cellText(r.getCell(c).value));
        out.rowNumber = r.number;
        rows.push(out);
      });
      return rows;
    },
    wb,
  };
}

const headerAt = (rows) => rows.findIndex((r) => r.some((h) => CODE_HEADS.includes(norm(h)) || NAME_HEADS.includes(norm(h))));

// Header row = the first row naming a code or product column.
function toItems(rows) {
  const at = headerAt(rows);
  if (at < 0) throw new Error('No header row with a Product Code or Product Name column was found on this sheet.');
  const heads = rows[at].map((h) => String(h || '').trim());
  const find = (list) => { for (const k of list) { const i = heads.findIndex((h) => norm(h) === k); if (i >= 0) return i; } return -1; };
  const ci = find(CODE_HEADS);
  const ni = find(NAME_HEADS);
  const qi = find(QTY_HEADS);
  const ki = find(CHECK_HEADS);
  const seen = new Set();
  const extra = heads.map((h, i) => ({ h: h || `Column ${i + 1}`, i }))
    .filter((x) => ![ci, ni, qi, ki].includes(x.i) && !SYNC_KEYS.has(norm(x.h)))
    .map((x) => { let h = x.h; while (seen.has(h)) h += ' '; seen.add(h); return { ...x, h }; });
  const items = rows.slice(at + 1)
    .filter((r) => (ci >= 0 && r[ci]) || (ni >= 0 && r[ni]))
    .map((r) => ({
      product_code: ci >= 0 ? r[ci] : '',
      product_name: ni >= 0 ? r[ni] : '',
      qty: qi >= 0 ? r[qi] : '',
      checked: ki >= 0 && /^(✓|y|yes|1|true|checked)$/i.test(String(r[ki] ?? '').trim()),
      rowNumber: r.rowNumber,
      extra: Object.fromEntries(extra.map((x) => [x.h, r[x.i] ?? ''])),
    }));
  return { items, heads: extra.map((x) => x.h), headerRow: rows[at].rowNumber };
}

function loadSaved() {
  try { return JSON.parse(localStorage.getItem(SAVE_KEY) || '{}') || {}; } catch { return {}; }
}
function save(all) {
  try { localStorage.setItem(SAVE_KEY, JSON.stringify(all)); } catch { /* storage full or blocked: the list still works this session */ }
}
function savedWidth() {
  try { return Number(localStorage.getItem(WIDTH_KEY)) || 0; } catch { return 0; }
}

function allCols(list) {
  return [...BASE_COLS, ...(list?.heads || []).map((h) => ({ key: `x:${h}`, label: h }))];
}
function defaultOrder(cols) {
  const excel = cols.filter((c) => c.key.startsWith('x:'));
  const taken = new Set();
  const lead = [];
  for (const m of LEAD) {
    let c;
    if (typeof m === 'string') c = cols.find((x) => x.key === m);
    else {
      const label = pickHead(excel.filter((x) => !taken.has(x.key)).map((x) => x.label), m);
      c = excel.find((x) => x.label === label);
    }
    if (c) { taken.add(c.key); lead.push(c); }
  }
  return [...lead, ...excel.filter((c) => !taken.has(c.key)), ...cols.filter((c) => !c.key.startsWith('x:') && !taken.has(c.key))];
}
// The grid's columns after Product in the user's order; new ones go to the end.
function orderedCols(list) {
  const cols = defaultOrder(allCols(list));
  const order = (list?.colOrder || []).filter((k) => cols.some((c) => c.key === k));
  if (!order.length) return cols;
  const out = order.map((k) => cols.find((c) => c.key === k));
  cols.forEach((c, i) => {
    if (order.includes(c.key)) return;
    const after = i > 0 ? out.findIndex((x) => x.key === cols[i - 1].key) : -1;
    out.splice(after + 1, 0, c);
  });
  return out;
}
function cellValue(r, key) {
  if (key === 'stock') return r.product_code == null ? '-' : n(r.total_stock);
  if (key === 'mrp') return n(r.mrp);
  const v = r.excel.extra?.[key.slice(2)];
  return v === '' || v === undefined ? '-' : v;
}

async function exportList(list, storeCode, plans = {}) {
  const cols = orderedCols(list).filter((c) => !(list.hidden || []).includes(c.key));
  const wb = new ExcelJS.Workbook();
  const ws = wb.addWorksheet('Stock Analysis');
  const heads = ['Product Code', 'Product Name', ...cols.map((c) => c.label.trim())];
  ws.addRow(heads).font = { bold: true };
  list.rows.forEach((r) => ws.addRow([
    r.product_code ?? r.excel.product_code, r.product_name || r.excel.product_name,
    ...cols.map((c) => {
      if (c.key === 'qty') return r.qty === '' || r.qty === undefined ? null : Number(r.qty);
      if (c.key === 'stock') return r.product_code == null ? null : Number(r.total_stock || 0);
      if (c.key === 'mrp') return r.mrp ?? null;
      if (c.key === 'engine') return plans[r.product_code]?.order_qty ?? null;
      if (c.key === 'class') return plans[r.product_code]?.label ?? '';
      if (c.key === 'hist') return plans[r.product_code]?.hist_low?.cost ?? null;
      return r.excel.extra?.[c.key.slice(2)] ?? '';
    }),
  ]));
  heads.forEach((h, i) => { ws.getColumn(i + 1).width = i === 1 ? 40 : Math.max(10, h.length + 2); });
  const blob = new Blob([await wb.xlsx.writeBuffer()], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${storeCode || 'Store'} Stock Analysis ${String(list.fileName || '').replace(/\.[^.]+$/, '')} ${new Date().toISOString().slice(0, 10)}.xlsx`;
  a.click();
  URL.revokeObjectURL(url);
}


export function StockAnalysisPage() {
  const { tenantId, storeId: headerStoreId, stores } = useAuth();
  const tenantStores = stores.filter((s) => String(s.tenant_id) === String(tenantId));
  const [storeId, setStoreId] = useState('');
  useEffect(() => {
    if (tenantStores.some((s) => String(s.store_id) === String(storeId))) return;
    const pick = tenantStores.find((s) => String(s.store_id) === String(headerStoreId)) || tenantStores[0];
    setStoreId(pick ? pick.store_id : '');
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId, headerStoreId, tenantStores.map((s) => s.store_id).join(',')]);
  const store = tenantStores.find((s) => String(s.store_id) === String(storeId)) || null;
  const storeCode = String(store?.store_code || '').trim();

  const [list, setList] = useState(null); // { fileName, sheets, sheet, heads, rows, colOrder, hidden }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [supFilter, setSupFilter] = useState('');
  const [histPop, setHistPop] = useState(null); // the rate quotes + bills popup
  useEffect(() => {
    if (!histPop) return undefined;
    const close = (e) => { if (e.type === 'mousedown' || e.key === 'Escape') setHistPop(null); };
    window.addEventListener('mousedown', close);
    window.addEventListener('keydown', close);
    return () => { window.removeEventListener('mousedown', close); window.removeEventListener('keydown', close); };
  }, [histPop]);
  const [labelFilter, setLabelFilter] = useState('all');
  const [showFilter, setShowFilter] = useState('all');
  const [selected, setSelected] = useState(-1);
  const [width, setWidth] = useState(savedWidth);
  const fileRef = useRef(null);
  const bookRef = useRef(null); // { file, book } of the file opened this session
  const [headerEl, setHeaderEl] = useState(null);
  const gridRef = useRef(null);
  const dragCol = useRef(null);

  useEffect(() => {
    let saved = storeId ? loadSaved()[storeId] || null : null;
    if (saved && !saved.qtyFilled) {
      const head = pickHead(saved.heads || [], LEAD[2]);
      saved = {
        ...saved, qtyFilled: true,
        rows: saved.rows.map((r) => (r.qty === '' || r.qty == null ? { ...r, qty: head ? qtyOf(r.excel?.extra?.[head]) : '' } : r)),
      };
      const all = loadSaved();
      all[storeId] = saved;
      save(all);
    }
    setList(saved);
    setSelected(-1);
    setError('');
  }, [storeId]);

  function keep(next) {
    setList(next);
    const all = loadSaved();
    if (next) all[storeId] = next; else delete all[storeId];
    save(all);
  }

  async function loadSheet(book, fileName, sheet, prev) {
    const { items, heads, headerRow } = toItems(book.rowsOf(sheet));
    if (!items.length) throw new Error('The sheet has no product rows under its header.');
    const res = await apiPost('/api/supplier-purchase-analysis/lookup-products', {
      tenant_id: tenantId,
      store_id: storeId,
      items: items.map(({ product_code, product_name }) => ({ product_code, product_name })),
    }, { timeoutMs: 120000 });
    const orderHead = pickHead(heads, LEAD[2]);
    const rows = (res.items || []).map((r, i) => ({
      ...r, excel: items[i], checked: items[i].checked,
      qty: qtyOf(items[i].qty) || (orderHead ? qtyOf(items[i].extra?.[orderHead]) : ''),
    }));
    // A layout belongs to its sheet: another sheet starts from the default.
    const same = prev && prev.fileName === fileName && prev.sheet === sheet;
    keep({
      fileName, sheets: book.sheets, sheet, heads, headerRow, rows, qtyFilled: true,
      filePath: bookRef.current?.path || prev?.filePath || '',
      colOrder: same ? prev.colOrder || [] : [], hidden: same ? prev.hidden || [] : [], loadedAt: new Date().toISOString(),
    });
    setSelected(rows.findIndex((r) => r.product_code != null));
  }

  async function run(job) {
    setBusy(true);
    setError('');
    try { await job(); } catch (e) { setError(e?.message || 'Could not read the file'); } finally { setBusy(false); }
  }

  function openFile(file) {
    if (!file || !storeId) return;
    run(async () => {
      const original = await file.arrayBuffer();
      const book = await openWorkbook(file);
      // file.path: Electron's full path of the picked file -- where edits are saved.
      bookRef.current = { file, book, wb: book.wb, path: file.path || '', original, backedUp: false };
      // First sheet that has a product header row.
      const sheet = book.sheets.find((name) => headerAt(book.rowsOf(name)) >= 0) || book.sheets[0];
      await loadSheet(book, file.name, sheet, list);
    }).finally(() => { if (fileRef.current) fileRef.current.value = ''; });
  }

  function changeSheet(sheet) {
    const opened = bookRef.current;
    if (!opened?.book || opened.file?.name !== list?.fileName) {
      setError('Load the file again to switch sheets.');
      return;
    }
    run(() => loadSheet(opened.book, opened.file.name, sheet, list));
  }

  // Once a list is loaded, every product's all-store detail is fetched in the
  // background (owner 2026-12-22: "immediately read product details, store in
  // cache"), so picking a row shows it at once.
  // Order qty engine (qty_engine.py): one call per 300 products once the list
  // is loaded; the plans stay in memory for the open page.
  const [plans, setPlans] = useState({});
  const [engine, setEngine] = useState({ busy: false, error: '' });
  const [aiTick, setAiTick] = useState(0); // > 0: asked again, skip the server's 10-min cache
  useEffect(() => {
    const codes = [...new Set((list?.rows || []).filter((r) => r.product_code != null).map((r) => r.product_code))];
    setPlans({});
    if (!tenantId || !storeId || !codes.length) return undefined;
    let stop = false;
    setEngine({ busy: true, error: '' });
    (async () => {
      try {
        for (let k = 0; k < codes.length && !stop; k += ENGINE_CHUNK) {
          const res = await apiPost('/api/supplier-purchase-analysis/qty-plan',
            { tenant_id: tenantId, store_id: storeId, product_codes: codes.slice(k, k + ENGINE_CHUNK), refresh: aiTick > 0 },
            { timeoutMs: 240000 });
          if (!stop) setPlans((cur) => ({ ...cur, ...(res.plans || {}) }));
        }
        if (!stop) setEngine({ busy: false, error: '' });
      } catch (e) {
        if (!stop) setEngine({ busy: false, error: e?.message || 'Order qty engine failed' });
      }
    })();
    return () => { stop = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId, storeId, list?.loadedAt, aiTick]);

  // AI mode: the AI qty goes into every Order box not checked yet.
  function applyEngineQty() {
    if (!list?.rows?.length) return;
    // eslint-disable-next-line no-alert
    if (!window.confirm('AI mode: put the AI qty into every Order box not checked yet? Rows you edited or checked (✓) keep their qty.')) return;
    keep({ ...list, rows: list.rows.map((r) => (plans[r.product_code] && !r.checked ? { ...r, qty: String(plans[r.product_code].order_qty) } : r)) });
  }

  const [ready, setReady] = useState({ done: 0, total: 0 });
  useEffect(() => {
    const codes = [...new Set((list?.rows || []).filter((r) => r.product_code != null).map((r) => r.product_code))];
    if (!tenantId || !storeId || !codes.length) { setReady({ done: 0, total: 0 }); return undefined; }
    let stop = false;
    // 6 months: the sales trend Stock Analysis shows (ProductStoreDetails compact).
    let done = codes.filter((c) => productDetailCached(tenantId, storeId, c, 6)).length;
    const queue = codes.filter((c) => !productDetailCached(tenantId, storeId, c, 6));
    setReady({ done, total: codes.length });
    const worker = async () => {
      while (!stop && queue.length) {
        const code = queue.shift();
        try { await loadProductDetail(tenantId, storeId, code, 6); } catch { /* shown when the row is opened */ }
        if (!stop) { done += 1; setReady({ done, total: codes.length }); }
      }
    };
    for (let k = 0; k < PREFETCH_WORKERS; k += 1) worker();
    return () => { stop = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [tenantId, storeId, list?.loadedAt]);

  const cols = useMemo(() => orderedCols(list).filter((c) => !(list?.hidden || []).includes(c.key)), [list]);
  const needle = search.trim().toLowerCase();
  const supHead = supplierHead(list);
  const rHead = rateHead(list);
  const supOf = (r) => String(r.excel.extra?.[supHead] ?? '').trim();
  const supOptions = useMemo(() => {
    const count = new Map();
    for (const r of list?.rows || []) { const s = supHead ? supOf(r) : ''; if (s) count.set(s, (count.get(s) || 0) + 1); }
    return [...count.entries()].sort((a, b) => a[0].localeCompare(b[0]));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [list, supHead]);
  useEffect(() => { if (supFilter && !supOptions.some(([s]) => s === supFilter)) setSupFilter(''); }, [supOptions, supFilter]);
  const shown = useMemo(() => (list?.rows || [])
    .map((r, i) => ({ r, i }))
    .filter(({ r }) => !needle || String(r.product_name || r.excel.product_name || '').toLowerCase().includes(needle)
      || String(r.product_code ?? r.excel.product_code ?? '').startsWith(needle))
    .filter(({ r }) => !supFilter || supOf(r) === supFilter)
    .filter(({ r }) => {
      if (labelFilter === 'all') return true;
      const pl = plans[r.product_code];
      if (!pl) return false;
      return labelFilter === 'NIL' ? (pl.flags || []).includes('NIL_RISK') : pl.class === labelFilter;
    })
    .filter(({ r }) => {
      if (showFilter === 'all') return true;
      if (showFilter === 'checked') return !!r.checked;
      if (showFilter === 'unchecked') return !r.checked;
      if (showFilter === 'rate_high') {
        const chk = rateCheck(r.excel.extra?.[rHead], plans[r.product_code]?.hist_low);
        return !!chk && chk.over > 0.005;
      }
      if (showFilter === 'rate_doubt') return !!rateCheck(r.excel.extra?.[rHead], plans[r.product_code]?.hist_low)?.doubt;
      const q = Number(r.qty) || 0;
      if (showFilter === 'ordered') return q > 0;
      const ai = plans[r.product_code]?.order_qty;
      if (ai === undefined || ai === null) return false;
      if (showFilter === 'ai_more') return ai > q;
      if (showFilter === 'ai_less') return ai < q;
      return showFilter === 'ai_zero' && ai === 0 && q > 0;
    // eslint-disable-next-line react-hooks/exhaustive-deps
    }), [list, needle, supFilter, supHead, rHead, labelFilter, showFilter, plans]);
  const filtering = !!(needle || supFilter || labelFilter !== 'all' || showFilter !== 'all');
  const current = list?.rows?.[selected];
  const unmatched = (list?.rows || []).filter((r) => r.product_code == null).length;
  const ordered = (list?.rows || []).filter((r) => Number(r.qty) > 0).length;

  // One row changed from the latest list (functional, so a quick edit then
  // Enter never works on a stale copy).
  // The rate popup (quotes + bills) for one row, from Low Rate or Hist Low.
  function openRates(e, r, i, name) {
    e.stopPropagation();
    setSelected(i);
    const b = e.currentTarget.getBoundingClientRect();
    setHistPop({ plan: plans[r.product_code], name, code: r.product_code, rate: rHead ? r.excel.extra?.[rHead] : '',
      supplier: supHead ? supOf(r) : '', x: b.left, y: b.bottom });
  }

  function updateRow(i, patch) {
    setList((cur) => {
      if (!cur?.rows?.[i]) return cur;
      if (Object.keys(patch).every((k) => cur.rows[i][k] === patch[k])) return cur;
      const rows = cur.rows.slice();
      rows[i] = { ...rows[i], ...patch };
      const next = { ...cur, rows };
      const all = loadSaved();
      all[storeId] = next;
      save(all);
      return next;
    });
  }

  // A qty the buyer types (or takes from AI for one row) marks the row
  // checked, so AI mode leaves it alone (owner 2026-12-22: "AI mode must not
  // change the user's edits, checked products not marked").
  function setQty(i, value) {
    updateRow(i, { qty: value.replace(/[^0-9.]/g, ''), checked: true });
  }

  // One row's Order box takes its AI qty (owner: "edit mode also allow assign
  // AI qty"): click the AI Qty cell, press A in the box, or the AI line's button.
  function useAiQty(i) {
    const pl = plans[list?.rows?.[i]?.product_code];
    if (pl) setQty(i, String(pl.order_qty));
  }

  // Checked = the buyer confirmed the row's qty (Enter in the box, or the
  // tick), like Qty Check in Procurement; kept in the file's MediQ Checked column.
  function setChecked(i, value) {
    updateRow(i, { checked: value });
  }

  // Moving on from a row checks it, qty changed or not (owner 2026-12-22):
  // the buyer has seen it. Arrow keys, Enter and clicking another row all count.
  const prevSel = useRef(-1);
  useEffect(() => { prevSel.current = -1; }, [storeId, list?.loadedAt]);
  useEffect(() => {
    const p = prevSel.current;
    prevSel.current = selected;
    if (p >= 0 && selected >= 0 && p !== selected) setChecked(p, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected]);

  // Every change is written into the Excel file SAVE_DELAY_MS after the last
  // edit. After an app restart the workbook is read again from its path.
  const [saved, setSaved] = useState({ at: null, error: '' });
  useEffect(() => {
    if (!list?.filePath || bookRef.current?.wb || !canWriteBack()) return;
    reopenWorkbook(list.filePath)
      .then((wb) => { if (wb && !bookRef.current) bookRef.current = { wb, path: list.filePath, original: null, backedUp: true }; })
      .catch(() => {});
  }, [list?.filePath]);
  useEffect(() => {
    const opened = bookRef.current;
    if (!list?.rows?.length || !opened?.wb || !opened.path || !canWriteBack()) return undefined;
    const timer = setTimeout(() => {
      writeBack({ opened, list, plans })
        .then((at) => setSaved({ at, error: '' }))
        .catch((e) => setSaved((cur) => ({ ...cur, error: /EBUSY|EPERM|locked|busy/i.test(String(e?.message))
          ? 'Close the file in Excel to save -- your edits are kept here.' : (e?.message || 'Could not save the Excel file') })));
    }, SAVE_DELAY_MS);
    return () => clearTimeout(timer);
  }, [list, plans]);

  function dropCol(target) {
    const from = dragCol.current;
    dragCol.current = null;
    if (!from || from === target) return;
    const keys = orderedCols(list).map((c) => c.key).filter((k) => k !== from);
    keys.splice(keys.indexOf(target), 0, from);
    keep({ ...list, colOrder: keys });
  }

  function toggleCol(key) {
    const hidden = list.hidden || [];
    keep({ ...list, hidden: hidden.includes(key) ? hidden.filter((k) => k !== key) : [...hidden, key] });
  }

  function startResize(e) {
    e.preventDefault();
    const x0 = e.clientX;
    const w0 = width || defaultListWidth(cols);
    let w = w0;
    const onMove = (ev) => { w = Math.min(1400, Math.max(320, w0 + ev.clientX - x0)); setWidth(w); };
    const onUp = () => {
      window.removeEventListener('mousemove', onMove);
      window.removeEventListener('mouseup', onUp);
      try { localStorage.setItem(WIDTH_KEY, String(w)); } catch { /* width is a convenience */ }
    };
    window.addEventListener('mousemove', onMove);
    window.addEventListener('mouseup', onUp);
  }

  function move(step) {
    const pos = shown.findIndex((x) => x.i === selected);
    const next = shown[Math.min(shown.length - 1, Math.max(0, pos + step))];
    if (!next) return;
    setSelected(next.i);
    gridRef.current?.querySelector(`[data-row="${next.i}"]`)?.scrollIntoView({ block: 'nearest' });
  }

  function onGridKey(e) {
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') {
      e.preventDefault();
      move(e.key === 'ArrowDown' ? 1 : -1);
      if (e.target.tagName === 'INPUT') setTimeout(() => gridRef.current?.querySelector('tr.ow-row-sel input')?.focus(), 0);
    } else if (e.key === 'Enter' && e.target.tagName === 'INPUT') {
      e.preventDefault();
      if (selected >= 0) setChecked(selected, true);
      move(1);
      setTimeout(() => gridRef.current?.querySelector('tr.ow-row-sel input')?.select(), 0);
    }
  }

  return (
    <PageLayout
      title="Stock Analysis"
      description={list ? `${list.fileName}${list.sheets?.length > 1 ? ` (${list.sheet})` : ''} · ${list.rows.length} products${filtering ? ` (${shown.length} shown)` : ''} · ${unmatched} not found in ${storeCode} · ${ordered} with an order qty${ready.total ? ` · details ready ${ready.done}/${ready.total}` : ''}${engine.busy ? ' · AI working…' : Object.keys(plans).length ? ` · AI: ${Object.values(plans).filter((p) => p.order_qty > 0).length} to order` : ''} · ${list.rows.filter((r) => r.checked).length} checked${saved.error ? ` · ${saved.error}` : saved.at ? ` · saved to Excel ${saved.at.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit' })}` : list.filePath ? '' : ' · Excel save needs the desktop app'}` : 'Load a product list from Excel, then pick a product to see it in every store.'}
      dense
    >
      <div className="ntm-supplier-stock__toolbar">
        <label>
          Store
          <select value={storeId} onChange={(e) => setStoreId(e.target.value)}>
            {tenantStores.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_code ? `${String(s.store_code).trim()} - ` : ''}{s.store_name}</option>)}
          </select>
        </label>
        <button type="button" className="ntm-button ntm-button--primary" disabled={!storeId || busy} onClick={() => fileRef.current?.click()}>
          {busy ? 'Loading…' : 'Load Excel'}
        </button>
        <input ref={fileRef} type="file" accept=".xlsx,.xlsm,.csv" hidden onChange={(e) => openFile(e.target.files?.[0])} />
        {list?.sheets?.length > 1 ? (
          <label>
            Sheet
            <select value={list.sheet} disabled={busy} onChange={(e) => changeSheet(e.target.value)}>
              {list.sheets.map((name) => <option key={name} value={name}>{name}</option>)}
            </select>
          </label>
        ) : null}
        <label>
          Search
          <input type="text" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Product name or code…" autoComplete="off" disabled={!list} />
        </label>
        {list ? (
          <>
            <label>
              Supplier
              <select value={supFilter} onChange={(e) => setSupFilter(e.target.value)} disabled={!supOptions.length} style={{ maxWidth: 220 }}
                title={supHead ? `From the file's ${supHead} column` : 'The file has no supplier column'}>
                <option value="">All suppliers</option>
                {supOptions.map(([s, k]) => <option key={s} value={s}>{s} ({k})</option>)}
              </select>
            </label>
            <label>
              AI label
              <select value={labelFilter} onChange={(e) => setLabelFilter(e.target.value)} disabled={!Object.keys(plans).length}>
                {LABEL_FILTERS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </label>
            <label>
              Show
              <select value={showFilter} onChange={(e) => setShowFilter(e.target.value)}>
                {SHOW_FILTERS.map(([v, t]) => <option key={v} value={v}>{t}</option>)}
              </select>
            </label>
            {filtering ? (
              <button type="button" className="ntm-button" style={{ alignSelf: 'flex-end' }}
                title="Clear search and filters" onClick={() => { setSearch(''); setSupFilter(''); setLabelFilter('all'); setShowFilter('all'); }}>
                {shown.length} of {list.rows.length} · Clear filters
              </button>
            ) : null}
          </>
        ) : null}
        {list ? (
          <details style={{ position: 'relative', alignSelf: 'flex-end' }}>
            <summary className="ntm-button" style={{ listStyle: 'none' }}>Columns</summary>
            <div style={{ position: 'absolute', zIndex: 20, background: 'var(--ntm-elevated, #fff)', border: '1px solid var(--ntm-border, #ccc)', borderRadius: 6, padding: 8, minWidth: 200, maxHeight: 360, overflow: 'auto', boxShadow: '0 6px 18px rgba(0,0,0,0.18)' }}>
              {orderedCols(list).map((c) => (
                <label key={c.key} style={{ display: 'flex', gap: 6, alignItems: 'center', whiteSpace: 'nowrap', fontSize: 12 }}>
                  <input type="checkbox" checked={!(list.hidden || []).includes(c.key)} onChange={() => toggleCol(c.key)} />
                  {c.label}
                </label>
              ))}
              <button type="button" className="ntm-button" style={{ marginTop: 6 }} onClick={() => keep({ ...list, colOrder: [], hidden: [] })}>Reset layout</button>
            </div>
          </details>
        ) : null}
        <button type="button" className="ntm-button" disabled={!list?.rows?.length || engine.busy || !Object.keys(plans).length}
          title="Fill every Order box not checked yet with the AI qty; rows you edited are checked and kept" onClick={applyEngineQty}>
          {engine.busy ? 'AI working…' : 'AI mode'}
        </button>
        <button type="button" className="ntm-button" disabled={!list?.rows?.length || engine.busy}
          title="Work the AI qty out again from the latest stock and sales" onClick={() => setAiTick((t) => t + 1)}>
          ↻ AI
        </button>
        <button type="button" className="ntm-button" disabled={!list?.rows?.length} onClick={() => exportList(list, storeCode, plans)}>
          Export
        </button>
        <button type="button" className="ntm-button" disabled={!list} onClick={() => { keep(null); setSelected(-1); setSearch(''); bookRef.current = null; }}>
          Clear
        </button>
      </div>
      {error ? <div role="alert" className="ntm-supplier-stock__import-status">{error}</div> : null}

      {!tenantId ? (
        <EmptyState title="Select a tenant" description="Choose a tenant in the header." />
      ) : !list ? (
        <EmptyState title="No product list" description="Load an Excel file with a Product Code or Product Name column. Columns start as Packing, Instant Order Qty, Order Qty, Low Rate, Supplier, then the rest." />
      ) : (
        <div style={{ display: 'flex', flexDirection: 'column', gap: 6, height: 'calc(100vh - 190px)', minHeight: 0 }}>
        {/* the picked product's bar, full width above the list (owner 2026-12-22) */}
        <div ref={setHeaderEl} style={{ flex: '0 0 auto' }} />
        <div style={{ display: 'flex', minHeight: 0, flex: 1 }}>
          <style>{GRID_CSS + SA_THEME_CSS}</style>
          {histPop ? <div onMouseDown={(e) => e.stopPropagation()}><RatePopup pop={histPop} tenantId={tenantId} storeId={storeId} onClose={() => setHistPop(null)} /></div> : null}
          <div className="ow-screen" style={{ flex: `0 0 ${width || defaultListWidth(cols)}px`, minWidth: 0 }}>
            <div className="ow-grid" ref={gridRef} onKeyDown={onGridKey} tabIndex={0} style={{ outline: 'none' }}>
              <table className="ow-fixed sa-grid"
                style={{ tableLayout: 'fixed', width: `${SNO_WIDTH + TICK_WIDTH + NAME_WIDTH + cols.reduce((t, c) => t + colWidth(c), 0)}px` }}>
                <colgroup>
                  <col style={{ width: `${SNO_WIDTH}px` }} />
                  <col style={{ width: `${TICK_WIDTH}px` }} />
                  <col style={{ width: `${NAME_WIDTH}px` }} />
                  {cols.map((c) => <col key={c.key} style={{ width: `${colWidth(c)}px` }} />)}
                </colgroup>
                <thead>
                  <tr>
                    <th className="ow-num">S.No</th>
                    <th title="Checked: the qty is confirmed (Enter in the box). Saved in the file's MediQ Checked column.">✓</th>
                    <th>Product</th>
                    {cols.map((c) => {
                      const text = norm(c.label).includes('supplier') || c.key === 'class';
                      return (
                        <th key={c.key} className={text ? undefined : 'ow-num'} draggable
                          style={{ cursor: 'grab', color: inkOf(c) }}
                          title={c.key === 'qty' ? "Quantity to order now: starts at the file's total order qty, saved on this PC and included in Export. Drag to move." : `${c.label} - drag to move`}
                          onDragStart={() => { dragCol.current = c.key; }} onDragOver={(e) => e.preventDefault()} onDrop={() => dropCol(c.key)}>
                          {c.key === 'qty' ? 'Order' : shortLabel(c.label)}
                        </th>
                      );
                    })}
                  </tr>
                </thead>
                <tbody>
                  {shown.map(({ r, i }, pos) => {
                    const name = r.product_name || r.excel.product_name || '-';
                    const code = r.product_code ?? r.excel.product_code;
                    const missing = r.product_code == null;
                    return (
                      <tr key={i} data-row={i} className={i === selected ? 'ow-row-sel' : undefined} onClick={() => setSelected(i)}
                        style={{ cursor: 'pointer', opacity: missing ? 0.55 : 1 }}>
                        <td className="ow-num">{pos + 1}</td>
                        <td style={{ textAlign: 'center', cursor: 'pointer', padding: 0 }}
                          title={r.checked ? 'Checked -- click to uncheck' : 'Click to mark checked'}
                          onClick={(e) => { e.stopPropagation(); setChecked(i, !r.checked); }}>
                          {r.checked
                            ? <span style={{ color: 'var(--sa-qty)', fontWeight: 800 }}>{CHECK_MARK}</span>
                            : <span style={{ color: 'var(--sa-muted)', opacity: 0.6 }}>–</span>}
                        </td>
                        <td title={`${name}${code ? ` - ${code}` : ''}${missing ? ` - not found in ${storeCode}` : ''}`} style={{ fontWeight: 600 }}>
                          {missing ? <span style={{ color: 'var(--nx-danger-ink, #b91c1c)', marginRight: 4 }}>●</span> : null}
                          {name}
                        </td>
                        {cols.map((c) => {
                          if (c.key === 'qty') {
                            return (
                              <td key="qty" className="ow-num">
                                <input className="ow-qty" type="text" inputMode="decimal" value={r.qty ?? ''} onChange={(e) => setQty(i, e.target.value)}
                                  onKeyDown={(e) => { if (e.key === 'a' || e.key === 'A') { e.preventDefault(); useAiQty(i); } }}
                                  onFocus={(e) => { setSelected(i); e.target.select(); }} style={{ width: 48, color: INK.qty, fontWeight: 700 }}
                                  title="Order qty in packs (strips). Typing checks the row (AI mode keeps it). Press A for the AI qty, Enter for the next row."
                                  aria-label={`Order qty for ${name}`} />
                              </td>
                            );
                          }
                          if (c.key === 'engine') {
                            const pl = plans[r.product_code];
                            return (
                              <td key="engine" className="ow-num" title={pl ? `Click: Order = ${n(pl.order_qty)} packs\n${pl.analysis}` : undefined}
                                style={{ color: INK.engine, fontWeight: 700, cursor: pl ? 'copy' : undefined }}
                                onClick={pl ? (e) => { e.stopPropagation(); setSelected(i); useAiQty(i); } : undefined}>
                                {missing ? '-' : pl ? n(pl.order_qty) : '…'}
                              </td>
                            );
                          }
                          if (c.key === 'class') {
                            return <td key="class">{missing ? '-' : <EngineChip plan={plans[r.product_code]} small />}</td>;
                          }
                          if (c.key === 'hist') {
                            const h = plans[r.product_code]?.hist_low;
                            return (
                              <td key="hist" className="ow-num" title={histText(h)}
                                style={{ color: INK.rate, fontWeight: 600, cursor: missing ? undefined : 'pointer', textDecoration: h ? 'underline dotted' : undefined }}
                                onClick={missing ? undefined : (e) => openRates(e, r, i, name)}>
                                {missing ? '-' : plans[r.product_code] ? (h ? n(h.cost) : '-') : '…'}
                              </td>
                            );
                          }
                          const text = norm(c.label).includes('supplier');
                          const v = cellValue(r, c.key);
                          if (rHead && c.key === `x:${rHead}`) {
                            const h = plans[r.product_code]?.hist_low;
                            const chk = rateCheck(v, h);
                            return (
                              <td key={c.key} className="ow-num" style={{ color: chk?.ink || inkOf(c), fontWeight: 700, cursor: missing ? undefined : 'pointer', textDecoration: missing ? undefined : 'underline dotted' }}
                                onClick={missing ? undefined : (e) => openRates(e, r, i, name)}
                                title={chk ? `${v} is ${chk.doubt ? `${(-chk.over * 100).toFixed(0)}% BELOW anything bought -- no bill supports it, check the rate` : chk.over > 0 ? `${(chk.over * 100).toFixed(1)}% above` : 'at or below'} the lowest bought.\n${histText(h)}` : `${v}\nClick for supplier quotes and the supply history.`}>
                                {v}{chk && chk.over > 0.02 ? ' ▲' : chk?.doubt ? ' ?' : ''}
                              </td>
                            );
                          }
                          return <td key={c.key} className={text ? undefined : 'ow-num'} title={String(v)} style={{ color: inkOf(c), fontWeight: inkOf(c) ? 600 : undefined }}>{v}</td>;
                        })}
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          </div>
          <div role="separator" aria-orientation="vertical" title="Drag to resize" onMouseDown={startResize}
            style={{ flex: '0 0 6px', cursor: 'col-resize', background: 'var(--ntm-border, #cbd5e1)', margin: '0 4px', borderRadius: 3 }} />
          <div style={{ flex: 1, minWidth: 0, overflowX: 'auto', overflowY: 'hidden', display: 'flex', flexDirection: 'column' }}>
            {current && current.product_code != null ? (
              <>
                <div style={{ flex: '1 1 auto', minHeight: 0 }}>
                  <ProductStoreDetails tenantId={tenantId} compact headerTarget={headerEl}
                    item={{ product: current.product_name, product_code: current.product_code, wh_store_id: storeId }} />
                </div>
                {/* one line under the store rows (owner: it wasted space on top) */}
                <div style={{ flex: '0 0 auto' }}>
                  <EngineCard plan={plans[current.product_code]} loading={engine.busy} error={engine.error}
                    qty={current.qty} onUse={() => useAiQty(selected)} />
                </div>
              </>
            ) : (
              <EmptyState title="Pick a product" description={current ? `This row was not found in ${storeCode}.` : 'Select a product on the left (arrow keys move).'} />
            )}
          </div>
        </div>
        </div>
      )}
    </PageLayout>
  );
}

export default StockAnalysisPage;
