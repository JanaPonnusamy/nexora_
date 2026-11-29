import React from 'react';
import { Icon } from '../../ui/icons.jsx';
import {
  formatCompactInr, formatPercent, barWidths, classTone, activityKind, humanizeAction, relativeTime,
  niceTicks, stockCoverDays, percentOf,
} from './dashboardModel.js';

// Shared frame: title row, then skeleton / error / forbidden / content.
// `live` is the usePanel result: while saved data is on screen it says how old
// it is, that a refresh is running, or that the last refresh failed.
export function Panel({ title, hint, status, error, onRetry, actions, icon, className = '', live, children }) {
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
        <div className="ntm-dash__panel-actions">
          <Freshness live={live} />
          {actions}
        </div>
      </header>
      {body}
    </section>
  );
}

function Freshness({ live }) {
  if (!live || live.status !== 'ready' || !live.updatedAt) return null;
  if (live.refreshing) {
    return <span className="ntm-dash__fresh is-busy" title="Showing the last saved result while it refreshes"><i />Refreshing</span>;
  }
  if (live.error) {
    return (
      <button type="button" className="ntm-dash__fresh is-bad" onClick={live.reload}
        title={`Refresh failed: ${live.error}. Showing data from ${new Date(live.updatedAt).toLocaleString('en-IN')}. Click to retry.`}>
        <i />Saved {relativeTime(live.updatedAt)}
      </button>
    );
  }
  const age = Date.now() - live.updatedAt;
  if (age < 2 * 60 * 1000) return null;
  return (
    <button type="button" className="ntm-dash__fresh" onClick={live.reload} title="Click to refresh now">
      Updated {relativeTime(live.updatedAt)}
    </button>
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

// Series of the store chart, in fixed order (colour follows the series, never
// its rank), matching the Procurement workspace: sales green, purchase blue,
// closing stock red.
const STORE_SERIES = [
  { key: 'sales', label: 'Sales', cls: 's1' },
  { key: 'purchase', label: 'Purchase', cls: 's2' },
  { key: 'stock', label: 'Closing stock', cls: 's3' },
];

// Short axis label: "₹20 L", "₹1.5 Cr".
function axisInr(v) {
  if (v >= 1e7) return `₹${+(v / 1e7).toFixed(1)} Cr`;
  if (v >= 1e5) return `₹${+(v / 1e5).toFixed(0)} L`;
  if (v >= 1e3) return `₹${+(v / 1e3).toFixed(0)} K`;
  return `₹${v}`;
}

function storeTip(row, daysElapsed) {
  const cover = stockCoverDays(row.stock, row.sales, row.gp, daysElapsed);
  const ratio = percentOf(row.purchase, row.sales);
  return [
    row.title || row.label,
    `Sales ${formatCompactInr(row.sales)}`,
    `Purchase ${formatCompactInr(row.purchase)}${ratio === null ? '' : ` (${ratio.toFixed(0)}% of sales)`}`,
    `Closing stock ${formatCompactInr(row.stock)}${cover === null ? '' : ` (~${Math.round(cover)} days of sales)`}`,
  ].join('\n');
}

// Grouped columns per store on ONE ₹ axis: sales, purchase and closing stock.
// Totals double as the legend; each store group has a hover/focus tooltip;
// `view="table"` shows the same numbers as a table (light-theme orange/aqua sit
// under 3:1 contrast, so the values are always reachable as text too).
export function StoreColumns({ rows, view = 'chart', daysElapsed = 1 }) {
  const totals = STORE_SERIES.map((s) => ({ ...s, value: rows.reduce((t, r) => t + (Number(r[s.key]) || 0), 0) }));
  const max = Math.max(0, ...rows.flatMap((r) => STORE_SERIES.map((s) => Number(r[s.key]) || 0)));
  const ticks = niceTicks(max);
  const top = ticks[ticks.length - 1] || 1;
  return (
    <div className="ntm-dash__cols">
      <div className="ntm-dash__cols-totals">
        {totals.map((t) => (
          <div key={t.key} className={`ntm-dash__cols-total ${t.cls}`}>
            <span><i className={`sw ${t.cls}`} />{t.label}</span>
            <b>{formatCompactInr(t.value)}</b>
          </div>
        ))}
      </div>
      {view === 'table' ? (
        <table className="ntm-dash__table">
          <thead><tr>
            <th>Store</th>
            <th><i className="sw s1" />Sales</th>
            <th><i className="sw s2" />Purchase</th>
            <th>Purch. %</th>
            <th><i className="sw s3" />Closing stock</th>
            <th>Stock cover</th>
          </tr></thead>
          <tbody>
            {rows.map((r) => {
              const cover = stockCoverDays(r.stock, r.sales, r.gp, daysElapsed);
              return (
                <tr key={r.label}>
                  <td title={r.title}>{r.label}</td>
                  <td className="v s1"><b>{formatCompactInr(r.sales)}</b></td>
                  <td className="v s2">{formatCompactInr(r.purchase)}</td>
                  <td className="muted">{formatPercent(percentOf(r.purchase, r.sales), 0)}</td>
                  <td className="v s3">{formatCompactInr(r.stock)}</td>
                  <td className="muted">{cover === null ? '—' : `${Math.round(cover)} d`}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      ) : (
        <div className="ntm-dash__cols-plot" role="img"
          aria-label={`Sales, purchase and closing stock for ${rows.length} stores. Use the Table view for the values.`}>
          <div className="ntm-dash__cols-area">
            {ticks.map((t) => (
              <div key={t} className="ntm-dash__cols-tick" style={{ bottom: `${(t / top) * 100}%` }}>
                <span>{axisInr(t)}</span>
              </div>
            ))}
            <div className="ntm-dash__cols-groups">
              {rows.map((r) => (
                <div key={r.label} className="ntm-dash__cols-group" data-tip={storeTip(r, daysElapsed)} tabIndex={0}>
                  <div className="bars">
                    {STORE_SERIES.map((s) => (
                      <span key={s.key} className={`bar ${s.cls}`}
                        style={{ height: `${Math.max(0, ((Number(r[s.key]) || 0) / top) * 100)}%` }} />
                    ))}
                  </div>
                  <span className="x">{r.label}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      )}
    </div>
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
