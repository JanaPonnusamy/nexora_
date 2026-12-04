import { useCallback, useEffect, useLayoutEffect, useRef, useState } from 'react'
import { legacyOrderService } from '../../services/legacyOrderService'
import { ApiError } from '../../services/apiClient'
import PulseTrace from '../../components/sync/PulseTrace'
import type { LegacyStore, PmOrderEntryState, PmOrderQueueRow } from '../../types/legacyOrder'
import { PM_ORDER_STORE_KEY } from './format'
import './pm-order-entry.css'

/* Purchase Entry Complete -- the purchase manager submits the store's LAST GRN
 * and nothing else (owner ruling 2026-12-04): no Pending Supply Review step, no
 * GRN / sale-bill lists to check, no sync log. Pressing Submit syncs the store
 * and processes the order in the background; the only progress shown is the
 * heartbeat monitor (the same PQRST model MediQ uses everywhere). */

const POLL_MS = 3000
const SYNC_DEADLINE_MS = 10 * 60 * 1000

function fmtStamp(value: string | null | undefined): string {
  if (!value) return '—'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return '—'
  return d
    .toLocaleString('en-GB', { day: '2-digit', month: '2-digit', hour: 'numeric', minute: '2-digit', hour12: true })
    .replace(/\b([ap])m\b/gi, (s) => s.toUpperCase())
}

function errorMessage(err: unknown, fallback: string): string {
  if (err instanceof ApiError) return err.message
  if (err instanceof Error) return err.message
  return fallback
}

