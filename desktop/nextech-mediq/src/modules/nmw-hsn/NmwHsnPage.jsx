// NMW HSN Check (owner request 2026-12-09): NMW e-invoice upload fails with
// "2311 : 6 digits HSN code is mandatory" when a bill line carries a padded
// 4-digit HSN (30010000, 30040000). This page connects straight to NMW's own
// Shopaid DB, lists bad-HSN sale lines and pending bills whose line HSN differs
// from the product master, and fixes them only when the user presses Update.
// Writes touch Products.HSNId and ProductSaleInformation.SalHSNId only; the
// backend backs the rows up first. Super admin only, NMW only.
// Backend: backend/modules/nmw_hsn.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { apiGet, apiPost } from '../../api/client.js';
import '../platform-hub/platformHub.css';
import './nmwHsn.css';

// NMW's DB is reached from the platform HO itself, whichever tenant is picked.
const OPTS = { skipHoRouting: true, timeoutMs: 180000 };
const SERIES = [['D', 'D (e-invoice)'], ['TO', 'TO (transfer)'], ['', 'All series']];

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const keyOf = (f) => `${f.product_code}|${f.from_hsn_id ?? ''}`;

function fmtDate(value) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short', year: '2-digit' });
}

function HsnPicker({ product, onPick, onClose }) {
  const [q, setQ] = useState('');
  const [rows, setRows] = useState([]);
  const [error, setError] = useState('');
  useEffect(() => {
    const t = setTimeout(() => {
      apiGet(`/api/nmw-hsn/hsn?q=${encodeURIComponent(q)}`, OPTS).then(setRows).catch((err) => setError(err.message));
    }, 250);
    return () => clearTimeout(t);
  }, [q]);
  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label="Pick HSN">
      <div className="phub-dialog nhsn-picker">
        <h3>New HSN — {product.product_name}</h3>
        <input className="nhsn-search" autoFocus placeholder="Type HSN digits or description…" value={q} onChange={(e) => setQ(e.target.value)} />
        {error && <div className="status-line error">{error}</div>}
        <div className="trp-tablewrap nhsn-pick-list">
          <table className="trp-table">
            <thead><tr><th className="trp-left">HSN</th><th className="trp-left">Id</th><th className="trp-left">Description</th><th className="trp-center">Products</th></tr></thead>
            <tbody>
              {rows.map((h) => (
                <tr key={h.hsn_id} className="nhsn-click" onClick={() => onPick(h)}>
                  <td className="trp-left"><b>{h.hsn}</b></td><td className="trp-left">{h.hsn_id}</td>
                  <td className="trp-left">{h.description}</td><td className="trp-center">{h.products}</td>
                </tr>
              ))}
              {!rows.length && <tr><td colSpan={4} className="ow-empty">No valid HSN matches.</td></tr>}
            </tbody>
          </table>
        </div>
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose}>Cancel</button>
        </div>
      </div>
    </div>
  );
}

