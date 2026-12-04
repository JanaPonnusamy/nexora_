import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import { useNavigate } from 'react-router-dom'
import type { LiveStore, SyncOverview, SyncOverviewActivity, SyncOverviewStore } from '../../types/sync'
import { syncService } from '../../services/syncService'
import { ErrorState } from '../common/ErrorState'
import { SyncPulse } from './SyncPulse'
import './sync-dashboard.css'

/* ------------------------------------------------------------------------
 * Sync Live — one-page colourful dashboard.
 *
 * Performance: the old page fanned out to 4 requests on load (control-center,
 * stores, tenants, history?limit=200) and then 3 more every 2s regardless of
 * whether the previous poll had finished. This page makes ONE request
 * (/api/sync/overview), never overlaps polls, polls fast (3s) only while a
 * sync is in flight and slowly (12s) otherwise, and pauses while the browser
 * tab is hidden.
 * ---------------------------------------------------------------------- */

const FAST_POLL_MS = 3000
const SLOW_POLL_MS = 12000
const PAGE_SIZE = 10 // fallback when the viewport does not drive the fit layout
const FIT_MIN_WIDTH = 1201
const FIT_MIN_HEIGHT = 700
const TENANT_KEY = 'nexora.syncLive.tenant'
const FOCUS_KEY = 'nexora.syncLive.stores'

type StoreState = 'syncing' | 'queued' | 'success' | 'failed' | 'offline' | 'idle' | 'inactive'
type StoreFilter = 'all' | 'online' | 'syncing' | 'offline' | 'failed' | 'inactive'
type Notice = { tone: 'success' | 'danger'; text: string }

const STATE_META: Record<StoreState, { label: string; tone: string }> = {
  syncing: { label: 'Syncing', tone: 'blue' },
  queued: { label: 'Queued', tone: 'amber' },
  success: { label: 'Success', tone: 'green' },
  failed: { label: 'Failed', tone: 'red' },
  offline: { label: 'Offline', tone: 'red' },
  idle: { label: 'Idle', tone: 'slate' },
  inactive: { label: 'Inactive', tone: 'slate' },
}

/* ---- helpers ------------------------------------------------------------ */

function readTenant(): string {
  try { return localStorage.getItem(TENANT_KEY) ?? '' } catch { return '' }
}
function readFocus(): boolean {
  try { return localStorage.getItem(FOCUS_KEY) === '1' } catch { return false }
}

function writeTenant(value: string) {
  try { localStorage.setItem(TENANT_KEY, value) } catch { /* storage unavailable */ }
}

const compact = new Intl.NumberFormat('en', { notation: 'compact', maximumFractionDigits: 1 })

function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return '—'
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return '—'
  const today = d.toDateString() === new Date().toDateString()
  const time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return today ? `Today ${time}` : `${d.toLocaleDateString('en-GB', { day: '2-digit', month: 'short' })} ${time}`
}

function fmtTime(ms: number): string {
  return new Date(ms).toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit', second: '2-digit' })
}

function fmtDuration(sec: number | null | undefined): string {
  if (sec == null) return '—'
  const h = Math.floor(sec / 3600)
  const m = Math.floor((sec % 3600) / 60)
  const s = Math.floor(sec % 60)
  return [h, m, s].map((n) => String(n).padStart(2, '0')).join(':')
}

function pct(part: number, total: number): number {
  return total ? Math.round((part / total) * 100) : 0
}

// 09:29 today, else 04/11; date-only stamps (GRN) show just the day.
function stamp(iso: string | null | undefined): string {
  if (!iso) return ''
  const d = new Date(iso)
  if (Number.isNaN(d.getTime())) return ''
  const today = d.toDateString() === new Date().toDateString()
  const dateOnly = d.getHours() === 0 && d.getMinutes() === 0 && d.getSeconds() === 0
  const day = today ? 'Today' : d.toLocaleDateString('en-GB', { day: '2-digit', month: '2-digit' })
  if (dateOnly) return day
  const time = d.toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' })
  return today ? time : `${day} ${time}`
}

function storeState(s: SyncOverviewStore, live?: LiveStore): StoreState {
  if (!s.is_active) return 'inactive'
  if (live || s.is_syncing) return 'syncing'
  const last = (s.last_execution_status ?? '').toUpperCase()
  if (last === 'PENDING' || last === 'QUEUED') return 'queued'
  if (s.agent_status !== 'Online') return 'offline'
  if (last === 'FAILED') return 'failed'
  if (last === 'COMPLETED') return 'success'
  return 'idle'
}

