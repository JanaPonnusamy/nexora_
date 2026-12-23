// Review Reports -- super admin. One click rebuilds the tenant's review pack
// and every report behind it on the HO, from fresh store data (read only):
// review pack, store comparison (Monthly Sales Analysis -> Compare Months),
// all-stores stock review (non-moving + expiry, excess with interest, marked
// stock-in-hand buying), supplier contribution, buying findings, expiry, deep
// analysis, salesman and purchase entry, RG Life sales. Past runs stay
// downloadable, file by file or as one zip.
import React, { useCallback, useEffect, useRef, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  downloadReviewFile,
  downloadReviewZip,
  reviewReportsRun,
  reviewReportsStatus,
  startReviewReports,
} from '../../services/reviewReportsService.js';
import '../monthly-sales/monthlySales.css';
import '../tenant-analysis/tenantAnalysis.css';

const OPEN = new Set(['QUEUED', 'RUNNING']);
const STATUS_TEXT = { QUEUED: 'Queued', RUNNING: 'Running', DONE: 'Done', FAILED: 'Failed' };

function when(value) {
  if (!value) return '';
  const d = new Date(String(value).replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function duration(run) {
  if (!run.started_at || !run.finished_at) return '';
  const s = (new Date(run.finished_at) - new Date(run.started_at)) / 1000;
  return Number.isFinite(s) ? `${Math.round(s / 60)} min` : '';
}

const size = (b) => (b >= 1e6 ? `${(b / 1e6).toFixed(1)} MB` : `${Math.max(1, Math.round(b / 1e3))} KB`);

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function ReviewReportsPage() {
  const { tenantId, tenants, changeTenant } = useAuth();
  const [data, setData] = useState(null);
  const [form, setForm] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [openRun, setOpenRun] = useState(null);
  const [downloading, setDownloading] = useState('');
  const timer = useRef(null);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError('');
    try {
      const d = await reviewReportsStatus(tenantId);
      setData(d);
      setForm((f) => f || { ...d.defaults });
      setOpenRun((d.runs || []).find((r) => OPEN.has(r.status)) || null);
    } catch (e) {
      setError(e?.message || 'Could not load Review Reports');
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  useEffect(() => {
    setData(null); setForm(null); setOpenRun(null);
    load();
  }, [load]);

  // Poll an open run until it finishes, then refresh the list.
  useEffect(() => {
    clearInterval(timer.current);
    if (!openRun) return undefined;
    timer.current = setInterval(async () => {
      try {
        const r = await reviewReportsRun(tenantId, openRun.run_id);
        if (OPEN.has(r.status)) setOpenRun(r);
        else { setOpenRun(null); load(); }
      } catch {
        /* keep polling */
      }
    }, 15000);
    return () => clearInterval(timer.current);
  }, [openRun?.run_id, tenantId, load]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = async () => {
    setStarting(true);
    setError('');
    try {
      const r = await startReviewReports(tenantId, form);
      setOpenRun(r.run);
      if (!r.created) setError('A run is already in progress; showing it.');
      load();
    } catch (e) {
      setError(e?.message || 'Could not start the run');
    } finally {
      setStarting(false);
    }
  };

  const get = async (run, name) => {
    setDownloading(`${run.run_id}:${name || 'zip'}`);
    try {
      const { blob, name: n } = name ? await downloadReviewFile(tenantId, run.run_id, name) : await downloadReviewZip(tenantId, run.run_id);
      saveBlob(blob, n);
    } catch (e) {
      setError(e?.message || 'Download failed');
    } finally {
      setDownloading('');
    }
  };

  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const runs = data?.runs || [];
  const latest = runs.find((r) => r.status === 'DONE');
  const tenantName = data?.tenant_name || (tenants || []).find((t) => String(t.tenant_id) === String(tenantId))?.tenant_name;

  return (
    <PageLayout
      title="Review Reports"
      description={`Review pack and reports for ${tenantName || 'the tenant'}, rebuilt from fresh store data: store comparison, non-moving and expiry, excess and interest, stock-in-hand buying, suppliers, buying findings, expiry, deep analysis, salesman and RG Life.`}
      actions={(tenants || []).length > 1 ? (
        <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
          {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
        </select>
      ) : null}
    >
      <div className="ms-screen ta-screen">
        <div className="ta-hero">
          <div>
            <div className="ta-hero__title">Generate the reports</div>
            <div className="ms-note">
              {data && !data.available ? data.reason : 'Reads every store on the HO (read only) and builds every PDF and Excel; about 30–40 minutes. One run at a time.'}
            </div>
          </div>
          <div className="ms-actions">
            <button type="button" className="ntm-button" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
            <button type="button" className="ntm-button ntm-button--primary" onClick={start}
              disabled={starting || Boolean(openRun) || !tenantId || !data?.available || !form}>
              {starting ? 'Starting…' : 'Generate'}
            </button>
          </div>
        </div>

        {form ? (
          <div className="ta-settings">
            <div className="ta-settings__grid">
              <label className="ms-field">Review date
                <input type="date" value={form.date} onChange={(e) => set('date', e.target.value)} />
              </label>
              <label className="ms-field">Month (salesman, suppliers, RG Life)
                <input type="month" value={form.month} onChange={(e) => setForm((f) => ({ ...f, month: e.target.value, month_b: e.target.value }))} />
              </label>
              <label className="ms-field">Compare: Month A (base)
                <input type="month" value={form.month_a} onChange={(e) => set('month_a', e.target.value)} />
              </label>
              <label className="ms-field">Compare: Month B
                <input type="month" value={form.month_b} onChange={(e) => set('month_b', e.target.value)} />
              </label>
            </div>
          </div>
        ) : null}

        {error ? <div className="ms-error" role="alert">{error}</div> : null}

        {openRun ? (
          <div className="ta-run">
            <span className={`ta-pill ta-pill--${openRun.status.toLowerCase()}`}>{STATUS_TEXT[openRun.status] || openRun.status}</span>
            <span className="ms-note">
              {openRun.steps ? `Step ${openRun.step} of ${openRun.steps}: ${openRun.step_name}. ` : ''}
              Started {when(openRun.started_at)} by {openRun.requested_by}. The page checks every 15 seconds.
            </span>
          </div>
        ) : null}

        {latest ? (
          <>
            <div className="ta-section">
              Latest reports · review date {latest.params?.date} · compare {latest.params?.month_a} vs {latest.params?.month_b} · built {when(latest.finished_at)}
            </div>
            <div className="ms-tablewrap">
              <table className="ms-table">
                <thead><tr><th className="ms-left">File</th><th>Size</th><th /></tr></thead>
                <tbody>
                  {(latest.files || []).map((f) => (
                    <tr key={f.name}>
                      <td className="ms-left">{f.name}</td>
                      <td>{size(f.bytes)}</td>
                      <td>
                        <button type="button" className="ms-chip" onClick={() => get(latest, f.name)} disabled={downloading === `${latest.run_id}:${f.name}`}>Download</button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="ms-actions ms-actions--left">
              <button type="button" className="ntm-button" onClick={() => get(latest, null)} disabled={downloading === `${latest.run_id}:zip`}>Download all (zip)</button>
            </div>
          </>
        ) : null}

        <div className="ta-section">Runs</div>
        <div className="ms-tablewrap">
          <table className="ms-table">
            <thead>
              <tr><th className="ms-left">Requested</th><th className="ms-left">By</th><th className="ms-left">Parameters</th><th className="ms-left">Status</th><th>Time</th><th>Files</th></tr>
            </thead>
            <tbody>
              {runs.length === 0 ? (
                <tr><td colSpan={6} className="ms-left ms-muted">No runs yet for this tenant.</td></tr>
              ) : runs.map((r) => (
                <tr key={r.run_id}>
                  <td className="ms-left">{when(r.requested_at)}</td>
                  <td className="ms-left">{r.requested_by}</td>
                  <td className="ms-left">{r.params?.date} · {r.params?.month} · {r.params?.month_a} vs {r.params?.month_b}</td>
                  <td className="ms-left">
                    <span className={`ta-pill ta-pill--${String(r.status).toLowerCase()}`} title={r.error || ''}>{STATUS_TEXT[r.status] || r.status}</span>
                    {r.status === 'FAILED' && r.error ? <span className="ms-down" title={r.error}> {String(r.error).slice(0, 80)}</span> : null}
                  </td>
                  <td>{duration(r)}</td>
                  <td>
                    {r.status === 'DONE' ? (
                      <button type="button" className="ms-chip" onClick={() => get(r, null)} disabled={downloading === `${r.run_id}:zip`}>Zip ({(r.files || []).length})</button>
                    ) : ''}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </div>
    </PageLayout>
  );
}
