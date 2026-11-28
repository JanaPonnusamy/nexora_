import { useId, useMemo, useState } from 'react'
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

/* ---- Area / line trend chart ------------------------------------------- */
export interface TrendSeries {
  name: string
  color: string
  values: number[]
  /** Draw as filled area (default) or a dashed line. */
  style?: 'area' | 'line'
}

export function TrendChart({ labels, series, height = 240, format = compactNumber }: {
  labels: string[]
  series: TrendSeries[]
  height?: number
  format?: (v: number) => string
}) {
  const id = useId().replace(/:/g, '')
  const [hover, setHover] = useState<number | null>(null)
  const W = 760
  const H = height
  const pad = { l: 56, r: 16, t: 14, b: 28 }
  const all = series.flatMap((s) => s.values)
  const maxRaw = Math.max(0, ...all)
  const minRaw = Math.min(0, ...all)
  const max = niceMax(maxRaw)
  const min = minRaw < 0 ? -niceMax(-minRaw) : 0
  const n = labels.length
  const x = (i: number) => pad.l + (n <= 1 ? (W - pad.l - pad.r) / 2 : (i / (n - 1)) * (W - pad.l - pad.r))
  const y = (v: number) => pad.t + (1 - (v - min) / (max - min || 1)) * (H - pad.t - pad.b)
  const ticks = [0, 0.25, 0.5, 0.75, 1].map((f) => min + (max - min) * f)

  const paths = useMemo(() => series.map((s) => {
    const pts = s.values.map((v, i) => [x(i), y(v)] as const)
    const line = smoothPath(pts)
    const area = pts.length ? `${line} L${pts[pts.length - 1][0]},${y(Math.max(min, 0))} L${pts[0][0]},${y(Math.max(min, 0))} Z` : ''
    return { line, area }
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }), [series, labels.length, max, min, H])

  if (!n) return <div className="nx-chart-empty">No data for this period</div>

  return (
    <div className="nx-trend">
      <div className="nx-legend">
        {series.map((s) => <span key={s.name}><i style={{ background: s.color }} />{s.name}</span>)}
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} className="nx-trend__svg" onMouseLeave={() => setHover(null)} role="img" aria-label={series.map((s) => s.name).join(', ')}>
        <defs>
          {series.map((s, i) => (
            <linearGradient key={s.name} id={`tg${id}${i}`} x1="0" y1="0" x2="0" y2="1">
              <stop offset="0" stopColor={s.color} stopOpacity=".32" />
              <stop offset="1" stopColor={s.color} stopOpacity="0" />
            </linearGradient>
          ))}
          <filter id={`glow${id}`} x="-5%" y="-20%" width="110%" height="140%">
            <feGaussianBlur stdDeviation="3" result="b" />
            <feMerge><feMergeNode in="b" /><feMergeNode in="SourceGraphic" /></feMerge>
          </filter>
        </defs>
        {ticks.map((t) => (
          <g key={t}>
            <line className="nx-grid" x1={pad.l} x2={W - pad.r} y1={y(t)} y2={y(t)} />
            <text className="nx-axis" x={pad.l - 8} y={y(t) + 4} textAnchor="end">{format(t)}</text>
          </g>
        ))}
        {labels.map((l, i) => (n <= 14 || i % Math.ceil(n / 12) === 0) && (
          <text key={l + i} className="nx-axis" x={x(i)} y={H - 8} textAnchor="middle">{l}</text>
        ))}
        {series.map((s, i) => (
          <g key={s.name}>
            {(s.style ?? 'area') === 'area' && <path d={paths[i].area} fill={`url(#tg${id}${i})`} />}
            <path
              d={paths[i].line}
              fill="none"
              stroke={s.color}
              strokeWidth={s.style === 'line' ? 2 : 2.6}
              strokeDasharray={s.style === 'line' ? '5 5' : undefined}
              strokeLinecap="round"
              filter={s.style === 'line' ? undefined : `url(#glow${id})`}
            />
          </g>
        ))}
        {hover != null && (
          <g>
            <line className="nx-crosshair" x1={x(hover)} x2={x(hover)} y1={pad.t} y2={H - pad.b} />
            {series.map((s) => <circle key={s.name} cx={x(hover)} cy={y(s.values[hover] ?? 0)} r="4.5" fill="var(--nx-surface, #fff)" stroke={s.color} strokeWidth="2.5" />)}
          </g>
        )}
        {labels.map((l, i) => (
          <rect
            key={`h${l}${i}`}
            x={x(i) - (W - pad.l - pad.r) / Math.max(n - 1, 1) / 2}
            y={pad.t}
            width={(W - pad.l - pad.r) / Math.max(n - 1, 1)}
            height={H - pad.t - pad.b}
            fill="transparent"
            onMouseEnter={() => setHover(i)}
          />
        ))}
      </svg>
      {hover != null && (
        <div className="nx-tooltip" style={{ left: `${(x(hover) / W) * 100}%` }}>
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

/* ---- Donut ------------------------------------------------------------- */
export function Donut({ parts, centerLabel, format = compactNumber }: {
  parts: { label: string; value: number }[]
  centerLabel: string
  format?: (v: number) => string
}) {
  const [active, setActive] = useState<number | null>(null)
  const total = parts.reduce((s, p) => s + Math.max(0, p.value), 0)
  const top = [...parts].sort((a, b) => b.value - a.value)
  const shown = top.slice(0, 6)
  const rest = top.slice(6).reduce((s, p) => s + Math.max(0, p.value), 0)
  if (rest > 0) shown.push({ label: 'Others', value: rest })
  const R = 70
  const C = 2 * Math.PI * R
  const lengths = shown.map((p) => (total ? (Math.max(0, p.value) / total) * C : 0))
  const offsets = lengths.map((_, i) => lengths.slice(0, i).reduce((s, l) => s + l, 0))
  if (!total) return <div className="nx-chart-empty">No data</div>
  const focus = active != null ? shown[active] : null
  return (
    <div className="nx-donut">
      <svg viewBox="0 0 180 180" role="img" aria-label={centerLabel}>
        <circle cx="90" cy="90" r={R} className="nx-donut__track" />
        {shown.map((p, i) => {
          const len = lengths[i]
          return (
            <circle
              key={p.label}
              cx="90" cy="90" r={R}
              fill="none"
              stroke={CHART_COLORS[i % CHART_COLORS.length]}
              strokeWidth={active === i ? 22 : 18}
              strokeDasharray={`${Math.max(0, len - 2)} ${C}`}
              strokeDashoffset={-offsets[i]}
              strokeLinecap="butt"
              transform="rotate(-90 90 90)"
              onMouseEnter={() => setActive(i)}
              onMouseLeave={() => setActive(null)}
              className="nx-donut__seg"
            />
          )
        })}
        <text x="90" y="84" textAnchor="middle" className="nx-donut__big">{format(focus ? focus.value : total)}</text>
        <text x="90" y="104" textAnchor="middle" className="nx-donut__small">{focus ? focus.label.slice(0, 18) : centerLabel}</text>
      </svg>
      <ul className="nx-legend nx-legend--col">
        {shown.map((p, i) => (
          <li key={p.label} onMouseEnter={() => setActive(i)} onMouseLeave={() => setActive(null)} className={active === i ? 'is-active' : undefined}>
            <i style={{ background: CHART_COLORS[i % CHART_COLORS.length] }} />
            <span>{p.label}</span>
            <em>{((Math.max(0, p.value) / total) * 100).toFixed(1)}%</em>
          </li>
        ))}
      </ul>
    </div>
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

/** Monotone-ish cubic smoothing so lines read as modern curves, not polylines. */
function smoothPath(pts: readonly (readonly [number, number])[]): string {
  if (!pts.length) return ''
  if (pts.length < 3) return pts.map(([px, py], i) => `${i ? 'L' : 'M'}${px},${py}`).join(' ')
  let d = `M${pts[0][0]},${pts[0][1]}`
  for (let i = 0; i < pts.length - 1; i += 1) {
    const [x0, y0] = pts[Math.max(0, i - 1)]
    const [x1, y1] = pts[i]
    const [x2, y2] = pts[i + 1]
    const [x3, y3] = pts[Math.min(pts.length - 1, i + 2)]
    const t = 0.18
    d += ` C${x1 + (x2 - x0) * t},${y1 + (y2 - y0) * t} ${x2 - (x3 - x1) * t},${y2 - (y3 - y1) * t} ${x2},${y2}`
  }
  return d
}
