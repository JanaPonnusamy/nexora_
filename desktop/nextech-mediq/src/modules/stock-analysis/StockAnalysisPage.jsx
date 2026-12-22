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
import { ProductStoreDetails } from '../supplier-stock/WarehouseReceiptsAnalysis.jsx';

const SAVE_KEY = 'mediq.stockAnalysis.v3';
const WIDTH_KEY = 'mediq.stockAnalysis.listWidth';
const inr = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const n = (v) => (v === null || v === undefined || v === '' ? '-' : inr.format(Number(v)));

const norm = (h) => String(h || '').toLowerCase().replace(/[^a-z]/g, '');
const CODE_HEADS = ['productcode', 'pcode', 'code', 'prodcode', 'itemcode'];
const NAME_HEADS = ['productname', 'pname', 'product', 'name', 'itemname', 'item', 'description'];
// Only our own exported column refills the edit box; the file's order qty
// stays a column of its own beside it.
const QTY_HEADS = ['instantorderqty', 'instantqty'];
const BASE_COLS = [{ key: 'qty', label: 'Instant Order Qty' }, { key: 'stock', label: 'Stock' }, { key: 'mrp', label: 'MRP' }];
// Default layout after Product (owner 2026-12-22).
const LEAD = [
  (h) => h.includes('pack'),
  'qty',
  (h) => h.includes('order') || h.includes('qty'),
  (h) => h.includes('lowrate') || h.includes('rate'),
  (h) => h.includes('supplier') || h === 'sup',
];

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
        rows.push(out);
      });
      return rows;
    },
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
  const seen = new Set();
  const extra = heads.map((h, i) => ({ h: h || `Column ${i + 1}`, i }))
    .filter((x) => ![ci, ni, qi].includes(x.i))
    .map((x) => { let h = x.h; while (seen.has(h)) h += ' '; seen.add(h); return { ...x, h }; });
  const items = rows.slice(at + 1)
    .filter((r) => (ci >= 0 && r[ci]) || (ni >= 0 && r[ni]))
    .map((r) => ({
      product_code: ci >= 0 ? r[ci] : '',
      product_name: ni >= 0 ? r[ni] : '',
      qty: qi >= 0 ? r[qi] : '',
      extra: Object.fromEntries(extra.map((x) => [x.h, r[x.i] ?? ''])),
    }));
  return { items, heads: extra.map((x) => x.h) };
}

function loadSaved() {
  try { return JSON.parse(localStorage.getItem(SAVE_KEY) || '{}') || {}; } catch { return {}; }
}
function save(all) {
  try { localStorage.setItem(SAVE_KEY, JSON.stringify(all)); } catch { /* storage full or blocked: the list still works this session */ }
}
function savedWidth() {
  try { return Number(localStorage.getItem(WIDTH_KEY)) || 620; } catch { return 620; }
}

function allCols(list) {
  return [...BASE_COLS, ...(list?.heads || []).map((h) => ({ key: `x:${h}`, label: h }))];
}
function defaultOrder(cols) {
  const excel = cols.filter((c) => c.key.startsWith('x:'));
  const taken = new Set();
  const lead = [];
  for (const m of LEAD) {
    const c = m === 'qty' ? cols.find((x) => x.key === 'qty') : excel.find((x) => !taken.has(x.key) && m(norm(x.label)));
    if (c) { taken.add(c.key); lead.push(c); }
  }
  return [...lead, ...excel.filter((c) => !taken.has(c.key)), ...cols.filter((c) => !c.key.startsWith('x:') && !taken.has(c.key))];
}
// The grid's columns after Product in the user's order; new ones go to the end.
function orderedCols(list) {
  const cols = defaultOrder(allCols(list));
  const order = list?.colOrder || [];
  return [...order.map((k) => cols.find((c) => c.key === k)).filter(Boolean), ...cols.filter((c) => !order.includes(c.key))];
}
function cellValue(r, key) {
  if (key === 'stock') return r.product_code == null ? '-' : n(r.total_stock);
  if (key === 'mrp') return n(r.mrp);
  const v = r.excel.extra?.[key.slice(2)];
  return v === '' || v === undefined ? '-' : v;
}

