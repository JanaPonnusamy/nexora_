import { useId, useLayoutEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import './charts.css'

/* Lightweight SVG charts — no chart library. Each one is responsive through a
   viewBox, themed through CSS custom properties, and shows a tooltip on hover. */

export const CHART_COLORS = ['#4c6ef5', '#0ea5e9', '#16a34a', '#f59e0b', '#8b5cf6', '#e11d48', '#0d9488', '#ea580c'] as const

export function compactNumber(value: number): string {
  const abs = Math.abs(value)
  if (abs >= 1e7) return `${(value / 1e7).toFixed(2)} Cr`
  if (abs >= 1e5) return `${(value / 1e5).toFixed(2)} L`
  if (abs >= 1e3) return `${(value / 1e3).toFixed(1)} K`
  return value.toFixed(0)
}

/* ---- Card shell -------------------------------------------------------- */
export function ChartCard({ title, subtitle, icon, accent = CHART_COLORS[0], actions, children, className = '' }: {
  title: string
  subtitle?: ReactNode
  icon?: string
  accent?: string
  actions?: ReactNode
  children: ReactNode
  className?: string
}) {
  return (
    <section className={`nx-chartcard ${className}`.trim()} style={{ ['--cc-accent' as string]: accent }}>
      <header className="nx-chartcard__head">
        {icon && <span className="nx-chartcard__icon"><i className={`bi ${icon}`} aria-hidden="true" /></span>}
        <div className="nx-chartcard__titles">
          <h3>{title}</h3>
          {subtitle && <p>{subtitle}</p>}
        </div>
        {actions && <div className="nx-chartcard__actions">{actions}</div>}
      </header>
      <div className="nx-chartcard__body">{children}</div>
    </section>
  )
}

/* ---- Sparkline (KPI cards) --------------------------------------------- */
export function Sparkline({ values, color = CHART_COLORS[0] }: { values: number[]; color?: string }) {
  const id = useId().replace(/:/g, '')
  if (values.length < 2) return null
  const w = 100
  const h = 28
  const min = Math.min(...values)
  const max = Math.max(...values)
  const span = max - min || 1
  const pts = values.map((v, i) => [(i / (values.length - 1)) * w, h - 2 - ((v - min) / span) * (h - 4)])
  const line = pts.map(([x, y], i) => `${i ? 'L' : 'M'}${x.toFixed(2)},${y.toFixed(2)}`).join(' ')
  return (
    <svg className="nx-spark" viewBox={`0 0 ${w} ${h}`} preserveAspectRatio="none" aria-hidden="true">
      <defs>
        <linearGradient id={`sg${id}`} x1="0" y1="0" x2="0" y2="1">
          <stop offset="0" stopColor={color} stopOpacity=".35" />
          <stop offset="1" stopColor={color} stopOpacity="0" />
        </linearGradient>
      </defs>
      <path d={`${line} L${w},${h} L0,${h} Z`} fill={`url(#sg${id})`} />
      <path d={line} fill="none" stroke={color} strokeWidth="1.6" vectorEffect="non-scaling-stroke" strokeLinecap="round" />
    </svg>
  )
}

/* ---- KPI card ---------------------------------------------------------- */
export function KpiCard({ label, value, icon, color, delta, hint, spark }: {
  label: string
  value: string
  icon: string
  color: string
  delta?: number | null
  hint?: string
  spark?: number[]
}) {
  return (
    <div className="nx-kpi" style={{ ['--kpi-accent' as string]: color }}>
      <div className="nx-kpi__top">
        <span className="nx-kpi__icon"><i className={`bi ${icon}`} aria-hidden="true" /></span>
        <span className="nx-kpi__label">{label}</span>
        {delta != null && Number.isFinite(delta) && (
          <span className={`nx-kpi__delta ${delta >= 0 ? 'is-up' : 'is-down'}`}>
            <i className={`bi ${delta >= 0 ? 'bi-arrow-up-right' : 'bi-arrow-down-right'}`} aria-hidden="true" />
            {Math.abs(delta).toFixed(1)}%
          </span>
        )}
      </div>
      <strong className="nx-kpi__value">{value}</strong>
      {spark && spark.length > 1 ? <Sparkline values={spark} color={color} /> : hint ? <span className="nx-kpi__hint">{hint}</span> : <span className="nx-kpi__hint">&nbsp;</span>}
    </div>
  )
}

/* ---- Vertical (grouped) bar chart ------------------------------------- */
export interface BarSeries {
  name: string
  color: string
  values: number[]
}

export function BarChart({ labels, series, height = 240, format = compactNumber }: {
  labels: string[]
  series: BarSeries[]
  height?: number
  format?: (v: number) => string
}) {
  const id = useId().replace(/:/g, '')
  const [hover, setHover] = useState<number | null>(null)
  // Lay out in real pixels so axis text stays 11px at any card width.
  const [W, setW] = useState(760)
  const boxRef = useRef<HTMLDivElement>(null)
  const hasData = labels.length > 0
  useLayoutEffect(() => {
    const el = boxRef.current
    if (!el) return
    const measure = () => {
      const next = Math.round(el.clientWidth)
      if (next > 0) setW((prev) => (prev === next ? prev : next))
    }
    measure()
    const ro = new ResizeObserver(measure)
    ro.observe(el)
    return () => ro.disconnect()
  }, [hasData])

  if (!hasData) return <div className="nx-chart-empty">No data for this period</div>

  const H = height
  const pad = { l: 56, r: 12, t: 14, b: 28 }
  const all = series.flatMap((s) => s.values)
  const max = niceMax(Math.max(0, ...all))
  const min = Math.min(0, ...all) < 0 ? -niceMax(-Math.min(0, ...all)) : 0
  const n = labels.length
  const plotW = W - pad.l - pad.r
  const slot = plotW / n
  const groupW = Math.min(slot * 0.72, 26 * series.length + 6 * (series.length - 1))
  const gap = series.length > 1 ? Math.min(6, groupW * 0.08) : 0
  const barW = (groupW - gap * (series.length - 1)) / series.length
  const y = (v: number) => pad.t + (1 - (v - min) / (max - min || 1)) * (H - pad.t - pad.b)
  const y0 = y(0)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => min + (max - min) * f)
  const labelEvery = Math.max(1, Math.ceil(n / Math.max(1, Math.floor(plotW / 64))))
  const r = Math.min(5, barW / 2)

  /** Bar with rounded outer end (top for positive, bottom for negative). */
  const barPath = (x: number, v: number) => {
    const top = Math.min(y(v), y0)
    const bottom = Math.max(y(v), y0)
    const h = Math.max(1, bottom - top)
    const rr = Math.min(r, h)
    if (v >= 0) {
      return `M${x},${bottom} V${top + rr} Q${x},${top} ${x + rr},${top} H${x + barW - rr} Q${x + barW},${top} ${x + barW},${top + rr} V${bottom} Z`
    }
    return `M${x},${top} V${bottom - rr} Q${x},${bottom} ${x + rr},${bottom} H${x + barW - rr} Q${x + barW},${bottom} ${x + barW},${bottom - rr} V${top} Z`
  }

  return (
    <div className="nx-trend" ref={boxRef}>
      <div className="nx-legend">
        {series.map((s) => <span key={s.name}><i style={{ background: s.color }} />{s.name}</span>)}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="nx-trend__svg" onMouseLeave={() => setHover(null)} role="img" aria-label={series.map((s) => s.name).join(', ')}>
        <defs>
          {series.map((s, i) => (
            <linearGradient key={s.name} id={`bg${id}${i}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={s.color} />
              <stop offset="1" stopColor={s.color} stopOpacity=".55" />
            </linearGradient>
          ))}
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line className="nx-grid" x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} />
            <text className="nx-axis" x={pad.l - 8} y={y(t) + 4} textAnchor="end">{format(t)}</text>
          </g>
        ))}
        {hover != null && <rect className="nx-bar-band" x={pad.l + slot * hover + 2} y={pad.t} width={slot - 4} height={H - pad.t - pad.b} rx="8" />}
        {labels.map((l, i) => {
          const gx = pad.l + slot * i + (slot - groupW) / 2
          return (
            <g key={l + i} className={hover != null && hover !== i ? 'nx-bar-dim' : undefined}>
              {series.map((s, si) => (
                <path key={s.name} className="nx-bar" d={barPath(gx + si * (barW + gap), s.values[i] ?? 0)} fill={`url(#bg${id}${si})`} />
              ))}
              {i % labelEvery === 0 && <text className="nx-axis" x={pad.l + slot * i + slot / 2} y={H - 8} textAnchor="middle">{l}</text>}
              <rect x={pad.l + slot * i} y={pad.t} width={slot} height={H - pad.t - pad.b} fill="transparent" onMouseEnter={() => setHover(i)} />
            </g>
          )
        })}
        <line className="nx-baseline" x1={pad.l} x2={W - pad.r} y1={y0} y2={y0} />
      </svg>
      {hover != null && (
        <div className="nx-tooltip" style={{ left: `${Math.min(88, Math.max(12, ((pad.l + slot * hover + slot / 2) / W) * 100))}%` }}>
          <b>{labels[hover]}</b>
          {series.map((s) => <span key={s.name}><i style={{ background: s.color }} />{s.name}<em>{format(s.values[hover] ?? 0)}</em></span>)}
        </div>
      )}
    </div>
  )
}