function matchesFilter(state: StoreState, s: SyncOverviewStore, filter: StoreFilter): boolean {
  switch (filter) {
    case 'all': return true
    case 'online': return s.is_active && s.agent_status === 'Online'
    case 'syncing': return state === 'syncing' || state === 'queued'
    case 'offline': return state === 'offline'
    case 'failed': return (s.last_execution_status ?? '').toUpperCase() === 'FAILED' && s.is_active
    case 'inactive': return state === 'inactive'
  }
}

function modeLabel(mode: string | null): string {
  const m = (mode ?? '').toUpperCase()
  if (m === 'FULL') return 'Full Sync'
  if (m === 'UPSERT' || m === 'INCREMENTAL') return 'Incremental'
  return mode ?? 'Sync'
}

function activityMeta(row: SyncOverviewActivity): { icon: string; tone: string; text: string } {
  const st = (row.status ?? '').toUpperCase()
  if (st === 'COMPLETED') return { icon: 'bi-check-lg', tone: 'green', text: 'sync completed successfully' }
  if (st === 'RUNNING') return { icon: 'bi-arrow-repeat', tone: 'blue', text: 'sync in progress' }
  if (st === 'FAILED') return { icon: 'bi-x-lg', tone: 'red', text: 'sync failed' }
  if (st === 'PENDING' || st === 'QUEUED') return { icon: 'bi-hourglass-split', tone: 'amber', text: 'sync queued' }
  if (st === 'PAUSED') return { icon: 'bi-pause-fill', tone: 'violet', text: 'sync paused' }
  if (st === 'SKIPPED') return { icon: 'bi-skip-forward-fill', tone: 'slate', text: row.skip_reason ? `sync skipped — ${row.skip_reason}` : 'sync skipped' }
  if (st === 'CANCELLED') return { icon: 'bi-slash-circle', tone: 'slate', text: 'sync cancelled' }
  return { icon: 'bi-dot', tone: 'slate', text: (row.status ?? 'unknown').toLowerCase() }
}

/* ---- small presentational pieces ---------------------------------------- */

function Card({ title, icon, action, className = '', children }: {
  title?: string; icon?: string; action?: ReactNode; className?: string; children: ReactNode
}) {
  return (
    <section className={`sd-card ${className}`}>
      {title && (
        <header className="sd-card__head">
          <h2 className="sd-card__title">{icon && <i className={`bi ${icon}`} aria-hidden="true" />}{title}</h2>
          {action}
        </header>
      )}
      {children}
    </section>
  )
}

function Kpi({ icon, tone, label, value, subLabel, subValue, spin }: {
  icon: string; tone: string; label: string; value: ReactNode; subLabel: string; subValue: ReactNode; spin?: boolean
}) {
  return (
    <div className={`sd-kpi sd-tone-${tone}`}>
      <span className="sd-kpi__icon"><i className={`bi ${icon}${spin ? ' sd-spin' : ''}`} aria-hidden="true" /></span>
      <div className="sd-kpi__body">
        <div className="sd-kpi__label">{label}</div>
        <div className="sd-kpi__value">{value}</div>
        <div className="sd-kpi__sub"><span>{subLabel}</span><strong>{subValue}</strong></div>
      </div>
    </div>
  )
}

function Delta({ now, prev, lowerIsBetter = false, unit = '' }: {
  now: number | null; prev: number | null; lowerIsBetter?: boolean; unit?: string
}) {
  if (now == null || prev == null) return <span className="sd-delta sd-delta--flat">No data yesterday</span>
  const diff = now - prev
  if (Math.abs(diff) < 0.05) return <span className="sd-delta sd-delta--flat">No change</span>
  const good = lowerIsBetter ? diff < 0 : diff > 0
  const shown = unit === 's' ? fmtDuration(Math.abs(diff)) : unit === '%' ? `${Math.abs(diff).toFixed(1)}%` : compact.format(Math.abs(diff))
  return (
    <span className={`sd-delta ${good ? 'sd-delta--good' : 'sd-delta--bad'}`}>
      <i className={`bi ${diff > 0 ? 'bi-arrow-up' : 'bi-arrow-down'}`} aria-hidden="true" />
      {shown} <span className="sd-delta__vs">vs yesterday</span>
    </span>
  )
}

function Metric({ icon, tone, label, value, foot }: { icon: string; tone: string; label: string; value: ReactNode; foot: ReactNode }) {
  return (
    <div className={`sd-metric sd-tone-${tone}`}>
      <span className="sd-metric__icon"><i className={`bi ${icon}`} aria-hidden="true" /></span>
      <div className="sd-metric__body">
        <div className="sd-metric__label">{label}</div>
        <div className="sd-metric__value">{value}</div>
        <div className="sd-metric__foot">{foot}</div>
      </div>
    </div>
  )
}