function ConfirmDialog({ items, range, onClose, onDone }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async () => {
    setBusy(true); setError('');
    try {
      onDone(await apiPost('/api/nmw-hsn/apply', {
        date_from: range.from, date_to: range.to, series: range.series ? [range.series] : [],
        items: items.map((i) => ({ product_code: i.product_code, from_hsn_id: i.from_hsn_id, to_hsn_id: i.to_hsn_id, update_product: i.update_product })),
      }, OPTS));
    } catch (err) { setError(err.message || 'Update failed — nothing was changed'); setBusy(false); }
  };
  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label="Confirm HSN update">
      <div className="phub-dialog nhsn-picker">
        <h3>Update HSN in the NMW database?</h3>
        <div className="status-line">
          Sale lines dated {range.from} to {range.to} ({range.series || 'all series'}) that still carry the old HSN are changed.
          Bills that already have an IRN are never touched. The rows are backed up first, then everything is saved in one go.
        </div>
        <div className="trp-tablewrap">
          <table className="trp-table">
            <thead><tr><th className="trp-left">Product</th><th className="trp-left">Old HSN</th><th className="trp-left">New HSN</th><th className="trp-center">Product master too</th></tr></thead>
            <tbody>
              {items.map((i) => (
                <tr key={keyOf(i)}>
                  <td className="trp-left">{i.product_code} {i.product_name}</td>
                  <td className="trp-left">{i.from_hsn || 'none'}</td>
                  <td className="trp-left"><b>{i.to_hsn}</b> ({i.to_hsn_id})</td>
                  <td className="trp-center">{i.update_product ? 'yes' : 'no'}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={run} disabled={busy}>{busy ? 'Updating…' : `Update ${items.length} product${items.length === 1 ? '' : 's'}`}</button>
        </div>
      </div>
    </div>
  );
}

export function NmwHsnPage() {
  const today = new Date();
  const [from, setFrom] = useState(iso(new Date(today.getFullYear(), today.getMonth() - 1, 1)));
  const [to, setTo] = useState(iso(today));
  const [series, setSeries] = useState('D');
  const [conn, setConn] = useState(null);
  const [connError, setConnError] = useState('');
  const [report, setReport] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [edits, setEdits] = useState({});
  const [selected, setSelected] = useState(() => new Set());
  const [picking, setPicking] = useState(null);
  const [confirming, setConfirming] = useState(false);
  const [result, setResult] = useState(null);
  const [tab, setTab] = useState('fixes');

  useEffect(() => {
    apiGet('/api/nmw-hsn/status', OPTS).then(setConn).catch((err) => setConnError(err.message || 'Cannot reach the NMW database'));
  }, []);

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const r = await apiGet(`/api/nmw-hsn/report?date_from=${from}&date_to=${to}${series ? `&series=${series}` : ''}`, OPTS);
      setReport(r);
      const next = {};
      r.fixes.forEach((f) => {
        next[keyOf(f)] = { to_hsn_id: f.suggested_hsn_id, to_hsn: f.suggested_hsn, update_product: f.update_product };
      });
      setEdits(next);
      setSelected(new Set(r.fixes.filter((f) => f.suggested_hsn_id).map(keyOf)));
    } catch (err) {
      setError(err.message || 'Could not load the report');
    } finally {
      setLoading(false);
    }
  }, [from, to, series]);
  useEffect(() => { if (conn) load(); }, [conn]); // eslint-disable-line react-hooks/exhaustive-deps

  const fixes = report?.fixes || [];
  const rows = useMemo(() => fixes.map((f) => ({ ...f, ...(edits[keyOf(f)] || {}) })), [fixes, edits]);
  const chosen = rows.filter((r) => selected.has(keyOf(r)) && r.to_hsn_id && r.to_hsn_id !== r.from_hsn_id);
  const edit = (f, patch) => setEdits((cur) => ({ ...cur, [keyOf(f)]: { ...cur[keyOf(f)], ...patch } }));
  const toggle = (f) => setSelected((cur) => {
    const next = new Set(cur);
    if (next.has(keyOf(f))) next.delete(keyOf(f)); else next.add(keyOf(f));
    return next;
  });

  const lines = tab === 'bad' ? report?.bad_lines || [] : report?.mismatch_lines || [];
  return (
    <PageLayout title="NMW HSN Check" description="Finds NMW bill lines whose HSN the e-invoice portal rejects (error 2311) and fixes them in the NMW database when you press Update. Super admin only." dense>
      <div className="phub-bar">
        {conn ? <span className="phub-ok">Connected: {conn.connected_server} / {conn.connected_database}</span>
          : connError ? <span className="rta-warn">No direct access to the NMW database from this HO: {connError}</span>
            : <span className="status-line">Connecting to NMW…</span>}
      </div>
      <div className="phub-bar">
        <label className="nhsn-field">From <input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></label>
        <label className="nhsn-field">To <input type="date" value={to} min={from} onChange={(e) => setTo(e.target.value)} /></label>
        <select value={series} onChange={(e) => setSeries(e.target.value)} aria-label="Series">
          {SERIES.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
        </select>
        <button type="button" className="ntm-button ntm-button--primary" onClick={load} disabled={!conn || loading}>{loading ? 'Checking…' : 'Check'}</button>
        <span className="phub-spacer" />
        {report && (
          <span className="status-line">
            {report.bills_in_range} bills · {report.bills_without_irn} without IRN · {report.bad_lines.length} bad-HSN bill lines · {report.mismatch_lines.length} pending lines differ from product
          </span>
        )}
      </div>
      {error && <div className="status-line error">{error}</div>}

      {result && (
        <div className="nhsn-result">
          <b>Updated.</b>{' '}
          {result.results.map((r) => `${r.product_code}: ${r.lines_updated} line${r.lines_updated === 1 ? '' : 's'}${r.products_updated ? ' + product master' : ''}`).join(' · ')}
          <div className="status-line">Backup: {result.backups.map((b) => `${b.path} (${b.rows} rows)`).join(', ')}</div>
          <div className="status-line">Now re-upload those bills in Shopaid: Continuous Bill Print → E-invoice Pending/Failure → E-Invoice Upload (Alt+D).</div>
        </div>
      )}

      {report && (
        <>
          <div className="phub-bar">
            <div className="nhsn-chips" role="tablist">
              {[['fixes', `Fix list (${fixes.length})`], ['bad', `Bad-HSN lines (${report.bad_lines.length})`], ['mismatch', `Differs from product (${report.mismatch_lines.length})`]].map(([id, label]) => (
                <button key={id} type="button" role="tab" aria-selected={tab === id} className={`ntm-button ${tab === id ? 'ntm-button--primary' : 'ntm-button--secondary'}`} onClick={() => setTab(id)}>{label}</button>
              ))}
            </div>
            <span className="phub-spacer" />
            {tab === 'fixes' && (
              <button type="button" className="ntm-button ntm-button--primary" disabled={!chosen.length} onClick={() => setConfirming(true)}>
                Update HSN ({chosen.length})
              </button>
            )}
          </div>

          {tab === 'fixes' ? (
            <div className="trp-tablewrap">
              <table className="trp-table">
                <thead><tr>
                  <th className="trp-center">
                    <input type="checkbox" aria-label="Select all" checked={rows.length > 0 && rows.every((r) => selected.has(keyOf(r)))}
                      onChange={(e) => setSelected(e.target.checked ? new Set(rows.map(keyOf)) : new Set())} />
                  </th>
                  <th className="trp-left">Problem</th><th className="trp-left">Code</th><th className="trp-left">Product</th><th className="trp-left">Tax</th>
                  <th className="trp-left">Bill line HSN</th><th className="trp-left">Product master HSN</th><th className="trp-center">Bills</th><th className="trp-center">Lines</th>
                  <th className="trp-left">New HSN</th><th className="trp-center">Fix product master</th>
                </tr></thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={keyOf(r)}>
                      <td className="trp-center"><input type="checkbox" checked={selected.has(keyOf(r))} onChange={() => toggle(r)} aria-label={`Select ${r.product_name}`} /></td>
                      <td className="trp-left">{r.reason === 'bad' ? <span className="rta-warn">Rejected HSN</span> : <span className="phub-tag">Differs</span>}</td>
                      <td className="trp-left">{r.product_code}</td>
                      <td className="trp-left"><b>{r.product_name}</b></td>
                      <td className="trp-left">{r.tax_name || r.tax_code}</td>
                      <td className="trp-left">{r.from_hsn || 'none'} <span className="status-line">({r.from_hsn_id ?? '—'})</span></td>
                      <td className="trp-left">
                        {r.product_hsn_bad ? <span className="rta-warn">{r.product_hsn || 'none'}</span> : r.product_hsn}
                        <span className="status-line"> ({r.product_hsn_id ?? '—'})</span>
                      </td>
                      <td className="trp-center" title={r.bills.join(', ')}>{r.bills.length}</td>
                      <td className="trp-center">{r.lines}</td>
                      <td className="trp-left">
                        <button type="button" className="ntm-button ntm-button--secondary nhsn-pick" onClick={() => setPicking(r)}>
                          {r.to_hsn ? `${r.to_hsn} (${r.to_hsn_id})` : 'Pick HSN…'}
                        </button>
                        <div className="status-line">{r.suggested_from}</div>
                      </td>
                      <td className="trp-center">
                        <input type="checkbox" checked={Boolean(r.update_product)} onChange={(e) => edit(r, { update_product: e.target.checked })}
                          disabled={r.product_hsn_id !== r.from_hsn_id} aria-label="Also fix product master"
                          title={r.product_hsn_id !== r.from_hsn_id ? 'Product master already has a different HSN' : 'Also change the product master'} />
                      </td>
                    </tr>
                  ))}
                  {!rows.length && <tr><td colSpan={11} className="ow-empty">{loading ? 'Checking…' : 'No HSN problems in this range.'}</td></tr>}
                </tbody>
              </table>
            </div>
          ) : (
            <div className="trp-tablewrap">
              <table className="trp-table">
                <thead><tr>
                  <th className="trp-left">Bill</th><th className="trp-left">Date</th><th className="trp-left">Series</th><th className="trp-left">Product</th>
                  <th className="trp-left">Line HSN</th>{tab === 'bad' ? <th className="trp-left">Tax</th> : <th className="trp-left">Product HSN</th>}
                  {tab === 'bad' && <th className="trp-center">IRN</th>}<th className="trp-center">Lines</th>
                </tr></thead>
                <tbody>
                  {lines.map((l) => (
                    <tr key={`${l.series}|${l.bill_number}|${l.product_code}|${l.line_hsn_id}`}>
                      <td className="trp-left"><b>{l.bill_number}</b></td><td className="trp-left">{fmtDate(l.bill_date)}</td><td className="trp-left">{l.series}</td>
                      <td className="trp-left">{l.product_code} {l.product_name}</td>
                      <td className="trp-left">{l.line_hsn || 'none'}</td>
                      {tab === 'bad' ? <td className="trp-left">{l.tax_name || l.tax_code}</td> : <td className="trp-left">{l.product_hsn}</td>}
                      {tab === 'bad' && <td className="trp-center">{l.has_irn ? <span className="phub-ok">yes</span> : <span className="rta-warn">no</span>}</td>}
                      <td className="trp-center">{l.lines}</td>
                    </tr>
                  ))}
                  {!lines.length && <tr><td colSpan={8} className="ow-empty">Nothing in this range.</td></tr>}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}

      {picking && (
        <HsnPicker product={picking} onClose={() => setPicking(null)}
          onPick={(h) => { edit(picking, { to_hsn_id: h.hsn_id, to_hsn: h.hsn }); setSelected((cur) => new Set(cur).add(keyOf(picking))); setPicking(null); }} />
      )}
      {confirming && (
        <ConfirmDialog items={chosen} range={{ from, to, series }} onClose={() => setConfirming(false)}
          onDone={(res) => { setConfirming(false); setResult(res); load(); }} />
      )}
    </PageLayout>
  );
}
