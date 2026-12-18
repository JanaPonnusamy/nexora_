// Warehouse order alert (owner request 2026-12-18): when an NMW (warehouse)
// Order Process runs on any HO, the super admin's MediQ comes to the front and
// shows where it came from -- user, MediQ / web / scheduler, the PC name and IP
// (HO records them on the job, router._tag_origin) and the HO running it -- and
// follows it until it finishes. A run started from this PC is not announced.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { apiGet } from '../../api/client.js';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { isSuperAdmin } from '../../navigation/access.js';
import { isPlatformSession, pinnedHo } from '../../services/hoRouting.js';
import './legacyOrder.css';

const POLL_MS = 30 * 1000;
const FOLLOW_MS = 5 * 1000;
const RECENT_MINUTES = 60;
const SEEN_KEY = 'nextech.mediq.warehouseOrderSeen';
// An HO older than the warehouse flag on jobs: the warehouse store names.
const WAREHOUSE_NAMES = new Set(['NMW', 'SHP']);
const TRIGGER_LABEL = {
  manual: 'Manual run', evening: 'Evening order (scheduler)', morning: 'Morning order (scheduler)',
  saturday: 'Saturday order (scheduler)', auto: 'Automated order (PM submit)',
};

const asArray = (value) => (Array.isArray(value) ? value : []);
const hoOpts = (ho) => (ho ? { headers: { 'X-Nexora-HO': ho } } : {});

function readSeen() {
  try { return new Set(JSON.parse(localStorage.getItem(SEEN_KEY) || '[]')); } catch { return new Set(); }
}
function writeSeen(seen) {
  try { localStorage.setItem(SEEN_KEY, JSON.stringify([...seen].slice(-100))); } catch { /* storage blocked */ }
}

function isWarehouseOrder(job) {
  if (job?.kind !== 'order') return false;
  if (typeof job.warehouse === 'boolean') return job.warehouse;
  return WAREHOUSE_NAMES.has(String(job.store_name || '').toUpperCase());
}

function minutesAgo(iso) {
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? Infinity : (Date.now() - at.getTime()) / 60000;
}

function fmt(iso) {
  if (!iso) return '—';
  const at = new Date(iso);
  return Number.isNaN(at.getTime()) ? String(iso)
    : at.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit', second: '2-digit' });
}

function sourceLabel(job) {
  const src = String(job?.source || '').toLowerCase();
  if (src === 'mediq') return 'MediQ app';
  if (src === 'web') return 'Web console';
  if (src) return src;
  return job?.started_by ? 'API' : 'HO scheduler (no person)';
}

