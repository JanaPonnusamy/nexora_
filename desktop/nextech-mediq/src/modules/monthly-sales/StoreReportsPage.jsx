// Store Reports -- every report of the legacy OrderDotNet "Reports" screen for
// one store: Stock Adjustment (stock correction), Sales (Discount), Monthly
// Sales, Margin, Daily Margin, Non Moving, Purchased Not Sold, Purchase
// Contribution, EYRUS 7-day, plus the expiry reports from the web catalog.
// Read-only over /api/reports/{key}?live=true, so a report with no rows shows
// "no rows" -- never sample data.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { storeReportCatalog, runStoreReport, storeReportSuppliers } from '../../services/legacyOrderService.js';
import './monthlySales.css';

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const nf = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 2 });
const nf0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });

function fmt(value, format) {
  if (value === null || value === undefined || value === '') return '';
  if (format === 'date') return String(value).slice(0, 10);
  if (format === 'money') return Number.isFinite(Number(value)) ? nf.format(Number(value)) : String(value);
  if (format === 'int') return Number.isFinite(Number(value)) ? nf0.format(Number(value)) : String(value);
  return String(value);
}

function toCsv(result) {
  const esc = (v) => `"${String(v ?? '').replace(/"/g, '""')}"`;
  const lines = [result.columns.map((c) => esc(c.label)).join(',')];
  result.rows.forEach((r) => lines.push(result.columns.map((c) => esc(r[c.key])).join(',')));
  if (result.summary) lines.push(result.columns.map((c) => esc(result.summary[c.key])).join(','));
  return `﻿${lines.join('\r\n')}`;
}

