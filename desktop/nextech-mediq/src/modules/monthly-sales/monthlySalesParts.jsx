// Small presentational pieces shared by the Monthly Sales Analysis tabs.
import React from 'react';

export function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

export function Growth({ value, suffix = '%' }) {
  if (value === null || value === undefined) return <span className="ms-muted">-</span>;
  const cls = value > 0 ? 'ms-up' : value < 0 ? 'ms-down' : 'ms-muted';
  return <span className={cls}>{value > 0 ? '▲' : value < 0 ? '▼' : ''} {Math.abs(value).toFixed(1)}{suffix}</span>;
}

export function Spark({ values }) {
  const w = 84;
  const h = 22;
  if (!values.length) return null;
  const max = Math.max(...values);
  const min = Math.min(...values);
  const span = max - min || 1;
  const pts = values.map((v, i) => `${(i / Math.max(values.length - 1, 1)) * w},${h - 2 - ((v - min) / span) * (h - 4)}`).join(' ');
  return (
    <svg className="ms-spark" width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
      <polyline points={pts} fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinejoin="round" />
    </svg>
  );
}

export function Kpi({ label, value, sub, tone }) {
  return (
    <div className={`ms-kpi${tone ? ` ms-kpi--${tone}` : ''}`}>
      <div className="ms-kpi__label">{label}</div>
      <div className="ms-kpi__value">{value}</div>
      {sub ? <div className="ms-kpi__sub">{sub}</div> : null}
    </div>
  );
}

// Monthly bar strip; `partial` months render hatched.
export function MonthBars({ cells }) {
  const max = Math.max(...cells.map((c) => c.value), 1);
  return (
    <div className="ms-bars">
      {cells.map((c) => (
        <div key={c.key} className="ms-bar" title={c.title}>
          <div className="ms-bar__val">{c.valueLabel}</div>
          <div className="ms-bar__col">
            <div className={`ms-bar__fill${c.partial ? ' is-partial' : ''}`} style={{ height: `${(Math.max(c.value, 0) / max) * 100}%` }} />
          </div>
          <div className="ms-bar__lbl">{c.label}</div>
        </div>
      ))}
    </div>
  );
}

const MONTH_NAMES = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

// Month + year selects ("YYYY-MM" value). The native month input is awkward
// to drive for a far-back month, so any month from 2020 on is one pick away.
export function MonthPicker({ value, onChange, ariaLabel }) {
  const [y, m] = /^\d{4}-\d{2}$/.test(value || '') ? value.split('-').map(Number) : [new Date().getFullYear(), new Date().getMonth() + 1];
  const last = new Date().getFullYear() + 1;
  const years = [];
  for (let yr = last; yr >= 2020; yr -= 1) years.push(yr);
  const set = (ny, nm) => onChange(`${ny}-${String(nm).padStart(2, '0')}`);
  return (
    <span className="ms-monthpick" role="group" aria-label={ariaLabel}>
      <select value={m} onChange={(e) => set(y, Number(e.target.value))} aria-label={`${ariaLabel || 'Month'} - month`}>
        {MONTH_NAMES.map((n, i) => <option key={n} value={i + 1}>{n}</option>)}
      </select>
      <select value={y} onChange={(e) => set(Number(e.target.value), m)} aria-label={`${ariaLabel || 'Month'} - year`}>
        {years.map((yr) => <option key={yr} value={yr}>{yr}</option>)}
      </select>
    </span>
  );
}