export function useWarehouseOrderWatch(user) {
  const { hos, tenants } = useAuth();
  const enabled = isSuperAdmin(user);
  const [alerts, setAlerts] = useState([]);
  const myHost = useRef('');
  useEffect(() => {
    Promise.resolve(window.nextechMediq?.app?.getPlatformInfo?.())
      .then((info) => { myHost.current = String(info?.hostname || '').toUpperCase(); })
      .catch(() => {});
  }, []);

  // Same HO set the Legacy Order screen reads: every HO with a tenant.
  const hoKey = useMemo(() => {
    if (!isPlatformSession() || pinnedHo() || !asArray(hos).length) return '';
    const self = new Set(asArray(hos).filter((h) => h.is_self).map((h) => String(h.ho_id)));
    const ids = new Set(asArray(tenants).map((t) => (!t.ho_id || self.has(String(t.ho_id)) ? '' : String(t.ho_id))));
    return [...ids].join(',');
  }, [hos, tenants]);

  useEffect(() => {
    if (!enabled) return undefined;
    const hoIds = hoKey ? hoKey.split(',') : [''];
    let stopped = false;
    const check = async () => {
      const seen = readSeen();
      const found = [];
      for (const ho of hoIds) {
        let jobs;
        try { jobs = await apiGet('/api/legacy-order/jobs?limit=40', hoOpts(ho)); } catch { continue; }
        for (const job of asArray(jobs)) {
          if (!isWarehouseOrder(job) || seen.has(job.job_id)) continue;
          seen.add(job.job_id);
          if (minutesAgo(job.started_at) > RECENT_MINUTES) continue;
          if (job.client_host && String(job.client_host).toUpperCase() === myHost.current) continue;
          found.push({ ho, job });
        }
      }
      writeSeen(seen);
      if (stopped || !found.length) return;
      setAlerts((list) => [...list, ...found]);
      window.nexoraDesktop?.requestAttention?.();
    };
    check();
    const timer = setInterval(check, POLL_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [enabled, hoKey]);

  const dismiss = () => setAlerts((list) => list.slice(1));
  return { alert: alerts[0] || null, more: Math.max(0, alerts.length - 1), dismiss, hos, tenants };
}

export function WarehouseOrderAlert({ user }) {
  const { alert, more, dismiss, hos, tenants } = useWarehouseOrderWatch(user);
  const navigate = useNavigate();
  const [job, setJob] = useState(null);

  // Follow the run while the dialog is open.
  useEffect(() => {
    setJob(alert?.job || null);
    if (!alert) return undefined;
    let stopped = false;
    const refresh = async () => {
      try {
        const next = await apiGet(`/api/legacy-order/jobs/${encodeURIComponent(alert.job.job_id)}`,
          { ...hoOpts(alert.ho), transientRetries: 0 });
        if (!stopped && next) setJob(next);
      } catch { /* HO restarted: keep the last state */ }
    };
    const timer = setInterval(refresh, FOLLOW_MS);
    refresh();
    return () => { stopped = true; clearInterval(timer); };
  }, [alert]);

  if (!alert || !job) return null;
  const header = job.result?.header || {};
  const tenant = asArray(tenants).find((t) => String(t.tenant_id).toUpperCase() === String(job.tenant_id || '').toUpperCase());
  const hoLabel = asArray(hos).find((h) => String(h.ho_id) === String(alert.ho))?.label
    || asArray(hos).find((h) => h.is_self)?.label || '';
  const status = job.status === 'completed' ? ['Completed', 'lgo-ok'] : job.status === 'running' ? ['Running', 'lgo-run'] : [job.status || '—', 'lgo-bad'];
  const rows = [
    ['Store', `${job.store_name}${tenant ? ` · ${tenant.tenant_name || ''}` : ''}`],
    ['Started', fmt(job.started_at)],
    ['Started by', job.started_by || 'No user (automatic)'],
    ['Run type', TRIGGER_LABEL[job.trigger] || job.trigger || '—'],
    ['From', sourceLabel(job)],
    ['PC name', job.client_host || (job.client_ip ? 'Not known' : '—')],
    ['PC IP', job.client_ip || '—'],
    ['Run on HO', [hoLabel, job.ho_host].filter(Boolean).join(' · ') || '—'],
    ['Min / max days', job.min_days != null ? `${job.min_days}` : '—'],
    ['Progress', job.status === 'running' ? `${job.message || ''} (step ${job.step || 0}/${job.total_steps || '?'})` : (job.message || '—')],
    ['Finished', fmt(job.finished_at)],
    ['Order', header.order_id ? `#${header.order_no ?? '—'} · ${header.order_id}` : '—'],
    ['Built on', header.last_sale_bill_no || header.last_grn ? `Last bill ${header.last_sale_bill_no || '—'} · last GRN ${header.last_grn || '—'}` : '—'],
  ];
  if (job.error) rows.push(['Error', job.error]);

  return (
    <div className="lgo-modal-backdrop who-backdrop">
      <div className="lgo-modal who-modal" role="dialog" aria-modal="true" aria-labelledby="who-title">
        <header className="lgo-modal-head">
          <h3 id="who-title">Warehouse order run · {job.store_name} <span className={`who-status ${status[1]}`}>{status[0]}</span></h3>
          <button type="button" className="lgo-modal-x" aria-label="Close" onClick={dismiss}>×</button>
        </header>
        <dl className="who-grid">
          {rows.map(([k, v]) => (
            <React.Fragment key={k}><dt>{k}</dt><dd className={k === 'Error' ? 'lgo-bad' : ''}>{v}</dd></React.Fragment>
          ))}
        </dl>
        <footer className="lgo-modal-foot">
          {more ? <span className="lgo-muted">{more} more run{more > 1 ? 's' : ''} waiting</span> : null}
          <button type="button" className="ntm-button" onClick={() => { dismiss(); navigate('/legacy-order'); }}>Open Legacy Order</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={dismiss}>OK</button>
        </footer>
      </div>
    </div>
  );
}
