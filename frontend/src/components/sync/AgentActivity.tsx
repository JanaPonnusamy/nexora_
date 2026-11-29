import { useEffect, useMemo, useRef, useState } from 'react'
import { deviceControllerService as dc } from '../../services/deviceControllerService'
import type { DcCommand, DcDevice } from '../../types/deviceController'

/* Live feed of what the PC agents are doing: every command sent through the
   Device Controller (start/stop/restart/update/...) from any page or user,
   with its status as the agent picks it up, runs it and reports back. Polls
   fast while anything is in flight, slowly when idle, paused when hidden. */

const IN_FLIGHT = new Set<DcCommand['status']>(['QUEUED', 'DELIVERED', 'RUNNING'])
const TONE: Record<DcCommand['status'], string> = {
  QUEUED: 'amber', DELIVERED: 'blue', RUNNING: 'blue',
  SUCCEEDED: 'green', FAILED: 'red', CANCELLED: 'slate', EXPIRED: 'slate',
}

// HO stores UTC; some values come without an offset.
const parse = (value: string) => new Date(/[zZ]|[+-]\d\d:\d\d$/.test(value) ? value : `${value}Z`)

function when(value: string | null | undefined): string {
  if (!value) return '—'
  const d = parse(value)
  if (Number.isNaN(d.getTime())) return value
  const today = d.toDateString() === new Date().toDateString()
  return today
    ? d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })
    : d.toLocaleString([], { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' })
}

function took(c: DcCommand): string | null {
  const a = c.started_at ?? c.delivered_at
  if (!a || !c.finished_at) return null
  const ms = parse(c.finished_at).getTime() - parse(a).getTime()
  if (!Number.isFinite(ms) || ms < 0) return null
  return ms < 60_000 ? `${Math.round(ms / 1000)}s` : `${Math.floor(ms / 60_000)}m ${Math.round((ms % 60_000) / 1000)}s`
}

export function AgentActivity({ devices, onInFlight }: {
  devices: DcDevice[]
  onInFlight?: (count: number) => void
}) {
  const [commands, setCommands] = useState<DcCommand[]>([])
  const [error, setError] = useState<string | null>(null)
  const [openId, setOpenId] = useState<string | null>(null)
  const onInFlightRef = useRef(onInFlight)
  useEffect(() => { onInFlightRef.current = onInFlight }, [onInFlight])

  useEffect(() => {
    let stopped = false
    let timer: number | undefined
    const ctrl = new AbortController()
    const tick = async () => {
      let busy = false
      try {
        const res = await dc.commands(60, ctrl.signal)
        if (stopped) return
        setCommands(res.commands)
        setError(null)
        const n = res.commands.filter((c) => IN_FLIGHT.has(c.status)).length
        busy = n > 0
        onInFlightRef.current?.(n)
      } catch (e) {
        if (!stopped && !ctrl.signal.aborted) setError((e as Error).message)
      }
      if (!stopped && !document.hidden) timer = window.setTimeout(() => { void tick() }, busy ? 2500 : 10000)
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

  const names = useMemo(() => {
    const m = new Map<string, string>()
    for (const d of devices) {
      const stores = d.stores.map((s) => s.store_code).join(', ')
      m.set(d.device_id, `${d.hostname || d.machine_name || d.device_id.slice(0, 8)}${stores ? ` · ${stores}` : ''}`)
    }
    return m
  }, [devices])

  if (error && !commands.length) return <div className="aa-empty aa-empty--err"><i className="bi bi-exclamation-octagon" /> {error}</div>
  if (!commands.length) {
    return (
      <div className="aa-empty">
        <i className="bi bi-activity" />
        <div>No agent commands yet. Start, stop, restart or update an app and the agent&apos;s progress shows here live.</div>
      </div>
    )
  }

  return (
    <ul className="aa-list">
      {commands.map((c) => {
        const tone = TONE[c.status] ?? 'slate'
        const flying = IN_FLIGHT.has(c.status)
        const version = typeof c.args?.version === 'string' ? ` ${c.args.version}` : ''
        const duration = took(c)
        const open = openId === c.command_id
        return (
          <li key={c.command_id} className={`aa-row aa-row--${tone}${flying ? ' is-live' : ''}`}>
            <button type="button" className="aa-row__main" onClick={() => setOpenId(open ? null : c.command_id)}
              aria-expanded={open} disabled={!c.result_text}>
              <span className="aa-dot" aria-hidden="true" />
              <span className="aa-what">
                <b>{c.action}</b> {c.app_key}{version}
              </span>
              <span className="aa-where">{names.get(c.device_id) ?? c.device_id.slice(0, 8)}</span>
              <span className={`aa-status aa-status--${tone}`}>{c.status.toLowerCase()}{duration ? ` · ${duration}` : ''}</span>
              <span className="aa-who">{c.requested_by ?? 'system'}</span>
              <time className="aa-when">{when(c.finished_at ?? c.started_at ?? c.requested_at)}</time>
              {c.result_text && <i className={`bi ${open ? 'bi-chevron-up' : 'bi-chevron-down'} aa-caret`} aria-hidden="true" />}
            </button>
            {open && c.result_text && <pre className="aa-output">{c.result_text}</pre>}
          </li>
        )
      })}
    </ul>
  )
}
