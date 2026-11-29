import { useEffect, useRef } from 'react'
import type { LiveStore } from '../../types/sync'

/* ------------------------------------------------------------------------
 * SyncPulse — bedside-monitor style trace for a store that is syncing.
 *
 * Nothing here is random. The beat is a fixed PQRST complex (sum of
 * Gaussians, timed in seconds like a real ECG, so the QRS stays narrow at
 * any rate) and only its RATE and STRENGTH come from the live sync:
 *
 *   rows/sec  → heart rate (log scale, 58–150 bpm, eased between polls)
 *   rows/sec  → R-wave amplitude (weak trickle = shallow beats)
 *   no rows processed for STALL_MS → slow, low, amber "struggling" rhythm
 *
 * Rendering mimics a monitor sweep: a write head moves left→right, the
 * trace behind it fades like phosphor, and a small gap erases ahead of it.
 * Beat starts are quantised to the sample grid so every complex at a given
 * rate is drawn identically — no jitter that reads as noise.
 * ---------------------------------------------------------------------- */

const SWEEP_PX_PER_SEC = 70
const SAMPLES_PER_PX = 2
const SAMPLE_RATE = SWEEP_PX_PER_SEC * SAMPLES_PER_PX
const GAP_PX = 9
const STALL_MS = 25_000

// PQRST template: [centre seconds after beat start, sigma seconds, amplitude]
const WAVES: [number, number, number][] = [
  [0.07, 0.022, 0.13],   // P
  [0.155, 0.008, -0.14], // Q
  [0.18, 0.0095, 1],     // R
  [0.205, 0.011, -0.3],  // S
  [0.4, 0.042, 0.3],     // T
]

function ecg(t: number): number {
  let v = 0
  for (const [c, s, a] of WAVES) {
    const d = (t - c) / s
    if (d > -5 && d < 5) v += a * Math.exp(-0.5 * d * d)
  }
  return v
}

function targetRhythm(speed: number, stalled: boolean): { bpm: number; amp: number } {
  if (stalled || speed <= 0) return { bpm: 42, amp: 0.45 }
  const l = Math.log10(speed + 1) // 0 … ~5
  return { bpm: Math.min(150, 58 + l * 22), amp: Math.min(1, 0.62 + l * 0.1) }
}

function cssColor(el: Element, name: string, fallback: string): string {
  const v = getComputedStyle(el).getPropertyValue(name).trim()
  return v || fallback
}