function Donut({ segments, total }: { segments: { label: string; value: number; tone: string }[]; total: number }) {
  const size = 168
  const stroke = 24
  const r = (size - stroke) / 2
  const c = 2 * Math.PI * r
  const sum = segments.reduce((a, s) => a + s.value, 0)
  let offset = 0
  return (
    <svg className="sd-donut" viewBox={`0 0 ${size} ${size}`} role="img" aria-label={`${total} total stores`}>
      <circle cx={size / 2} cy={size / 2} r={r} className="sd-donut__track" strokeWidth={stroke} fill="none" />
      <g transform={`rotate(-90 ${size / 2} ${size / 2})`}>
        {sum > 0 && segments.filter((s) => s.value > 0).map((s) => {
          const len = (s.value / sum) * c
          const gap = segments.filter((x) => x.value > 0).length > 1 ? 2 : 0
          const el = (
            <circle
              key={s.label}
              cx={size / 2} cy={size / 2} r={r} fill="none"
              className={`sd-donut__seg sd-stroke-${s.tone}`}
              strokeWidth={stroke}
              strokeDasharray={`${Math.max(0, len - gap)} ${c - Math.max(0, len - gap)}`}
              strokeDashoffset={-offset}
            />
          )
          offset += len
          return el
        })}
      </g>
      <text x="50%" y="46%" textAnchor="middle" className="sd-donut__total">{total}</text>
      <text x="50%" y="62%" textAnchor="middle" className="sd-donut__caption">Total Stores</text>
    </svg>
  )
}

function Pages({ page, pages, onPage }: { page: number; pages: number; onPage: (p: number) => void }) {
  const items: (number | '…')[] = []
  for (let i = 0; i < pages; i++) {
    if (i === 0 || i === pages - 1 || Math.abs(i - page) <= 1) items.push(i)
    else if (items[items.length - 1] !== '…') items.push('…')
  }
  return (
    <div className="sd-pages">
      <button type="button" className="sd-pages__btn" disabled={page === 0} onClick={() => onPage(page - 1)} aria-label="Previous page">
        <i className="bi bi-chevron-left" aria-hidden="true" />
      </button>
      {items.map((it, idx) => it === '…'
        ? <span key={`gap-${idx}`} className="sd-pages__gap">…</span>
        : (
          <button key={it} type="button" className={`sd-pages__btn${it === page ? ' is-active' : ''}`} onClick={() => onPage(it)}>
            {it + 1}
          </button>
        ))}
      <button type="button" className="sd-pages__btn" disabled={page >= pages - 1} onClick={() => onPage(page + 1)} aria-label="Next page">
        <i className="bi bi-chevron-right" aria-hidden="true" />
      </button>
    </div>
  )
}

function RefCell({ no, at }: { no: string | number | null; at: string | null }) {
  if (no == null || no === '') return <span className="sd-dim">—</span>
  const when = stamp(at)
  return (
    <span className="sd-ref" title={at ? `${no} · ${new Date(at).toLocaleString()}` : String(no)}>
      <span className="sd-ref__no">{no}</span>
      {when && <span className="sd-ref__at">{when}</span>}
    </span>
  )
}

/* ---- data hook: single endpoint, non-overlapping adaptive polling ------- */

function useSyncOverview(tenantId: string) {
  const [data, setData] = useState<SyncOverview | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [updatedAt, setUpdatedAt] = useState<number | null>(null)
  const [fetching, setFetching] = useState(false)
  const [nonce, setNonce] = useState(0)

  useEffect(() => {
    let cancelled = false
    let timer: ReturnType<typeof setTimeout> | undefined
    let inFlight = false
    let ctrl: AbortController | null = null
    let busy = false

    const schedule = () => {
      clearTimeout(timer)
      if (!cancelled && !document.hidden) timer = setTimeout(tick, busy ? FAST_POLL_MS : SLOW_POLL_MS)
    }

    async function tick() {
      if (cancelled || inFlight) return
      inFlight = true
      setFetching(true)
      ctrl = new AbortController()
      try {
        const next = await syncService.overviewAll(tenantId || undefined, ctrl.signal)
        if (cancelled) return
        busy = next.today.running + next.today.pending + next.today.paused > 0
        setData(next)
        setError(next.unreachable.length ? `${next.unreachable.join(', ')} did not answer, so its tenants are missing.` : null)
        setUpdatedAt(Date.now())
      } catch (err) {
        if (cancelled) return
        setError(err instanceof Error ? err.message : 'Failed to load sync overview')
      } finally {
        inFlight = false
        if (!cancelled) {
          setFetching(false)
          schedule()
        }
      }
    }

    const onVisibility = () => {
      if (document.hidden) clearTimeout(timer)
      else void tick()
    }

    void tick()
    document.addEventListener('visibilitychange', onVisibility)
    return () => {
      cancelled = true
      clearTimeout(timer)
      ctrl?.abort()
      document.removeEventListener('visibilitychange', onVisibility)
    }
  }, [tenantId, nonce])

  const refresh = useCallback(() => setNonce((n) => n + 1), [])
  return { data, error, updatedAt, fetching, refresh }
}

