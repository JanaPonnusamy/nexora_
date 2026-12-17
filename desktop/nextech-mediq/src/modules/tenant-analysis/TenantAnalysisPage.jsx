// Tenant Analysis -- super admin. One click runs every analysis report for the
// selected tenant on the HO (Nexora engine, read only over the synced store
// data): store summary, nil stock, dead & non-moving stock, rate difference and
// margin, delivered as one PDF and one Excel. "Run after next sync" waits until
// every store has finished a fresh sync. Past runs stay downloadable.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  deleteTenantAnalysisProfile,
  downloadTenantAnalysisFile,
  saveTenantAnalysisProfile,
  saveTenantAnalysisSettings,
  startTenantAnalysis,
  tenantAnalysisProfiles,
  tenantAnalysisRun,
  tenantAnalysisStatus,
} from '../../services/tenantAnalysisService.js';
import { ReportSettings } from './ReportSettings.jsx';
import '../monthly-sales/monthlySales.css';
import './tenantAnalysis.css';

const nf0 = new Intl.NumberFormat('en-IN', { maximumFractionDigits: 0 });
const lakh = (v) => (v === null || v === undefined ? '-' : `₹${(Number(v) / 1e5).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })} L`);
const money = (v) => (v === null || v === undefined ? '-' : `₹${nf0.format(Number(v))}`);
const OPEN = new Set(['WAITING', 'QUEUED', 'RUNNING']);
const STATUS_TEXT = { WAITING: 'Waiting for every store to sync', QUEUED: 'Queued', RUNNING: 'Running', DONE: 'Done', FAILED: 'Failed' };

function when(value) {
  if (!value) return 'never';
  const d = new Date(String(value).replace(' ', 'T'));
  if (Number.isNaN(d.getTime())) return String(value);
  return d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
}

function ageMinutes(value) {
  if (!value) return Infinity;
  const d = new Date(String(value).replace(' ', 'T'));
  return Number.isNaN(d.getTime()) ? Infinity : (Date.now() - d.getTime()) / 60000;
}

function duration(run) {
  if (!run.started_at || !run.finished_at) return '';
  const s = (new Date(run.finished_at.replace(' ', 'T')) - new Date(run.started_at.replace(' ', 'T'))) / 1000;
  return Number.isFinite(s) ? `${Math.round(s / 60)} min` : '';
}

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function Kpi({ label, value, sub, tone }) {
  return (
    <div className={`ms-kpi ta-kpi${tone ? ` ta-kpi--${tone}` : ''}`}>
      <div className="ms-kpi__label">{label}</div>
      <div className="ms-kpi__value">{value}</div>
      {sub ? <div className="ms-kpi__sub">{sub}</div> : null}
    </div>
  );
}

