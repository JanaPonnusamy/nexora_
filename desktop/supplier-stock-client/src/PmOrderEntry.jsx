// Purchase Entry Complete -- the purchase manager submits the store's LAST GRN
// and nothing else (owner ruling 2026-12-04): no Pending Supply Review step,
// no GRN / sale-bill lists to check, no sync log. Pressing Submit syncs the
// store and processes the order in the background; the only progress shown is
// the heartbeat monitor (the same PulseMonitor model MediQ uses everywhere).
// Automation settings live on the admin-only OrderAutomationSettings screen.
import { useCallback, useEffect, useRef, useState } from 'react';
import { api } from './api/client.js';
import { PulseMonitor } from './PulseMonitor.jsx';

const POLL_MS = 3000;
const SYNC_DEADLINE_MS = 10 * 60 * 1000;
const ORDER_WAIT_MS = 20 * 60 * 1000; // the longest order run waited for

function fmtStamp(value) {
  if (!value) return '—';
  const d = new Date(value);
  if (Number.isNaN(d.getTime())) return '—';
  return d.toLocaleString('en-GB', { day: '2-digit', month: '2-digit', hour: 'numeric', minute: '2-digit', hour12: true })
    .replace(/\b([ap])m\b/gi, (s) => s.toUpperCase());
}