/* ---- viewport fit: size the page to the window, then fit rows to the space ---- */

// Pins `root` to the bottom of the viewport and reports how many rows of
// `rowSel` fit inside `listSel` (table body / activity list), so nothing scrolls.
function useViewportFit(rootRef: React.RefObject<HTMLDivElement | null>, deps: unknown[]) {
  const [fit, setFit] = useState<{ on: boolean; tableRows: number; activityRows: number }>({ on: false, tableRows: PAGE_SIZE, activityRows: 4 })
  useLayoutEffect(() => {
    const root = rootRef.current
    if (!root) return
    const measure = () => {
      const on = window.innerWidth >= FIT_MIN_WIDTH && window.innerHeight >= FIT_MIN_HEIGHT
      if (!on) {
        root.style.height = ''
        setFit((f) => (f.on ? { on: false, tableRows: PAGE_SIZE, activityRows: 4 } : f))
        return
      }
      root.style.height = `${Math.max(480, window.innerHeight - root.getBoundingClientRect().top - 14)}px`
      const wrap = root.querySelector<HTMLElement>('.sd-card--table > .sd-tablewrap')
      const head = wrap?.querySelector('thead')
      const rowH = wrap?.querySelector<HTMLElement>('tbody tr')?.getBoundingClientRect().height || 46
      const tableRows = wrap ? Math.max(3, Math.floor((wrap.clientHeight - (head?.getBoundingClientRect().height ?? 34)) / rowH)) : PAGE_SIZE
      const list = root.querySelector<HTMLElement>('.sd-activity')
      const li = list?.querySelector<HTMLElement>('li')?.getBoundingClientRect().height || 52
      const activityRows = list ? Math.max(2, Math.floor(list.clientHeight / li)) : 4
      setFit((f) => (f.on && f.tableRows === tableRows && f.activityRows === activityRows ? f : { on: true, tableRows, activityRows }))
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(document.documentElement)
    window.addEventListener('resize', measure)
    return () => { ro.disconnect(); window.removeEventListener('resize', measure) }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, deps)
  return fit
}

/* ---- page --------------------------------------------------------------- */

export function SyncDashboard() {
  const navigate = useNavigate()
  const [tenantId, setTenantId] = useState(readTenant)
  const [focus, setFocus] = useState(readFocus)
  const toggleFocus = () => setFocus((v) => { try { localStorage.setItem(FOCUS_KEY, v ? '0' : '1') } catch { /* storage unavailable */ } return !v })
  const { data, error, updatedAt, fetching, refresh } = useSyncOverview(tenantId)
  const rootRef = useRef<HTMLDivElement>(null)
  useViewportFit(rootRef, [Boolean(data), data?.stores.length, data?.recent.length, focus])
  const pageSize = Number.MAX_SAFE_INTEGER // every store on one view, no paging

  const [filter, setFilter] = useState<StoreFilter>('all')
  const [search, setSearch] = useState('')
  const [page, setPage] = useState(0)
  const [busyKey, setBusyKey] = useState<string | null>(null)
  const [notice, setNotice] = useState<Notice | null>(null)

  // A tenant that was saved but no longer exists falls back to "All".
  useEffect(() => {
    if (data && tenantId && !data.tenants.some((t) => t.tenant_id === tenantId)) {
      setTenantId('')
      writeTenant('')
    }
  }, [data, tenantId])

  useEffect(() => { setPage(0) }, [filter, search, tenantId])

  const liveMap = useMemo(() => {
    const map = new Map<string, LiveStore>()
    for (const row of data?.live ?? []) map.set(row.store_id, row)
    return map
  }, [data])

  const rows = useMemo(() => (data?.stores ?? []).map((s) => {
    const live = liveMap.get(s.store_id)
    return { store: s, live, state: storeState(s, live) }
  }), [data, liveMap])

  const counts = useMemo(() => {
    const c: Record<StoreFilter, number> = { all: rows.length, online: 0, syncing: 0, offline: 0, failed: 0, inactive: 0 }
    for (const r of rows) {
      for (const f of ['online', 'syncing', 'offline', 'failed', 'inactive'] as StoreFilter[]) {
        if (matchesFilter(r.state, r.store, f)) c[f] += 1
      }
    }
    return c
  }, [rows])

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase()
    return rows
      .filter((r) => matchesFilter(r.state, r.store, filter))
      .filter((r) => !q || [r.store.store_code, r.store.store_name, r.store.tenant_name]
        .some((v) => (v ?? '').toLowerCase().includes(q)))
  }, [rows, filter, search])

  if (!data) {
    if (error) return <ErrorState description={error} onRetry={refresh} />
    return <DashboardSkeleton />
  }

  const { summary, today, yesterday, recent } = data
  const pages = Math.max(1, Math.ceil(filtered.length / pageSize))
  const safePage = Math.min(page, pages - 1)
  const pageRows = filtered.slice(safePage * pageSize, safePage * pageSize + pageSize)
  const actionable = data.stores.filter((s) => s.is_active && s.tenant_id)
  const finishedToday = today.completed + today.failed
  // Mutually exclusive buckets so the donut adds up to Total Stores.
  let dSync = 0, dOnline = 0, dOffline = 0, dInactive = 0
  for (const r of rows) {
    if (!r.store.is_active) dInactive += 1
    else if (r.state === 'syncing') dSync += 1
    else if (r.store.agent_status === 'Online') dOnline += 1
    else dOffline += 1
  }
  const donut = [
    { label: 'Online', value: dOnline, tone: 'green' },
    { label: 'Syncing', value: dSync, tone: 'blue' },
    { label: 'Offline', value: dOffline, tone: 'orange' },
    { label: 'Inactive', value: dInactive, tone: 'slate' },
  ]

  const changeTenant = (value: string) => {
    setTenantId(value)
    writeTenant(value)
  }

  const run = async (key: string, work: () => Promise<Notice>) => {
    setBusyKey(key)
    setNotice(null)
    try {
      setNotice(await work())
      refresh()
    } catch (err) {
      setNotice({ tone: 'danger', text: err instanceof Error ? err.message : 'Action failed.' })
    } finally {
      setBusyKey(null)
    }
  }

  const syncStore = (s: SyncOverviewStore) => run(`sync-${s.store_id}`, async () => {
    await syncService.createTask({ tenant_id: s.tenant_id as string, store_id: s.store_id, execution_type: 'FULL', sync_mode: 'FULL' }, s.ho_id)
    return { tone: 'success', text: `Queued full sync for ${s.store_code} — ${s.store_name}.` }
  })

  const syncAll = () => {
    if (actionable.length === 0) return
    if (!window.confirm(`Queue a full sync for ${actionable.length} active store${actionable.length === 1 ? '' : 's'}?`)) return
    void run('sync-all', async () => {
      const results = await Promise.allSettled(actionable.map((s) => syncService.createTask({
        tenant_id: s.tenant_id as string, store_id: s.store_id, execution_type: 'FULL', sync_mode: 'FULL',
      }, s.ho_id)))
      const failed = results.filter((r) => r.status === 'rejected').length
      const ok = results.length - failed
      return failed
        ? { tone: 'danger', text: `Queued ${ok} store${ok === 1 ? '' : 's'}; ${failed} failed to queue.` }
        : { tone: 'success', text: `Queued full sync for ${ok} store${ok === 1 ? '' : 's'}.` }
    })
  }

  const showFailed = () => {
    setFilter('failed')
    setSearch('')
    document.getElementById('sd-stores')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }

  const quick: { icon: string; tone: string; title: string; sub: string; onClick: () => void; badge?: number; busy?: boolean }[] = [
    { icon: 'bi-play-fill', tone: 'blue', title: 'Full Sync', sub: `Queue all ${actionable.length} active stores`, onClick: syncAll, busy: busyKey === 'sync-all' },
    { icon: 'bi-exclamation-triangle-fill', tone: 'red', title: 'Failed Stores', sub: 'Show stores whose last sync failed', onClick: showFailed, badge: counts.failed },
    { icon: 'bi-calendar-event', tone: 'violet', title: 'Schedules', sub: 'Plan automatic sync runs', onClick: () => navigate('/sync/schedules') },
    { icon: 'bi-gear-fill', tone: 'teal', title: 'Sync Configuration', sub: 'Tables & sync settings', onClick: () => navigate('/sync/config') },
    { icon: 'bi-diagram-3-fill', tone: 'amber', title: 'Column Mapping', sub: 'Map store columns', onClick: () => navigate('/sync/mapping') },
    { icon: 'bi-router-fill', tone: 'green', title: 'Sync Agents', sub: 'Store agent health', onClick: () => navigate('/sync/agents') },
  ]

  return (
    <div ref={rootRef} className={`sd sd--flow${fetching ? ' is-fetching' : ''}${focus ? ' sd--focus' : ''}`}>
      {/* ---- toolbar ---- */}
      <div className="sd-toolbar">
        <label className="sd-tenant">
          <span>Tenant</span>
          <select value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Filter by tenant">
            <option value="">All Tenants</option>
            {data.tenants.map((t) => (
              <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}{t.is_active ? '' : ' (inactive)'}</option>
            ))}
          </select>
        </label>
        <div className="sd-toolbar__right">
          <button type="button" className={`sd-focusbtn${focus ? ' is-on' : ''}`} onClick={toggleFocus} title="Hide the summary cards so the store grid gets the whole window">
            <i className={`bi ${focus ? 'bi-fullscreen-exit' : 'bi-arrows-fullscreen'}`} aria-hidden="true" /> {focus ? 'Show summary' : 'Stores only'}
          </button>
          <span className={`sd-live${error ? ' sd-live--err' : ''}`} title={error ?? (today.running ? 'Polling every 3s while syncs run' : 'Polling every 12s')}>
            <span className="sd-live__dot" />{error ? 'Connection issue' : 'Live'}
          </span>
          {updatedAt && <span className="sd-updated">Last updated {fmtTime(updatedAt)}</span>}
          <button type="button" className="sd-iconbtn" onClick={refresh} aria-label="Refresh now" title="Refresh now">
            <i className={`bi bi-arrow-clockwise${fetching ? ' sd-spin' : ''}`} aria-hidden="true" />
          </button>
        </div>
      </div>

      {notice && (
        <div className={`sd-notice sd-notice--${notice.tone}`} role="status">
          <i className={`bi ${notice.tone === 'success' ? 'bi-check-circle-fill' : 'bi-exclamation-octagon-fill'}`} aria-hidden="true" />
          {notice.text}
          <button type="button" onClick={() => setNotice(null)} aria-label="Dismiss"><i className="bi bi-x-lg" aria-hidden="true" /></button>
        </div>
      )}

      {/* ---- KPI row ---- */}
      <div className="sd-kpis">
        <Kpi icon="bi-buildings-fill" tone="blue" label="Total Tenants" value={summary.tenants_total} subLabel="Active Tenants" subValue={summary.tenants_active} />
        <Kpi icon="bi-shop" tone="green" label="Total Stores" value={summary.stores_total} subLabel="Active Stores" subValue={summary.stores_active} />
        <Kpi icon="bi-broadcast" tone="violet" label="Stores Online" value={summary.stores_online} subLabel="Online" subValue={`${pct(summary.stores_online, summary.stores_active)}%`} />
        <Kpi icon="bi-arrow-repeat" tone="sky" label="Stores Syncing" value={summary.stores_syncing} subLabel="Syncing Now" subValue={`${pct(summary.stores_syncing, summary.stores_active)}%`} spin={summary.stores_syncing > 0} />
        <Kpi icon="bi-check2-circle" tone="teal" label="Sync Completed Today" value={today.completed} subLabel="Success Rate" subValue={today.success_rate == null ? '—' : `${today.success_rate}%`} />
        <Kpi icon="bi-x-circle" tone="red" label="Failed Today" value={today.failed} subLabel="Failure Rate" subValue={finishedToday ? `${pct(today.failed, finishedToday)}%` : '—'} />
      </div>

      {/* ---- stores + quick actions ---- */}
      <div className="sd-row sd-row--main">
        <div id="sd-stores" className="sd-scroll-anchor">
          <Card
            title="Store Sync Status"
            icon="bi-hdd-stack-fill"
            className="sd-card--table"
            action={
              <div className="sd-search">
                <i className="bi bi-search" aria-hidden="true" />
                <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search store or tenant" aria-label="Search stores" />
              </div>
            }
          >
            <div className="sd-filters" role="tablist" aria-label="Filter stores by status">
              {([
                ['all', 'All', 'slate'], ['online', 'Online', 'green'], ['syncing', 'Syncing', 'blue'],
                ['offline', 'Offline', 'orange'], ['failed', 'Failed', 'red'], ['inactive', 'Inactive', 'slate'],
              ] as [StoreFilter, string, string][]).map(([key, label, tone]) => (
                <button
                  key={key}
                  type="button"
                  role="tab"
                  aria-selected={filter === key}
                  className={`sd-filter sd-filter--${tone}${filter === key ? ' is-active' : ''}`}
                  onClick={() => setFilter(key)}
                >
                  {label}<span>{counts[key]}</span>
                </button>
              ))}
            </div>

            <div className="sd-tablewrap">
              <table className="sd-table">
                <thead>
                  <tr>
                    <th>Store</th>
                    <th>Agent</th>
                    <th>Last Sync</th>
                    <th className="sd-col-progress">Progress</th>
                    <th>Last Bill</th>
                    <th>Last GRN</th>
                    <th>Status</th>
                    <th aria-label="Actions" />
                  </tr>
                </thead>
                <tbody>
                  {pageRows.length === 0 && (
                    <tr><td colSpan={8} className="sd-empty">No stores match this filter.</td></tr>
                  )}
                  {pageRows.map(({ store: s, live, state }) => {
                    const meta = STATE_META[state]
                    const progress = live ? live.progress_pct : state === 'success' ? 100 : 0
                    const barTone = live ? 'blue' : state === 'success' ? 'green' : state === 'failed' ? 'red' : 'slate'
                    return (
                      <tr key={s.store_id}>
                        <td className="sd-storecell" title={[s.store_code, s.store_name, s.tenant_name].filter(Boolean).join(' · ')}>
                          <span className="sd-code"><span className={`sd-dot sd-bg-${meta.tone}`} />{s.store_code}</span>
                          <span className="sd-storecell__sub">
                            {s.store_name}
                            {!tenantId && s.tenant_name && <span className="sd-storecell__tenant"> · {s.tenant_name}</span>}
                          </span>
                        </td>
                        <td>
                          <span className={`sd-agent ${s.agent_status === 'Online' ? 'is-online' : 'is-offline'}`} title={s.last_heartbeat ? `Last heartbeat ${new Date(s.last_heartbeat).toLocaleString()}` : 'No heartbeat'}>
                            <span className="sd-agent__dot" />{s.agent_status}
                          </span>
                        </td>
                        <td className="sd-when">{fmtDateTime(s.last_sync)}</td>
                        <td className="sd-col-progress">
                          {live ? (
                            <div className="sd-monitor" title={live.current_table ? `${live.current_table} · ${compact.format(live.speed_rows_sec)} rows/s` : undefined}>
                              <div className="sd-monitor__screen">
                                <SyncPulse live={live} />
                                <div className="sd-monitor__fill" style={{ width: `${Math.min(100, Math.max(0, progress))}%` }} />
                              </div>
                              <div className="sd-monitor__read">
                                <strong>{Math.round(progress)}%</strong>
                                <span>{live.speed_rows_sec ? `${compact.format(live.speed_rows_sec)}/s` : 'waiting'}</span>
                              </div>
                            </div>
                          ) : (
                            <div className="sd-progress">
                              <div className="sd-progress__track">
                                <div className={`sd-progress__bar sd-bg-${barTone}`} style={{ width: `${Math.min(100, Math.max(progress ? 2 : 0, progress))}%` }} />
                              </div>
                              <span className="sd-progress__pct">{Math.round(progress)}%</span>
                            </div>
                          )}
                          {live?.current_table && <div className="sd-progress__table">{live.current_table}</div>}
                        </td>
                        <td><RefCell no={s.last_bill_no} at={s.last_sale_bill_at} /></td>
                        <td><RefCell no={s.last_grn_no} at={s.last_grn_at} /></td>
                        <td><span className={`sd-pill sd-pill--${meta.tone}`}>{meta.label}</span></td>
                        <td className="sd-actions">
                          <button
                            type="button"
                            className="sd-iconbtn sd-iconbtn--play"
                            disabled={!s.tenant_id || !s.is_active || busyKey === `sync-${s.store_id}`}
                            onClick={() => void syncStore(s)}
                            title={s.tenant_id ? `Sync ${s.store_code}` : 'Tenant not available'}
                            aria-label={`Sync ${s.store_code}`}
                          >
                            {busyKey === `sync-${s.store_id}`
                              ? <span className="spinner-border spinner-border-sm" aria-hidden="true" />
                              : <i className="bi bi-play-fill" aria-hidden="true" />}
                          </button>
                        </td>
                      </tr>
                    )
                  })}
                </tbody>
              </table>
            </div>

            <footer className="sd-tablefoot">
              <span>
                Showing {filtered.length ? safePage * pageSize + 1 : 0} to {Math.min(filtered.length, (safePage + 1) * pageSize)} of {filtered.length} stores
              </span>
              {pages > 1 && <Pages page={safePage} pages={pages} onPage={setPage} />}
            </footer>
          </Card>
        </div>

        <div className="sd-side">
          <Card title="Quick Actions" icon="bi-lightning-charge-fill" className="sd-card--quick">
            <div className="sd-quick">
              {quick.map((q) => (
                <button key={q.title} type="button" className={`sd-quick__tile sd-tone-${q.tone}`} onClick={q.onClick} disabled={q.busy} title={q.sub}>
                  <span className="sd-quick__icon">
                    {q.busy ? <span className="spinner-border spinner-border-sm" aria-hidden="true" /> : <i className={`bi ${q.icon}`} aria-hidden="true" />}
                  </span>
                  <span className="sd-quick__text">
                    <strong>{q.title}</strong>
                    <span>{q.sub}</span>
                  </span>
                  {!!q.badge && <span className="sd-quick__badge">{q.badge}</span>}
                </button>
              ))}
            </div>
          </Card>
  
          <Card title="Today's Performance" icon="bi-speedometer2" className="sd-card--perf">
            <div className="sd-metrics">
              <Metric icon="bi-patch-check-fill" tone="teal" label="Success Rate" value={today.success_rate == null ? '—' : `${today.success_rate}%`} foot={<Delta now={today.success_rate} prev={yesterday.success_rate} unit="%" />} />
              <Metric icon="bi-stopwatch-fill" tone="amber" label="Avg Duration" value={fmtDuration(today.avg_duration_seconds)} foot={<Delta now={today.avg_duration_seconds} prev={yesterday.avg_duration_seconds} lowerIsBetter unit="s" />} />
              <Metric icon="bi-database-fill-up" tone="pink" label="Rows Synced" value={compact.format(today.rows_synced)} foot={<Delta now={today.rows_synced} prev={yesterday.rows_synced} />} />
            </div>
          </Card>
        </div>
      </div>

      {/* ---- overview row ---- */}
      <div className="sd-row sd-row--overview">
        <Card title="Platform Overview" icon="bi-pie-chart-fill">
          <div className="sd-platform">
            <Donut segments={donut} total={summary.stores_total} />
            <ul className="sd-legend">
              {donut.map((s) => (
                <li key={s.label}>
                  <span className={`sd-legend__dot sd-bg-${s.tone}`} />
                  <span className="sd-legend__label">{s.label}</span>
                  <span className="sd-legend__val">{s.value}</span>
                  <span className="sd-legend__pct">({pct(s.value, summary.stores_total)}%)</span>
                </li>
              ))}
            </ul>
          </div>
        </Card>

        <Card title="Sync Overview (Today)" icon="bi-activity">
          <div className="sd-today">
            {[
              { icon: 'bi-check-lg', tone: 'green', value: today.completed, label: 'Completed' },
              { icon: 'bi-x-lg', tone: 'red', value: today.failed, label: 'Failed' },
              { icon: 'bi-arrow-repeat', tone: 'blue', value: today.running, label: 'In Progress', spin: today.running > 0 },
              { icon: 'bi-hourglass-split', tone: 'amber', value: today.pending, label: 'Pending / Queued' },
              ...(today.skipped ? [{ icon: 'bi-skip-forward-fill', tone: 'slate', value: today.skipped, label: 'Skipped' }] : []),
            ].map((t) => (
              <div key={t.label} className={`sd-today__item sd-tone-${t.tone}`}>
                <span className="sd-today__icon"><i className={`bi ${t.icon}${'spin' in t && t.spin ? ' sd-spin' : ''}`} aria-hidden="true" /></span>
                <div>
                  <div className="sd-today__value">{t.value}</div>
                  <div className="sd-today__label">{t.label}</div>
                </div>
              </div>
            ))}
          </div>
        </Card>

        <Card title="Recent Sync Activity" icon="bi-clock-history" className="sd-card--recent">
          <ul className="sd-activity">
            {recent.length === 0 && <li className="sd-empty">No sync activity yet.</li>}
            {recent.slice(0, 8).map((row) => {
              const meta = activityMeta(row)
              return (
                <li key={row.execution_id} className="sd-activity__row">
                  <span className={`sd-activity__icon sd-tone-${meta.tone}`}>
                    <i className={`bi ${meta.icon}${meta.tone === 'blue' ? ' sd-spin' : ''}`} aria-hidden="true" />
                  </span>
                  <div className="sd-activity__body">
                    <div className="sd-activity__text">
                      <strong>{row.store_code ?? 'Store'}</strong>
                      {row.store_name ? ` - ${row.store_name}` : ''} {meta.text}
                    </div>
                    <div className="sd-activity__meta">
                      {fmtDateTime(row.started_at)}
                      {row.tenant_name && !tenantId && <> · {row.tenant_name}</>}
                      {row.duration_seconds != null && (row.status ?? '').toUpperCase() === 'COMPLETED' && <> · {fmtDuration(row.duration_seconds)}</>}
                    </div>
                  </div>
                  <span className={`sd-pill sd-pill--${meta.tone}`}>{modeLabel(row.sync_mode)}</span>
                </li>
              )
            })}
          </ul>
        </Card>
      </div>
    </div>
  )
}

function DashboardSkeleton() {
  return (
    <div className="sd sd--skeleton" aria-busy="true" aria-label="Loading sync dashboard">
      <div className="sd-kpis">{Array.from({ length: 6 }, (_, i) => <div key={i} className="sd-kpi sd-skel" />)}</div>
      <div className="sd-row sd-row--overview">{Array.from({ length: 3 }, (_, i) => <div key={i} className="sd-card sd-skel sd-skel--tall" />)}</div>
      <div className="sd-row sd-row--main">
        <div className="sd-card sd-skel sd-skel--table" />
        <div className="sd-card sd-skel sd-skel--table" />
      </div>
    </div>
  )
}