function SettingsPanel({ tenantId, settings, stores, onSaved }) {
  const [form, setForm] = useState(null);
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');

  useEffect(() => {
    if (!settings) return;
    setForm({
      own_supplier_pattern: settings.own_supplier_pattern || '',
      auto_daily_time: settings.auto_daily_time || '',
      warehouses: (settings.warehouses || []).join(', '),
      nil_min_bills: settings.nil_min_bills ?? 3,
      nil_recent_days: settings.nil_recent_days ?? 30,
      rate_days: settings.rate_days ?? 90,
      store_names: { ...(settings.store_names || {}) },
    });
  }, [settings]);

  if (!form) return null;
  const set = (k, v) => setForm((f) => ({ ...f, [k]: v }));
  const save = async () => {
    setBusy(true);
    setMsg('');
    try {
      await saveTenantAnalysisSettings(tenantId, {
        ...form,
        warehouses: form.warehouses.split(',').map((s) => s.trim().toUpperCase()).filter(Boolean),
        nil_min_bills: Number(form.nil_min_bills) || 3,
        nil_recent_days: Number(form.nil_recent_days) || 30,
        rate_days: Number(form.rate_days) || 90,
      });
      setMsg('Saved');
      onSaved();
    } catch (e) {
      setMsg(e?.message || 'Not saved');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ta-settings">
      <div className="ta-settings__grid">
        <label className="ms-field ta-wide">Own-group suppliers (pattern, never counted as a loss)
          <input value={form.own_supplier_pattern} onChange={(e) => set('own_supplier_pattern', e.target.value)} placeholder="e.g. SUCCES|MURUGAN HOSPITAL ?SUPPLIES" />
        </label>
        <label className="ms-field">Daily auto-run (HH:MM, blank = off)
          <input value={form.auto_daily_time} onChange={(e) => set('auto_daily_time', e.target.value)} placeholder="08:30" />
        </label>
        <label className="ms-field">Warehouses (blank = detect)
          <input value={form.warehouses} onChange={(e) => set('warehouses', e.target.value)} placeholder="MWH, SUC" />
        </label>
        <label className="ms-field">Nil: min bills in 90 d
          <input type="number" min="1" value={form.nil_min_bills} onChange={(e) => set('nil_min_bills', e.target.value)} />
        </label>
        <label className="ms-field">Nil: sold within days
          <input type="number" min="1" value={form.nil_recent_days} onChange={(e) => set('nil_recent_days', e.target.value)} />
        </label>
        <label className="ms-field">Rate window (days)
          <input type="number" min="7" value={form.rate_days} onChange={(e) => set('rate_days', e.target.value)} />
        </label>
      </div>
      <div className="ta-names">
        {stores.map((s) => (
          <label key={s.store_code} className="ms-field">{s.store_code}
            <input value={form.store_names[s.store_code] || ''} placeholder={s.store_name}
              onChange={(e) => set('store_names', { ...form.store_names, [s.store_code]: e.target.value })} />
          </label>
        ))}
      </div>
      <div className="ms-actions ms-actions--left">
        <button type="button" className="ntm-button ntm-button--primary" onClick={save} disabled={busy}>{busy ? 'Saving…' : 'Save settings'}</button>
        {msg ? <span className="ms-note">{msg}</span> : null}
      </div>
    </div>
  );
}

export function TenantAnalysisPage() {
  const { tenantId, tenants, changeTenant } = useAuth();
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);
  const [starting, setStarting] = useState(false);
  const [openRun, setOpenRun] = useState(null);
  const [showSettings, setShowSettings] = useState(false);
  const [downloading, setDownloading] = useState('');
  const [picked, setPicked] = useState(null); // report sections ticked for the next run
  // Per-report options (period, rows, rules, wording) and saved settings profiles
  const [opts, setOpts] = useState({});
  const [profiles, setProfiles] = useState([]);
  const [profileId, setProfileId] = useState(null);
  const [showReport, setShowReport] = useState(true);
  const [profBusy, setProfBusy] = useState(false);
  const [profMsg, setProfMsg] = useState('');
  const timer = useRef(null);

  const load = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError('');
    try {
      const d = await tenantAnalysisStatus(tenantId);
      setData(d);
      setOpenRun((d.runs || []).find((r) => OPEN.has(r.status)) || null);
      return d;
    } catch (e) {
      setError(e?.message || 'Could not load Tenant Analysis');
    } finally {
      setLoading(false);
    }
  }, [tenantId]);

  const loadProfiles = useCallback(async (applyDefault) => {
    if (!tenantId) return;
    try {
      const r = await tenantAnalysisProfiles(tenantId);
      const list = r.profiles || [];
      setProfiles(list);
      if (applyDefault) {
        // my default first, then the tenant's default
        const def = list.find((p) => p.is_default && p.scope === 'user') || list.find((p) => p.is_default && p.scope === 'tenant');
        if (def) {
          setProfileId(def.profile_id);
          setPicked(def.body?.sections?.length ? def.body.sections : null);
          setOpts(def.body?.section_opts || {});
        }
      }
    } catch {
      setProfiles([]); // an HO without saved settings support
    }
  }, [tenantId]);

  useEffect(() => {
    setData(null); setOpenRun(null); setPicked(null); setOpts({}); setProfileId(null); setProfMsg('');
    load();
    loadProfiles(true);
  }, [load, loadProfiles]);

  const pickProfile = (id) => {
    setProfileId(id);
    setProfMsg('');
    const p = profiles.find((x) => x.profile_id === id);
    if (!p) { setOpts({}); setPicked(null); return; }
    setPicked(p.body?.sections?.length ? p.body.sections : null);
    setOpts(p.body?.section_opts || {});
  };

  const saveProfile = async ({ name, scope, isDefault, profileId: pid }) => {
    setProfBusy(true);
    setProfMsg('');
    try {
      const r = await saveTenantAnalysisProfile(tenantId, { name, scope, isDefault, profileId: pid, body: { sections: chosen, section_opts: opts } });
      await loadProfiles(false);
      setProfileId(r.profile_id);
      setProfMsg(`Saved "${name}"`);
    } catch (e) {
      setProfMsg(e?.message || 'Not saved');
    } finally {
      setProfBusy(false);
    }
  };

  const deleteProfile = async (p) => {
    if (!window.confirm(`Delete the saved settings "${p.name}"?`)) return;
    setProfBusy(true);
    try {
      await deleteTenantAnalysisProfile(tenantId, p.profile_id);
      setProfileId(null);
      await loadProfiles(false);
      setProfMsg(`Deleted "${p.name}"`);
    } catch (e) {
      setProfMsg(e?.message || 'Not deleted');
    } finally {
      setProfBusy(false);
    }
  };

  // Poll an open run until it finishes, then refresh the page data.
  useEffect(() => {
    clearInterval(timer.current);
    if (!openRun) return undefined;
    timer.current = setInterval(async () => {
      try {
        const r = await tenantAnalysisRun(openRun.run_id);
        if (OPEN.has(r.status)) setOpenRun(r);
        else { setOpenRun(null); load(); }
      } catch {
        /* keep polling */
      }
    }, 10000);
    return () => clearInterval(timer.current);
  }, [openRun?.run_id, load]); // eslint-disable-line react-hooks/exhaustive-deps

  const start = async (wait) => {
    setStarting(true);
    setError('');
    try {
      const used = Object.fromEntries(Object.entries(opts).filter(([k]) => chosen.includes(k) || k === 'common'));
      const r = await startTenantAnalysis(tenantId, wait, chosen, Object.keys(used).length ? { section_opts: used } : null);
      setOpenRun(r.run);
      if (!r.created) setError('A run for this tenant is already open; showing it.');
      load();
    } catch (e) {
      setError(e?.message || 'Could not start the run');
    } finally {
      setStarting(false);
    }
  };

  const download = async (run, kind) => {
    setDownloading(`${run.run_id}:${kind}`);
    try {
      const { blob, name } = await downloadTenantAnalysisFile(run.run_id, kind);
      saveBlob(blob, name);
    } catch (e) {
      setError(e?.message || 'Download failed');
    } finally {
      setDownloading('');
    }
  };

  const stores = data?.stores || [];
  const active = stores.filter((s) => s.is_active);
  const sectionList = data?.sections || [];
  const defaultSections = (data?.settings?.sections || []).length ? data.settings.sections : (data?.default_sections || []);
  const chosen = picked || defaultSections;
  const toggle = (key) => {
    // ticking adds the report at the end; the order strip below moves it
    setPicked(chosen.includes(key) ? chosen.filter((k) => k !== key) : [...chosen, key]);
  };
  const move = (key, step) => {
    const i = chosen.indexOf(key);
    const j = i + step;
    if (i < 0 || j < 0 || j >= chosen.length) return;
    const next = [...chosen];
    [next[i], next[j]] = [next[j], next[i]];
    setPicked(next);
  };
  const fresh = active.filter((s) => ageMinutes(s.last_completed) <= 90).length;
  const latest = useMemo(() => (data?.runs || []).find((r) => r.status === 'DONE'), [data]);
  const sm = latest?.summary;
  const tenantName = data?.tenant_name || (tenants || []).find((t) => String(t.tenant_id) === String(tenantId))?.tenant_name;

  return (
    <PageLayout
      title="Tenant Analysis"
      description={`Analysis reports for ${tenantName || 'the tenant'}: tick the reports you want (nil stock, non-moving, excess, month comparison, salesman, suppliers, rate difference, margin, RG Life) and run. PDF + Excel, built by the Nexora engine on the HO.`}
      actions={(tenants || []).length > 1 ? (
        <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
          {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
        </select>
      ) : null}
    >
      <div className="ms-screen ta-screen">
        <div className="ta-hero">
          <div>
            <div className="ta-hero__title">Run the analysis</div>
            <div className="ms-note">
              {active.length ? `${fresh} of ${active.length} stores synced in the last 90 minutes.` : 'Loading stores…'}
              {' '}“After next sync” waits until every store finishes a sync started after you click (up to {data?.settings?.wait_timeout_minutes || 180} min).
            </div>
          </div>
          <div className="ms-actions">
            <button type="button" className="ntm-button" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
            <button type="button" className="ntm-button" onClick={() => start(true)} disabled={starting || Boolean(openRun) || !tenantId}>Run after next sync</button>
            <button type="button" className="ntm-button ntm-button--primary" onClick={() => start(false)} disabled={starting || Boolean(openRun) || !tenantId}>
              {starting ? 'Starting…' : 'Run now'}
            </button>
          </div>
        </div>

        {sectionList.length ? (
          <div className="ta-sections">
            <div className="ta-sections__head">
              <span className="ta-hero__title">Reports</span>
              <span className="ms-note">Tick the reports to run. Each goes into both the PDF and the Excel (change per report in Report settings); the store summary page is always included.</span>
              <button type="button" className="ntm-button" onClick={() => setPicked(sectionList.map((x) => x.key))}>All</button>
              <button type="button" className="ntm-button" onClick={() => setPicked(null)}>Default</button>
            </div>
            <div className="ta-sections__grid">
              {sectionList.map((x) => (
                <label key={x.key} className="ta-check">
                  <input type="checkbox" checked={chosen.includes(x.key)} onChange={() => toggle(x.key)} />
                  <span>{x.label}</span>
                </label>
              ))}
            </div>
            {chosen.length > 1 ? (
              <div className="ta-order">
                <span className="ms-note">Order in the PDF</span>
                {chosen.map((k, i) => (
                  <span key={k} className="ta-order__item">
                    <b>{i + 1}</b> {(sectionList.find((x) => x.key === k) || { label: k }).label}
                    <button type="button" aria-label="Move earlier" disabled={i === 0} onClick={() => move(k, -1)}>▲</button>
                    <button type="button" aria-label="Move later" disabled={i === chosen.length - 1} onClick={() => move(k, 1)}>▼</button>
                  </span>
                ))}
              </div>
            ) : null}
          </div>
        ) : null}

        {sectionList.length ? (
          <div className="ta-sections ta-card">
            <div className="ta-sections__head">
              <span className="ta-hero__title">Report settings</span>
              <span className="ms-note">Periods, stores, filters, sample sizes and wording for each report.</span>
              <button type="button" className="ntm-button" onClick={() => setShowReport((v) => !v)}>{showReport ? 'Hide' : 'Show'}</button>
            </div>
            {showReport ? (
              <ReportSettings sectionList={sectionList} chosen={chosen} fields={data?.section_fields || {}} opts={opts} setOpts={setOpts}
                profiles={profiles} profileId={profileId} onPickProfile={pickProfile} onSave={saveProfile} onDelete={deleteProfile}
                busy={profBusy} message={profMsg} storeList={(data?.stores || []).filter((s) => s.is_active)} />
            ) : null}
          </div>
        ) : null}

        {error ? <div className="ms-error" role="alert">{error}</div> : null}

        {openRun ? (
          <div className="ta-run">
            <span className={`ta-pill ta-pill--${openRun.status.toLowerCase()}`}>{STATUS_TEXT[openRun.status] || openRun.status}</span>
            <span className="ms-note">Requested {when(openRun.requested_at)} by {openRun.requested_by}. The page checks every 10 seconds; a full run takes about 5–10 minutes.</span>
          </div>
        ) : null}

        <div className="ta-sync">
          {stores.map((s) => {
            const age = ageMinutes(s.last_completed);
            const tone = !s.is_active ? 'off' : age <= 90 ? 'ok' : age <= 24 * 60 ? 'warn' : 'bad';
            return (
              <div key={s.store_code} className={`ta-store ta-store--${tone}`} title={s.store_name}>
                <div className="ta-store__code">{s.store_code}{s.open_runs ? <span className="ta-dot" title="Sync running or queued" /> : null}</div>
                <div className="ta-store__name">{s.store_name}</div>
                <div className="ta-store__when">{s.is_active ? `synced ${when(s.last_completed)}` : 'inactive'}</div>
              </div>
            );
          })}
        </div>

        {sm ? (
          <>
            <div className="ta-section">Latest result · as of {sm.asof} · run {when(latest.finished_at)}</div>
            <div className="ms-kpis">
              <Kpi label="Stock at cost" value={lakh(sm.stock_value)} sub={`${sm.stores} stores incl. ${(sm.warehouses || []).length} warehouses`} />
              <Kpi label="Nil items" value={nf0.format(sm.nil_items)} sub={`${nf0.format(sm.nil_move)} can be moved from a branch`} tone="bad" />
              <Kpi label="Non-moving 91–180 d" value={lakh(sm.nonmoving)} tone="warn" />
              <Kpi label="Dead / no sale" value={lakh(sm.dead)} sub={`expired in stock ${lakh(sm.expired)}`} tone="bad" />
              <Kpi label="Above best rate" value={money(sm.above_best)} sub={`on ${lakh(sm.purchases)} outside purchases`} tone="warn" />
              <Kpi label="Margin 90 d" value={sm.gp_pct === null || sm.gp_pct === undefined ? '-' : `${sm.gp_pct.toFixed(1)}%`} sub={`sales ${lakh(sm.sales90)}`} />
            </div>
            <div className="ms-tablewrap">
              <table className="ms-table">
                <thead>
                  <tr>
                    <th className="ms-left">Store</th><th>Stock at cost</th><th>Non-moving</th><th>Dead / no sale</th><th>Expired</th>
                    <th>Nil items</th><th>Outside purchases</th><th>Above best</th><th>Sales 90 d</th><th>Margin</th>
                  </tr>
                </thead>
                <tbody>
                  {(sm.per_store || []).map((r) => (
                    <tr key={r.st}>
                      <td className="ms-left">{data?.settings?.store_names?.[r.st] || r.st} <span className="ms-tag">{r.kind}</span></td>
                      <td>{lakh(r.stock_value)}</td><td>{lakh(r.nonmoving)}</td><td>{lakh(r.dead)}</td><td>{lakh(r.expired)}</td>
                      <td>{nf0.format(r.nil_items)}</td><td>{lakh(r.purchases)}</td><td>{money(r.above_best)}</td>
                      <td>{r.sales90 ? lakh(r.sales90) : '-'}</td><td>{r.gp_pct === null || r.gp_pct === undefined ? '-' : `${Number(r.gp_pct).toFixed(1)}%`}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            {(sm.notes || []).length ? <ul className="ta-notes">{sm.notes.map((n) => <li key={n}>{n}</li>)}</ul> : null}
          </>
        ) : null}

        <div className="ta-section">Runs</div>
        <div className="ms-tablewrap">
          <table className="ms-table">
            <thead>
              <tr><th className="ms-left">Requested</th><th className="ms-left">By</th><th className="ms-left">Trigger</th><th className="ms-left">Status</th><th>As of</th><th>Time</th><th>Files</th></tr>
            </thead>
            <tbody>
              {(data?.runs || []).length === 0 ? (
                <tr><td colSpan={7} className="ms-left ms-muted">No runs yet for this tenant.</td></tr>
              ) : (data.runs.map((r) => (
                <tr key={r.run_id}>
                  <td className="ms-left">{when(r.requested_at)}</td>
                  <td className="ms-left">{r.requested_by}</td>
                  <td className="ms-left">{r.trigger_type}{r.wait_for_sync ? ' · after sync' : ''}{(r.sections || []).length ? ` · ${r.sections.map((k) => (sectionList.find((x) => x.key === k) || { label: k }).label).join(', ')}` : ''}</td>
                  <td className="ms-left"><span className={`ta-pill ta-pill--${String(r.status).toLowerCase()}`} title={r.error || ''}>{STATUS_TEXT[r.status] || r.status}</span></td>
                  <td>{r.asof || ''}</td>
                  <td>{duration(r)}</td>
                  <td>
                    {r.status === 'DONE' ? (
                      <span className="ta-files">
                        <button type="button" className="ms-chip" onClick={() => download(r, 'pdf')} disabled={!r.has_pdf || downloading === `${r.run_id}:pdf`}>PDF</button>
                        <button type="button" className="ms-chip" onClick={() => download(r, 'xlsx')} disabled={!r.has_xlsx || downloading === `${r.run_id}:xlsx`}>Excel</button>
                      </span>
                    ) : (r.error ? <span className="ms-down" title={r.error}>{String(r.error).slice(0, 60)}</span> : '')}
                  </td>
                </tr>
              )))}
            </tbody>
          </table>
        </div>

        <div className="ms-actions ms-actions--left">
          <button type="button" className="ms-chip" onClick={() => setShowSettings((v) => !v)}>{showSettings ? 'Hide settings' : 'Settings for this tenant'}</button>
        </div>
        {showSettings && data ? <SettingsPanel tenantId={tenantId} settings={data.settings} stores={stores} onSaved={load} /> : null}
      </div>
    </PageLayout>
  );
}