export function StoreReportsPage() {
  const { tenantId, storeId, stores, changeStore } = useAuth();
  const [catalog, setCatalog] = useState([]);
  const [key, setKey] = useState('stock-adj');
  const [from, setFrom] = useState(() => { const d = new Date(); d.setDate(d.getDate() - 1); return iso(d); });
  const [to, setTo] = useState(() => { const d = new Date(); d.setDate(d.getDate() - 1); return iso(d); });
  const [dwell, setDwell] = useState(120);
  const [supplier, setSupplier] = useState({ code: '', name: '' });
  const [suggest, setSuggest] = useState([]);
  const [division, setDivision] = useState('');
  const [result, setResult] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');

  useEffect(() => {
    storeReportCatalog().then((c) => setCatalog(c?.reports || [])).catch((e) => setError(e?.message || 'Could not load the report list'));
  }, []);

  const def = catalog.find((c) => c.key === key);
  const groups = useMemo(() => {
    const map = new Map();
    catalog.forEach((c) => { map.set(c.group, [...(map.get(c.group) || []), c]); });
    return [...map.entries()];
  }, [catalog]);

  useEffect(() => { setResult(null); setError(''); }, [key, storeId]);

  useEffect(() => {
    if (!def?.needs_supplier || !tenantId || !storeId || supplier.name.length < 2) { setSuggest([]); return undefined; }
    const timer = setTimeout(() => {
      storeReportSuppliers(tenantId, storeId, supplier.name).then((r) => setSuggest(r?.suppliers || [])).catch(() => setSuggest([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [def, tenantId, storeId, supplier.name]);

  const run = useCallback(async () => {
    if (!def || !tenantId || !storeId) return;
    setLoading(true);
    setError('');
    try {
      setResult(await runStoreReport(key, {
        tenant_id: tenantId,
        store_id: storeId,
        from: def.needs_date_range ? from : undefined,
        to: def.needs_date_range ? to : undefined,
        dwell_days: def.needs_dwell_days ? dwell : undefined,
        supplier_code: def.needs_supplier ? supplier.code : undefined,
        division_code: def.needs_division ? division : undefined,
      }));
    } catch (e) {
      setResult(null);
      setError(e?.message || 'Could not run the report');
    } finally {
      setLoading(false);
    }
  }, [def, key, tenantId, storeId, from, to, dwell, supplier.code, division]);

  const rows = useMemo(() => {
    if (!result) return [];
    const q = filter.trim().toLowerCase();
    if (!q) return result.rows;
    return result.rows.filter((r) => result.columns.some((c) => String(r[c.key] ?? '').toLowerCase().includes(q)));
  }, [result, filter]);

  const download = () => {
    const blob = new Blob([toCsv(result)], { type: 'text/csv;charset=utf-8' });
    const url = URL.createObjectURL(blob);
    const link = document.createElement('a');
    link.href = url;
    link.download = `${key}_${storeId}_${from}_${to}.csv`;
    link.click();
    URL.revokeObjectURL(url);
  };

  const storeOptions = (stores || []).filter((s) => String(s.tenant_id) === String(tenantId));

  return (
    <PageLayout title="Store Reports" description="Every legacy Reports-screen report for one store, run live from the synced data.">
      <div className="ms-screen">
        <div className="sr-groups">
          {groups.map(([group, items]) => (
            <div key={group} className="sr-group">
              <span className="sr-group__name">{group}</span>
              {items.map((c) => (
                <button key={c.key} type="button" className={`ms-chip${c.key === key ? ' active' : ''}`} onClick={() => setKey(c.key)}>{c.label}</button>
              ))}
            </div>
          ))}
        </div>

        <div className="ms-bar-controls">
          <label className="ms-field">Store
            <select value={storeId} onChange={(e) => changeStore(e.target.value)}>
              {storeOptions.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_name}</option>)}
            </select>
          </label>
          {def?.needs_date_range ? (
            <>
              <label className="ms-field">From<input type="date" value={from} max={iso(new Date())} onChange={(e) => setFrom(e.target.value)} /></label>
              <label className="ms-field">To<input type="date" value={to} max={iso(new Date())} onChange={(e) => setTo(e.target.value)} /></label>
            </>
          ) : null}
          {def?.needs_dwell_days ? (
            <label className="ms-field">Dwell days<input type="number" min="0" value={dwell} onChange={(e) => setDwell(Number(e.target.value))} /></label>
          ) : null}
          {def?.needs_supplier ? (
            <label className="ms-field">Supplier (optional)
              <input list="sr-suppliers" placeholder="Type to search" value={supplier.name}
                onChange={(e) => {
                  const name = e.target.value;
                  const hit = suggest.find((s) => s.supplier_name === name);
                  setSupplier({ name, code: hit ? hit.supplier_code : '' });
                }} />
              <datalist id="sr-suppliers">{suggest.map((s) => <option key={s.supplier_code} value={s.supplier_name} />)}</datalist>
            </label>
          ) : null}
          {def?.needs_division ? (
            <label className="ms-field">Division code<input value={division} onChange={(e) => setDivision(e.target.value)} /></label>
          ) : null}
          <div className="ms-actions">
            <button type="button" className="ntm-button ntm-button--primary" onClick={run} disabled={loading || !storeId}>{loading ? 'Running…' : 'Run report'}</button>
            <button type="button" className="ntm-button" onClick={download} disabled={!result || !result.rows.length}>Download CSV</button>
          </div>
        </div>

        {error ? <div className="ms-error" role="alert">{error}</div> : null}

        {result ? (
          <>
            <div className="sr-head">
              <strong>{result.title}</strong>
              <span className="ms-note">{result.rows.length} rows</span>
              <input className="ms-select" placeholder="Filter rows…" value={filter} onChange={(e) => setFilter(e.target.value)} />
            </div>
            {result.rows.length === 0 ? (
              <div className="ms-note">No rows for this store and selection.</div>
            ) : (
              <div className="ms-tablewrap ms-tablewrap--tall">
                <table className="ms-table sr-table">
                  <thead>
                    <tr>{result.columns.map((c) => <th key={c.key} className={c.align === 'right' ? undefined : 'ms-left'}>{c.label}</th>)}</tr>
                  </thead>
                  <tbody>
                    {rows.slice(0, 2000).map((r, i) => (
                      <tr key={i}>
                        {result.columns.map((c) => <td key={c.key} className={c.align === 'right' ? undefined : 'ms-left'}>{fmt(r[c.key], c.format)}</td>)}
                      </tr>
                    ))}
                  </tbody>
                  {result.summary ? (
                    <tfoot>
                      <tr className="ms-foot">
                        {result.columns.map((c) => <td key={c.key} className={c.align === 'right' ? undefined : 'ms-left'}>{fmt(result.summary[c.key], c.format)}</td>)}
                      </tr>
                    </tfoot>
                  ) : null}
                </table>
              </div>
            )}
            {rows.length > 2000 ? <div className="ms-note">Showing 2000 of {rows.length} rows - download the CSV for all.</div> : null}
          </>
        ) : (loading ? <div className="ms-note">Running…</div> : <div className="ms-note">Pick a report, set the filters, then Run report.</div>)}
      </div>
    </PageLayout>
  );
}

export default StoreReportsPage;
