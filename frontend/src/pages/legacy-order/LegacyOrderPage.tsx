import { useCallback, useEffect, useMemo, useRef, useState } from 'react'
import { Link } from 'react-router-dom'
import { JobOriginTag, LiveJobLog } from './jobLive'
import { legacyOrderService, type CompareMode, type FastRule, type OrderEngine, type OrderHeader } from '../../services/legacyOrderService'
import { ApiError } from '../../services/apiClient'
import type { LegacyDbHealth, LegacyDbRecovery, LegacyJob, LegacyStore, OrderMode, PreviousOrder, PreviousOrderSupplier, QtyCheckConfirmation, RestorableOrderPreview, SupplierComparisonProduct } from '../../types/legacyOrder'
import './legacy-order.css'
import { FilterBar, FilterSearch, FilterSelect } from '../../design-system/components/FilterBar'
import { useAuth } from '../../hooks/useAuth'
import { isSuperAdmin } from '../label-export/labelExportAccess'

const POLL_MS = 1500
// Owner ruling 2026-11-05: one Compare mode per store.
const COMPARE_MODES: CompareMode[] = ['PREVIOUS_PENDING', 'TODAY', 'PENDING_LIST', 'TODAY_PENDING', 'NONE', 'HO']
const COMPARE_MODE_LABEL: Record<CompareMode, string> = {
  PREVIOUS_PENDING: 'Previous pending',
  TODAY: "Previous today's orders",
  PENDING_LIST: 'Pending list',
  TODAY_PENDING: "Today's orders + pending list",
  NONE: 'No compare',
  HO: 'HO order (no compare)',
}
// engine / fast / fastMin / fastMax / notify: this run only; unset = the store's saved setting.
type StoreSettings = {
  minDays: number; maxDays: number; recencyDays: number; mode: OrderMode
  engine?: OrderEngine | ''; fast?: boolean; fastMin?: string; fastMax?: string; fastTop?: string; notify?: boolean
}
const ENGINE_LABEL: Record<OrderEngine, string> = { LEGACY: 'Legacy', RULEBOOK: 'Rule book' }
const FAST_DEFAULT: FastRule = { enabled: false, auto_enabled: false, min_days: 8, max_days: 10, top_n: 100 }
type LayoutView = 'grid' | 'cards'
const VIEW_KEY = 'nexora.legacyOrder.view'
type OrderDefaults = Awaited<ReturnType<typeof legacyOrderService.defaults>>

// A store's Order settings defaults: recency (only products sold in the last
// N days are ordered) is 15 for a store and 90 for a warehouse.
function defaultSettings(defaults: OrderDefaults | null, storeName: string): StoreSettings {
  const warehouse = defaults?.warehouse_stores?.includes(storeName.toUpperCase()) ?? false
  return {
    minDays: defaults?.min_days ?? 13,
    maxDays: defaults?.max_days ?? 18,
    recencyDays: (warehouse ? defaults?.warehouse_recency_days : defaults?.recency_days) ?? (warehouse ? 90 : 15),
    mode: 'local',
  }
}

function fmtDateTime(value: string | null): string {
  if (!value) return '—'
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? '—' : date.toLocaleString()
}

type EveningSchedule = Awaited<ReturnType<typeof legacyOrderService.eveningSchedule>>
type EngineInfo = Awaited<ReturnType<typeof legacyOrderService.getOrderEngine>>

function fmtStamp(value: string | null | undefined): string {
  if (!value) return ''
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return ''
  return d.toLocaleString('en-GB', { day: '2-digit', month: '2-digit', hour: 'numeric', minute: '2-digit', hourCycle: 'h12' })
    .replace(/\b([ap])m\b/gi, (s) => s.toUpperCase())
}

function fmtNextRun(value: string | null | undefined): string {
  if (!value) return 'off'
  const d = new Date(value)
  if (Number.isNaN(d.getTime())) return 'off'
  const time = d.toLocaleTimeString('en-GB', { hour: 'numeric', minute: '2-digit', hourCycle: 'h12' }).replace(/\b([ap])m\b/gi, (x) => x.toUpperCase())
  const tomorrow = new Date()
  tomorrow.setDate(tomorrow.getDate() + 1)
  if (d.toDateString() === new Date().toDateString()) return `today ${time}`
  if (d.toDateString() === tomorrow.toDateString()) return `tomorrow ${time}`
  return fmtStamp(value)
}

function scheduleRunning(schedule: EveningSchedule | null): boolean {
  return Boolean(schedule?.running || (schedule?.last_run && !schedule.last_run.finished_at))
}

const codeKey = (value: string) => value.trim().toUpperCase()

function positiveIntOrNull(raw: string): number | null {
  if (raw.trim() === '') return null
  const n = parseInt(raw, 10)
  return Number.isFinite(n) && n > 0 ? n : null
}

