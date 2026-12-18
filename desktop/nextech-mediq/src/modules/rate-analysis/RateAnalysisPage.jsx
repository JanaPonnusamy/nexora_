// Rate Analysis -- supplier purchase-rate tools over /api/rate-analysis/*:
//   * Quote Compare & Order: paste a supplier's quoted list (Product, MRP, PTR),
//     confirm the product match, then compare with every store's last PTR and
//     get a 1-month order in strips (sales / days x 30, stock not deducted).
//   * Fast Movers: fast-moving products of chosen suppliers with the least
//     rate every supplier billed recently.
//   * Rate Difference: each bill vs the chain least rate (extra paid).
//   * NMW vs SMS/Success (Super Admin) / NMW 90-Day Activity (Super Admin).
// Every result comes back as {title, notes, sheets}; one grid renders it and
// the same request with ?format=xlsx downloads it as Excel.
//
// Ported from desktop/supplier-stock-client/src/RateAnalysis.jsx. Behavior is
// unchanged; only the API layer is adapted to this app's session-less
// legacyOrderService.js functions (tenantId comes from useAuth(), not from a
// settings prop or session argument).
import React, { useEffect, useMemo, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  rateSuppliers, rateQuoteMatch, rateReport, rateReportExcel,
  rateEngineVariantsUpload, rateEngineProductsSuggest, rateEngineVariantsSearch,
  rateEngineNmwActivity, rateEngineNmwActivityExcel,
  rateEngineVarianceReport, rateEngineVarianceReportExcel,
  rateEngineGenericProducts, rateEngineGenericProductsExportZip,
} from '../../services/legacyOrderService.js';
import { fmtCell, parseQuoteLine, toNum } from './rateAnalysisView.js';
import './rateAnalysis.css';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';

const TABS = [
  { id: 'quote', label: 'Quote Compare & Order' },
  { id: 'fast', label: 'Fast Movers - Least Rate' },
  { id: 'diff', label: 'Rate Difference' },
  { id: 'nmw', label: 'NMW vs SMS/Success (Super Admin)' },
  { id: 'nmwActivity', label: 'NMW 90-Day Activity (Super Admin)' },
  { id: 'generic', label: 'Generic Products - NMW Lowest (Super Admin)' },
  { id: 'genericAnalysis', label: 'Generic Analysis (Admin Reports)' },
];
const MAX_ROWS = 1000;
const iso = (d) => d.toISOString().slice(0, 10);

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

const num = toNum;

