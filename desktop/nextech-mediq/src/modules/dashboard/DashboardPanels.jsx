import React from 'react';
import { Icon } from '../../ui/icons.jsx';
import { Icon3D } from '../../ui/icons3d.jsx';
import {
  formatCompactInr, formatPercent, barWidths, classTone, activityKind, humanizeAction, relativeTime,
} from './dashboardModel.js';

// Shared frame: title row, then skeleton / error / forbidden / content.
export function Panel({ title, hint, status, error, onRetry, actions, icon, className = '', children }) {
  let body = children;
  if (status === 'loading' && !children) body = <Skeleton rows={4} />;
  if (status === 'forbidden') {
    body = <p className="ntm-dash__note"><Icon name="lock" size={14} /> Not available for your role.</p>;
  }
  if (status === 'error') {
    body = (
      <div className="ntm-dash__error" role="alert">
        <p>{error || 'Could not load this report.'}</p>
        {onRetry ? <button type="button" className="ntm-dash__btn" onClick={onRetry}>Try again</button> : null}
      </div>
    );
  }
  return (
    <section className={`ntm-dash__panel ${className}`.trim()}>
      <header className="ntm-dash__panel-head">
        <div className="ntm-dash__panel-title">
          {icon ? <span className="ntm-dash__panel-icon"><Icon name={icon} size={14} /></span> : null}
          <div>
            <h3>{title}</h3>
            {hint ? <p>{hint}</p> : null}
          </div>
        </div>
        {actions}
      </header>
      {body}
    </section>
  );
}

export function Skeleton({ rows = 3 }) {
  return (
    <div className="ntm-dash__skeleton" aria-busy="true" aria-label="Loading">
      {Array.from({ length: rows }, (_, i) => <span key={i} style={{ width: `${92 - i * 12}%` }} />)}
    </div>
  );
}

export function KpiTile({ label, value, sub, tone = 'accent', icon, status, error }) {
  const loading = status === 'loading' || status === 'idle';
  return (
    <article className={`ntm-dash__kpi ntm-dash__kpi--${tone}`} data-tip={status === 'error' ? error : undefined}>
      <span className="ntm-dash__kpi-icon"><Icon name={icon} size={16} /></span>
      <span className="ntm-dash__kpi-label">{label}</span>
      {loading ? <span className="ntm-dash__skel-line ntm-dash__skel-line--lg" /> : (
        <strong className="ntm-dash__kpi-value">{status === 'error' ? '—' : value}</strong>
      )}
      {loading ? <span className="ntm-dash__skel-line" /> : (
        <span className="ntm-dash__kpi-sub">{status === 'error' ? 'Could not load' : sub}</span>
      )}
    </article>
  );
}

// Sales and purchase bars per store; hover shows the full breakdown.
export function PairedBars({ rows }) {
  const widths = barWidths(rows.flatMap((row) => [row.a, row.b]));
  return (
    <ul className="ntm-dash__bars">
      {rows.map((row, i) => {
        const ratio = row.a ? (row.b / row.a) * 100 : null;
        const tip = `${row.title || row.label}\nSales ${formatCompactInr(row.a)}\nPurchase ${formatCompactInr(row.b)}${ratio === null ? '' : `\nPurchase is ${ratio.toFixed(0)}% of sales`}`;
        return (
          <li key={row.label} data-tip={tip}>
            <span className="ntm-dash__bar-label">{row.label}</span>
            <div className="ntm-dash__bar-pair">
              <div className="ntm-dash__bar ntm-dash__bar--a" style={{ width: `${widths[i * 2]}%` }} />
              <div className="ntm-dash__bar ntm-dash__bar--b" style={{ width: `${widths[i * 2 + 1]}%` }} />
            </div>
            <span className="ntm-dash__bar-values">
              <b>{formatCompactInr(row.a)}</b>
              <i>{formatCompactInr(row.b)}</i>
            </span>
          </li>
        );
      })}
    </ul>
  );
}

// One bar per store; `share` (0-1) paints the non-moving part in the risk colour.
export function ShareBars({ rows }) {
  const widths = barWidths(rows.map((row) => row.value));
  return (
    <ul className="ntm-dash__bars">
      {rows.map((row, i) => (
        <li key={row.label} data-tip={row.tip}>
          <span className="ntm-dash__bar-label">{row.label}</span>
          <div className="ntm-dash__bar-track">
            <div className="ntm-dash__bar ntm-dash__bar--a" style={{ width: `${widths[i]}%` }}>
              {row.share ? <span className="ntm-dash__bar-risk" style={{ width: `${Math.min(100, row.share * 100)}%` }} /> : null}
            </div>
          </div>
          <span className="ntm-dash__bar-values"><b>{formatCompactInr(row.value)}</b></span>
        </li>
      ))}
    </ul>
  );
}