export default function PmOrderEntryPage() {
  const [stores, setStores] = useState<LegacyStore[]>([])
  const [lastSync, setLastSync] = useState<Record<string, string | null>>({})
  const [store, setStore] = useState('')
  const [state, setState] = useState<PmOrderEntryState | null>(null)
  const [lastGrn, setLastGrn] = useState<string | null>(null)
  const [warning, setWarning] = useState('')
  const [error, setError] = useState('')
  const [busy, setBusy] = useState(false)
  const [fetching, setFetching] = useState(false)
  // 'sync' while the background sync runs, then 'order' once it is submitted.
  const [phase, setPhase] = useState<'' | 'sync' | 'order'>('')
  const [queue, setQueue] = useState<PmOrderQueueRow | { status: null } | null>(null)
  const [beat, setBeat] = useState(0)
  const storeRef = useRef(store)
  useLayoutEffect(() => { storeRef.current = store }, [store])

  useEffect(() => {
    if (!store) return
    try {
      localStorage.setItem(PM_ORDER_STORE_KEY, store)
    } catch {
      /* no storage */
    }
  }, [store])

  const loadStores = useCallback(() => {
    return legacyOrderService
      .listStores(true)
      .then((rows) => {
        setStores(rows)
        setLastSync(Object.fromEntries(rows.map((r) => [r.store_name, r.last_sync_time])))
        let last = ''
        try {
          last = localStorage.getItem(PM_ORDER_STORE_KEY) || ''
        } catch {
          /* no storage */
        }
        setStore((cur) => cur || (rows.some((r) => r.store_name === last) ? last : rows[0]?.store_name) || '')
      })
      .catch((err: unknown) => setError(errorMessage(err, 'Could not load your stores.')))
  }, [])
  useEffect(() => { loadStores() }, [loadStores])

  const refresh = useCallback(() => {
    if (!store) return Promise.resolve()
    return legacyOrderService
      .pmOrderEntry(store)
      .then(setState)
      .catch((err: unknown) => setError(errorMessage(err, 'Could not load the order state.')))
  }, [store])

  const refreshQueue = useCallback(() => {
    if (!store) return Promise.resolve()
    return legacyOrderService
      .pmOrderEntryQueue(store)
      .then(setQueue)
      .catch(() => {})
  }, [store])

  // The store's last GRN as of its last sync (one row, no list on screen).
  const loadLastGrn = useCallback((): Promise<string | null> => {
    if (!store) return Promise.resolve(null)
    const asked = store
    return legacyOrderService
      .pmOrderEntryRecent(store, 1)
      .then((r) => {
        if (asked !== storeRef.current) return null
        const grn = r.grns?.[0] ? String(r.grns[0].grn_no) : null
        setLastGrn(grn)
        return grn
      })
      .catch(() => null)
  }, [store])

  useEffect(() => {
    setState(null)
    setQueue(null)
    setLastGrn(null)
    setError('')
    setWarning('')
    setPhase('')
    refresh()
    refreshQueue()
    loadLastGrn()
  }, [refresh, refreshQueue, loadLastGrn])

  const queuePending = Boolean(queue && 'status' in queue && (queue.status === 'PENDING' || queue.status === 'RUNNING'))
  const running = state?.job?.status === 'running' || queuePending
  useEffect(() => {
    if (!running) return undefined
    const t = setInterval(() => {
      refresh()
      refreshQueue()
    }, POLL_MS)
    return () => clearInterval(t)
  }, [running, refresh, refreshQueue])

  const queueId = queue && 'queue_id' in queue ? queue.queue_id : null
  const queueStatus = queue?.status ?? null
  useEffect(() => {
    if (queueStatus === 'DONE') {
      setPhase('')
      refresh()
      loadStores()
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [queueId, queueStatus])

  // Background sync: starts the store's sync job and waits for it, with no log
  // shown. A failed or slow sync never blocks the submit -- the server's own
  // checkpoint wait handles a GRN that has not arrived yet.
  const syncQuietly = useCallback(async (syncStore: string) => {
    try {
      const started = await legacyOrderService.startSync(syncStore)
      const jobId = started.job_id
      if (!jobId) return
      const deadline = Date.now() + SYNC_DEADLINE_MS
      while (Date.now() < deadline) {
        await new Promise((r) => setTimeout(r, 2500))
        setBeat((n) => n + 1)
        const job = await legacyOrderService.getJob(jobId).catch(() => null)
        if (job && (job.status === 'completed' || job.status === 'failed')) return
      }
    } catch {
      /* the order still goes through on the last synced data */
    }
  }, [])

  // Fetch Data: the same quiet sync, then re-read the last GRN, the last-sync
  // label and the current order. Runs on open / store change and on the button.
  const fetchData = useCallback(async () => {
    if (!store) return
    const fetchStore = store
    setFetching(true)
    setPhase('sync')
    setError('')
    try {
      await syncQuietly(fetchStore)
      if (fetchStore !== storeRef.current) return
      await Promise.all([loadLastGrn(), loadStores(), refresh()])
    } finally {
      if (fetchStore === storeRef.current) {
        setFetching(false)
        setPhase('')
      }
    }
  }, [store, syncQuietly, loadLastGrn, loadStores, refresh])

  useEffect(() => {
    if (store) fetchData()
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [store])

  const submit = async (confirmed = false) => {
    if (!store) return
    setBusy(true)
    setError('')
    setWarning('')
    setPhase('sync')
    const submitStore = store
    try {
      if (!confirmed) await syncQuietly(submitStore)
      const grn = (await loadLastGrn()) || lastGrn
      if (!grn) throw new Error('No GRN found for this store yet.')
      setPhase('order')
      const result = await legacyOrderService.pmSubmitOrderEntry(submitStore, {
        lastBill: '',
        lastGrn: grn,
        orderType: 'REGULAR',
        confirmed,
      })
      if ('queued' in result && result.queued) setQueue(result)
      await refresh()
    } catch (err) {
      setPhase('')
      const message = errorMessage(err, 'Could not start the order.')
      if (/pending supplier assignment|confirm order & process/i.test(message) && !confirmed) setWarning(message)
      else setError(message)
    } finally {
      setBusy(false)
    }
  }

  const order = state?.latest_order
  const canSubmit = Boolean(store && lastGrn && !state?.blocked && !running && !busy && !fetching)
  const submitHint = state?.blocked ? 'The current order must be finalized in Procurement first.' : undefined
  const submitted = running || busy
  const working = submitted || fetching
  // The monitor beats steadily while the work keeps moving (a poll or job step
  // changing) and drops to the slow amber rhythm when it stalls.
  const moveKey = `${beat}:${phase}:${queueStatus ?? ''}:${state?.job?.status ?? ''}`
  const storeLabel = stores.find((x) => x.store_name === store)?.display_name || store

  return (
    <section className="pm-order-entry">
      <header className="poe-screen-head">
        <div>
          <h2>Purchase Entry Complete</h2>
          <p>Submit the store&apos;s last GRN. The order is processed for you.</p>
        </div>
        <div className="poe-tools">
          {stores.length > 1 && (
            <select aria-label="Store" value={store} disabled={working} onChange={(e) => setStore(e.target.value)}>
              {stores.map((s) => (
                <option key={s.store_name} value={s.store_name}>
                  {s.display_name || s.store_name}
                </option>
              ))}
            </select>
          )}
          <span className="poe-last-sync">
            <span className="poe-last-sync-label">Last sync</span>
            <span className="poe-last-sync-value">{fmtStamp(lastSync[store])}</span>
          </span>
          <button type="button" className="primary-button" disabled={working || !store} onClick={fetchData}>
            {fetching ? 'Fetching…' : 'Fetch Data'}
          </button>
        </div>
      </header>

      {error && <div className="status-line error">{error}</div>}

      <div className="poe-grid">
        <section className="poe-card">
          <header className="poe-card-head">
            <h3>Current order · {store || '—'}</h3>
          </header>
          {!state ? (
            <p className="poe-muted">Loading…</p>
          ) : order?.order_id ? (
            <dl className="poe-meta">
              <div>
                <dt>Order</dt>
                <dd>
                  #{order.order_no ?? order.order_id} · {fmtStamp(state?.header?.order_datetime)}
                </dd>
              </div>
              <div>
                <dt>Last GRN</dt>
                <dd>{state?.header?.last_grn || '—'}</dd>
              </div>
            </dl>
          ) : (
            <p className="poe-muted">No order yet.</p>
          )}
        </section>

        <section className="poe-card">
          <header className="poe-card-head">
            <h3>Submit</h3>
          </header>
          <div className="poe-form">
            <label>
              <span>Last GRN</span>
              <div className="poe-readonly-field poe-readonly-field--value">{lastGrn || '—'}</div>
            </label>
          </div>
          {warning ? (
            <div className="status-line poe-warn">
              {warning}
              <button type="button" className="primary-button poe-inline-btn" disabled={busy} onClick={() => submit(true)}>
                Continue &amp; Process
              </button>
            </div>
          ) : (
            <button type="button" className="primary-button" disabled={!canSubmit} title={submitHint} onClick={() => submit(false)}>
              {submitted ? 'Submitted, please wait…' : 'Submit'}
            </button>
          )}
        </section>
      </div>

      {working && (
        <section className="poe-card" aria-live="polite">
          <div className="oes-pulse" role="progressbar" aria-label={phase === 'sync' ? 'Syncing' : 'Processing order'}>
            <PulseTrace moveKey={moveKey} />
            <div className="oes-pulse-fill oes-pulse-fill--sweep" />
          </div>
          <div className="oes-pulse-read">
            <strong>{fetching ? 'Fetching latest data…' : phase === 'sync' ? 'Syncing…' : 'Processing order…'}</strong>
            <span className="poe-muted">{storeLabel} · you can leave this screen open</span>
          </div>
        </section>
      )}
    </section>
  )
}