// One settings dialog for everything the backend automates on its own: the
// evening (second) order -- every chosen store one after another from a set
// time, each with FIXED settings (not whatever the live grid shows at the
// moment it fires) -- and the per-store Compare mode. Mirrors nextech-mediq's
// OrderAutomationSettings (same backend, same OrderNMC-stored schedule).
function OrderAutomationSettings({ groups, compareToday, isWarehouse, minDefault, maxDefault, recencyDefault, onClose, onSaved }: {
  groups: { key: string; name: string; stores: LegacyStore[] }[]
  compareToday: Record<string, CompareMode>
  isWarehouse: (name: string) => boolean
  minDefault: (name: string) => number
  maxDefault: (name: string) => number
  recencyDefault: (name: string) => number
  onClose: () => void
  onSaved: (compare: Record<string, CompareMode>, schedule: EveningSchedule) => void
}) {
  const allNames = useMemo(() => groups.flatMap((g) => g.stores.map((st) => st.store_name)), [groups])
  const [schedule, setSchedule] = useState<EveningSchedule | null>(null)
  const [enabled, setEnabled] = useState(false)
  const [runAt, setRunAt] = useState('18:15')
  const [evening, setEvening] = useState<Set<string>>(new Set())
  const [compare, setCompare] = useState<Record<string, CompareMode>>({ ...compareToday })
  const [fixedDefaults, setFixedDefaults] = useState<Record<string, { min_days: number | null; max_days: number | null; recency_days: number | null }>>({})
  const [fixedDraft, setFixedDraft] = useState<Record<string, { min_days: number | null; max_days: number | null; recency_days: number | null }>>({})
  const [engineSaved, setEngineSaved] = useState<Record<string, OrderEngine>>({})
  const [engineDraft, setEngineDraft] = useState<Record<string, OrderEngine>>({})
  const [modeSaved, setModeSaved] = useState<Record<string, OrderMode>>({})
  const [modeDraft, setModeDraft] = useState<Record<string, OrderMode>>({})
  const [dirty, setDirty] = useState(false)
  const [busy, setBusy] = useState('')
  const [error, setError] = useState('')
  const [note, setNote] = useState('')
  const dialogRef = useRef<HTMLDivElement>(null)

  const applySchedule = useCallback((sch: EveningSchedule) => {
    setSchedule(sch)
    setEnabled(Boolean(sch.enabled))
    setRunAt(sch.run_at || '18:15')
    const wanted = sch.stores ? new Set(sch.stores.map(codeKey)) : null
    setEvening(new Set(allNames.filter((n) => !wanted || wanted.has(codeKey(n)))))
  }, [allNames])

  useEffect(() => {
    legacyOrderService.eveningSchedule().then(applySchedule).catch((err: Error) => setError(err.message))
  }, [applySchedule])

  useEffect(() => {
    let alive = true
    Promise.all(allNames.map((n) => legacyOrderService.getOrderEngine(n).then((r: EngineInfo) => [n, r] as const)))
      .then((pairs) => {
        if (!alive) return
        const defaults = Object.fromEntries(pairs.map(([n, r]) => [n, r.order_defaults]))
        const eng = Object.fromEntries(pairs.map(([n, r]) => [n, r.engine || 'LEGACY']))
        const mde = Object.fromEntries(pairs.map(([n, r]) => [n, r.mode || 'local']))
        setFixedDefaults(defaults); setFixedDraft(defaults)
        setEngineSaved(eng); setEngineDraft(eng)
        setModeSaved(mde); setModeDraft(mde)
      })
      .catch(() => {})
    return () => { alive = false }
  }, [allNames])

  const running = scheduleRunning(schedule)
  useEffect(() => {
    if (!running) return undefined
    const t = window.setInterval(() => {
      legacyOrderService.eveningSchedule().then(setSchedule).catch(() => {})
    }, 5000)
    return () => window.clearInterval(t)
  }, [running])

  useEffect(() => {
    dialogRef.current?.focus()
    const onKey = (e: KeyboardEvent) => { if (e.key === 'Escape') onClose() }
    window.addEventListener('keydown', onKey)
    return () => window.removeEventListener('keydown', onKey)
  }, [onClose])

  const touch = (fn: () => void) => { setDirty(true); setNote(''); fn() }
  const toggleEvening = (names: string[], on: boolean) => touch(() => setEvening((cur) => {
    const next = new Set(cur)
    names.forEach((n) => (on ? next.add(n) : next.delete(n)))
    return next
  }))
  const toggleCompare = (names: string[], mode: CompareMode) => touch(() => setCompare((cur) => {
    const next = { ...cur }
    names.forEach((n) => { next[n] = mode })
    return next
  }))
  const setFixedField = (name: string, field: 'min_days' | 'max_days' | 'recency_days', raw: string) => touch(() => setFixedDraft((cur) => ({
    ...cur, [name]: { ...(cur[name] || { min_days: null, max_days: null, recency_days: null }), [field]: positiveIntOrNull(raw) },
  })))
  const setEngineField = (name: string, v: OrderEngine) => touch(() => setEngineDraft((cur) => ({ ...cur, [name]: v })))
  const setModeField = (name: string, v: OrderMode) => touch(() => setModeDraft((cur) => ({ ...cur, [name]: v })))

  const allEvening = allNames.length > 0 && allNames.every((n) => evening.has(n))

  const save = async () => {
    setBusy('save'); setError('')
    try {
      const all = allNames.every((n) => evening.has(n))
      const saved = await legacyOrderService.saveEveningSchedule({
        enabled, run_at: runAt, stores: all ? null : allNames.filter((n) => evening.has(n)),
      })
      const changed = allNames.filter((n) => (compare[n] || 'NONE') !== (compareToday[n] || 'NONE'))
      await Promise.all(changed.map((n) => legacyOrderService.setCompareMode(n, compare[n] || 'NONE')))
      const fixedChanged = allNames.filter((n) => {
        const was = fixedDefaults[n] || { min_days: null, max_days: null, recency_days: null }
        const now = fixedDraft[n] || { min_days: null, max_days: null, recency_days: null }
        return was.min_days !== now.min_days || was.max_days !== now.max_days || was.recency_days !== now.recency_days
      })
      await Promise.all(fixedChanged.map((n) => {
        const d = fixedDraft[n] || { min_days: null, max_days: null, recency_days: null }
        return legacyOrderService.setOrderDefaults(n, d)
      }))
      if (fixedChanged.length) setFixedDefaults((cur) => ({ ...cur, ...Object.fromEntries(fixedChanged.map((n) => [n, fixedDraft[n]])) }))
      const engineChanged = allNames.filter((n) => (engineDraft[n] || 'LEGACY') !== (engineSaved[n] || 'LEGACY'))
      await Promise.all(engineChanged.map((n) => legacyOrderService.setOrderEngine(n, engineDraft[n] || 'LEGACY')))
      if (engineChanged.length) setEngineSaved((cur) => ({ ...cur, ...Object.fromEntries(engineChanged.map((n) => [n, engineDraft[n]])) }))
      const modeChanged = allNames.filter((n) => (modeDraft[n] || 'local') !== (modeSaved[n] || 'local'))
      await Promise.all(modeChanged.map((n) => legacyOrderService.setOrderMode(n, modeDraft[n] || 'local')))
      if (modeChanged.length) setModeSaved((cur) => ({ ...cur, ...Object.fromEntries(modeChanged.map((n) => [n, modeDraft[n]])) }))
      applySchedule(saved)
      setDirty(false)
      setNote('Saved.')
      onSaved(Object.fromEntries(allNames.map((n) => [n, compare[n] || 'NONE'])), saved)
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not save the settings.')
    } finally {
      setBusy('')
    }
  }

  const runNow = async () => {
    const names = allNames.filter((n) => evening.has(n))
    if (!window.confirm(`Run the evening order now for ${names.length} store${names.length === 1 ? '' : 's'}?\n\n${names.join(', ')}\n\nStores run one after another, each compared with its earlier order from today. This counts as today's evening run.`)) return
    setBusy('run'); setError('')
    try {
      await legacyOrderService.runEveningNow()
      setNote('Evening order started.')
      setSchedule(await legacyOrderService.eveningSchedule())
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start the evening order.')
    } finally {
      setBusy('')
    }
  }

  return (
    <div className="lo-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose() }}>
      <div className="lo-modal" role="dialog" aria-modal="true" aria-labelledby="lo-settings-title" tabIndex={-1} ref={dialogRef}>
        <header className="lo-modal-head">
          <h3 id="lo-settings-title">Order automation settings</h3>
          <button type="button" className="lo-modal-x" aria-label="Close settings" onClick={onClose}>×</button>
        </header>

        <section className="lo-set-section">
          <div className="lo-set-row">
            <label className="lo-inline lo-set-switch">
              <input type="checkbox" checked={enabled} onChange={(e) => { const v = e.target.checked; touch(() => setEnabled(v)) }} />
              Run the evening order automatically
            </label>
            <label className="lo-inline">
              Start at
              <input type="time" className="lo-time" value={runAt} disabled={!enabled} onChange={(e) => { const v = e.target.value; touch(() => setRunAt(v)) }} />
            </label>
            <span className="lo-set-next">Next run: <strong>{schedule ? fmtNextRun(schedule.next_run) : '…'}</strong></span>
          </div>
          <p className="lo-set-hint">
            From the start time, each ticked store runs Order Process one after another, then is compared with that
            store&apos;s earlier order from today. Order Process warnings are confirmed automatically. Saving after today&apos;s
            start time begins tomorrow.
          </p>
          {schedule?.last_run && (
            <div className="lo-set-status">
              <span className="lo-muted">
                {scheduleRunning(schedule) ? 'Running since' : 'Last run'} {fmtStamp(schedule.last_run.started_at)}{schedule.last_run.trigger === 'manual' ? ' (run now)' : ''}:
              </span>
              {schedule.last_run.stores.map((e) => {
                const tone = e.status === 'completed' ? 'lo-auto-ok' : e.status === 'running' ? 'lo-auto-run' : e.status === 'skipped' ? 'lo-auto-warn' : 'lo-auto-bad'
                return <span key={e.store_name} className={`lo-auto-tag ${tone}`} title={e.error || ''}>{e.store_name} {e.status}{e.rows != null ? ` · ${e.rows}` : ''}</span>
              })}
            </div>
          )}
        </section>

        <div className="lo-set-tablewrap">
          <table className="lo-table lo-set-table">
            <thead>
              <tr>
                <th className="lo-left">Store</th>
                <th>
                  <label className="lo-inline">
                    <input type="checkbox" aria-label="Evening order for every store" checked={allEvening} onChange={(e) => toggleEvening(allNames, e.target.checked)} />
                    Evening order
                  </label>
                </th>
                <th>
                  <select aria-label="Compare mode for every store" value="" onChange={(e) => { if (e.target.value) toggleCompare(allNames, e.target.value as CompareMode) }}>
                    <option value="">Compare mode (set all…)</option>
                    {COMPARE_MODES.map((m) => <option key={m} value={m}>{COMPARE_MODE_LABEL[m]}</option>)}
                  </select>
                </th>
                <th title="Fixed per-store settings the evening run always uses -- shows the resolved default when unset">Min</th>
                <th title="Fixed per-store settings the evening run always uses -- shows the resolved default when unset">Max</th>
                <th title="Only products sold in this many days are ordered -- shows the resolved default when unset">Recency</th>
                <th title="Fixed Order Process engine the evening run always uses">Engine</th>
                <th title="Fixed data source the evening run always uses">Source</th>
              </tr>
            </thead>
            <tbody>
              {groups.map((g) => [
                <tr key={`sg-${g.key}`} className="lo-set-group"><td colSpan={8}>{g.name}</td></tr>,
                ...g.stores.map((st) => {
                  const d = fixedDraft[st.store_name] || { min_days: null, max_days: null, recency_days: null }
                  const agentSynced = !st.server_name && !st.database
                  const effMin = minDefault(st.store_name)
                  const effMax = maxDefault(st.store_name)
                  const effRecency = recencyDefault(st.store_name)
                  return (
                    <tr key={st.store_name}>
                      <td className="lo-left"><strong>{st.display_name || st.store_name}</strong></td>
                      <td><input type="checkbox" aria-label={`Evening order ${st.store_name}`} checked={evening.has(st.store_name)} onChange={(e) => toggleEvening([st.store_name], e.target.checked)} /></td>
                      <td>
                        <select aria-label={`Compare mode ${st.store_name}`} value={compare[st.store_name] || 'NONE'} onChange={(e) => toggleCompare([st.store_name], e.target.value as CompareMode)}>
                          {COMPARE_MODES.map((m) => <option key={m} value={m}>{COMPARE_MODE_LABEL[m]}</option>)}
                        </select>
                      </td>
                      <td>
                        <input type="number" min={1} className={`lo-set-num${d.min_days != null ? ' lo-num-override' : ''}`}
                          aria-label={`Min days ${st.store_name}`} title={d.min_days == null ? `Using the default: ${effMin}` : 'Fixed override'}
                          value={d.min_days ?? effMin} onChange={(e) => setFixedField(st.store_name, 'min_days', e.target.value)} />
                      </td>
                      <td>
                        <input type="number" min={1} className={`lo-set-num${d.max_days != null ? ' lo-num-override' : ''}`}
                          aria-label={`Max days ${st.store_name}`} title={d.max_days == null ? `Using the default: ${effMax}` : 'Fixed override'}
                          value={d.max_days ?? effMax} onChange={(e) => setFixedField(st.store_name, 'max_days', e.target.value)} />
                      </td>
                      <td>
                        <input type="number" min={1} className={`lo-set-num${d.recency_days != null ? ' lo-num-override' : ''}`}
                          aria-label={`Recency days ${st.store_name}`} title={d.recency_days == null ? `Using the default: ${effRecency}` : 'Fixed override'}
                          value={d.recency_days ?? effRecency} onChange={(e) => setFixedField(st.store_name, 'recency_days', e.target.value)} />
                      </td>
                      <td>
                        <select aria-label={`Engine ${st.store_name}`} value={engineDraft[st.store_name] || 'LEGACY'} onChange={(e) => setEngineField(st.store_name, e.target.value as OrderEngine)}>
                          <option value="LEGACY">Legacy</option>
                          <option value="RULEBOOK">Rule book</option>
                        </select>
                      </td>
                      <td>
                        {agentSynced ? (
                          <select aria-label={`Source ${st.store_name}`} value="agent" disabled
                            title="Agent-synced store -- Source has no effect here; its run always goes through the platform sync relay.">
                            <option value="agent">Agent sync (fixed)</option>
                          </select>
                        ) : (
                          <select aria-label={`Source ${st.store_name}`} value={modeDraft[st.store_name] || 'local'} onChange={(e) => setModeField(st.store_name, e.target.value as OrderMode)}>
                            <option value="local">Local copy</option>
                            {!isWarehouse(st.store_name) && <option value="remote">Remote live</option>}
                            <option value="nexora">Nexora live</option>
                          </select>
                        )}
                      </td>
                    </tr>
                  )
                }),
              ])}
            </tbody>
          </table>
        </div>

        <footer className="lo-modal-foot">
          <span className={error ? 'lo-auto-bad lo-foot-msg' : 'lo-auto-ok lo-foot-msg'}>{error || note}</span>
          <button type="button" className="lo-btn" disabled={Boolean(busy) || dirty || running || !evening.size}
            title={dirty ? 'Save first' : running ? 'Already running' : ''} onClick={runNow}>
            {busy === 'run' ? 'Starting…' : 'Run evening order now'}
          </button>
          <button type="button" className="lo-btn" onClick={onClose}>Close</button>
          <button type="button" className="lo-btn lo-btn-primary" disabled={Boolean(busy) || !dirty} onClick={save}>{busy === 'save' ? 'Saving…' : 'Save'}</button>
        </footer>
      </div>
    </div>
  )
}

// ⚡ Fast: tick = the fast-mover rule for this run (top products by bills get
// F-min / F-max days instead of Min/Max; stock already covering F-min = left
// out of the order). The days are editable while ticked.
function FastControls({ storeName, config, saved, disabled, onChange }: {
  storeName: string; config: StoreSettings; saved: FastRule | undefined; disabled: boolean
  onChange: (patch: Partial<StoreSettings>) => void
}) {
  const rule = saved ?? FAST_DEFAULT
  const savedOn = Boolean(rule.enabled)
  const on = typeof config.fast === 'boolean' ? config.fast : savedOn
  const fields: Array<['fastMin' | 'fastMax', number, string]> = [['fastMin', rule.min_days, 'F-min'], ['fastMax', rule.max_days, 'F-max']]
  return (
    <span className={`lo-fast${typeof config.fast === 'boolean' && config.fast !== savedOn ? ' is-override' : ''}`}
      title={`Top ${rule.top_n} products get F-min / F-max days; products whose stock already covers F-min days are left out of the order.${typeof config.fast === 'boolean' && config.fast !== savedOn ? ` This run only (saved: ${savedOn ? 'on' : 'off'}).` : ' Saved setting.'}`}>
      <input type="checkbox" aria-label={`${storeName} fast-mover rule`} checked={on} disabled={disabled}
        onChange={(e) => onChange({ fast: e.target.checked === savedOn ? undefined : e.target.checked })} />
      {fields.map(([field, savedDays, label], i) => (
        <span key={field} className="lo-fast-pair">
          {i === 1 && <span className="lo-muted">/</span>}
          <input className={`lo-fast-num${config[field] && Number(config[field]) !== savedDays ? ' is-override' : ''}`}
            inputMode="numeric" aria-label={`${storeName} ${label} days`} title={`${label} days`}
            value={config[field] ?? String(savedDays)} disabled={disabled || !on}
            onChange={(e) => onChange({ [field]: e.target.value.replace(/\D/g, '').slice(0, 2) })} />
        </span>
      ))}
    </span>
  )
}

