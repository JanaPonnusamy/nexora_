// Bedside-monitor progress for every long task in MediQ -- the web Sync
// Dashboard's trace (frontend/src/components/sync/SyncPulse.tsx).
//
// The beat is a fixed PQRST complex; only its RATE and STRENGTH change: while
// the task keeps moving (moveKey changes) the rhythm is steady and strong, and
// after STALL_MS without movement it drops to a slow, low, amber beat. Without
// a moveKey (a plain wait, e.g. an export) it simply beats steadily. A thin bar
// along the bottom of the screen shows pct, or sweeps when pct is unknown.
import React, { useEffect, useRef } from 'react';
import './pulse.css';

const SWEEP_PX_PER_SEC = 70;
const SAMPLES_PER_PX = 2;
const SAMPLE_RATE = SWEEP_PX_PER_SEC * SAMPLES_PER_PX;
const GAP_PX = 9;
const STALL_MS = 25000;

// PQRST template: [centre seconds after beat start, sigma seconds, amplitude]
const WAVES = [
  [0.07, 0.022, 0.13],
  [0.155, 0.008, -0.14],
  [0.18, 0.0095, 1],
  [0.205, 0.011, -0.3],
  [0.4, 0.042, 0.3],
];

function ecg(t) {
  let v = 0;
  WAVES.forEach(([c, s, a]) => {
    const d = (t - c) / s;
    if (d > -5 && d < 5) v += a * Math.exp(-0.5 * d * d);
  });
  return v;
}

function targetRhythm(stalled) {
  return stalled ? { bpm: 42, amp: 0.45 } : { bpm: 84, amp: 0.9 };
}

function cssColor(el, name, fallback) {
  const v = getComputedStyle(el).getPropertyValue(name).trim();
  return v || fallback;
}