export function ResultView({ result, onExcel, busy }) {
  const [sheetIdx, setSheetIdx] = useState(0);
  const [filter, setFilter] = useState('');
  useEffect(() => { setSheetIdx(0); setFilter(''); }, [result]);
  const sheet = result.sheets[sheetIdx] || result.sheets[0];
  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    if (!q) return sheet.rows;
    return sheet.rows.filter((r) => r._total || sheet.columns.some((c) => String(r[c.key] ?? '').toLowerCase().includes(q)));
  }, [sheet, filter]);
  const cols = sheet.columns;
  const grouped = cols.some((c) => c.group);
  const groupRow = [];
  if (grouped) {
    for (let i = 0; i < cols.length;) {
      const g = cols[i].group;
      let n = 1;
      while (g && i + n < cols.length && cols[i + n].group === g) n += 1;
      groupRow.push({ g, n, col: cols[i] });
      i += n;
    }
  }
  const right = (c) => ['money', 'int', 'num1', 'pct'].includes(c.format);
  return (
    <div className="trp-result">
      <div className="rta-result-head">
        <div>
          <div className="trp-period">{result.title}</div>
          {(result.notes || []).map((n) => <div key={n} className="trp-subnote rta-note">{n}</div>)}
        </div>
        <button type="button" className="ntm-button ntm-button--primary" disabled={busy} onClick={onExcel}>{busy ? 'Preparing…' : 'Download Excel'}</button>
      </div>
      <div className="rta-sheetbar">
        {result.sheets.length > 1 && result.sheets.map((s, i) => (
          <button key={s.name} type="button" className={`rta-chip${i === sheetIdx ? ' active' : ''}`} onClick={() => setSheetIdx(i)}>
            {s.name} <span className="rta-count">{s.rows.length}</span>
          </button>
        ))}
        <input className="rta-filter" placeholder="Filter rows…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        {rows.length > MAX_ROWS && <span className="trp-subnote">Showing {MAX_ROWS} of {rows.length} rows - Excel has all.</span>}
      </div>
      <div className="trp-tablewrap">
        <table className="trp-table rta-table">
          <thead>
            {grouped && (
              <tr>
                {groupRow.map(({ g, n, col }) => (g
                  ? <th key={`g-${col.key}`} colSpan={n} className="trp-center rta-group">{g}</th>
                  : <th key={`g-${col.key}`} rowSpan={2} className={right(col) ? 'rta-num' : 'trp-left'}>{col.label}</th>))}
              </tr>
            )}
            <tr>
              {cols.filter((c) => !grouped || c.group).map((c) => (
                <th key={c.key} className={right(c) ? 'rta-num' : 'trp-left'}>{c.label}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.slice(0, MAX_ROWS).map((r, i) => (
              <tr key={i} className={r._total ? 'trp-foot' : undefined}>
                {cols.map((c) => {
                  const flag = r._flags?.[c.key];
                  return (
                    <td key={c.key} className={`${right(c) ? 'rta-num' : 'trp-left'}${flag ? ` rta-${flag}` : ''}`} title={c.width > 30 ? String(r[c.key] ?? '') : undefined}>
                      {fmtCell(r[c.key], c.format)}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function SupplierPicker({ suppliers, selected, onChange, loading, emptyMeansAll }) {
  const [q, setQ] = useState('');
  const list = useMemo(() => {
    const t = q.trim().toLowerCase();
    return t ? suppliers.filter((s) => s.name.toLowerCase().includes(t) || (s.gst || '').toLowerCase().includes(t)) : suppliers;
  }, [suppliers, q]);
  const toggle = (key) => onChange(selected.includes(key) ? selected.filter((k) => k !== key) : [...selected, key]);
  const byKey = useMemo(() => Object.fromEntries(suppliers.map((s) => [s.key, s])), [suppliers]);
  return (
    <div className="rta-picker">
      <div className="rta-picker-head">
        <strong>Suppliers</strong>
        <span className="trp-subnote">{selected.length ? `${selected.length} chosen` : (emptyMeansAll ? 'none chosen = all suppliers' : 'choose one or more')}</span>
        {selected.length > 0 && <button type="button" className="ntm-button ntm-button--secondary" onClick={() => onChange([])}>Clear</button>}
      </div>
      {selected.length > 0 && (
        <div className="rta-chips">
          {selected.map((k) => (
            <button key={k} type="button" className="rta-chip active" title="Remove" onClick={() => toggle(k)}>{byKey[k]?.name || k} ✕</button>
          ))}
        </div>
      )}
      <input className="rta-filter" placeholder={loading ? 'Loading suppliers…' : 'Search supplier or GST…'} value={q} onChange={(e) => setQ(e.target.value)} />
      <div className="rta-picker-list">
        {list.slice(0, 200).map((s) => (
          <label key={s.key} className="rta-picker-row">
            <input type="checkbox" checked={selected.includes(s.key)} onChange={() => toggle(s.key)} />
            <span className="rta-picker-name">{s.name}</span>
            <span className="rta-picker-meta">{s.bills} bills · {s.stores.join(' ')}</span>
          </label>
        ))}
      </div>
    </div>
  );
}

function NumField({ label, value, onChange, min = 1, max = 730 }) {
  return (
    <label className="trp-field">{label}
      <input type="number" className="trp-num" min={min} max={max} value={value} onChange={(e) => onChange(e.target.value)} />
    </label>
  );
}

// NMW vs SMS/Success variance -- step 1: upload a reference Excel of product
// names, review every stored NMW variant (name/MRP/unit) per name and pick the
// ones that are really the product meant (never auto-merged - the NAN PRO
// false-match lesson), step 2: pick ONE tenant and generate its own report.
function NmwVarianceTab() {
  const [source, setSource] = useState('upload'); // 'upload' | 'nmw'
  const [file, setFile] = useState(null);
  const [searchText, setSearchText] = useState('');
  const [days, setDays] = useState(90);
  const [tenant, setTenant] = useState('SMS');
  const [picking, setPicking] = useState(false);
  const [picker, setPicker] = useState(null); // {window_days, results:[{query, variants}]}
  const [selected, setSelected] = useState({}); // `${query}|${idx}` -> variant
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting rate analysis…');
  const [result, setResult] = useState(null);

  const autoSelect = (results) => {
    const sel = {};
    (results || []).forEach((r) => { if (r.variants.length === 1) sel[`${r.query}|0`] = r.variants[0]; });
    return sel;
  };

  const upload = async () => {
    if (!file) { setError('Choose a reference Excel file first (needs a "Product Name" column).'); return; }
    setError(''); setPicking(true); setResult(null);
    try {
      const res = await rateEngineVariantsUpload(file, days || 90);
      setPicker(res);
      setSelected(autoSelect(res.results));
    } catch (err) {
      setError(err.message || 'Upload failed');
    } finally {
      setPicking(false);
    }
  };

  // Source the reference list straight from NMW's own purchase history
  // instead of an external file: build up a list of product names first
  // (add as many as needed), then submit the whole list in one go, the same
  // way an uploaded file's rows would have produced it.
  const [pendingNames, setPendingNames] = useState([]);
  const addPendingName = (name) => {
    const q = (name ?? searchText).trim();
    if (!q) return;
    setPendingNames((ns) => (ns.includes(q) ? ns : [...ns, q]));
    setSearchText('');
    setSuggestions([]);
  };
  const removePendingName = (q) => setPendingNames((ns) => ns.filter((n) => n !== q));

  // Live typeahead: as the user types, show real NMW product names (not a
  // blind free-text box) so they pick an exact stored name instead of
  // guessing one that might substring-match the wrong product.
  const [suggestions, setSuggestions] = useState([]);
  const [suggestLoading, setSuggestLoading] = useState(false);
  useEffect(() => {
    const q = searchText.trim();
    if (q.length < 2) { setSuggestions([]); return; }
    let cancelled = false;
    setSuggestLoading(true);
    const t = setTimeout(() => {
      rateEngineProductsSuggest(q)
        .then((res) => { if (!cancelled) setSuggestions(res?.names || []); })
        .catch(() => { if (!cancelled) setSuggestions([]); })
        .finally(() => { if (!cancelled) setSuggestLoading(false); });
    }, 300);
    return () => { cancelled = true; clearTimeout(t); };
  }, [searchText]);

  const searchNmw = async () => {
    if (searchText.trim()) addPendingName();
    const names = searchText.trim() ? [...pendingNames, searchText.trim()] : pendingNames;
    if (!names.length) { setError('Add at least one product name first.'); return; }
    setError(''); setPicking(true);
    try {
      const results = [];
      for (const q of names) {
        const res = await rateEngineVariantsSearch(q, days || 90);
        results.push(...(res.results || []));
      }
      setPicker((p) => ({ window_days: days || 90, results: p ? [...p.results.filter((r) => !names.includes(r.query)), ...results] : results }));
      setSelected((s) => ({ ...s, ...autoSelect(results) }));
      setPendingNames([]);
    } catch (err) {
      setError(err.message || 'Search failed');
    } finally {
      setPicking(false);
    }
  };

  const toggle = (query, idx, variant) => {
    const key = `${query}|${idx}`;
    setSelected((s) => {
      const next = { ...s };
      if (next[key]) delete next[key]; else next[key] = variant;
      return next;
    });
  };

  const chosen = Object.values(selected);

  const generate = async (fmt) => {
    if (!chosen.length) { setError('Select at least one NMW variant first.'); return; }
    setError('');
    const body = { tenant, days: days || 90, variants: chosen.map((v) => ({ product_name: v.product_name, mrp: v.mrp, sale_unit: v.sale_unit, purchase_unit: v.purchase_unit })) };
    if (fmt === 'xlsx') {
      setExporting(true);
      try {
        const { blob, filename } = await rateEngineVarianceReportExcel(body);
        saveBlob(blob, filename);
      } catch (err) {
        setError(err.message || 'Export failed');
      } finally {
        setExporting(false);
      }
      return;
    }
    setLoading(true);
    try {
      const res = await rateEngineVarianceReport(body);
      setResult(res);
    } catch (err) {
      setError(err.message || 'Request failed');
    } finally {
      setLoading(false);
    }
  };

  const asSheets = result && {
    title: `NMW vs ${result.tenant} - Rate Variance (${result.batch_wise ? 'batch-wise' : 'bill-wise'})`,
    notes: [
      `YTD total loss: ${result.ytd_total_loss?.toLocaleString('en-IN')}. ${result.unit_mismatch_count} line(s) unit-mismatched, ${result.unit_unknown_count} line(s) unit unknown (not assumed equal). ${result.unmatched_mrp_lines} line(s) matched by name but not by MRP (left out).`,
    ],
    sheets: [
      { name: 'Top 25 Products', columns: [
        { key: 'product_code', label: 'Code' }, { key: 'product_name', label: 'Product', width: 34 },
        { key: 'total_loss', label: 'Total Loss', format: 'money' },
      ], rows: result.top_products.map((p) => ({ product_code: p.product_code, product_name: p.product_name, total_loss: p.total_loss })) },
      { name: 'Monthwise', columns: [
        { key: 'ym', label: 'Month' }, { key: 'store', label: 'Store' },
        { key: 'qty', label: 'Qty', format: 'num1' }, { key: 'loss', label: 'Loss', format: 'money' },
      ], rows: result.monthwise },
      { name: `${(result.group_field || 'bill_no').replace('_', ' ')}-wise Detail`, columns: [
        { key: 'bill_no', label: 'Bill No' }, { key: 'batch_code', label: 'Batch' }, { key: 'grn_date', label: 'Date', format: 'date' },
        { key: 'store', label: 'Store' }, { key: 'product_code', label: 'Code' }, { key: 'product_name', label: 'Product', width: 34 },
        { key: 'mrp', label: 'MRP', format: 'money' }, { key: 'qty', label: 'Qty', format: 'num1' },
        { key: 'actual_cost', label: 'Actual Cost', format: 'money' }, { key: 'nmw_low_rate', label: 'NMW Low Rate', format: 'money' },
        { key: 'nmw_rate_source', label: 'NMW Rate Source', width: 30 }, { key: 'unit', label: 'Unit' },
        { key: 'unit_mismatch', label: 'Unit Mismatch?' }, { key: 'loss', label: 'Loss', format: 'money' },
      ], rows: result.bill_rows },
    ],
  };

  return (
    <>
      <div className="rta-tabs" role="tablist">
        <button type="button" role="tab" aria-selected={source === 'upload'} className={`rta-chip${source === 'upload' ? ' active' : ''}`} onClick={() => setSource('upload')}>Upload reference Excel</button>
        <button type="button" role="tab" aria-selected={source === 'nmw'} className={`rta-chip${source === 'nmw' ? ' active' : ''}`} onClick={() => setSource('nmw')}>Pick straight from NMW</button>
      </div>

      {source === 'upload' && (
        <div className="trp-bar rta-bar">
          <label className="trp-field rta-grow">Reference Excel (column "Product Name")
            <input type="file" accept=".xlsx,.xls" onChange={(e) => setFile(e.target.files?.[0] || null)} />
          </label>
          <NumField label="Source window (days)" value={days} onChange={setDays} max={365} />
          <div className="trp-actions">
            <button type="button" className="ntm-button ntm-button--secondary" disabled={picking || !file} onClick={upload}>
              {picking ? 'Reading NMW…' : '1. Upload & find NMW variants'}
            </button>
          </div>
        </div>
      )}

      {source === 'nmw' && (
        <>
          <div className="rta-search-bar">
            <div className="rta-search-box rta-typeahead">
              <svg className="rta-search-icon" width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                <circle cx="11" cy="11" r="8" /><line x1="21" y1="21" x2="16.65" y2="16.65" />
              </svg>
              <input className="rta-search-input" value={searchText} onChange={(e) => setSearchText(e.target.value)}
                onKeyDown={(e) => { if (e.key === 'Enter') { e.preventDefault(); addPendingName(); } }}
                placeholder="Search NMW products - e.g. OMEE, PANTOCID…" autoComplete="off" />
              {searchText && (
                <button type="button" className="rta-search-clear" aria-label="Clear" onClick={() => { setSearchText(''); setSuggestions([]); }}>✕</button>
              )}
              {searchText.trim().length >= 2 && (
                <div className="rta-suggest rta-suggest-modern">
                  {suggestLoading && <div className="rta-suggest-row rta-suggest-empty"><span className="rta-spinner" /> Searching NMW…</div>}
                  {!suggestLoading && suggestions.length === 0 && (
                    <div className="rta-suggest-row rta-suggest-empty">No NMW product matches "{searchText.trim()}"</div>
                  )}
                  {!suggestLoading && suggestions.map((name) => (
                    <button key={name} type="button" className="rta-suggest-row rta-suggest-row-modern" onClick={() => addPendingName(name)}>
                      <span className="rta-suggest-dot" />
                      <span>{name}</span>
                      <span className="rta-suggest-add">+ Add</span>
                    </button>
                  ))}
                </div>
              )}
            </div>
            <NumField label="Source window (days)" value={days} onChange={setDays} max={365} />
            <button type="button" className="ntm-button ntm-button--primary rta-search-submit" disabled={picking || (!pendingNames.length && !searchText.trim())} onClick={searchNmw}>
              {picking ? 'Searching NMW…' : `Fetch benchmarks ${pendingNames.length + (searchText.trim() ? 1 : 0) ? `(${pendingNames.length + (searchText.trim() ? 1 : 0)})` : ''}`}
            </button>
          </div>
          {pendingNames.length > 0 && (
            <div className="rta-chips rta-pending-chips">
              {pendingNames.map((n) => (
                <button key={n} type="button" className="rta-chip active" title="Remove" onClick={() => removePendingName(n)}>{n} ✕</button>
              ))}
            </div>
          )}
        </>
      )}

      {picker && (
        <div className="rta-benchmark-list">
          {picker.results.map((r) => {
            const lowestCost = r.variants.length
              ? Math.min(...r.variants.map((v) => v.min_cost).filter((c) => c != null))
              : null;
            return (
              <div key={r.query} className="rta-benchmark-group">
                <div className="rta-benchmark-ref">
                  <span className="rta-benchmark-ref-label">Reference</span>
                  <span className="rta-benchmark-ref-name">{r.query}</span>
                  {r.variants.length > 0 && <span className="rta-benchmark-count">{r.variants.length} NMW match{r.variants.length > 1 ? 'es' : ''}</span>}
                </div>
                {r.variants.length === 0 && (
                  <div className="rta-benchmark-empty">No NMW purchase in the last {picker.window_days} days</div>
                )}
                {r.variants.length > 0 && (
                  <div className="rta-variant-cards">
                    {r.variants.map((v, idx) => {
                      const key = `${r.query}|${idx}`;
                      const isBest = v.min_cost === lowestCost && r.variants.length > 1;
                      const isChosen = !!selected[key];
                      return (
                        <button
                          key={key}
                          type="button"
                          className={`rta-variant-card${isChosen ? ' chosen' : ''}${isBest ? ' best' : ''}`}
                          onClick={() => toggle(r.query, idx, v)}
                        >
                          <div className="rta-variant-card-top">
                            <span className="rta-variant-check" aria-hidden="true">{isChosen ? '✓' : ''}</span>
                            <span className="rta-variant-name">{v.product_name}</span>
                            {isBest && <span className="rta-best-badge">Best rate</span>}
                          </div>
                          <div className="rta-variant-badges">
                            <span className="rta-badge">MRP {v.mrp ?? '-'}</span>
                            <span className="rta-badge">Unit {v.sale_unit || v.purchase_unit || '?'}</span>
                            <span className={`rta-badge rta-badge-cost${isBest ? ' best' : ''}`}>Cost {v.min_cost}–{v.max_cost}</span>
                            <span className="rta-badge rta-badge-muted">{v.line_count} line{v.line_count > 1 ? 's' : ''}</span>
                          </div>
                        </button>
                      );
                    })}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}

      {picker && (
        <div className="trp-bar rta-bar">
          <label className="trp-field">Target tenant
            <select value={tenant} onChange={(e) => setTenant(e.target.value)}>
              <option value="SMS">SMS (bill-wise)</option>
              <option value="SUCCESS">Success (batch-wise)</option>
            </select>
          </label>
          <div className="trp-actions">
            <button type="button" className="ntm-button ntm-button--primary" disabled={loading || !chosen.length} onClick={() => generate('json')}>
              {loading ? 'Working…' : `2. Generate ${tenant} report`}
            </button>
            <button type="button" className="ntm-button ntm-button--secondary" disabled={exporting || !chosen.length} onClick={() => generate('xlsx')}>
              {exporting ? 'Preparing…' : 'Download Excel'}
            </button>
          </div>
        </div>
      )}

      {error && <div className="status-line error">{error}</div>}
      {asSheets && <ResultView result={asSheets} onExcel={() => generate('xlsx')} busy={exporting} />}
    </>
  );
}

// NMW 90-day batch-wise purchase activity: cost/PTR/MRP/unit for every
// product with a real transaction in the window, even if current stock = 0
// (this is a transaction report, not a stock snapshot).
function NmwActivityTab() {
  const [days, setDays] = useState(90);
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting…');
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  const fetchIt = async () => {
    setError(''); setLoading(true);
    try {
      setResult(await rateEngineNmwActivity(days || 90));
    } catch (err) {
      setError(err.message || 'Request failed');
    } finally {
      setLoading(false);
    }
  };

  const exportExcel = async () => {
    setExporting(true);
    try {
      const { blob, filename } = await rateEngineNmwActivityExcel(days || 90);
      saveBlob(blob, filename);
    } catch (err) {
      setError(err.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <div className="trp-bar rta-bar">
        <NumField label="Window (days)" value={days} onChange={setDays} max={365} />
        <div className="trp-actions">
          <button type="button" className="ntm-button ntm-button--primary" disabled={loading} onClick={fetchIt}>
            {loading ? 'Fetching NMW…' : 'Fetch NMW activity'}
          </button>
        </div>
      </div>
      {error && <div className="status-line error">{error}</div>}
      {result && <ResultView result={result} onExcel={exportExcel} busy={exporting} />}
      {!result && !loading && <div className="empty-state">Fetch every NMW batch-wise purchase (cost, PTR, MRP, unit) in the window, including products currently at stock = 0.</div>}
    </>
  );
}

// Generic-products report: NMW's lowest cost per product/month as the base
// price vs every real SMS or Success purchase line in that month --
// monthwise + product-wise loss, MRP checked (flagged, never assumed equal
// to the NMW benchmark). Excel export is a ZIP of one workbook PER STORE
// (owner: "each store in separate files"), not one combined file.
function GenericProductsTab() {
  const [tenant, setTenant] = useState('SMS');
  const [year, setYear] = useState(() => new Date().getFullYear());
  const [month, setMonth] = useState(''); // '' = whole year
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Preparing per-store Excel files…');
  const [error, setError] = useState('');
  const [result, setResult] = useState(null);

  const fetchIt = async () => {
    setError(''); setLoading(true);
    try {
      setResult(await rateEngineGenericProducts(tenant, year, month || undefined));
    } catch (err) {
      setError(err.message || 'Request failed');
    } finally {
      setLoading(false);
    }
  };

  const exportZip = async () => {
    setExporting(true);
    try {
      const { blob, filename } = await rateEngineGenericProductsExportZip(tenant, year, month || undefined);
      saveBlob(blob, filename);
    } catch (err) {
      setError(err.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const asSheets = result && {
    title: `Generic Products - NMW lowest vs ${result.tenant} - ${month ? `${year}-${String(month).padStart(2, '0')}` : year}`,
    notes: [
      `YTD total loss: ${result.ytd_total_loss?.toLocaleString('en-IN')}. Base price = NMW's LOWEST real unit cost for this product in the same month (the achievable floor), not a median.`,
      `${result.mrp_mismatch_count} line(s) MRP-mismatched against the NMW benchmark, ${result.mrp_unknown_count} line(s) MRP unknown (MRP is checked, never assumed equal).`,
      `Matched ${result.matched_line_count} of ${result.line_count} lines to an NMW benchmark (${(result.match_rate * 100).toFixed(1)}%).`,
    ],
    sheets: [
      { name: 'Top 25 Products', columns: [
        { key: 'product_code', label: 'Code' }, { key: 'product_name', label: 'Product', width: 34 },
        { key: 'total_loss', label: 'Total Loss', format: 'money' },
      ], rows: result.top_products.map((p) => ({ product_code: p.product_code, product_name: p.product_name, total_loss: p.total_loss })) },
      { name: 'Monthwise', columns: [
        { key: 'ym', label: 'Month' }, { key: 'store', label: 'Store' },
        { key: 'qty', label: 'Qty', format: 'num1' }, { key: 'loss', label: 'Loss', format: 'money' },
      ], rows: result.monthwise },
      { name: `${(result.group_field || 'bill_no').replace('_', ' ')}-wise Detail`, columns: [
        { key: 'bill_no', label: 'Bill No' }, { key: 'batch_code', label: 'Batch' }, { key: 'grn_date', label: 'Date', format: 'date' },
        { key: 'store', label: 'Store' }, { key: 'product_code', label: 'Code' }, { key: 'product_name', label: 'Product', width: 34 },
        { key: 'mrp', label: 'MRP', format: 'money' }, { key: 'nmw_mrp', label: 'NMW MRP', format: 'money' },
        { key: 'mrp_mismatch', label: 'MRP Mismatch?' }, { key: 'qty', label: 'Qty', format: 'num1' },
        { key: 'actual_cost', label: 'Actual Cost', format: 'money' }, { key: 'nmw_lowest_cost', label: 'NMW Lowest Cost', format: 'money' },
        { key: 'nmw_rate_source', label: 'NMW Rate Source', width: 30 }, { key: 'loss', label: 'Loss', format: 'money' },
      ], rows: result.bill_rows },
    ],
  };

  return (
    <>
      <div className="trp-bar rta-bar">
        <label className="trp-field">Tenant
          <select value={tenant} onChange={(e) => setTenant(e.target.value)}>
            <option value="SMS">SMS (bill-wise)</option>
            <option value="SUCCESS">Success (batch-wise)</option>
          </select>
        </label>
        <NumField label="Year" value={year} onChange={setYear} min={2020} max={2100} />
        <label className="trp-field">Month (optional)
          <select value={month} onChange={(e) => setMonth(e.target.value)}>
            <option value="">Whole year</option>
            {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
              <option key={m} value={m}>{new Date(2000, m - 1, 1).toLocaleString('en-IN', { month: 'long' })}</option>
            ))}
          </select>
        </label>
        <div className="trp-actions">
          <button type="button" className="ntm-button ntm-button--primary" disabled={loading} onClick={fetchIt}>
            {loading ? 'Working…' : `Generate ${tenant} report`}
          </button>
          <button type="button" className="ntm-button ntm-button--secondary" disabled={exporting} onClick={exportZip}>
            {exporting ? 'Preparing…' : 'Download per-store Excel (.zip)'}
          </button>
        </div>
      </div>
      {error && <div className="status-line error">{error}</div>}
      {asSheets && <ResultView result={asSheets} onExcel={exportZip} busy={exporting} />}
      {!result && !loading && (
        <div className="empty-state">
          Pick a tenant (SMS or Success) and a period, then Generate. NMW's lowest cost per product/month is the base
          price; a higher purchase anywhere in {tenant} that period is a traceable loss. The Excel download gives one
          workbook per store in a zip, not a combined file.
        </div>
      )}
    </>
  );
}

export function RateAnalysisPage() {
  const { tenantId } = useAuth();
  const [searchParams] = useSearchParams();
  const initialTab = TABS.some((t) => t.id === searchParams.get('tab')) ? searchParams.get('tab') : 'quote';
  const [tab, setTab] = useState(initialTab);
  const [suppliers, setSuppliers] = useState([]);
  const [supLoading, setSupLoading] = useState(false);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting…');
  const [results, setResults] = useState({});
  const [lastRequest, setLastRequest] = useState({});

  // quote tab
  const [quoteText, setQuoteText] = useState('');
  const [quoteLines, setQuoteLines] = useState([]);
  const [compareDays, setCompareDays] = useState(90);
  const [salesDays, setSalesDays] = useState(90);
  const [orderDays, setOrderDays] = useState(30);
  // fast movers tab
  const [fastSup, setFastSup] = useState([]);
  const [rateDays, setRateDays] = useState(30);
  const [minStores, setMinStores] = useState(3);
  const [fastSalesDays, setFastSalesDays] = useState(90);
  const [excludeText, setExcludeText] = useState('');
  // rate difference tab
  const [diffSup, setDiffSup] = useState([]);
  const today = useMemo(() => new Date(), []);
  const [dateFrom, setDateFrom] = useState(iso(new Date(today.getFullYear(), today.getMonth() - 2, 1)));
  const [dateTo, setDateTo] = useState(iso(today));
  const [gapPct, setGapPct] = useState(20);
  // generic analysis tab (Admin Reports)
  const [gaPeriodMode, setGaPeriodMode] = useState('current_month');
  const [gaYear, setGaYear] = useState(today.getFullYear());
  const [gaMonth, setGaMonth] = useState(today.getMonth() + 1);
  const [gaBenchmarkDays, setGaBenchmarkDays] = useState(45);

  const [supRequested, setSupRequested] = useState(false);
  useEffect(() => {
    if (!tenantId || tab === 'quote' || supRequested) return;
    setSupRequested(true);
    setSupLoading(true);
    rateSuppliers(tenantId, 90)
      .then((res) => setSuppliers(res?.suppliers || []))
      .catch((err) => setError(err.message || 'Could not load suppliers'))
      .finally(() => setSupLoading(false));
  }, [tab, tenantId, supRequested]);

  const run = async (kind, body) => {
    setError('');
    setLoading(true);
    try {
      const res = await rateReport(kind, body);
      setResults((r) => ({ ...r, [tab]: res }));
      setLastRequest((r) => ({ ...r, [tab]: { kind, body } }));
    } catch (err) {
      setError(err.message || 'Request failed');
    } finally {
      setLoading(false);
    }
  };

  const exportExcel = async () => {
    const req = lastRequest[tab];
    if (!req) return;
    setExporting(true);
    try {
      const { blob, filename } = await rateReportExcel(req.kind, req.body);
      saveBlob(blob, filename);
    } catch (err) {
      setError(err.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const matchQuote = async () => {
    const parsed = quoteText.split(/\r?\n/).map(parseQuoteLine).filter(Boolean);
    if (!parsed.length) { setError('Paste the quoted products first (Product, MRP, PTR - one per line).'); return; }
    setError('');
    setLoading(true);
    try {
      const res = await rateQuoteMatch({ tenant_id: tenantId, lines: parsed.map((p) => ({ text: p.text, mrp: p.mrp })) });
      setQuoteLines(parsed.map((p, i) => {
        const cands = res.lines?.[i]?.candidates || [];
        return { ...p, candidates: cands, key: cands[0]?.key || '' };
      }));
    } catch (err) {
      setError(err.message || 'Match failed');
    } finally {
      setLoading(false);
    }
  };

  const updateLine = (i, patch) => setQuoteLines((ls) => ls.map((l, j) => (j === i ? { ...l, ...patch } : l)));

  const result = results[tab];
  const days = (v, d) => Math.max(1, Number(v) || d);

  if (!tenantId) {
    return (
      <PageLayout title="Rate Analysis">
        <div className="status-line error">No tenant selected. Choose one in the header first.</div>
      </PageLayout>
    );
  }

  return (
    <PageLayout title="Rate Analysis" description="Supplier rates across all stores - quotes, least rates and extra paid." dense>
      <div className="rta-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={`rta-chip${tab === t.id ? ' active' : ''}`}
            onClick={() => { setTab(t.id); setError(''); }}>{t.label}</button>
        ))}
      </div>

      {tab === 'quote' && (
        <div className="trp-bar rta-bar">
          <label className="trp-field rta-grow">Quoted products - one per line: Product, MRP, PTR (paste straight from Excel)
            <textarea className="rta-text" rows={6} value={quoteText} onChange={(e) => setQuoteText(e.target.value)}
              placeholder={'SPASMONIL\t33.00\t11.65\nBETAMOX LB\t177.00\t25.50\nOKACET 20.16 5.05'} />
          </label>
          <NumField label="Compare rates (days)" value={compareDays} onChange={setCompareDays} />
          <NumField label="Sales basis (days)" value={salesDays} onChange={setSalesDays} />
          <NumField label="Order for (days)" value={orderDays} onChange={setOrderDays} max={365} />
          <div className="trp-actions">
            <button type="button" className="ntm-button ntm-button--secondary" disabled={loading} onClick={matchQuote}>{loading && !quoteLines.length ? 'Matching…' : '1. Match products'}</button>
            <button type="button" className="ntm-button ntm-button--primary" disabled={loading || !quoteLines.some((l) => l.key)}
              onClick={() => run('quote/compare', {
                tenant_id: tenantId,
                compare_days: days(compareDays, 90), sales_days: days(salesDays, 90), order_days: days(orderDays, 30),
                lines: quoteLines.filter((l) => l.key).map((l) => ({ label: l.text, key: l.key, mrp: l.mrp, ptr: l.ptr })),
              })}>{loading && quoteLines.length ? 'Working…' : '2. Compare & order'}</button>
          </div>
        </div>
      )}
      {tab === 'quote' && quoteLines.length > 0 && (
        <div className="trp-tablewrap rta-match">
          <table className="trp-table">
            <thead><tr><th>#</th><th className="trp-left">Quoted</th><th className="rta-num">MRP</th><th className="rta-num">PTR</th><th className="trp-left">Matched product (check / change)</th></tr></thead>
            <tbody>
              {quoteLines.map((l, i) => (
                <tr key={i}>
                  <td>{i + 1}</td>
                  <td className="trp-left">{l.text}</td>
                  <td className="rta-num"><input className="rta-cell" value={l.mrp ?? ''} onChange={(e) => updateLine(i, { mrp: num(e.target.value) })} /></td>
                  <td className="rta-num"><input className="rta-cell" value={l.ptr ?? ''} onChange={(e) => updateLine(i, { ptr: num(e.target.value) })} /></td>
                  <td className={`trp-left${l.key ? '' : ' rta-warn'}`}>
                    <select value={l.key} onChange={(e) => updateLine(i, { key: e.target.value })}>
                      <option value="">- not matched / skip -</option>
                      {l.candidates.map((c) => (
                        <option key={c.key} value={c.key}>{c.label} · MRP {c.mrp ?? '-'} · pack {c.packs} · {c.stores.length} stores</option>
                      ))}
                    </select>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'fast' && (
        <div className="trp-bar rta-bar">
          <SupplierPicker suppliers={suppliers} selected={fastSup} onChange={setFastSup} loading={supLoading} />
          <div className="rta-side">
            <NumField label="Sales basis (days)" value={fastSalesDays} onChange={setFastSalesDays} />
            <NumField label="Least rate within (days)" value={rateDays} onChange={setRateDays} max={365} />
            <NumField label="Sold in at least (stores)" value={minStores} onChange={setMinStores} max={50} />
            <label className="trp-field">Skip products (one per line, optional)
              <textarea className="rta-text rta-small" rows={3} value={excludeText} onChange={(e) => setExcludeText(e.target.value)} />
            </label>
            <button type="button" className="ntm-button ntm-button--primary" disabled={loading || !fastSup.length}
              onClick={() => run('fast-movers', {
                tenant_id: tenantId, supplier_keys: fastSup, sales_days: days(fastSalesDays, 90), rate_days: days(rateDays, 30),
                min_stores: days(minStores, 3), exclude_names: excludeText.split(/\r?\n/).map((s) => s.trim()).filter(Boolean),
              })}>{loading ? 'Working… (about 30s)' : 'Show fast movers'}</button>
          </div>
        </div>
      )}

      {tab === 'diff' && (
        <div className="trp-bar rta-bar">
          <SupplierPicker suppliers={suppliers} selected={diffSup} onChange={setDiffSup} loading={supLoading} emptyMeansAll />
          <div className="rta-side">
            <label className="trp-field">From<input type="date" value={dateFrom} onChange={(e) => setDateFrom(e.target.value)} /></label>
            <label className="trp-field">To<input type="date" value={dateTo} onChange={(e) => setDateTo(e.target.value)} /></label>
            <NumField label="To verify above (% gap)" value={gapPct} onChange={setGapPct} max={500} />
            <button type="button" className="ntm-button ntm-button--primary" disabled={loading}
              onClick={() => run('rate-difference', {
                tenant_id: tenantId, supplier_keys: diffSup, date_from: dateFrom, date_to: dateTo, check_gap_pct: Number(gapPct) || 20,
              })}>{loading ? 'Working…' : 'Show rate difference'}</button>
          </div>
        </div>
      )}

      {tab === 'genericAnalysis' && (
        <div className="trp-bar rta-bar">
          <label className="trp-field">Period
            <select value={gaPeriodMode} onChange={(e) => setGaPeriodMode(e.target.value)}>
              <option value="current_month">Current month</option>
              <option value="last_90">Last 90 days</option>
              <option value="month">Single month</option>
            </select>
          </label>
          {gaPeriodMode === 'month' && (
            <>
              <NumField label="Year" value={gaYear} onChange={setGaYear} min={2020} max={2100} />
              <label className="trp-field">Month
                <select value={gaMonth} onChange={(e) => setGaMonth(Number(e.target.value))}>
                  {Array.from({ length: 12 }, (_, i) => i + 1).map((m) => (
                    <option key={m} value={m}>{new Date(2000, m - 1, 1).toLocaleString('en-IN', { month: 'long' })}</option>
                  ))}
                </select>
              </label>
            </>
          )}
          <NumField label="Best-rate window (days)" value={gaBenchmarkDays} onChange={setGaBenchmarkDays} min={7} max={365} />
          <div className="trp-actions">
            <button type="button" className="ntm-button ntm-button--primary" disabled={loading}
              onClick={() => run('generic-analysis', {
                tenant_id: tenantId, period_mode: gaPeriodMode,
                year: gaPeriodMode === 'month' ? gaYear : undefined,
                month: gaPeriodMode === 'month' ? gaMonth : undefined,
                benchmark_days: days(gaBenchmarkDays, 45),
              })}>{loading ? 'Working…' : 'Run analysis'}</button>
          </div>
        </div>
      )}

      {tab === 'nmw' && <NmwVarianceTab />}
      {tab === 'nmwActivity' && <NmwActivityTab />}
      {tab === 'generic' && <GenericProductsTab />}

      {!['nmw', 'nmwActivity', 'generic'].includes(tab) && error && <div className="status-line error">{error}</div>}
      {!['nmw', 'nmwActivity', 'generic'].includes(tab) && (result ? <ResultView result={result} onExcel={exportExcel} busy={exporting} />
        : !loading && <div className="empty-state">{tab === 'quote'
          ? 'Paste the quoted list, press "Match products", check the matches, then "Compare & order".'
          : tab === 'genericAnalysis'
          ? 'Pick a period and best-rate window, then Run analysis.'
          : 'Choose suppliers and press Show.'}</div>)}
    </PageLayout>
  );
}
