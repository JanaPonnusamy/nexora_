// Stock Analysis (Procurement) — the VB "Stock Enquiry With Non Moving"
// screen (D:\VBDOTNET\NMStock Analysis): load a product list from Excel,
// pick a product and see it in every store the way Supplier Stock shows a
// product (stock, trend, batches, purchase and billing history), with an
// Instant Order Qty column typed per row and exported with the list.
//
// Codes in the file are the chosen store's product codes; a row without a
// code is matched by exact product name. The list and the typed quantities
// are kept per store in this PC's browser storage until Clear.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import ExcelJS from 'exceljs';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { apiPost } from '../../api/client.js';
import { EmptyState } from '../../components/states/EmptyState.jsx';
import { ProductStoreDetails } from '../supplier-stock/WarehouseReceiptsAnalysis.jsx';

const SAVE_KEY = 'mediq.stockAnalysis.v1';
const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const n = (v) => (v === null || v === undefined || v === '' ? '-' : inr.format(Number(v)));

const norm = (h) => String(h || '').toLowerCase().replace(/[^a-z]/g, '');
const CODE_HEADS = ['productcode', 'pcode', 'code', 'prodcode', 'itemcode'];
const NAME_HEADS = ['productname', 'pname', 'product', 'name', 'itemname', 'item', 'description'];
const QTY_HEADS = ['instantorderqty', 'instantqty', 'orderqty', 'qty', 'quantity', 'order'];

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

async function readSheet(file) {
  if (/\.csv$/i.test(file.name)) return parseCsv(await file.text());
  if (!/\.xlsx$|\.xlsm$/i.test(file.name)) throw new Error('Open an .xlsx or .csv file (save an old .xls as .xlsx first).');
  const wb = new ExcelJS.Workbook();
  await wb.xlsx.load(await file.arrayBuffer());
  const ws = wb.worksheets[0];
  if (!ws) return [];
  const rows = [];
  ws.eachRow({ includeEmpty: false }, (r) => {
    const out = [];
    for (let c = 1; c <= r.cellCount; c += 1) out.push(cellText(r.getCell(c).value));
    rows.push(out);
  });
  return rows;
}

// Header row = the first row naming a code or product column.
function toItems(rows) {
  const at = rows.findIndex((r) => r.some((h) => CODE_HEADS.includes(norm(h)) || NAME_HEADS.includes(norm(h))));
  if (at < 0) throw new Error('No header row with a Product Code or Product Name column was found.');
  const heads = rows[at].map((h) => String(h || '').trim());
  const find = (list) => { for (const k of list) { const i = heads.findIndex((h) => norm(h) === k); if (i >= 0) return i; } return -1; };
  const ci = find(CODE_HEADS);
  const ni = find(NAME_HEADS);
  const qi = find(QTY_HEADS);
  const extra = heads.map((h, i) => ({ h, i })).filter((x) => x.h && ![ci, ni, qi].includes(x.i)).slice(0, 4);
  const items = rows.slice(at + 1)
    .filter((r) => (ci >= 0 && r[ci]) || (ni >= 0 && r[ni]))
    .map((r) => ({
      product_code: ci >= 0 ? r[ci] : '',
      product_name: ni >= 0 ? r[ni] : '',
      qty: qi >= 0 ? r[qi] : '',
      extra: Object.fromEntries(extra.map((x) => [x.h, r[x.i] ?? ''])),
    }));
  return { items, extraHeads: extra.map((x) => x.h) };
}

function loadSaved() {
  try { return JSON.parse(localStorage.getItem(SAVE_KEY) || '{}') || {}; } catch { return {}; }
}
function save(all) {
  try { localStorage.setItem(SAVE_KEY, JSON.stringify(all)); } catch { /* storage full or blocked: the list still works this session */ }
}