// Top N: how many top-selling products (by bills in 90 days) the fast rule
// covers -- default 100, editable for this run (saved with "Save as default").
function TopNControl({ storeName, config, saved, disabled, onChange }: {
  storeName: string; config: StoreSettings; saved: FastRule | undefined; disabled: boolean
  onChange: (patch: Partial<StoreSettings>) => void
}) {
  const rule = saved ?? FAST_DEFAULT
  const on = typeof config.fast === 'boolean' ? config.fast : Boolean(rule.enabled)
  return (
    <input className={`lo-fast-num lo-top-num${config.fastTop && Number(config.fastTop) !== rule.top_n ? ' is-override' : ''}`}
      inputMode="numeric" aria-label={`${storeName} fast top N products`}
      title={`Top ${rule.top_n} products by bills (saved). Change for this run, or Save as default.`}
      value={config.fastTop ?? String(rule.top_n)} disabled={disabled || !on}
      onChange={(e) => onChange({ fastTop: e.target.value.replace(/D/g, '').slice(0, 4) })} />
  )
}

function OrderMeta({ head }: { head: OrderHeader | undefined }) {
  if (!head || head.order_id == null) return <span className="lo-muted">—</span>
  const today = head.order_datetime ? new Date(head.order_datetime).toDateString() === new Date().toDateString() : false
  const parts = [
    head.min_days != null && head.max_days != null ? `${head.min_days}/${head.max_days} days` : '',
    head.engine ? ENGINE_LABEL[head.engine] : '',
    head.fast_days ? `⚡ ${head.fast_days}` : '',
    head.run_type ?? '',
  ].filter(Boolean)
  return (
    <span className="lo-order-cell">
      #{head.order_no ?? head.order_id}<span className="lo-muted"> · {fmtStamp(head.order_datetime)}</span>
      {today && <span className="lo-chip lo-chip-ok">today</span>}
      {parts.length > 0 && <small className="lo-order-meta">{parts.join(' · ')}</small>}
    </span>
  )
}

