import { useEffect, useRef } from 'react'

/* Bedside-monitor heartbeat trace, the same model as MediQ's PulseMonitor and
   the Sync Dashboard's SyncPulse: a fixed PQRST complex; only its RATE and
   STRENGTH change. While the task keeps moving (moveKey changes) the rhythm is
   steady and strong; after STALL_MS without movement it drops to a slow, low,
   amber beat. */

const SWEEP_PX_PER_SEC = 70
const SAMPLES_PER_PX = 2
const SAMPLE_RATE = SWEEP_PX_PER_SEC * SAMPLES_PER_PX
const GAP_PX = 9
const STALL_MS = 25_000

const WAVES: [number, number, number][] = [
  [0.07, 0.022, 0.13],
  [0.155, 0.008, -0.14],
  [0.18, 0.0095, 1],
  [0.205, 0.011, -0.3],
  [0.4, 0.042, 0.3],
]

function ecg(t: number): number {
  let v = 0
  for (const [c, s, a] of WAVES) {
    const d = (t - c) / s
    if (d > -5 && d < 5) v += a * Math.exp(-0.5 * d * d)
  }
  return v
}

function cssColor(el: Element, names: string[], fallback: string): string {
  const cs = getComputedStyle(el)
  for (const n of names) {
    const v = cs.getPropertyValue(n).trim()
    if (v) return v
  }
  return fallback
}

export default function PulseTrace({ moveKey, failed = false }: { moveKey?: string | number; failed?: boolean }) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const lastMoveRef = useRef({ key: moveKey, at: Date.now() })
  const failedRef = useRef(failed)
  failedRef.current = failed

  useEffect(() => {
    if (lastMoveRef.current.key !== moveKey) lastMoveRef.current = { key: moveKey, at: Date.now() }
  }, [moveKey])

  useEffect(() => {
    const canvas = canvasRef.current
    const ctx = canvas?.getContext('2d')
    if (!canvas || !ctx) return undefined

    let raf = 0
    let w = 0
    let h = 0
    let buf = new Float32Array(0)
    let head = 0
    let sinceBeat = 0
    let interval = SAMPLE_RATE
    let bpm = 84
    let amp = 0.9
    let acc = 0
    let prev = performance.now()
    let colors = { ok: '#14b8a6', warn: '#f59e0b', bad: '#ef4444', grid: 'rgba(20,184,166,0.10)' }
    let colorCheckedAt = 0
    let breath = 0

    const resize = () => {
      const rect = canvas.getBoundingClientRect()
      const dpr = Math.min(window.devicePixelRatio || 1, 2)
      const nw = Math.max(40, Math.round(rect.width))
      const nh = Math.max(16, Math.round(rect.height))
      if (nw === w && nh === h) return
      w = nw
      h = nh
      canvas.width = Math.round(w * dpr)
      canvas.height = Math.round(h * dpr)
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0)
      buf = new Float32Array(w * SAMPLES_PER_PX).fill(NaN)
      head = 0
    }

    const stalledNow = () => moveKey !== undefined && Date.now() - lastMoveRef.current.at > STALL_MS
    const readColors = () => {
      colors = {
        ok: cssColor(canvas, ['--ntm-bright-teal', '--bs-primary'], colors.ok),
        warn: cssColor(canvas, ['--ntm-warning', '--bs-warning'], colors.warn),
        bad: cssColor(canvas, ['--bs-danger'], colors.bad),
        grid: cssColor(canvas, ['--ntm-pulse-grid'], 'rgba(128,128,128,0.14)'),
      }
    }

    const write = (n: number) => {
      const len = buf.length
      for (let i = 0; i < n; i += 1) {
        if (sinceBeat >= interval) {
          sinceBeat = 0
          interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE))
        }
        breath += (2 * Math.PI * 0.22) / SAMPLE_RATE
        buf[head] = ecg(sinceBeat / SAMPLE_RATE) * amp + Math.sin(breath) * 0.025
        sinceBeat += 1
        head = (head + 1) % len
      }
      for (let g = 0; g < GAP_PX * SAMPLES_PER_PX; g += 1) buf[(head + g) % len] = NaN
    }

    const draw = (stalled: boolean) => {
      ctx.clearRect(0, 0, w, h)
      ctx.strokeStyle = colors.grid
      ctx.lineWidth = 1
      ctx.beginPath()
      for (let x = 0.5; x < w; x += 10) { ctx.moveTo(x, 0); ctx.lineTo(x, h) }
      for (let y = 0.5; y < h; y += 8) { ctx.moveTo(0, y); ctx.lineTo(w, y) }
      ctx.stroke()

      const len = buf.length
      if (!len) return
      const base = h * 0.66
      const scale = h * 0.56
      const color = failedRef.current ? colors.bad : stalled ? colors.warn : colors.ok
      ctx.strokeStyle = color
      ctx.lineWidth = 1.5
      ctx.lineJoin = 'round'
      ctx.lineCap = 'butt'

      const BANDS = 10
      for (let b = 0; b < BANDS; b += 1) {
        const from = Math.floor((b * len) / BANDS)
        const to = Math.floor(((b + 1) * len) / BANDS)
        ctx.globalAlpha = 0.12 + 0.88 * ((b + 1) / BANDS) ** 1.6
        ctx.beginPath()
        let pen = false
        for (let k = from; k <= to && k < len; k += 1) {
          const idx = (head + k) % len
          const v = buf[idx]
          if (Number.isNaN(v)) { pen = false; continue }
          const x = idx / SAMPLES_PER_PX
          const y = base - v * scale
          if (!pen || idx === 0) { ctx.moveTo(x, y); pen = true } else ctx.lineTo(x, y)
        }
        ctx.stroke()
      }
      ctx.globalAlpha = 1
    }

    const frame = (now: number) => {
      resize()
      if (now - colorCheckedAt > 1000) {
        colorCheckedAt = now
        readColors()
      }
      const stalled = stalledNow() || failedRef.current
      const target = stalled ? { bpm: 42, amp: 0.45 } : { bpm: 84, amp: 0.9 }
      const dt = Math.min(0.1, (now - prev) / 1000)
      prev = now
      const k = 1 - Math.exp(-dt / 1.5)
      bpm += (target.bpm - bpm) * k
      amp += (target.amp - amp) * k
      acc += dt * SAMPLE_RATE
      const n = Math.floor(acc)
      acc -= n
      if (n > 0) write(n)
      draw(stalled)
      raf = requestAnimationFrame(frame)
    }

    resize()
    interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE))
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
    // moveKey is read through lastMoveRef; only "watched or not" matters here.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [moveKey === undefined])

  return <canvas ref={canvasRef} className="oes-pulse-trace" aria-hidden="true" />
}