async function exportList(rows, extraHeads, storeCode, fileName) {
  const wb = new ExcelJS.Workbook();
  const ws = wb.addWorksheet('Stock Analysis');
  const heads = ['Product Code', 'Product Name', 'Stock', 'MRP', ...extraHeads, 'Instant Order Qty'];
  ws.addRow(heads).font = { bold: true };
  rows.forEach((r) => ws.addRow([
    r.product_code ?? r.excel.product_code, r.product_name || r.excel.product_name,
    r.product_code == null ? null : Number(r.total_stock || 0), r.mrp ?? null,
    ...extraHeads.map((h) => r.excel.extra?.[h] ?? ''),
    r.qty === '' || r.qty === undefined ? null : Number(r.qty),
  ]));
  heads.forEach((h, i) => { ws.getColumn(i + 1).width = i === 1 ? 40 : Math.max(10, h.length + 2); });
  const blob = new Blob([await wb.xlsx.writeBuffer()], { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `${storeCode || 'Store'} Stock Analysis ${String(fileName || '').replace(/\.[^.]+$/, '')} ${new Date().toISOString().slice(0, 10)}.xlsx`;
  a.click();
  URL.revokeObjectURL(url);
}

const th = { position: 'sticky', top: 0, background: 'var(--ntm-surface-2, #12384d)', fontSize: 11, padding: '4px 6px', textAlign: 'right', zIndex: 1 };
const td = { padding: '3px 6px', textAlign: 'right', whiteSpace: 'nowrap', fontVariantNumeric: 'tabular-nums' };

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

  const [list, setList] = useState(null); // { fileName, extraHeads, rows }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(-1);
  const fileRef = useRef(null);
  const gridRef = useRef(null);

  useEffect(() => {
    setList(storeId ? loadSaved()[storeId] || null : null);
    setSelected(-1);
    setError('');
  }, [storeId]);

  function keep(next) {
    setList(next);
    const all = loadSaved();
    if (next) all[storeId] = next; else delete all[storeId];
    save(all);
  }

  async function openFile(file) {
    if (!file || !storeId) return;
    setBusy(true);
    setError('');
    try {
      const { items, extraHeads } = toItems(await readSheet(file));
      if (!items.length) throw new Error('The file has no product rows under its header.');
      const res = await apiPost('/api/supplier-purchase-analysis/lookup-products', {
        tenant_id: tenantId,
        store_id: storeId,
        items: items.map(({ product_code, product_name }) => ({ product_code, product_name })),
      }, { timeoutMs: 120000 });
      const rows = (res.items || []).map((r, i) => ({ ...r, excel: items[i], qty: items[i].qty ?? '' }));
      keep({ fileName: file.name, extraHeads, rows, loadedAt: new Date().toISOString() });
      setSelected(rows.findIndex((r) => r.product_code != null));
    } catch (e) {
      setError(e?.message || 'Could not read the file');
    } finally {
      setBusy(false);
      if (fileRef.current) fileRef.current.value = '';
    }
  }

  const needle = search.trim().toLowerCase();
  const shown = useMemo(() => (list?.rows || [])
    .map((r, i) => ({ r, i }))
    .filter(({ r }) => !needle || String(r.product_name || r.excel.product_name || '').toLowerCase().includes(needle)
      || String(r.product_code ?? r.excel.product_code ?? '').startsWith(needle)), [list, needle]);
  const current = list?.rows?.[selected];
  const unmatched = (list?.rows || []).filter((r) => r.product_code == null).length;
  const ordered = (list?.rows || []).filter((r) => Number(r.qty) > 0).length;

  function setQty(i, value) {
    const rows = list.rows.slice();
    rows[i] = { ...rows[i], qty: value.replace(/[^0-9.]/g, '') };
    keep({ ...list, rows });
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
      if (e.target.tagName === 'INPUT') setTimeout(() => gridRef.current?.querySelector('tr.is-selected input')?.focus(), 0);
    } else if (e.key === 'Enter' && e.target.tagName === 'INPUT') {
      e.preventDefault();
      move(1);
      setTimeout(() => gridRef.current?.querySelector('tr.is-selected input')?.select(), 0);
    }
  }

  return (
    <PageLayout
      title="Stock Analysis"
      description={list ? `${list.fileName} · ${list.rows.length} products · ${unmatched} not found in ${storeCode} · ${ordered} with an order qty` : 'Load a product list from Excel, then pick a product to see it in every store.'}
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
        <label>
          Search
          <input type="text" value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Product name or code…" autoComplete="off" disabled={!list} />
        </label>
        <button type="button" className="ntm-button" disabled={!list?.rows?.length} onClick={() => exportList(list.rows, list.extraHeads || [], storeCode, list.fileName)}>
          Export
        </button>
        <button type="button" className="ntm-button" disabled={!list} onClick={() => { keep(null); setSelected(-1); setSearch(''); }}>
          Clear
        </button>
      </div>
      {error ? <div role="alert" className="ntm-supplier-stock__import-status">{error}</div> : null}

      {!tenantId ? (
        <EmptyState title="Select a tenant" description="Choose a tenant in the header." />
      ) : !list ? (
        <EmptyState title="No product list" description="Load an Excel file with a Product Code or Product Name column. A Qty column, if present, fills Instant Order Qty." />
      ) : (
        <div style={{ display: 'flex', gap: 8, minHeight: 0, flex: 1, height: 'calc(100vh - 190px)' }}>
          <div ref={gridRef} onKeyDown={onGridKey} tabIndex={0} style={{ flex: '0 0 520px', overflow: 'auto', outline: 'none' }}>
            <table className="ms-table" style={{ fontSize: 12, width: '100%' }}>
              <thead>
                <tr>
                  <th style={{ ...th, textAlign: 'left' }}>Product</th>
                  <th style={th}>Stock</th>
                  <th style={th}>MRP</th>
                  {(list.extraHeads || []).map((h) => <th key={h} style={th}>{h}</th>)}
                  <th style={{ ...th, color: '#4ade80' }} title="Quantity to order now; saved on this PC and included in Export">Instant Order Qty</th>
                </tr>
              </thead>
              <tbody>
                {shown.map(({ r, i }) => (
                  <tr key={i} data-row={i} className={i === selected ? 'is-selected' : ''} onClick={() => setSelected(i)}
                    style={{ cursor: 'pointer', background: i === selected ? 'rgba(59,130,246,0.22)' : undefined, opacity: r.product_code == null ? 0.6 : 1 }}>
                    <td style={{ ...td, textAlign: 'left', whiteSpace: 'normal' }}>
                      {r.product_name || r.excel.product_name || '-'}
                      <div style={{ fontSize: 10, opacity: 0.7 }}>
                        {r.product_code ?? r.excel.product_code}
                        {r.product_code == null ? <b style={{ color: '#f59e0b', marginLeft: 6 }}>not found in {storeCode}</b> : null}
                      </div>
                    </td>
                    <td style={td}>{r.product_code == null ? '-' : n(r.total_stock)}</td>
                    <td style={td}>{n(r.mrp)}</td>
                    {(list.extraHeads || []).map((h) => <td key={h} style={td}>{r.excel.extra?.[h] || '-'}</td>)}
                    <td style={td}>
                      <input type="text" inputMode="decimal" value={r.qty ?? ''} onChange={(e) => setQty(i, e.target.value)}
                        onFocus={() => setSelected(i)} style={{ width: 64, textAlign: 'right' }} aria-label={`Instant order qty for ${r.product_name || r.excel.product_name}`} />
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>
            {current && current.product_code != null ? (
              <ProductStoreDetails tenantId={tenantId}
                item={{ product: current.product_name, product_code: current.product_code, wh_store_id: storeId }} />
            ) : (
              <EmptyState title="Pick a product" description={current ? `This row was not found in ${storeCode}.` : 'Select a product on the left (arrow keys move).'} />
            )}
          </div>
        </div>
      )}
    </PageLayout>
  );
}

export default StockAnalysisPage;