export default function LegacyOrderPage() {
  const { user } = useAuth()
  // Restore remains an admin-only action (server-enforced in router.py via
  // require_admin on the restore endpoints); isAdmin below gates only the
  // restore UI, not the ordinary Qty Check warning confirmation.
  const isAdmin = isSuperAdmin(user)
  const [stores, setStores] = useState<LegacyStore[]>([])
  const [settings, setSettings] = useState<Record<string, StoreSettings>>({})
  const [orderDefaults, setOrderDefaults] = useState<OrderDefaults | null>(null)
  const [jobs, setJobs] = useState<Record<string, LegacyJob>>({})
  const [error, setError] = useState<string | null>(null)
  // Pending-supplier-assignment WARNING dialog state (count > 1 of
  // qty_check=1/status=0 products on the current-date order). This is NOT a
  // lock -- Process is never permanently blocked; an admin can confirm
  // Admin Override & Process to continue despite the warning.
  const [confirmFor, setConfirmFor] = useState<{ storeName: string; preview: QtyCheckConfirmation } | null>(null)
  const [confirmBusy, setConfirmBusy] = useState(false)
  // Stale-current-order WARNING dialog (see service.StaleCurrentOrder): the
  // store's latest order was not generated today. Also not a lock -- the
  // operator can Continue (confirmed_stale_order=True) to generate a fresh
  // order anyway, or Cancel and go look at/restore the previous order first.
  const [staleFor, setStaleFor] = useState<{ storeName: string; message: string } | null>(null)
  const [staleBusy, setStaleBusy] = useState(false)
  const [compareStore, setCompareStore] = useState('')
  const [previousOrders, setPreviousOrders] = useState<PreviousOrder[]>([])
  const [selectedOrderId, setSelectedOrderId] = useState('')
  const [suppliers, setSuppliers] = useState<PreviousOrderSupplier[]>([])
  const [selectedSupplier, setSelectedSupplier] = useState('')
  const [reviewProducts, setReviewProducts] = useState<SupplierComparisonProduct[]>([])
  const [reviewLoading, setReviewLoading] = useState(false)
  const [compareBusy, setCompareBusy] = useState(false)
  const [compareMessage, setCompareMessage] = useState('')
  const [restorePreview, setRestorePreview] = useState<RestorableOrderPreview | null>(null)
  const [restoreBusy, setRestoreBusy] = useState(false)
  const [orderSearch, setOrderSearch] = useState('')
  const [settingsOpenFor, setSettingsOpenFor] = useState<string | null>(null)
  const [infoOpenFor, setInfoOpenFor] = useState<string | null>(null)
  // Order engine per store (both kept): legacy SQL or the Procurement rule book.
  const [engines, setEngines] = useState<Record<string, OrderEngine>>({})
  const [fastRules, setFastRules] = useState<Record<string, FastRule>>({})
  const [headers, setHeaders] = useState<Record<string, OrderHeader>>({})
  // Grid (same as MediQ / Stock Client) or the original cards; remembered per browser.
  const [view, setView] = useState<LayoutView>(() => {
    try { return localStorage.getItem(VIEW_KEY) === 'cards' ? 'cards' : 'grid' } catch { return 'grid' }
  })
  const changeView = (next: LayoutView) => {
    setView(next)
    try { localStorage.setItem(VIEW_KEY, next) } catch { /* storage blocked */ }
  }
  const [comparing, setComparing] = useState<string | null>(null)
  const [pushNote, setPushNote] = useState<Record<string, string>>({})
  const [pushAllBusy, setPushAllBusy] = useState(false)
  const [pushAllNote, setPushAllNote] = useState<string | null>(null)
  // Saved per-store Compare mode (owner ruling 2026-11-05).
  const [compareMode, setCompareModeState] = useState<Record<string, CompareMode>>({})
  const [dbHealth, setDbHealth] = useState<LegacyDbHealth | null>(null)
  const [dbBusy, setDbBusy] = useState<'' | 'check' | 'recover' | 'repair'>('')
  const [recovery, setRecovery] = useState<LegacyDbRecovery | null>(null)
  const [automationOpen, setAutomationOpen] = useState(false)
  const [eveningSchedule, setEveningSchedule] = useState<EveningSchedule | null>(null)
  const pollers = useRef(new Map<string, number>())

  const loadStores = useCallback(() =>
    Promise.all([legacyOrderService.listStores(), legacyOrderService.defaults()])
      .then(([storeList, defaults]) => {
        setStores(storeList)
        setOrderDefaults(defaults)
        setSettings(Object.fromEntries(storeList.map((store) => [
          store.store_name, defaultSettings(defaults, store.store_name),
        ])))
        setCompareStore((current) => current || (storeList[0]?.store_name ?? ''))
        void Promise.all(storeList.map((store) => legacyOrderService.getOrderEngine(store.store_name)
          .then((r) => [store.store_name, r.engine, (r.compare_mode ?? (r.compare_today_previous ? 'TODAY' : 'NONE')) as CompareMode, r.order_defaults] as const)
          .catch(() => [store.store_name, 'RULEBOOK' as OrderEngine, 'NONE' as CompareMode, null] as const)))
          .then((rows) => {
            setEngines(Object.fromEntries(rows.map(([name, engine]) => [name, engine])))
            setCompareModeState(Object.fromEntries(rows.map(([name, , mode]) => [name, mode])))
            // The store's saved Min / Max / Recency ("Save as default"), not the
            // HO-wide 13/18 (owner 2026-12-17: the saved days did not load).
            setSettings((cur) => {
              const next = { ...cur }
              for (const [name, , , saved] of rows) {
                if (!saved || !next[name]) continue
                next[name] = {
                  ...next[name],
                  minDays: saved.min_days ?? next[name].minDays,
                  maxDays: saved.max_days ?? next[name].maxDays,
                  recencyDays: saved.recency_days ?? next[name].recencyDays,
                }
              }
              return next
            })
          })
        void Promise.all(storeList.map((store) => legacyOrderService.getFastRule(store.store_name)
          .then((r) => [store.store_name, r] as const).catch(() => [store.store_name, FAST_DEFAULT] as const)))
          .then((rows) => setFastRules(Object.fromEntries(rows)))
        void Promise.all(storeList.map((store) => legacyOrderService.orderHeader(store.store_name)
          .then((r) => [store.store_name, r] as const).catch(() => null)))
          .then((rows) => setHeaders(Object.fromEntries(rows.filter((r): r is readonly [string, OrderHeader] => r !== null))))
      }), [])

  const changeEngine = (storeName: string, engine: OrderEngine) => {
    legacyOrderService.setOrderEngine(storeName, engine)
      .then((r) => { setEngines((cur) => ({ ...cur, [storeName]: r.engine })); setError(null) })
      .catch((e: Error) => setError(e.message))
  }

  const changeCompareMode = (storeName: string, mode: CompareMode) => {
    setCompareModeState((cur) => ({ ...cur, [storeName]: mode }))
    legacyOrderService.setCompareMode(storeName, mode)
      .then((r) => { setCompareModeState((cur) => ({ ...cur, [storeName]: r.compare_mode })); setError(null) })
      .catch((e: Error) => setError(e.message))
  }

  const pushToRemote = (storeName: string) => {
    setPushNote((cur) => ({ ...cur, [storeName]: 'Pushing…' }))
    legacyOrderService.pushToRemoteOrderNmc(storeName)
      .then((r) => {
        const minutes = Math.max(1, Math.round(Math.max(0, ...r.pushed.map((p) => p.interval_seconds)) / 60))
        setPushNote((cur) => ({
          ...cur,
          [storeName]: r.pushed.length
            ? `Queued for ${r.pushed.length} remote OrderNMC — arrives within ~${minutes} min`
            : 'No remote OrderNMC carries this store',
        }))
      })
      .catch((e: Error) => { setPushNote((cur) => ({ ...cur, [storeName]: '' })); setError(e.message) })
  }

  const downloadEngineCompare = (storeName: string) => {
    setComparing(storeName)
    legacyOrderService.compareEnginesXlsx(storeName, (settings[storeName] ?? defaultSettings(orderDefaults, storeName)).recencyDays)
      .then((blob) => {
        const url = URL.createObjectURL(blob)
        const a = document.createElement('a')
        a.href = url
        a.download = `${storeName}_Legacy_vs_RuleBook.xlsx`
        a.click()
        URL.revokeObjectURL(url)
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setComparing(null))
  }

  // Read DB state without changing it. On success (DB healthy) reload the stores
  // and clear the outage banner; on failure surface it so the recovery card shows.
  const checkHealth = useCallback((silent = false): Promise<LegacyDbHealth | null> => {
    if (!silent) setDbBusy('check')
    return legacyOrderService.dbHealth()
      .then((health) => {
        setDbHealth(health)
        if (health.online) {
          setError(null)
          void loadStores()
        }
        return health
      })
      .catch((e: Error) => { if (!silent) setError(e.message); return null })
      .finally(() => { if (!silent) setDbBusy('') })
  }, [loadStores])

  useEffect(() => {
    loadStores().catch((e: Error) => {
      setError(e.message)
      void checkHealth(true)
    })
  }, [loadStores, checkHealth])

  useEffect(() => {
    legacyOrderService.eveningSchedule().then(setEveningSchedule).catch(() => {})
  }, [])

  const runRecovery = (mode: 'recover' | 'repair') => {
    if (mode === 'repair' && !window.confirm(
      'Emergency Repair runs DBCC CHECKDB with REPAIR_ALLOW_DATA_LOSS. It can permanently '
      + 'delete corrupt rows/pages to bring the database back online. This is a last resort — continue?',
    )) return
    setDbBusy(mode)
    setRecovery(null)
    setError(null)
    const call = mode === 'repair'
      ? legacyOrderService.dbEmergencyRepair()
      : legacyOrderService.dbRecover()
    call
      .then((result) => {
        setRecovery(result)
        return checkHealth(true)
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setDbBusy(''))
  }

  const updateJob = useCallback((job: LegacyJob) => {
    setJobs((current) => ({ ...current, [job.job_id]: job }))
    if (job.status !== 'running') {
      const poller = pollers.current.get(job.job_id)
      if (poller) window.clearInterval(poller)
      pollers.current.delete(job.job_id)
    }
  }, [])

  const watch = useCallback((jobId: string) => {
    // Jobs live in the backend's memory: a 404 means the server restarted
    // mid-run and the task is gone. Other errors (server briefly down while
    // restarting) keep polling for a while instead of freezing the card.
    let failures = 0
    const lose = (message: string) => {
      setJobs((current) => {
        const job = current[jobId]
        return job ? { ...current, [jobId]: { ...job, status: 'failed', message, error: message } } : current
      })
      const poller = pollers.current.get(jobId)
      if (poller) window.clearInterval(poller)
      pollers.current.delete(jobId)
      setError(message)
    }
    const poll = () => legacyOrderService.getJob(jobId).then((job) => { failures = 0; updateJob(job) }).catch((e: Error) => {
      if (e instanceof ApiError && e.status === 404) {
        lose('The server restarted while this task was running, so the task was lost. Run it again.')
      } else if (++failures * POLL_MS >= 120_000) {
        lose(`Lost contact with the server: ${e.message}`)
      }
    })
    void poll()
    pollers.current.set(jobId, window.setInterval(poll, POLL_MS))
  }, [updateJob])

  useEffect(() => () => {
    pollers.current.forEach((poller) => window.clearInterval(poller))
    pollers.current.clear()
  }, [])

  // Follow EVERY job on HO, not only the ones this tab started: an Order
  // Process started from MediQ (or another browser) shows up here with its
  // live log. Fast while anything runs, slow when idle, paused when hidden.
  useEffect(() => {
    let timer: number | undefined
    let stopped = false
    const ctrl = new AbortController()
    const tick = async () => {
      let busy = false
      try {
        const list = await legacyOrderService.listJobs(40, ctrl.signal)
        if (stopped) return
        busy = list.some((job) => job.status === 'running')
        setJobs((current) => {
          const next = { ...current }
          for (const job of list) next[job.job_id] = job
          return next
        })
      } catch { /* transient: the next tick retries */ }
      if (!stopped && !document.hidden) timer = window.setTimeout(() => { void tick() }, busy ? 3000 : 10000)
    }
    const onVisible = () => { if (!document.hidden) { window.clearTimeout(timer); void tick() } }
    void tick()
    document.addEventListener('visibilitychange', onVisible)
    return () => {
      stopped = true
      ctrl.abort()
      window.clearTimeout(timer)
      document.removeEventListener('visibilitychange', onVisible)
    }
  }, [])

  const start = (run: () => Promise<{ job_id: string }>) => {
    setError(null)
    run().then(({ job_id }) => watch(job_id)).catch((e: Error) => setError(e.message))
  }

  // Push the tenant's warehouse stock (e.g. SHP for SMS, NMW for Nathan --
  // resolved server-side) into every other active store's SupplierStock in
  // one click, instead of opening each store's settings and clicking "Stock
  // update only" one at a time. Reports a storewise before -> after record
  // count once every push job finishes (before_count comes back with the
  // start response; after_count is read back from the same count endpoint
  // once that store's job is no longer running).
  const pushStockToAllStores = () => {
    setError(null)
    setPushAllBusy(true)
    legacyOrderService.startStockUpdateAll()
      .then((result) => {
        result.started.forEach((s) => watch(s.job_id))
        const headerParts = [`Pushing ${result.source_store}'s stock to ${result.started.length} store(s)…`]
        if (result.skipped.length > 0) {
          headerParts.push(`Skipped ${result.skipped.length}: ${result.skipped.map((s) => `${s.store_name} (${s.reason})`).join('; ')}`)
        }
        setPushAllNote(headerParts.join(' '))
        if (result.started.length === 0) return

        const pollAfterCounts = () => {
          Promise.all(result.started.map((s) => legacyOrderService.getJob(s.job_id)))
            .then((statuses) => {
              if (statuses.some((j) => j.status === 'running')) {
                window.setTimeout(pollAfterCounts, POLL_MS)
                return
              }
              finishAfterCounts()
            })
            .catch(() => window.setTimeout(pollAfterCounts, POLL_MS))
        }

        const finishAfterCounts = () => {
          Promise.all(
            result.started.map((s) =>
              s.supplier_code
                ? legacyOrderService.supplierStockCount(s.store_name, s.supplier_code).then((r) => ({ ...s, after_count: r.count })).catch(() => ({ ...s, after_count: null }))
                : Promise.resolve({ ...s, after_count: null }),
            ),
          ).then((rows) => {
            const lines = rows.map((r) => `${r.store_name}: ${r.before_count ?? '?'} -> ${r.after_count ?? '?'}`)
            const parts = [`Pushed ${result.source_store}'s stock to ${result.started.length} store(s). ${lines.join(', ')}.`]
            if (result.skipped.length > 0) {
              parts.push(`Skipped ${result.skipped.length}: ${result.skipped.map((s) => `${s.store_name} (${s.reason})`).join('; ')}`)
            }
            setPushAllNote(parts.join(' '))
          })
        }
        window.setTimeout(pollAfterCounts, POLL_MS)
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setPushAllBusy(false))
  }

  // Process is gated server-side (service.start_order_process) by a
  // pending-supplier-assignment WARNING (409) when more than one qty_check=
  // 1/status=0 product exists on the current-date order -- re-validated on
  // every attempt, never a locally-cached guess. This is NOT a lock: a
  // cancelled dialog simply doesn't process yet; nothing blocks a later
  // attempt once the count drops, or the user confirms via Order & Process.
  //
  // Agent-synced stores (no server_name/database on file -- e.g. NMV) skip
  // BOTH warnings server-side (owner-simplified 2026-10-23: no gates for an
  // internet-connected store, just sync platform -> OrderNMC -> generate).
  // Pre-empt the client-side preview call too, so the picker never shows a
  // dialog the server will no longer honor.
  const startProcess = (storeName: string) => {
    const config = settings[storeName] ?? defaultSettings(orderDefaults, storeName)
    setError(null)
    const storeInfo = stores.find((s) => s.store_name === storeName)
    const agentSynced = storeInfo ? !storeInfo.server_name && !storeInfo.database : false
    if (agentSynced) {
      runProcess(storeName, config)
      return
    }
    legacyOrderService.qtyCheckConfirmation(storeName)
      .then((preview) => {
        if (preview.count > 1) {
          setConfirmFor({ storeName, preview })
          setCompareStore(storeName)
          return
        }
        runProcess(storeName, config)
      })
      .catch((e: Error) => setError(e.message))
  }

  // service.StaleCurrentOrder is the only 409 that reaches runProcess
  // directly (the pending-supplier-assignment 409 is pre-empted by
  // startProcess's qtyCheckConfirmation preview above, before this ever
  // runs) -- so any 409 here is the stale-order warning.
  const runProcess = (
    storeName: string,
    config: StoreSettings,
    confirm?: { orderId: number; count: number },
    confirmStaleOrder = false,
  ) => {
    setError(null)
    legacyOrderService.startOrderProcess(
      storeName, config.minDays, config.maxDays, config.mode, confirm, confirmStaleOrder, config.recencyDays,
      undefined, compareMode[storeName],
      {
        engine: config.engine || null,
        fastRule: typeof config.fast === 'boolean' ? config.fast : null,
        fastMinDays: positiveIntOrNull(config.fastMin ?? ''),
        fastMaxDays: positiveIntOrNull(config.fastMax ?? ''),
        fastTopN: positiveIntOrNull(config.fastTop ?? ''),
        notifyGroup: config.notify !== false,
      },
    )
      .then(({ job_id }) => watch(job_id))
      .catch((e: Error) => {
        // Not every 409 is the stale-order warning: re-showing the stale
        // dialog for these made "Continue & Process" loop on a warning.
        if (e instanceof ApiError && e.status === 409 && /already running/i.test(e.message)) {
          setError(e.message)
          return
        }
        if (e instanceof ApiError && e.status === 409 && /pending supplier assignment/i.test(e.message)) {
          legacyOrderService.qtyCheckConfirmation(storeName)
            .then((preview) => { setConfirmFor({ storeName, preview }); setCompareStore(storeName) })
            .catch((err: Error) => setError(err.message))
          return
        }
        if (e instanceof ApiError && e.status === 409) {
          setStaleFor({ storeName, message: e.message })
          setCompareStore(storeName)
          return
        }
        setError(e.message)
      })
  }

  // Continue: re-submit with the stale-order warning acknowledged. Cancel
  // (dialog's own Cancel button) just closes it -- nothing is processed,
  // matching the existing pending-supplier-assignment dialog's semantics.
  const confirmStaleAndProcess = () => {
    if (!staleFor) return
    const { storeName } = staleFor
    const config = settings[storeName] ?? defaultSettings(orderDefaults, storeName)
    setStaleBusy(true)
    setStaleFor(null)
    runProcess(storeName, config, undefined, true)
    setStaleBusy(false)
  }

  // Order & Process: re-fetches the preview immediately before submitting
  // (requirement: "revalidate the store, current OrderId, count and
  // processing state immediately before starting") so a dialog left open
  // while the order changed underneath it cannot push through a stale
  // count -- if the live count no longer matches what was shown, the
  // dialog is replaced with the fresh preview instead of processing,
  // requiring the user to look again and reconfirm.
  const confirmAndProcess = () => {
    if (!confirmFor) return
    const { storeName, preview } = confirmFor
    const config = settings[storeName] ?? defaultSettings(orderDefaults, storeName)
    setConfirmBusy(true)
    setError(null)
    legacyOrderService.qtyCheckConfirmation(storeName)
      .then((fresh) => {
        if (fresh.order_id == null || fresh.count <= 1) {
          // No longer pending -- just process normally, nothing to confirm.
          setConfirmFor(null)
          runProcess(storeName, config)
          return
        }
        if (fresh.order_id !== preview.order_id || fresh.count !== preview.count) {
          // State changed since the dialog opened -- show the fresh
          // numbers and require the user to look again before confirming.
          setConfirmFor({ storeName, preview: fresh })
          return
        }
        setConfirmFor(null)
        runProcess(storeName, config, { orderId: fresh.order_id, count: fresh.count })
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setConfirmBusy(false))
  }

  const runningFor = useCallback((storeName: string) =>
    Object.values(jobs).find((job) => job.store_name === storeName && job.status === 'running'), [jobs])

  const patchSettings = (storeName: string, patch: Partial<StoreSettings>) => {
    setSettings((current) => ({
      ...current,
      [storeName]: { ...current[storeName], ...patch },
    }))
  }


  useEffect(() => {
    if (!compareStore) return
    setPreviousOrders([])
    setSelectedOrderId('')
    setCompareMessage('')
    legacyOrderService.previousOrders(compareStore)
      .then((orders) => {
        setPreviousOrders(orders)
        if (orders.length) setSelectedOrderId(String(orders[0].order_id))
      })
      .catch((e: Error) => setError(e.message))
  }, [compareStore])

  useEffect(() => {
    if (!compareStore || !selectedOrderId) {
      setSuppliers([])
      setSelectedSupplier('')
      setReviewProducts([])
      return
    }
    legacyOrderService.previousOrderSuppliers(compareStore, Number(selectedOrderId))
      .then((rows) => {
        setSuppliers(rows)
        setSelectedSupplier('')
        setReviewProducts([])
      })
      .catch((e: Error) => setError(e.message))
  }, [compareStore, selectedOrderId])

  const compare = () => {
    if (!compareStore || !selectedOrderId) return
    setCompareBusy(true)
    setCompareMessage('')
    legacyOrderService.comparePreviousOrder(compareStore, Number(selectedOrderId))
      .then((result) => setCompareMessage(
        `Compared order ${result.order_id}. ${result.affected_rows} row updates applied.`,
      ))
      .catch((e: Error) => setError(e.message))
      .finally(() => setCompareBusy(false))
  }

  const compareSupplier = (supplierCode: string) => {
    if (!compareStore || !selectedOrderId) return
    setCompareBusy(true)
    setCompareMessage('')
    legacyOrderService.comparePreviousOrderSupplier(
      compareStore, Number(selectedOrderId), supplierCode,
    )
      .then((result) => setCompareMessage(
        `Compared supplier ${result.supplier_code}. ${result.affected_rows} row updates applied.`,
      ))
      .catch((e: Error) => setError(e.message))
      .finally(() => setCompareBusy(false))
  }

  const openRestorePreview = () => {
    if (!compareStore || !selectedOrderId) return
    setError(null)
    setRestorePreview(null)
    legacyOrderService.restorableOrderPreview(compareStore, Number(selectedOrderId))
      .then(setRestorePreview)
      .catch((e: Error) => setError(e.message))
  }

  const confirmRestore = () => {
    if (!restorePreview) return
    setRestoreBusy(true)
    legacyOrderService.restoreBackupOrder(restorePreview.store_name, restorePreview.order_id)
      .then((result) => {
        setCompareMessage(
          `Restored order #${result.source_order_id}. ${result.restored_count} row(s) restored.`,
        )
        setRestorePreview(null)
      })
      .catch((e: Error) => setError(e.message))
      .finally(() => setRestoreBusy(false))
  }

  const reviewSupplier = (supplierCode: string) => {
    setSelectedSupplier(supplierCode)
    setReviewProducts([])
    setReviewLoading(true)
    legacyOrderService.previousOrderSupplierProducts(
      compareStore, Number(selectedOrderId), supplierCode,
    )
      .then(setReviewProducts)
      .catch((e: Error) => setError(e.message))
      .finally(() => setReviewLoading(false))
  }

  // Picker label: display name, plus the tenant when two stores share it (.32: SMA).
  const storeLabel = (store: LegacyStore) => {
    const name = store.display_name || store.store_name
    const shared = stores.some((s) => s !== store && (s.display_name || s.store_name) === name)
    return shared && store.tenant_name ? `${name} · ${store.tenant_name}` : name
  }

  // Store cards grouped per tenant (multi-tenant HOs such as .32: Success + SMS).
  const finishedKey = Object.values(jobs).filter((j) => j.status !== 'running').map((j) => j.job_id).sort().join(',')
  useEffect(() => {
    if (!stores.length) return
    void Promise.all(stores.map((store) => legacyOrderService.orderHeader(store.store_name)
      .then((r) => [store.store_name, r] as const).catch(() => null)))
      .then((rows) => setHeaders(Object.fromEntries(rows.filter((r): r is readonly [string, OrderHeader] => r !== null))))
  }, [finishedKey, stores])

  // Saves this row's Min/Max/Recency and fast F-min / F-max as the store's default.
  const saveRowDefaults = (storeName: string) => {
    const config = settings[storeName] ?? defaultSettings(orderDefaults, storeName)
    const now = fastRules[storeName] ?? FAST_DEFAULT
    const fast = {
      ...now,
      min_days: positiveIntOrNull(config.fastMin ?? '') ?? now.min_days,
      max_days: positiveIntOrNull(config.fastMax ?? '') ?? now.max_days,
      top_n: positiveIntOrNull(config.fastTop ?? '') ?? now.top_n,
    }
    Promise.all([
      legacyOrderService.setOrderDefaults(storeName, { min_days: config.minDays, max_days: config.maxDays, recency_days: config.recencyDays }),
      fast.min_days !== now.min_days || fast.max_days !== now.max_days || fast.top_n !== now.top_n ? legacyOrderService.setFastRule(storeName, fast) : Promise.resolve(now),
    ])
      .then(([, savedFast]) => {
        setFastRules((cur) => ({ ...cur, [storeName]: savedFast }))
        patchSettings(storeName, { fastMin: undefined, fastMax: undefined, fastTop: undefined })
        setError(null)
      })
      .catch((e: Error) => setError(e.message))
  }

  const storeGroups = useMemo(() => {
    const groups = new Map<string, { key: string; name: string; stores: LegacyStore[] }>()
    for (const store of stores) {
      const key = store.tenant_id || 'none'
      if (!groups.has(key)) groups.set(key, { key, name: store.tenant_name || 'Other', stores: [] })
      groups.get(key)!.stores.push(store)
    }
    return [...groups.values()].sort((a, b) => a.name.localeCompare(b.name))
  }, [stores])

  const sortedJobs = useMemo(() => Object.values(jobs).sort(
    (a, b) => new Date(b.started_at).getTime() - new Date(a.started_at).getTime(),
  ), [jobs])

  const filteredOrders = useMemo(() => {
    const term = orderSearch.trim().toLowerCase()
    if (!term) return previousOrders
    return previousOrders.filter((order) => String(order.order_id).includes(term))
  }, [previousOrders, orderSearch])

  const healthyCount = stores.filter((store) => (store.last_sync_status ?? '').toLowerCase() === 'success').length
  const failedCount = stores.filter((store) => (store.last_sync_status ?? '').toLowerCase() === 'failed').length
  const runningCount = sortedJobs.filter((job) => job.status === 'running').length
  const lastGlobalSync = stores.reduce<string | null>((latest, store) => {
    if (!store.last_sync_time) return latest
    if (!latest || new Date(store.last_sync_time) > new Date(latest)) return store.last_sync_time
    return latest
  }, null)

  const infoStore = infoOpenFor ? stores.find((store) => store.store_name === infoOpenFor) : undefined
  const infoJob = infoOpenFor ? runningFor(infoOpenFor) ?? sortedJobs.find((job) => job.store_name === infoOpenFor) : undefined

  return (
    <div className="legacy-order">
      <header className="lo-header">
        <div>
          <h1>Legacy Order Console</h1>
          <div className="lo-kpis">
            <span>{stores.length} Stores</span>
            <span className="lo-kpi-ok"><span className="lo-dot lo-dot-ok" />{healthyCount} Healthy</span>
            <span className="lo-kpi-fail"><span className="lo-dot lo-dot-fail" />{failedCount} Failed</span>
            <span className="lo-kpi-run"><span className="lo-dot lo-dot-run" />{runningCount} Running</span>
            <span className="lo-kpi-sync">Last sync {fmtDateTime(lastGlobalSync)}</span>
          </div>
        </div>
        <div className="lo-actions">
          <button
            type="button"
            className="lo-btn"
            disabled={pushAllBusy}
            title="Push the warehouse's current stock into every other active store's supplier feed (e.g. SHP -> SMA/SMF/SMG)."
            onClick={pushStockToAllStores}
          >
            <i className="bi bi-cloud-arrow-up-fill" /> {pushAllBusy ? 'Pushing…' : 'Push Warehouse Stock to All Stores'}
          </button>
          <Link to="/legacy-order/workspace" className="lo-btn lo-btn-primary"><i className="bi bi-grid-3x3-gap" /> Order Workspace</Link>
          <button type="button" className="lo-btn" onClick={() => setAutomationOpen(true)}>
            <i className="bi bi-gear-wide-connected" /> Settings{eveningSchedule ? ` · evening ${eveningSchedule.enabled ? (eveningSchedule.running ? 'running' : fmtNextRun(eveningSchedule.next_run)) : 'off'}` : ''}
          </button>
          <span className="lo-badge">Legacy DB</span>
        </div>
      </header>

      {automationOpen && (
        <OrderAutomationSettings
          groups={storeGroups}
          compareToday={compareMode}
          isWarehouse={(name) => (orderDefaults?.warehouse_stores ?? []).includes(name.toUpperCase())}
          minDefault={(name) => settings[name]?.minDays ?? defaultSettings(orderDefaults, name).minDays}
          maxDefault={(name) => settings[name]?.maxDays ?? defaultSettings(orderDefaults, name).maxDays}
          recencyDefault={(name) => settings[name]?.recencyDays ?? defaultSettings(orderDefaults, name).recencyDays}
          onClose={() => setAutomationOpen(false)}
          onSaved={(compare, sch) => { setCompareModeState(compare); setEveningSchedule(sch) }}
        />
      )}

      {pushAllNote && <div className="lo-banner-info" role="status">{pushAllNote}<button type="button" onClick={() => setPushAllNote(null)} aria-label="Dismiss">×</button></div>}
      {error && <div className="lo-error" role="alert">{error}<button type="button" onClick={() => setError(null)} aria-label="Dismiss">×</button></div>}

      {((dbHealth && !dbHealth.online) || recovery) && (
        <section className={`lo-db-recovery${dbHealth?.online ? ' is-online' : ''}`} role="region" aria-label="Legacy database recovery">
          <div className="lo-db-recovery-head">
            <div>
              {dbHealth?.online
                ? <strong><i className="bi bi-database-check" /> Legacy database is back online ({dbHealth.state} / {dbHealth.access})</strong>
                : <strong><i className="bi bi-database-exclamation" /> Legacy database {dbHealth?.state ? `is ${dbHealth.state}` : 'unavailable'}{dbHealth?.access ? ` / ${dbHealth.access}` : ''}</strong>}
              <p className="lo-note">{dbHealth?.message}</p>
            </div>
            <div className="lo-db-recovery-actions">
              <button type="button" className="lo-btn" disabled={Boolean(dbBusy)} onClick={() => { if (dbHealth?.online) setRecovery(null); void checkHealth() }}>
                <i className="bi bi-arrow-repeat" /> {dbBusy === 'check' ? 'Checking…' : dbHealth?.online ? 'Dismiss' : 'Recheck'}
              </button>
              {!dbHealth?.online && (
                <button type="button" className="lo-btn lo-btn-primary" disabled={Boolean(dbBusy)} title="Non-destructive: flips single-user back to multi-user or restarts crash recovery. Never loses data." onClick={() => runRecovery('recover')}>
                  <i className="bi bi-bandaid" /> {dbBusy === 'recover' ? 'Recovering…' : 'Auto Recover'}
                </button>
              )}
              {!dbHealth?.online && (
                <button type="button" className="lo-btn lo-btn-danger" disabled={Boolean(dbBusy)} title="Last resort: EMERGENCY + DBCC CHECKDB REPAIR_ALLOW_DATA_LOSS. Can permanently lose data." onClick={() => runRecovery('repair')}>
                  <i className="bi bi-exclamation-octagon" /> {dbBusy === 'repair' ? 'Repairing…' : 'Emergency Repair'}
                </button>
              )}
            </div>
          </div>
          {recovery && (
            <div className={`lo-db-recovery-result ${recovery.ok ? 'is-ok' : 'is-fail'}`}>
              <p><i className={`bi ${recovery.ok ? 'bi-check-circle' : 'bi-exclamation-triangle'}`} /> {recovery.message}</p>
              {recovery.steps.length > 0 && (
                <ol className="lo-db-steps">
                  {recovery.steps.map((step, index) => (
                    <li key={`${step.action}-${index}`} className={step.ok ? 'is-ok' : 'is-fail'}>
                      <i className={`bi ${step.ok ? 'bi-check-lg' : 'bi-x-lg'}`} />
                      <span>{step.action}</span>
                      {step.detail && <small>{step.detail}</small>}
                    </li>
                  ))}
                </ol>
              )}
            </div>
          )}
        </section>
      )}

      <section className="lo-card">
        <div className="lo-section-title">
          <div><h2>Store operations</h2><p className="lo-note">Process runs Sync → Order → Stock automatically. Defaults: Rule book, 13 min days / 18 max days, fast movers 8/10.</p></div>
          <div className="lo-view-toggle" role="tablist" aria-label="Layout">
            <button type="button" role="tab" aria-selected={view === 'grid'} className={`lo-btn${view === 'grid' ? ' lo-btn-primary' : ''}`} onClick={() => changeView('grid')}><i className="bi bi-table" /> Grid</button>
            <button type="button" role="tab" aria-selected={view === 'cards'} className={`lo-btn${view === 'cards' ? ' lo-btn-primary' : ''}`} onClick={() => changeView('cards')}><i className="bi bi-grid-3x2-gap" /> Cards</button>
          </div>
        </div>
        {view === 'grid' && stores.length > 0 && (
          <div className="lo-grid-wrap">
            <table className="lo-grid">
              <thead>
                <tr>
                  <th className="lo-left">Store</th><th>Type</th><th>Engine</th><th>Source</th>
                  <th>Min</th><th>Max</th><th>Recency</th>
                  <th title="Fast-mover rule for this run: top products by bills get F-min / F-max days (default 8/10) instead of Min/Max; products whose stock already covers F-min days are left out of the order. An HO order (Min days over 25) never uses it.">⚡ Fast (F-min / F-max)</th>
                  <th title="How many top-selling products (by bills in 90 days) the fast rule covers. Default 100; change it for this run, or Save as default.">Top N</th>
                  <th className="lo-left">Current order</th><th>Compare mode</th><th className="lo-left">Status</th><th />
                </tr>
              </thead>
              <tbody>
                {storeGroups.map((group) => [
                  storeGroups.length > 1 && (
                    <tr key={`g-${group.key}`} className="lo-grid-group"><td colSpan={13}>{group.name} <span className="lo-muted">· {group.stores.length} store{group.stores.length === 1 ? '' : 's'}</span></td></tr>
                  ),
                  ...group.stores.map((store) => {
                    const name = store.store_name
                    const config = settings[name] ?? defaultSettings(orderDefaults, name)
                    const running = runningFor(name)
                    const agentSynced = !store.server_name && !store.database
                    const warehouse = orderDefaults?.warehouse_stores?.includes(name.toUpperCase()) ?? false
                    const invalid = config.minDays <= 0 || config.maxDays <= 0 || config.minDays > config.maxDays || config.recencyDays <= 0
                    const lastJob = sortedJobs.find((job) => job.store_name === name && job.status !== 'running')
                    const busy = Boolean(running)
                    const fast = fastRules[name] ?? FAST_DEFAULT
                    const edited = Boolean(config.fastMin && Number(config.fastMin) !== fast.min_days) || Boolean(config.fastMax && Number(config.fastMax) !== fast.max_days)
                    const num = (field: 'minDays' | 'maxDays' | 'recencyDays') => (
                      <input className="lo-grid-num" inputMode="numeric" aria-label={`${name} ${field}`} value={config[field]} disabled={busy}
                        onChange={(e) => patchSettings(name, { [field]: Number(e.target.value.replace(/\D/g, '')) })} />
                    )
                    return (
                      <tr key={name} className={running ? 'is-running' : ''}>
                        <td className="lo-left"><strong>{store.display_name || name}</strong></td>
                        <td>{warehouse ? <span className="lo-chip lo-chip-wh">Warehouse</span> : agentSynced ? <span className="lo-chip lo-chip-agent">Agent</span> : <span className="lo-chip">LAN</span>}</td>
                        <td>
                          <select aria-label={`${name} engine`} value={config.engine ?? ''} disabled={busy}
                            onChange={(e) => patchSettings(name, { engine: e.target.value as OrderEngine | '' })}>
                            <option value="">{`Saved · ${ENGINE_LABEL[engines[name] ?? 'RULEBOOK']}`}</option>
                            <option value="LEGACY">Legacy</option>
                            <option value="RULEBOOK">Rule book</option>
                          </select>
                        </td>
                        <td>
                          {agentSynced ? (
                            <select aria-label={`${name} order source`} value="agent" disabled><option value="agent">Agent sync (fixed)</option></select>
                          ) : (
                            <select aria-label={`${name} order source`} value={config.mode} disabled={busy} onChange={(e) => patchSettings(name, { mode: e.target.value as OrderMode })}>
                              <option value="local">Local copy</option>{!warehouse && <option value="remote">Remote live</option>}<option value="nexora">Nexora live</option>
                            </select>
                          )}
                        </td>
                        <td>{num('minDays')}</td><td>{num('maxDays')}</td><td>{num('recencyDays')}</td>
                        <td>{warehouse ? <span className="lo-muted" title="Warehouses keep their own cover days">—</span> : (
                          <FastControls storeName={name} config={config} saved={fastRules[name]} disabled={busy} onChange={(patch) => patchSettings(name, patch)} />
                        )}</td>
                        <td>{warehouse ? <span className="lo-muted">—</span> : (
                          <TopNControl storeName={name} config={config} saved={fastRules[name]} disabled={busy} onChange={(patch) => patchSettings(name, patch)} />
                        )}</td>
                        <td className="lo-left"><OrderMeta head={headers[name]} /></td>
                        <td>
                          <select aria-label={`${name} compare mode`} value={compareMode[name] ?? 'NONE'} disabled={busy}
                            onChange={(e) => changeCompareMode(name, e.target.value as CompareMode)}>
                            {COMPARE_MODES.map((m) => <option key={m} value={m}>{COMPARE_MODE_LABEL[m]}</option>)}
                          </select>
                        </td>
                        <td className="lo-left lo-grid-status">
                          {running ? <small>{running.message}</small>
                            : lastJob ? <span className={`lo-chip lo-chip-${lastJob.status}`} title={lastJob.message ?? ''}>{lastJob.status}{lastJob.finished_at ? ` · ${fmtStamp(lastJob.finished_at)}` : ''}</span>
                              : <span className="lo-muted">—</span>}
                        </td>
                        <td className="lo-grid-actions">
                          <label className="lo-inline" title="Send the order summary image to the store's WhatsApp group when this run finishes. Untick for an HO / warehouse order.">
                            <input type="checkbox" checked={config.notify !== false} disabled={busy} onChange={(e) => patchSettings(name, { notify: e.target.checked })} /> Group image
                          </label>
                          <button type="button" className="lo-btn lo-btn-primary" disabled={busy || invalid} onClick={() => startProcess(name)}>{busy ? 'Processing…' : 'Generate'}</button>
                          {edited && <button type="button" className="lo-btn" title="Save this row's Min/Max/Recency and F-min/F-max as the store's default" onClick={() => saveRowDefaults(name)}>Save default</button>}
                        </td>
                      </tr>
                    )
                  }),
                ])}
              </tbody>
            </table>
          </div>
        )}
        {view === 'cards' && storeGroups.map((group) => (
        <div className="lo-tenant-group" key={group.key}>
          {storeGroups.length > 1 && (
            <h3 className="lo-tenant-title">{group.name}<span>{group.stores.length} store{group.stores.length === 1 ? '' : 's'}</span></h3>
          )}
        <div className="lo-store-cards">
          {group.stores.map((store) => {
            const config = settings[store.store_name] ?? defaultSettings(orderDefaults, store.store_name)
            const warehouseSource = orderDefaults?.warehouse_source
            const running = runningFor(store.store_name)
            const invalid = config.minDays <= 0 || config.maxDays <= 0 || config.minDays > config.maxDays || config.recencyDays <= 0
            const failed = (store.last_sync_status ?? '').toLowerCase() === 'failed'
            const dotClass = running ? 'lo-dot-run' : failed ? 'lo-dot-fail' : 'lo-dot-ok'
            const lastJob = sortedJobs.find((job) => job.store_name === store.store_name && job.status !== 'running')
            const cardState = running ? 'running' : lastJob?.status === 'failed' ? 'failed' : lastJob?.status === 'completed' ? 'completed' : 'idle'
            // Agent-synced stores (no server_name/database on file -- e.g. NMV)
            // are forced through service.start_order_process's agent_synced
            // branch regardless of mode (see backend/modules/legacy_order/
            // service.py) -- the Source choice has no effect for them, so it
            // must not be offered as a live, editable control (owner-flagged
            // 2026-11-24: showing Local/Remote/Nexora here was misleading --
            // nothing the user picked actually changed server behaviour).
            const agentSynced = !store.server_name && !store.database
            return (
              <article className="lo-op-card" key={store.store_name} data-state={cardState}>
                <div className="lo-op-head">
                  <span className={`lo-dot ${dotClass}`} />
                  <strong>{store.display_name || store.store_name}</strong>
                  {engines[store.store_name] === 'RULEBOOK' && <span className="lo-chip lo-chip-ok" title="Order Process uses the Procurement rule book">Rule book</span>}
                  {compareMode[store.store_name] && compareMode[store.store_name] !== 'NONE' && <span className="lo-chip" title="Compare mode used by Order Process">{COMPARE_MODE_LABEL[compareMode[store.store_name]]}</span>}
                  {lastJob?.warning && (
                    <i className="bi bi-exclamation-triangle-fill lo-stale-warn" title={lastJob.warning} aria-label="Stale sale bill warning" />
                  )}
                  <span className="lo-op-icons">
                    <button type="button" className="lo-icon-btn" title="Processing settings" aria-label={`${store.store_name} settings`} onClick={() => setSettingsOpenFor(settingsOpenFor === store.store_name ? null : store.store_name)}><i className="bi bi-gear" /></button>
                    <button type="button" className="lo-icon-btn" title="Store information" aria-label={`${store.store_name} info`} onClick={() => setInfoOpenFor(store.store_name)}><i className="bi bi-info-circle" /></button>
                  </span>
                </div>
                <p className="lo-op-owner">{store.database || '—'}</p>
                <small className="lo-op-conn">{store.server_name || '—'}</small>

                {settingsOpenFor === store.store_name && (
                  <div className="lo-op-settings">
                    <label><span>Min days</span><input aria-label={`${store.store_name} minimum days`} type="number" min={1} value={config.minDays} onChange={(e) => patchSettings(store.store_name, { minDays: Number(e.target.value) })} /></label>
                    <label><span>Max days</span><input aria-label={`${store.store_name} maximum days`} type="number" min={1} value={config.maxDays} onChange={(e) => patchSettings(store.store_name, { maxDays: Number(e.target.value) })} /></label>
                    <label title="Only products sold in the last N days are ordered (store default 15, warehouse 90)."><span>Recency days</span><input aria-label={`${store.store_name} recency days`} type="number" min={1} value={config.recencyDays} onChange={(e) => patchSettings(store.store_name, { recencyDays: Number(e.target.value) })} /></label>
                    <label>
                      <span>Source</span>
                      {agentSynced ? (
                        <select aria-label={`${store.store_name} order source`} value="agent" disabled title="This store has no direct DB connection -- its agent pushes data to NEXORA_PLATFORM.sync.*, always relayed into the central copy before Order Process runs. The Source choice has no effect here.">
                          <option value="agent">Agent sync (fixed)</option>
                        </select>
                      ) : (
                        <select aria-label={`${store.store_name} order source`} value={config.mode} onChange={(e) => patchSettings(store.store_name, { mode: e.target.value as OrderMode })}><option value="local">Local copy</option><option value="remote">Remote live</option><option value="nexora">Nexora live</option></select>
                      )}
                    </label>
                    <label title="Which calculation Order Process uses for this store. Both write the same order tables; switch any time.">
                      <span>Order engine</span>
                      <select aria-label={`${store.store_name} order engine`} value={engines[store.store_name] ?? 'RULEBOOK'} disabled={Boolean(running)}
                        onChange={(e) => changeEngine(store.store_name, e.target.value as OrderEngine)}>
                        <option value="LEGACY">Legacy (old SQL)</option>
                        <option value="RULEBOOK">Rule book</option>
                      </select>
                    </label>
                    {!(orderDefaults?.warehouse_stores?.includes(store.store_name.toUpperCase()) ?? false) && (
                      <label title="Fast-mover rule for this run: top products get F-min / F-max days; stock already covering F-min is left out of the order.">
                        <span>⚡ Fast (F-min / F-max)</span>
                        <FastControls storeName={store.store_name} config={config} saved={fastRules[store.store_name]} disabled={Boolean(running)} onChange={(patch) => patchSettings(store.store_name, patch)} />
                      </label>
                    )}
                    {!(orderDefaults?.warehouse_stores?.includes(store.store_name.toUpperCase()) ?? false) && (
                      <label title="How many top-selling products (by bills in 90 days) the fast rule covers. Default 100.">
                        <span>Top N</span>
                        <TopNControl storeName={store.store_name} config={config} saved={fastRules[store.store_name]} disabled={Boolean(running)} onChange={(patch) => patchSettings(store.store_name, patch)} />
                      </label>
                    )}
                    {invalid && <small className="lo-invalid">{config.recencyDays <= 0 ? 'Recency days must be positive' : 'Min must be ≤ max'}</small>}
                    <div className="lo-op-settings-actions">
                      <button type="button" className="lo-btn" onClick={() => { patchSettings(store.store_name, defaultSettings(orderDefaults, store.store_name)) }}>Reset default</button>
                      <button type="button" className="lo-btn" disabled={Boolean(running)} onClick={() => start(() => legacyOrderService.startSync(store.store_name))}><i className="bi bi-arrow-repeat" /> Sync only</button>
                      <button type="button" className="lo-btn" disabled={pushNote[store.store_name] === 'Pushing…'} title="Send this store's current order and transaction data to the remote OrderNMC (only changed rows are sent). Order Process does this automatically when it finishes." onClick={() => pushToRemote(store.store_name)}><i className="bi bi-send" /> Push to remote OrderNMC</button>
                      {pushNote[store.store_name] && <span className="lo-push-note">{pushNote[store.store_name]}</span>}
                      <button type="button" className="lo-btn" disabled={comparing === store.store_name} title="Calculate both engines from the current data and download an Excel comparison. Writes nothing." onClick={() => downloadEngineCompare(store.store_name)}><i className="bi bi-file-earmark-spreadsheet" /> {comparing === store.store_name ? 'Comparing…' : 'Compare engines (dry run)'}</button>
                      {warehouseSource && store.store_name !== warehouseSource && <button type="button" className="lo-btn" disabled={Boolean(running)} title={`Push ${warehouseSource}'s stock into this store's supplier feed`} onClick={() => start(() => legacyOrderService.startStockUpdate(store.store_name, warehouseSource))}><i className="bi bi-cloud-arrow-up" /> Stock update only</button>}
                    </div>
                  </div>
                )}

                {running ? (
                  <div className="lo-op-progress">
                    <div className="lo-op-stepper">
                      <span className={running.kind !== undefined ? 'is-done' : ''}>Sync</span>
                      <span className={running.kind === 'order' || running.kind === 'stock' ? 'is-done' : running.kind === 'sync' ? 'is-active' : ''}>Order</span>
                      <span className={running.kind === 'stock' ? 'is-active' : ''}>Stock</span>
                    </div>
                    <small className="lo-cell-sub">{running.message}</small>
                    <button type="button" className="lo-btn lo-op-process" disabled><i className="bi bi-hourglass-split" /> Processing…</button>
                  </div>
                ) : (
                  <>
                    <label className="lo-op-compare" title="How Order Process compares the new order. Saved for this store.">
                      <span>Compare mode</span>
                      <select aria-label={`${store.store_name} compare mode`} disabled={Boolean(running)}
                        value={compareMode[store.store_name] ?? 'NONE'}
                        onChange={(e) => changeCompareMode(store.store_name, e.target.value as CompareMode)}>
                        {COMPARE_MODES.map((m) => <option key={m} value={m}>{COMPARE_MODE_LABEL[m]}</option>)}
                      </select>
                    </label>
                    <div className="lo-op-meta"><span>Current order</span><OrderMeta head={headers[store.store_name]} /></div>
                    <label className="lo-inline" title="Send the order summary image to the store's WhatsApp group when this run finishes. Untick for an HO / warehouse order.">
                      <input type="checkbox" checked={config.notify !== false} onChange={(e) => patchSettings(store.store_name, { notify: e.target.checked })} /> Group image
                    </label>
                    <button
                      type="button"
                      className={`lo-btn lo-btn-primary lo-op-process${failed ? ' lo-op-retry' : ''}`}
                      disabled={invalid}
                      onClick={() => startProcess(store.store_name)}
                    >
                      <i className={`bi ${failed ? 'bi-arrow-clockwise' : 'bi-play-fill'}`} /> {failed ? 'Retry' : 'Process'}
                    </button>
                  </>
                )}
              </article>
            )
          })}
        </div>
        </div>
        ))}
        {!stores.length && <div className="lo-empty">No active stores found.</div>}
      </section>

      {infoStore && (
        <div className="lo-drawer-backdrop" role="presentation" onClick={() => setInfoOpenFor(null)}>
          <aside className="lo-drawer" role="dialog" aria-label={`${infoStore.store_name} information`} onClick={(e) => e.stopPropagation()}>
            <div className="lo-drawer-head">
              <h3>Store information — {infoStore.store_name}</h3>
              <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setInfoOpenFor(null)}>×</button>
            </div>
            <div className="lo-drawer-body">
              <h4>Last operation</h4>
              <dl className="lo-meta">
                <div><dt>Status</dt><dd>{infoJob ? <span className={`lo-chip lo-chip-${infoJob.status}`}>{infoJob.status}</span> : (infoStore.last_sync_status ?? '—')}</dd></div>
                <div><dt>Started</dt><dd>{infoJob ? fmtDateTime(infoJob.started_at) : '—'}</dd></div>
                <div><dt>Completed</dt><dd>{infoJob?.finished_at ? fmtDateTime(infoJob.finished_at) : '—'}</dd></div>
                <div><dt>Message</dt><dd>{infoJob?.message ?? '—'}</dd></div>
                {infoJob && <div><dt>Started from</dt><dd><JobOriginTag job={infoJob} /></dd></div>}
              </dl>
              {infoJob?.warning && (
                <div className="lo-warn" role="alert"><i className="bi bi-exclamation-triangle-fill" /> {infoJob.warning}</div>
              )}
              <h4>Connection</h4>
              <dl className="lo-meta">
                <div><dt>Server</dt><dd>{infoStore.server_name || '—'}</dd></div>
                <div><dt>Database</dt><dd>{infoStore.database || '—'}</dd></div>
                <div><dt>Store code</dt><dd>{infoStore.store_code}</dd></div>
                <div><dt>Last sync</dt><dd>{fmtDateTime(infoStore.last_sync_time)}</dd></div>
              </dl>
              {infoJob?.result?.tables && infoJob.result.tables.length > 0 && (
                <>
                  <h4>Sync tables</h4>
                  <table className="lo-table">
                    <thead><tr><th>Table</th><th className="lo-num">Rows</th><th>Status</th></tr></thead>
                    <tbody>
                      {infoJob.result.tables.map((t) => (
                        <tr key={t.table}><td>{t.table}</td><td className="lo-num">{t.rows}</td><td><span className={`lo-chip lo-chip-${t.status}`}>{t.status}</span></td></tr>
                      ))}
                    </tbody>
                  </table>
                </>
              )}
              {infoJob?.log && infoJob.log.length > 0 && (
                <>
                  <h4>Log</h4>
                  <ol className="lo-drawer-log">
                    {infoJob.log.map((entry, index) => <li key={`${entry.at}-${index}`}><time>{entry.at.split('T')[1] ?? entry.at}</time>{entry.message}</li>)}
                  </ol>
                </>
              )}
            </div>
          </aside>
        </div>
      )}

      <div className="lo-lower-grid">
        <section className="lo-card">
          <h2>Compare previous order</h2>
          <p className="lo-note">Uses the original VB.NET comparison rules. Recent two-day orders are shown first, with the latest five as fallback.</p>
          <div className="lo-compare-controls visually-hidden">
            <label><span>Store</span><select value={compareStore} onChange={(e) => setCompareStore(e.target.value)}>{stores.map((store) => <option key={store.store_name} value={store.store_name}>{storeLabel(store)}</option>)}</select></label>
            <label className="lo-grow"><span>Previous order</span><select value={selectedOrderId} onChange={(e) => setSelectedOrderId(e.target.value)}><option value="">Select order</option>{previousOrders.map((order) => <option key={order.order_id} value={order.order_id}>#{order.order_id} — {fmtDateTime(order.wanted_date)}</option>)}</select></label>
            <button type="button" className="lo-btn lo-btn-primary" disabled={!selectedOrderId || compareBusy || Boolean(runningFor(compareStore))} onClick={compare}>{compareBusy ? 'Comparing…' : 'Compare Order'}</button>
          </div>
          <div className="lo-modern-compare">
            <FilterBar compact className="lo-compare-toprow" ariaLabel="Previous order filters">
              <FilterSelect label="Store" ariaLabel="Store" value={compareStore} onChange={setCompareStore}>
                {stores.map((store) => <option key={store.store_name} value={store.store_name}>{storeLabel(store)}</option>)}
              </FilterSelect>
              <FilterSearch value={orderSearch} placeholder="Search order #" ariaLabel="Search previous orders" onChange={setOrderSearch} />
            </FilterBar>
            <div className="lo-compare-grid" role="listbox" aria-label="Previous orders">
              {filteredOrders.map((order) => (
                <button type="button" role="option" aria-selected={selectedOrderId === String(order.order_id)} className={`lo-order-tile${selectedOrderId === String(order.order_id) ? ' is-selected' : ''}`} key={order.order_id} onClick={() => setSelectedOrderId(String(order.order_id))}>
                  <span className="lo-order-icon"><i className="bi bi-receipt" /></span>
                  <span><strong>#{order.order_id}</strong><small>{fmtDateTime(order.wanted_date)}</small></span>
                  <i className="bi bi-chevron-right" />
                </button>
              ))}
              {!filteredOrders.length && <div className="lo-empty">No previous orders match.</div>}
            </div>
            {selectedOrderId && (
              <div className="lo-supplier-area">
                <div className="lo-compare-toolbar">
                  <div><strong>Order #{selectedOrderId}</strong><small>{suppliers.length} suppliers available</small></div>
                  <div className="lo-op-settings-actions">
                    {isAdmin && (
                      <button type="button" className="lo-btn" title="Restore this backup order's rows back onto the current order" disabled={compareBusy || Boolean(runningFor(compareStore))} onClick={openRestorePreview}>
                        <i className="bi bi-arrow-counterclockwise" /> Restore this order
                      </button>
                    )}
                    <button type="button" className="lo-btn" disabled={compareBusy || Boolean(runningFor(compareStore))} onClick={compare}>{compareBusy ? 'Comparing…' : 'Compare Entire Order'}</button>
                  </div>
                </div>
                <div className="lo-supplier-grid">
                  <div className="lo-supplier-head"><span>Supplier</span><span>Products</span><span>Action</span></div>
                  {suppliers.map((supplier) => <button type="button" className={`lo-supplier-row${selectedSupplier === supplier.supplier_code ? ' is-selected' : ''}`} key={supplier.supplier_code} onClick={() => reviewSupplier(supplier.supplier_code)}><span><strong>{supplier.supplier_name}</strong><small>{supplier.supplier_code}</small></span><span className="lo-product-count">{supplier.product_count}</span><span className="lo-review-link">Review <i className="bi bi-arrow-right" /></span></button>)}
                  {!suppliers.length && <div className="lo-empty">No assigned suppliers in this backup order.</div>}
                </div>
              </div>
            )}
          </div>
          {compareMessage && <div className="lo-success"><i className="bi bi-check-circle" /> {compareMessage}</div>}
        </section>

        <section className="lo-card lo-activity">
          <div className="lo-section-title"><div><h2>Task log</h2><p className="lo-note">Live progress from every store task, wherever it was started (web, MediQ or the scheduler).</p></div><span className="lo-count">{sortedJobs.filter((job) => job.status === 'running').length} running</span></div>
          <div className="lo-job-list">
            {sortedJobs.map((job) => {
              const progress = job.total_steps ? Math.round((job.step / job.total_steps) * 100) : 0
              return <article className="lo-job" key={job.job_id}><div className="lo-job-head"><strong>{job.store_name} · {job.kind === 'sync' ? 'Sync' : job.kind === 'order' ? 'Order Process' : 'Stock Update'}</strong><span className={`lo-chip lo-chip-${job.status}`}>{job.status}</span></div><div className="lo-progress"><div className={`lo-progress-bar lo-progress-${job.status}`} style={{ width: `${progress}%` }} /></div><div className="lo-job-meta"><JobOriginTag job={job} /><time>{fmtDateTime(job.started_at)}</time></div><p>{job.message}</p>{job.error && <small className="lo-invalid">{job.error}</small>}<LiveJobLog job={job} /></article>
            })}
            {!sortedJobs.length && <div className="lo-empty">Start Sync or Order Process to see live task activity.</div>}
          </div>
          {selectedSupplier && (
            <div className="lo-product-review">
              <div className="lo-review-header">
                <div><span className="lo-eyebrow">Supplier comparison review</span><h3>{suppliers.find((supplier) => supplier.supplier_code === selectedSupplier)?.supplier_name ?? selectedSupplier}</h3><p>Order #{selectedOrderId} · {reviewProducts.length} products</p></div>
                <span className="lo-chip lo-chip-running">Review required</span>
              </div>
              <div className="lo-review-scroll">
                <table className="lo-table lo-review-table">
                  <thead><tr><th>Product</th><th className="lo-num">Previous qty</th><th className="lo-num">Current qty</th><th className="lo-num">Previous stock</th><th className="lo-num">Current stock</th><th>Result</th></tr></thead>
                  <tbody>
                    {reviewProducts.map((product) => {
                      const changed = product.PreviousOrderedQty !== product.CurrentOrderQty || product.PreviousStock !== product.CurrentStock
                      return <tr key={product.PreviousProductCode}><td><strong>{product.CurrentProductName ?? product.PreviousProductName}</strong><small className="lo-cell-sub">{product.PreviousProductCode}</small></td><td className="lo-num">{product.PreviousOrderedQty ?? '—'}</td><td className="lo-num">{product.CurrentOrderQty ?? '—'}</td><td className="lo-num">{product.PreviousStock ?? '—'}</td><td className="lo-num">{product.CurrentStock ?? '—'}</td><td><span className={`lo-chip ${changed ? 'lo-chip-partial' : 'lo-chip-success'}`}>{changed ? 'Changed' : 'Same'}</span></td></tr>
                    })}
                    {!reviewProducts.length && <tr><td colSpan={6} className="lo-empty">{reviewLoading ? 'Loading product comparison…' : 'No products available for review.'}</td></tr>}
                  </tbody>
                </table>
              </div>
              <div className="lo-review-footer"><div><strong>Review complete?</strong><small>This applies the VB.NET supplier comparison rules to these products.</small></div><button type="button" className="lo-btn lo-btn-primary" disabled={reviewLoading || !reviewProducts.length || compareBusy || Boolean(runningFor(compareStore))} onClick={() => compareSupplier(selectedSupplier)}>{compareBusy ? 'Comparing…' : `Compare ${reviewProducts.length} Products`}</button></div>
            </div>
          )}
        </section>
      </div>

      {confirmFor && (
        <div className="lo-drawer-backdrop" role="presentation" onClick={() => setConfirmFor(null)}>
          <aside className="lo-drawer lo-drawer-compact" role="dialog" aria-label="Pending supplier assignment warning" onClick={(e) => e.stopPropagation()}>
            <div className="lo-drawer-head">
              <h3>Pending supplier assignment — {confirmFor.storeName}</h3>
              <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setConfirmFor(null)}>×</button>
            </div>
            <div className="lo-drawer-body">
              <p>
                <strong>{confirmFor.preview.count}</strong> products have been reviewed (quantity confirmed) but are not
                yet assigned to a supplier. Processing will regenerate this order and these reviewed quantities will be
                recalculated.
              </p>
              {confirmFor.preview.sample.length > 0 && (
                <table className="lo-table">
                  <thead><tr><th>Code</th><th>Product</th></tr></thead>
                  <tbody>
                    {confirmFor.preview.sample.map((row) => (
                      <tr key={row.product_code}><td>{row.product_code}</td><td>{row.product_name}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
              {confirmFor.preview.count > confirmFor.preview.sample.length && (
                <p className="lo-note">…and {confirmFor.preview.count - confirmFor.preview.sample.length} more.</p>
              )}
              <p className="lo-note">
                You can review this store's prior order below in <strong>Compare previous order</strong>, or open the{' '}
                <Link to="/legacy-order/workspace">Order Workspace</Link> to assign suppliers first instead.
                Proceeding will regenerate the current live order; the existing order is retained in backup and can
                be restored below if needed. Saved quantity edits and supplier assignments on the CURRENT order are
                not discarded by Cancel — only Order & Process regenerates the order.
              </p>
              <div className="lo-op-settings-actions">
                <button type="button" className="lo-btn" onClick={() => setConfirmFor(null)}>Cancel</button>
                <button type="button" className="lo-btn lo-btn-danger" disabled={confirmBusy} onClick={confirmAndProcess}>
                  {confirmBusy ? 'Checking…' : 'Order & Process'}
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}

      {staleFor && (
        <div className="lo-drawer-backdrop" role="presentation" onClick={() => setStaleFor(null)}>
          <aside className="lo-drawer lo-drawer-compact" role="dialog" aria-label="Stale current order warning" onClick={(e) => e.stopPropagation()}>
            <div className="lo-drawer-head">
              <h3>Order not from today — {staleFor.storeName}</h3>
              <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setStaleFor(null)}>×</button>
            </div>
            <div className="lo-drawer-body">
              <p>{staleFor.message}</p>
              <p className="lo-note">
                Cancel to leave the existing order untouched — you can review it below in{' '}
                <strong>Compare previous order</strong>{isAdmin ? ' (an admin can restore it from there)' : ''} first.
                Continue to generate a fresh order for today anyway; the existing order is retained in backup
                {isAdmin ? ' and can still be restored afterward if needed' : ''}.
              </p>
              <div className="lo-op-settings-actions">
                <button type="button" className="lo-btn" onClick={() => setStaleFor(null)}>Cancel</button>
                <button type="button" className="lo-btn lo-btn-danger" disabled={staleBusy} onClick={confirmStaleAndProcess}>
                  {staleBusy ? 'Processing…' : 'Continue & Process'}
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}

      {restorePreview && (
        <div className="lo-drawer-backdrop" role="presentation" onClick={() => setRestorePreview(null)}>
          <aside className="lo-drawer" role="dialog" aria-label="Confirm restore" onClick={(e) => e.stopPropagation()}>
            <div className="lo-drawer-head">
              <h3>Restore order #{restorePreview.order_id} — {restorePreview.store_name}</h3>
              <button type="button" className="lo-icon-btn" aria-label="Close" onClick={() => setRestorePreview(null)}>×</button>
            </div>
            <div className="lo-drawer-body">
              <p>
                This backup was taken <strong>{fmtDateTime(restorePreview.backed_up_at)}</strong> and contains{' '}
                <strong>{restorePreview.product_count}</strong> product(s) across{' '}
                <strong>{restorePreview.suppliers.length}</strong> supplier(s).
              </p>
              <p className="lo-note">
                Restoring will overwrite the CURRENT order's matching rows (quantity, supplier assignment, status,
                remarks) with this backup's values. Products in the backup with no matching row on the current order
                will block the entire restore — nothing is partially applied. This cannot be undone from here.
              </p>
              {restorePreview.suppliers.length > 0 && (
                <table className="lo-table">
                  <thead><tr><th>Supplier</th><th className="lo-num">Products</th></tr></thead>
                  <tbody>
                    {restorePreview.suppliers.map((supplier) => (
                      <tr key={supplier.supplier_code}><td>{supplier.supplier_name}</td><td className="lo-num">{supplier.product_count}</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
              <div className="lo-op-settings-actions">
                <button type="button" className="lo-btn" onClick={() => setRestorePreview(null)}>Cancel</button>
                <button type="button" className="lo-btn lo-btn-danger" disabled={restoreBusy} onClick={confirmRestore}>
                  {restoreBusy ? 'Restoring…' : `Restore ${restorePreview.product_count} Product(s)`}
                </button>
              </div>
            </div>
          </aside>
        </div>
      )}
    </div>
  )
}