// A segmented bar plus a legend: where the selected store's stock value sits.
export function StockMix({ rows }) {
  return (
    <div className="ntm-dash__mix">
      <div className="ntm-dash__mix-bar" role="img" aria-label="Stock value by movement class">
        {rows.map((row) => (
          <span key={row.key} className={`tone-${classTone(row.key)}`} style={{ width: `${row.pct}%` }}
            data-tip={`${row.label}\n${formatCompactInr(row.value)} · ${row.pct.toFixed(1)}%\n${row.products.toLocaleString('en-IN')} products`} />
        ))}
      </div>
      <ul className="ntm-dash__mix-legend">
        {rows.map((row) => (
          <li key={row.key}>
            <i className={`tone-${classTone(row.key)}`} />
            <span className="name">{row.label}</span>
            <span className="num">{formatCompactInr(row.value)}</span>
            <span className="pct">{row.pct.toFixed(1)}%</span>
          </li>
        ))}
      </ul>
    </div>
  );
}

// Line chart in HTML + SVG: axis labels and hover points are HTML so text is never stretched.
export function TrendChart({ points }) {
  if (points.length < 2) return <p className="ntm-dash__note">Not enough history yet.</p>;
  const values = points.map((p) => p.value);
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = max - min || 1;
  const xy = points.map((p, i) => ({
    ...p,
    x: (i / (points.length - 1)) * 100,
    y: ((p.value - min) / span) * 100,
  }));
  const line = xy.map((p) => `${p.x},${100 - p.y}`).join(' ');
  const last = points[points.length - 1];
  const first = points[0];
  const change = first.value ? ((last.value - first.value) / first.value) * 100 : null;
  return (
    <div className="ntm-dash__trend">
      <div className="ntm-dash__trend-head">
        <strong>{formatCompactInr(last.value)}</strong>
        {change === null ? null : (
          <span className={`ntm-dash__chip ${change >= 0 ? 'is-up' : 'is-down'}`}>{change >= 0 ? '▲' : '▼'} {formatPercent(Math.abs(change))} <small>vs {first.label}</small></span>
        )}
      </div>
      <div className="ntm-dash__trend-plot">
        <span className="ntm-dash__trend-y top">{formatCompactInr(max)}</span>
        <span className="ntm-dash__trend-y bottom">{formatCompactInr(min)}</span>
        <svg viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden="true">
          <line x1="0" y1="0" x2="100" y2="0" className="grid" />
          <line x1="0" y1="50" x2="100" y2="50" className="grid" />
          <line x1="0" y1="100" x2="100" y2="100" className="grid" />
          <polygon points={`${line} 100,100 0,100`} className="area" />
          <polyline points={line} className="line" />
        </svg>
        {xy.map((p) => (
          <span key={p.label} className="ntm-dash__trend-dot" style={{ left: `${p.x}%`, bottom: `${p.y}%` }}
            data-tip={`${p.label}\n${formatCompactInr(p.value)}`} tabIndex={0} />
        ))}
      </div>
      <div className="ntm-dash__trend-x">
        {points.map((p) => <span key={p.label}>{p.label}</span>)}
      </div>
    </div>
  );
}

export function ChangeChip({ value }) {
  if (value === null || value === undefined || Number.isNaN(Number(value))) return <span className="ntm-dash__chip">—</span>;
  const n = Number(value);
  return <span className={`ntm-dash__chip ${n >= 0 ? 'is-up' : 'is-down'}`}>{n >= 0 ? '▲' : '▼'} {formatPercent(Math.abs(n))}</span>;
}

export function Timeline({ items }) {
  return (
    <ol className="ntm-dash__timeline">
      {items.map((it) => {
        const kind = activityKind(it);
        return (
          <li key={it.log_id}>
            <span className={`ntm-dash__tl-icon tone-${kind.tone}`}><Icon name={kind.icon} size={13} /></span>
            <div className="ntm-dash__tl-body">
              <p><b>{it.actor_name || it.actor_email || 'System'}</b> {humanizeAction(it.action)}</p>
              <small>{it.target_label || it.target_type || it.category || ''}</small>
            </div>
            <time dateTime={it.timestamp} title={it.timestamp ? new Date(it.timestamp).toLocaleString('en-IN') : ''}>
              {relativeTime(it.timestamp)}
            </time>
          </li>
        );
      })}
    </ol>
  );
}

// Shown until the heavy report is requested; explains why it is not automatic.
export function OnDemandPrompt({ onLoad }) {
  return (
    <div className="ntm-dash__ondemand">
      <Icon3D name="supplier" size={44} />
      <div>
        <h4>Supplier ranking loads on request</h4>
        <p>
          This report scans every store's stock and sales, so it takes about a minute. It is not run automatically when you
          open the dashboard, and the result is kept for 30 minutes.
        </p>
        <button type="button" className="ntm-dash__btn ntm-dash__btn--primary" onClick={onLoad}>Load supplier snapshot</button>
      </div>
    </div>
  );
}