/* ---- Ranked horizontal bars ------------------------------------------- */
export function RankBars({ rows, format = compactNumber, max: maxRows = 8, onSelect }: {
  rows: { key: string; label: string; sub?: string; value: number }[]
  format?: (v: number) => string
  max?: number
  onSelect?: (key: string) => void
}) {
  const sorted = [...rows].sort((a, b) => b.value - a.value).slice(0, maxRows)
  const top = Math.max(1, ...sorted.map((r) => r.value))
  if (!sorted.length) return <div className="nx-chart-empty">No stores</div>
  return (
    <ol className="nx-rank">
      {sorted.map((r, i) => {
        const color = CHART_COLORS[i % CHART_COLORS.length]
        return (
          <li key={r.key}>
            <button type="button" disabled={!onSelect} onClick={() => onSelect?.(r.key)} title={onSelect ? `Open ${r.label} monthly analysis` : undefined}>
              <span className="nx-rank__pos" style={{ color }}>{i + 1}</span>
              <span className="nx-rank__name">{r.label}{r.sub && <small>{r.sub}</small>}</span>
              <span className="nx-rank__track">
                <span style={{ width: `${Math.max(2, (r.value / top) * 100)}%`, background: `linear-gradient(90deg, ${color}, color-mix(in srgb, ${color} 55%, #fff))` }} />
              </span>
              <span className="nx-rank__val">{format(r.value)}</span>
            </button>
          </li>
        )
      })}
    </ol>
  )
}

/* ---- helpers ----------------------------------------------------------- */
function niceMax(v: number): number {
  if (v <= 0) return 1
  const exp = Math.pow(10, Math.floor(Math.log10(v)))
  const f = v / exp
  const nice = f <= 1 ? 1 : f <= 2 ? 2 : f <= 2.5 ? 2.5 : f <= 5 ? 5 : 10
  return nice * exp
}