export default function PmOrderEntry({ session }) {
  const [stores, setStores] = useState([]);
  const [storeLabels, setStoreLabels] = useState({});
  const [lastSync, setLastSync] = useState({});
  const [store, setStore] = useState('');
  const [state, setState] = useState(null);
  const [lastGrn, setLastGrn] = useState(null);
  const [warning, setWarning] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [fetching, setFetching] = useState(false);
  // 'sync' while the background sync runs, then 'order' once it is submitted.
  const [phase, setPhase] = useState('');
  const [queue, setQueue] = useState(null);
  const [beat, setBeat] = useState(0);
  const [orderRunning, setOrderRunning] = useState(false);
  const storeRef = useRef(store);
  storeRef.current = store;

  useEffect(() => {
    if (!store) return;
    try { localStorage.setItem('nexora.desktop.pmOrderStore', store); } catch { /* no storage */ }
  }, [store]);

  const loadStores = useCallback(() => api.legacyStores(session, true)
    .then((rows) => {
      const all = Array.isArray(rows) ? rows : [];
      const list = all.map((r) => r.store_name);
      setStoreLabels(Object.fromEntries(all.map((r) => [r.store_name, r.display_name || r.store_name])));
      setLastSync(Object.fromEntries(all.map((r) => [r.store_name, r.last_sync_time])));
      setStores(list);
      let last = '';
      try { last = localStorage.getItem('nexora.desktop.pmOrderStore') || ''; } catch { /* no storage */ }
      setStore((cur) => cur || (list.includes(last) ? last : list[0]) || '');
    })
    .catch((err) => setError(err.message || 'Could not load your stores.')), [session]);
  useEffect(() => { loadStores(); }, [loadStores]);

  const refresh = useCallback(() => {
    if (!store) return Promise.resolve();
    return api.legacyOrderEntry(store, session).then(setState).catch((err) => setError(err.message));
  }, [session, store]);
  const refreshQueue = useCallback(() => {
    if (!store) return Promise.resolve();
    return api.legacyOrderEntryQueue(store, session).then(setQueue).catch(() => {});
  }, [session, store]);
  // The store's last GRN as of its last sync (one row, no list on screen).
  const loadLastGrn = useCallback(() => {
    if (!store) return Promise.resolve(null);
    const asked = store;
    return api.legacyOrderEntryRecent(store, session, 1)
      .then((r) => {
        if (asked !== storeRef.current) return null;
        const grn = r?.grns?.[0] ? String(r.grns[0].grn_no) : null;
        setLastGrn(grn);
        return grn;
      })
      .catch(() => null);
  }, [session, store]);

  useEffect(() => {
    setState(null); setQueue(null); setLastGrn(null); setError(''); setWarning(''); setPhase('');
    refresh(); refreshQueue(); loadLastGrn();
  }, [refresh, refreshQueue, loadLastGrn]);

  const queuePending = queue?.status === 'PENDING' || queue?.status === 'RUNNING';
  const running = state?.job?.status === 'running' || queuePending;
  useEffect(() => {
    if (!running) return undefined;
    const t = setInterval(() => { refresh(); refreshQueue(); }, POLL_MS);
    return () => clearInterval(t);
  }, [running, refresh, refreshQueue]);

  const lastQueueId = queue?.queue_id;
  const lastQueueStatus = queue?.status;
  useEffect(() => {
    if (lastQueueStatus === 'DONE') { setPhase(''); refresh(); loadStores(); }
  }, [lastQueueId, lastQueueStatus, refresh, loadStores]);

  // Background sync: starts the store's sync job and waits for it, with no
  // log shown. A failed or slow sync never blocks the submit -- the server's
  // own checkpoint wait handles a GRN that has not arrived yet.
  const syncQuietly = useCallback(async (syncStore) => {
    try {
      // Owner 2026-12-16: while HO is calculating this store's order its own
      // sync already runs -- a second one from here would only slow it down.
      // Wait for the order instead, then go on with its freshly synced data.
      const jobs = await api.legacyJobs(session, 30).catch(() => []);
      const orderJob = (Array.isArray(jobs) ? jobs : []).find((j) => j?.kind === 'order' && j?.status === 'running'
        && String(j.store_name || '').toUpperCase() === String(syncStore).toUpperCase());
      if (orderJob) {
        setOrderRunning(true);
        try {
          const until = Date.now() + ORDER_WAIT_MS;
          while (Date.now() < until) {
            await new Promise((r) => setTimeout(r, 4000));
            setBeat((n) => n + 1);
            const job = await api.legacyJob(orderJob.job_id, session).catch(() => null);
            if (!job || job.status !== 'running') return;
          }
        } finally { setOrderRunning(false); }
        return;
      }
      const started = await api.legacyStartSync(syncStore, session);
      const jobId = started?.job_id;
      if (!jobId) return;
      const deadline = Date.now() + SYNC_DEADLINE_MS;
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 2500));
        setBeat((n) => n + 1);
        const job = await api.legacyJob(jobId, session).catch(() => null);
        if (job && (job.status === 'completed' || job.status === 'failed')) return;
      }
    } catch { /* the order still goes through on the last synced data */ }
  }, [session]);

  // Fetch Data: the same quiet sync, then re-read the last GRN, the last-sync
  // label and the current order. Runs on open / store change and on the button.
  const fetchData = useCallback(async () => {
    if (!store) return;
    const fetchStore = store;
    setFetching(true);
    setPhase('sync');
    setError('');
    try {
      await syncQuietly(fetchStore);
      if (fetchStore !== storeRef.current) return;
      await Promise.all([loadLastGrn(), loadStores(), refresh()]);
    } finally {
      if (fetchStore === storeRef.current) { setFetching(false); setPhase(''); }
    }
  }, [store, syncQuietly, loadLastGrn, loadStores, refresh]);

  useEffect(() => {
    if (store) fetchData();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store]);

  const submit = async (confirmed = false) => {
    if (!store) return;
    setBusy(true);
    setError('');
    setWarning('');
    setPhase('sync');
    const submitStore = store;
    try {
      if (!confirmed) await syncQuietly(submitStore);
      const grn = (await loadLastGrn()) || lastGrn;
      if (!grn) throw new Error('No GRN found for this store yet.');
      setPhase('order');
      const result = await api.legacyPmStartOrder(submitStore, {
        last_bill: '', last_grn: grn,
        order_type: 'REGULAR',
        confirmed,
      }, session);
      if (result?.queued) setQueue(result);
      await refresh();
    } catch (err) {
      setPhase('');
      const message = err.message || 'Could not start the order.';
      if (/pending supplier assignment|confirm order & process/i.test(message) && !confirmed) setWarning(message);
      else setError(message);
    } finally {
      setBusy(false);
    }
  };

  const order = state?.latest_order;
  const canSubmit = store && lastGrn && !state?.blocked && !running && !busy && !fetching;
  const submitHint = state?.blocked ? 'The current order must be finalized in Procurement first.' : undefined;
  const submitted = running || busy;
  const working = submitted || fetching;
  // The monitor beats steadily while the work keeps moving (a poll or job step
  // changing) and drops to the slow amber rhythm when it stalls.
  const moveKey = `${beat}:${phase}:${queue?.status || ''}:${state?.job?.step ?? ''}:${state?.job?.status || ''}`;
  const jobPct = Number.isFinite(state?.job?.step) && state?.job?.total_steps
    ? Math.round((state.job.step / state.job.total_steps) * 100) : null;

  return (
    <section className="screen-panel poe-screen">
      <header className="screen-header">
        <div>
          <h2>Purchase Entry Complete</h2>
          <p>Submit the store&apos;s last GRN. The order is processed for you.</p>
        </div>
        <div className="poe-tools">
          {stores.length > 1 && (
            <select aria-label="Store" value={store} disabled={working}
              onChange={(e) => setStore(e.target.value)}>
              {stores.map((s) => <option key={s} value={s}>{storeLabels[s] || s}</option>)}
            </select>
          )}
          <span className="poe-muted poe-last-sync">Last sync: {fmtStamp(lastSync[store])}</span>
          <button type="button" className="primary-button" disabled={working || !store} onClick={fetchData}>
            {fetching ? 'Fetching…' : 'Fetch Data'}
          </button>
        </div>
      </header>

      {error && <div className="status-line error">{error}</div>}

      <div className="poe-grid">
        <section className="poe-card">
          <header className="poe-card-head"><h3>Current order · {store || '—'}</h3></header>
          {!state ? <p className="poe-muted">Loading…</p> : order?.order_id ? (
            <dl className="poe-meta">
              <div><dt>Order</dt><dd>#{order.order_no ?? order.order_id} · {fmtStamp(state?.header?.order_datetime)}</dd></div>
              <div><dt>Last GRN</dt><dd>{state?.header?.last_grn || '—'}</dd></div>
            </dl>
          ) : <p className="poe-muted">No order yet.</p>}
        </section>

        <section className="poe-card">
          <header className="poe-card-head"><h3>Submit</h3></header>
          <div className="poe-form">
            <label><span>Last GRN</span>
              <div className="poe-readonly-field">{lastGrn || '—'}<span className="poe-auto-tag">(auto)</span></div>
            </label>
          </div>
          {warning ? (
            <div className="status-line poe-warn">
              {warning}
              <button type="button" className="primary-button poe-inline-btn" disabled={busy} onClick={() => submit(true)}>Continue &amp; Process</button>
            </div>
          ) : (
            <button type="button" className="primary-button" disabled={!canSubmit} onClick={() => submit(false)} title={submitHint}>
              {submitted ? 'Submitted, please wait…' : 'Submit'}
            </button>
          )}
        </section>
      </div>

      {working && (
        <section className="poe-card poe-monitor-card" aria-live="polite">
          <PulseMonitor pct={jobPct} moveKey={moveKey}
            label={orderRunning ? 'Order is being calculated at HO… waiting' : fetching ? 'Fetching latest data…' : phase === 'sync' ? 'Syncing…' : 'Processing order…'}
            sub={`${storeLabels[store] || store} · you can leave this screen open`} />
        </section>
      )}
    </section>
  );
}