export function SyncPulse({ live }: { live: LiveStore }) {
  const canvasRef = useRef<HTMLCanvasElement>(null)
  const liveRef = useRef(live)
  const lastMoveRef = useRef({ rows: live.execution_rows_processed, pct: live.progress_pct, at: 0 })

  // Track real movement between polls; the draw loop reads refs only.
  useEffect(() => {
    liveRef.current = live
    const last = lastMoveRef.current
    if (last.at === 0 || live.execution_rows_processed !== last.rows || live.progress_pct !== last.pct) {
      lastMoveRef.current = { rows: live.execution_rows_processed, pct: live.progress_pct, at: Date.now() }
    }
  }, [live])

  useEffect(() => {
    const canvas = canvasRef.current
    if (!canvas) return
    const ctx = canvas.getContext('2d')
    if (!ctx) return

    let raf = 0
    let w = 0
    let h = 0
    let buf = new Float32Array(0)
    let head = 0
    let sinceBeat = 0
    let interval = SAMPLE_RATE
    let bpm = 72
    let amp = 0.8
    let acc = 0
    let prev = performance.now()
    let colors = { ok: '#60a5fa', warn: '#fbbf24', grid: 'rgba(148,163,184,0.14)' }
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

    const stalledNow = () => Date.now() - lastMoveRef.current.at > STALL_MS

    const write = (n: number) => {
      const len = buf.length
      for (let i = 0; i < n; i++) {
        if (sinceBeat >= interval) {
          sinceBeat = 0
          interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE))
        }
        breath += (2 * Math.PI * 0.22) / SAMPLE_RATE // slow, deterministic baseline wander
        buf[head] = ecg(sinceBeat / SAMPLE_RATE) * amp + Math.sin(breath) * 0.025
        sinceBeat++
        head = (head + 1) % len
      }
      // erase the gap ahead of the head
      for (let g = 0; g < GAP_PX * SAMPLES_PER_PX; g++) buf[(head + g) % len] = NaN
    }

    const draw = (stalled: boolean) => {
      ctx.clearRect(0, 0, w, h)
      // faint monitor grid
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
      const color = stalled ? colors.warn : colors.ok
      ctx.strokeStyle = color
      ctx.lineWidth = 1.5
      ctx.lineJoin = 'round'
      ctx.lineCap = 'butt' // round caps would double-paint where fade bands meet

      // Oldest → newest in bands so the tail fades like phosphor.
      const BANDS = 10
      const span = len
      for (let b = 0; b < BANDS; b++) {
        const from = Math.floor((b * span) / BANDS)
        const to = Math.floor(((b + 1) * span) / BANDS)
        ctx.globalAlpha = 0.12 + 0.88 * ((b + 1) / BANDS) ** 1.6
        ctx.beginPath()
        let pen = false
        for (let k = from; k <= to && k < span; k++) {
          const idx = (head + k) % len // k=0 is oldest
          const v = buf[idx]
          if (Number.isNaN(v)) { pen = false; continue }
          const x = idx / SAMPLES_PER_PX
          const y = base - v * scale
          if (!pen || idx === 0) { ctx.moveTo(x, y); pen = true } else ctx.lineTo(x, y)
        }
        ctx.stroke()
      }
      ctx.globalAlpha = 1

      // glowing write head
      const last = buf[(head - 1 + len) % len]
      if (!Number.isNaN(last)) {
        const x = ((head - 1 + len) % len) / SAMPLES_PER_PX
        const y = base - last * scale
        ctx.save()
        ctx.shadowColor = color
        ctx.shadowBlur = 8
        ctx.fillStyle = color
        ctx.beginPath()
        ctx.arc(x, y, 2, 0, Math.PI * 2)
        ctx.fill()
        ctx.restore()
      }
    }

    const reduceMotion = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches

    const frame = (now: number) => {
      resize()
      if (now - colorCheckedAt > 1000) {
        colorCheckedAt = now
        colors = {
          ok: cssColor(canvas, '--c-blue', colors.ok),
          warn: cssColor(canvas, '--c-amber', colors.warn),
          grid: cssColor(canvas, '--sd-pulse-grid', colors.grid),
        }
      }
      const stalled = stalledNow()
      const target = targetRhythm(liveRef.current.speed_rows_sec || 0, stalled)
      const dt = Math.min(0.1, (now - prev) / 1000)
      prev = now
      // ease toward the new rhythm so a poll never makes the beat jump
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
    // Start on the real rhythm so the first beats aren't an easing ramp.
    const initial = targetRhythm(liveRef.current.speed_rows_sec || 0, stalledNow())
    bpm = initial.bpm
    amp = initial.amp
    interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE))
    if (reduceMotion) {
      // Static strip: one full sweep at the current rhythm, no animation.
      write(buf.length - GAP_PX * SAMPLES_PER_PX)
      colors.ok = cssColor(canvas, '--c-blue', colors.ok)
      colors.warn = cssColor(canvas, '--c-amber', colors.warn)
      draw(stalledNow())
      return
    }
    raf = requestAnimationFrame(frame)
    return () => cancelAnimationFrame(raf)
  }, [])

  const speed = live.speed_rows_sec || 0
  return (
    <canvas
      ref={canvasRef}
      className="sd-pulse"
      role="img"
      aria-label={`Syncing ${Math.round(live.progress_pct)}%${speed ? `, ${Math.round(speed)} rows per second` : ''}`}
    />
  )
}