export function PulseTrace({ moveKey }) {
  const canvasRef = useRef(null);
  const lastMoveRef = useRef({ key: moveKey, at: Date.now() });

  // Any change of moveKey counts as movement; the draw loop reads refs only.
  useEffect(() => {
    if (lastMoveRef.current.key !== moveKey) lastMoveRef.current = { key: moveKey, at: Date.now() };
  }, [moveKey]);

  useEffect(() => {
    const canvas = canvasRef.current;
    const ctx = canvas?.getContext('2d');
    if (!ctx) return undefined;

    let raf = 0;
    let w = 0;
    let h = 0;
    let buf = new Float32Array(0);
    let head = 0;
    let sinceBeat = 0;
    let interval = SAMPLE_RATE;
    let bpm = 84;
    let amp = 0.9;
    let acc = 0;
    let prev = performance.now();
    let colors = { ok: '#14b8a6', warn: '#f59e0b', grid: 'rgba(20,184,166,0.10)' };
    let colorCheckedAt = 0;
    let breath = 0;

    const resize = () => {
      const rect = canvas.getBoundingClientRect();
      const dpr = Math.min(window.devicePixelRatio || 1, 2);
      const nw = Math.max(40, Math.round(rect.width));
      const nh = Math.max(16, Math.round(rect.height));
      if (nw === w && nh === h) return;
      w = nw;
      h = nh;
      canvas.width = Math.round(w * dpr);
      canvas.height = Math.round(h * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
      buf = new Float32Array(w * SAMPLES_PER_PX).fill(NaN);
      head = 0;
    };

    // No moveKey = nothing to watch, so never "stalled".
    const stalledNow = () => moveKey !== undefined && Date.now() - lastMoveRef.current.at > STALL_MS;
    const readColors = () => {
      colors = {
        ok: cssColor(canvas, '--ntm-bright-teal', colors.ok),
        warn: cssColor(canvas, '--ntm-warning', colors.warn),
        grid: cssColor(canvas, '--ntm-pulse-grid', colors.grid),
      };
    };

    const write = (n) => {
      const len = buf.length;
      for (let i = 0; i < n; i += 1) {
        if (sinceBeat >= interval) {
          sinceBeat = 0;
          interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE));
        }
        breath += (2 * Math.PI * 0.22) / SAMPLE_RATE; // slow baseline wander
        buf[head] = ecg(sinceBeat / SAMPLE_RATE) * amp + Math.sin(breath) * 0.025;
        sinceBeat += 1;
        head = (head + 1) % len;
      }
      for (let g = 0; g < GAP_PX * SAMPLES_PER_PX; g += 1) buf[(head + g) % len] = NaN;
    };

    const draw = (stalled) => {
      ctx.clearRect(0, 0, w, h);
      ctx.strokeStyle = colors.grid;
      ctx.lineWidth = 1;
      ctx.beginPath();
      for (let x = 0.5; x < w; x += 10) { ctx.moveTo(x, 0); ctx.lineTo(x, h); }
      for (let y = 0.5; y < h; y += 8) { ctx.moveTo(0, y); ctx.lineTo(w, y); }
      ctx.stroke();

      const len = buf.length;
      if (!len) return;
      const base = h * 0.66;
      const scale = h * 0.56;
      const color = stalled ? colors.warn : colors.ok;
      ctx.strokeStyle = color;
      ctx.lineWidth = 1.5;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'butt';

      // Oldest -> newest in bands so the tail fades like phosphor.
      const BANDS = 10;
      for (let b = 0; b < BANDS; b += 1) {
        const from = Math.floor((b * len) / BANDS);
        const to = Math.floor(((b + 1) * len) / BANDS);
        ctx.globalAlpha = 0.12 + 0.88 * ((b + 1) / BANDS) ** 1.6;
        ctx.beginPath();
        let pen = false;
        for (let k = from; k <= to && k < len; k += 1) {
          const idx = (head + k) % len;
          const v = buf[idx];
          if (Number.isNaN(v)) { pen = false; continue; } // eslint-disable-line no-continue
          const x = idx / SAMPLES_PER_PX;
          const y = base - v * scale;
          if (!pen || idx === 0) { ctx.moveTo(x, y); pen = true; } else ctx.lineTo(x, y);
        }
        ctx.stroke();
      }
      ctx.globalAlpha = 1;

      const last = buf[(head - 1 + len) % len];
      if (!Number.isNaN(last)) {
        ctx.save();
        ctx.shadowColor = color;
        ctx.shadowBlur = 8;
        ctx.fillStyle = color;
        ctx.beginPath();
        ctx.arc(((head - 1 + len) % len) / SAMPLES_PER_PX, base - last * scale, 2, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    };

    const frame = (now) => {
      resize();
      if (now - colorCheckedAt > 1000) {
        colorCheckedAt = now;
        readColors();
      }
      const stalled = stalledNow();
      const target = targetRhythm(stalled);
      const dt = Math.min(0.1, (now - prev) / 1000);
      prev = now;
      const k = 1 - Math.exp(-dt / 1.5); // ease so a change never makes the beat jump
      bpm += (target.bpm - bpm) * k;
      amp += (target.amp - amp) * k;
      acc += dt * SAMPLE_RATE;
      const n = Math.floor(acc);
      acc -= n;
      if (n > 0) write(n);
      draw(stalled);
      raf = requestAnimationFrame(frame);
    };

    resize();
    interval = Math.max(1, Math.round((60 / bpm) * SAMPLE_RATE));
    if (window.matchMedia?.('(prefers-reduced-motion: reduce)').matches) {
      // Static strip: one full sweep, no animation.
      readColors();
      write(buf.length - GAP_PX * SAMPLES_PER_PX);
      draw(stalledNow());
      return undefined;
    }
    raf = requestAnimationFrame(frame);
    return () => cancelAnimationFrame(raf);
    // moveKey is read through lastMoveRef; only "watched or not" matters here.
  }, [moveKey === undefined]); // eslint-disable-line react-hooks/exhaustive-deps

  return <canvas ref={canvasRef} className="ntm-pulse-trace" aria-hidden="true" />;
}

/**
 * Monitor screen with an optional readout.
 *   pct   0-100, or null/undefined for an unknown length (the bar sweeps)
 *   main  big readout text (defaults to "<pct>%" when pct is known)
 *   sub   small readout text under it
 *   size  'sm' (table cell) | 'md' (loading line) | 'lg' (centred card)
 */
export function PulseMonitor({ pct, main, sub, moveKey, size = 'sm', label }) {
  const known = typeof pct === 'number' && Number.isFinite(pct);
  const value = known ? Math.min(100, Math.max(0, Math.round(pct))) : null;
  const big = main ?? (known ? `${value}%` : null);
  return (
    <span className={`ntm-monitor ntm-monitor--${size}`} role="progressbar" aria-valuemin={0} aria-valuemax={100}
      aria-valuenow={known ? value : undefined} aria-label={label || (known ? `${value}%` : 'Working')}>
      <span className="ntm-monitor__screen">
        <PulseTrace moveKey={moveKey} />
        <span className={`ntm-monitor__fill${known ? '' : ' ntm-monitor__fill--sweep'}`} style={known ? { width: `${value}%` } : undefined} />
      </span>
      {(big || sub) && (
        <span className="ntm-monitor__read">
          {big && <strong>{big}</strong>}
          {sub && <span>{sub}</span>}
        </span>
      )}
    </span>
  );
}