async function exportList(list, storeCode) {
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

const th = { fontSize: 11, padding: '5px 6px' };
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

  const [list, setList] = useState(null); // { fileName, sheets, sheet, heads, rows, colOrder, hidden }
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [search, setSearch] = useState('');
  const [selected, setSelected] = useState(-1);
  const [width, setWidth] = useState(savedWidth);
  const fileRef = useRef(null);
  const bookRef = useRef(null); // { file, book } of the file opened this session
  const gridRef = useRef(null);
  const dragCol = useRef(null);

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

  async function loadSheet(book, fileName, sheet, prev) {
    const { items, heads } = toItems(book.rowsOf(sheet));
    if (!items.length) throw new Error('The sheet has no product rows under its header.');
    const res = await apiPost('/api/supplier-purchase-analysis/lookup-products', {
      tenant_id: tenantId,
      store_id: storeId,
      items: items.map(({ product_code, product_name }) => ({ product_code, product_name })),
    }, { timeoutMs: 120000 });
    const rows = (res.items || []).map((r, i) => ({ ...r, excel: items[i], qty: items[i].qty ?? '' }));
    keep({
      fileName, sheets: book.sheets, sheet, heads, rows,
      colOrder: prev?.colOrder || [], hidden: prev?.hidden || [], loadedAt: new Date().toISOString(),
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
      const book = await openWorkbook(file);
      bookRef.current = { file, book };
      // First sheet that has a product header row.
      const sheet = book.sheets.find((name) => headerAt(book.rowsOf(name)) >= 0) || book.sheets[0];
      await loadSheet(book, file.name, sheet, list);
    }).finally(() => { if (fileRef.current) fileRef.current.value = ''; });
  }

  function changeSheet(sheet) {
    const opened = bookRef.current;
    if (!opened || opened.file.name !== list?.fileName) {
      setError('Load the file again to switch sheets.');
      return;
    }
    run(() => loadSheet(opened.book, opened.file.name, sheet, list));
  }

  const cols = useMemo(() => orderedCols(list).filter((c) => !(list?.hidden || []).includes(c.key)), [list]);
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
    const w0 = width;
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
      description={list ? `${list.fileName}${list.sheets?.length > 1 ? ` (${list.sheet})` : ''} · ${list.rows.length} products · ${unmatched} not found in ${storeCode} · ${ordered} with an order qty` : 'Load a product list from Excel, then pick a product to see it in every store.'}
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
        <button type="button" className="ntm-button" disabled={!list?.rows?.length} onClick={() => exportList(list, storeCode)}>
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
        <div style={{ display: 'flex', minHeight: 0, flex: 1, height: 'calc(100vh - 190px)' }}>
          <div ref={gridRef} onKeyDown={onGridKey} tabIndex={0} style={{ flex: `0 0 ${width}px`, overflow: 'auto', outline: 'none' }}>
            <table className="ms-table" style={{ fontSize: 12 }}>
              <thead>
                <tr>
                  <th style={{ ...th, textAlign: 'left', cursor: 'default', minWidth: 200 }}>Product</th>
                  {cols.map((c) => (
                    <th key={c.key} style={{ ...th, cursor: 'grab', color: c.key === 'qty' ? '#16a34a' : undefined }} draggable
                      title={c.key === 'qty' ? 'Quantity to order now; saved on this PC and included in Export. Drag to move.' : 'Drag to move this column'}
                      onDragStart={() => { dragCol.current = c.key; }} onDragOver={(e) => e.preventDefault()} onDrop={() => dropCol(c.key)}>
                      {c.label}
                    </th>
                  ))}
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
                    {cols.map((c) => (c.key === 'qty' ? (
                      <td key="qty" style={td}>
                        <input type="text" inputMode="decimal" value={r.qty ?? ''} onChange={(e) => setQty(i, e.target.value)}
                          onFocus={() => setSelected(i)} style={{ width: 64, textAlign: 'right' }} aria-label={`Instant order qty for ${r.product_name || r.excel.product_name}`} />
                      </td>
                    ) : <td key={c.key} style={td}>{cellValue(r, c.key)}</td>))}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div role="separator" aria-orientation="vertical" title="Drag to resize" onMouseDown={startResize}
            style={{ flex: '0 0 6px', cursor: 'col-resize', background: 'var(--ntm-border, #cbd5e1)', margin: '0 4px', borderRadius: 3 }} />
          <div style={{ flex: 1, minWidth: 0, overflow: 'auto' }}>
            {current && current.product_code != null ? (
              <ProductStoreDetails tenantId={tenantId} compact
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
