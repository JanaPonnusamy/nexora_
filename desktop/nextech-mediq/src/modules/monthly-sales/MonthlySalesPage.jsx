// Monthly Sales Analysis -- tenant-wide store x month report (Pharmacy Reports,
// rebuilt natively for MediQ).
//   * Trend Matrix: every store for the last 6 / 12 months (or a custom range),
//     switchable metric, heat-shaded cells, MoM growth, sparkline, share,
//     best/worst month, run-rate projection for the running month.
//   * Compare Months: any two months side by side, per store, with deltas.
//   * Store drill-down: click a store for its month chart and full metric table.
// Read-only. Data from /api/procurement/reports/{matrix,compare}.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  monthlySalesMatrix, monthlySalesCompare,
  monthlySalesMatrixExcel, monthlySalesCompareExcel,
} from '../../services/legacyOrderService.js';
import {
  METRICS, PRESETS, presetRange, monthLabel, fmtMoney, fmtPct, fmtMetric, heat,
  sortStores, compareDelta,
} from './monthlySalesView.js';
import './monthlySales.css';

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function Growth({ value, suffix = '%' }) {
  if (value === null || value === undefined) return <span className="ms-muted">-</span>;
  const cls = value > 0 ? 'ms-up' : value < 0 ? 'ms-down' : 'ms-muted';
  return <span className={cls}>{value > 0 ? '▲' : value < 0 ? '▼' : ''} {Math.abs(value).toFixed(1)}{suffix}</span>;
}

function Spark({ values }) {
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

function Kpi({ label, value, sub }) {
  return (
    <div className="ms-kpi">
      <div className="ms-kpi__label">{label}</div>
      <div className="ms-kpi__value">{value}</div>
      {sub ? <div className="ms-kpi__sub">{sub}</div> : null}
    </div>
  );
}

function StoreDrill({ store, months, onClose }) {
  const cells = store.Months;
  const max = Math.max(...cells.map((c) => c.Sales), 1);
  return (
    <div className="ms-drill">
      <div className="ms-drill__head">
        <div>
          <strong>{store.Store}</strong> <span className="ms-muted">({store.StoreCode})</span>
          <div className="ms-note">
            Best {store.BestMonth ? `${monthLabel(store.BestMonth.Month)} (${fmtMoney(store.BestMonth.Sales)})` : '-'}
            {' · '}Worst {store.WorstMonth ? `${monthLabel(store.WorstMonth.Month)} (${fmtMoney(store.WorstMonth.Sales)})` : '-'}
            {' · '}Trend <Growth value={store.TrendPercent} />
          </div>
        </div>
        <button type="button" className="ntm-button" onClick={onClose}>Close</button>
      </div>
      <div className="ms-bars">
        {cells.map((c) => (
          <div key={c.Month} className="ms-bar" title={`${monthLabel(c.Month)}: ${fmtMoney(c.Sales)}`}>
            <div className="ms-bar__val">{fmtMoney(c.Sales, true)}</div>
            <div className="ms-bar__col">
              <div className={`ms-bar__fill${c.Partial ? ' is-partial' : ''}`} style={{ height: `${(c.Sales / max) * 100}%` }} />
            </div>
            <div className="ms-bar__lbl">{monthLabel(c.Month, true)}</div>
          </div>
        ))}
      </div>
      <div className="ms-tablewrap">
        <table className="ms-table">
          <thead>
            <tr>
              <th className="ms-left">Month</th>
              {['Sales', 'MoM', 'Avg/Day', 'Purchase', 'GP', 'GP %', 'Closing Stock', 'Pending'].map((h) => <th key={h}>{h}</th>)}
            </tr>
          </thead>
          <tbody>
            {cells.map((c) => (
              <tr key={c.Month}>
                <td className="ms-left">{monthLabel(c.Month)}{c.Partial ? <span className="ms-tag">running</span> : null}</td>
                <td>{fmtMoney(c.Sales)}</td>
                <td><Growth value={c.MoMPercent} /></td>
                <td>{fmtMoney(c.AvgDailySales)}</td>
                <td>{fmtMoney(c.Purchase)}</td>
                <td>{fmtMoney(c.GP)}</td>
                <td>{fmtPct(c.GPPercent)}</td>
                <td>{fmtMoney(c.ClosingStock)}</td>
                <td>{fmtMoney(c.PendingAmount)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {cells.some((c) => c.Projected) ? (
        <div className="ms-note">
          Running month projection at current daily rate: {fmtMoney(cells.find((c) => c.Projected)?.Projected)} (not included in best/worst/trend).
        </div>
      ) : null}
      <span hidden>{months.length}</span>
    </div>
  );
}

function TrendTab({ tenantId, source }) {
  const [preset, setPreset] = useState('LAST_6');
  const [custom, setCustom] = useState({ from: '', to: '' });
  const [metric, setMetric] = useState('Sales');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState({ key: 'TotalSales', dir: -1 });
  const [drill, setDrill] = useState(null);
  const [exporting, setExporting] = useState(false);

  const range = useMemo(() => presetRange(preset, custom), [preset, custom]);

  const run = useCallback(async () => {
    if (!tenantId || !range.from || !range.to) return;
    setLoading(true);
    setError('');
    setDrill(null);
    try {
      setData(await monthlySalesMatrix(tenantId, range.from, range.to, source));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the report');
    } finally {
      setLoading(false);
    }
  }, [tenantId, range.from, range.to, source]);

  useEffect(() => { run(); }, [run]);

  const metricDef = METRICS.find((m) => m.key === metric) || METRICS[0];
  const stores = useMemo(() => {
    if (!data) return [];
    const q = filter.trim().toLowerCase();
    const ok = data.stores.filter((s) => s.Status === 'Success'
      && (!q || `${s.Store} ${s.StoreCode}`.toLowerCase().includes(q)));
    return sortStores(ok, sort);
  }, [data, filter, sort]);
  const failed = data ? data.stores.filter((s) => s.Status !== 'Success') : [];
  const totals = data?.totals || [];
  const latest = totals[totals.length - 1];
  const completed = totals.filter((t) => !t.Partial);
  const lastFull = completed[completed.length - 1];
  const prevFull = completed[completed.length - 2];

  const onSort = (key) => setSort((s) => (s.key === key ? { key, dir: -s.dir } : { key, dir: -1 }));
  const arrow = (key) => (sort.key === key ? (sort.dir > 0 ? ' ▲' : ' ▼') : '');

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await monthlySalesMatrixExcel(tenantId, range.from, range.to, metric, source), `Monthly_${metric}_${range.from}_to_${range.to}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <div className="ms-bar-controls">
        <label className="ms-field">Period
          <select value={preset} onChange={(e) => setPreset(e.target.value)}>
            {PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
        </label>
        {preset === 'CUSTOM' ? (
          <>
            <label className="ms-field">From<input type="month" value={custom.from} onChange={(e) => setCustom((c) => ({ ...c, from: e.target.value }))} /></label>
            <label className="ms-field">To<input type="month" value={custom.to} onChange={(e) => setCustom((c) => ({ ...c, to: e.target.value }))} /></label>
          </>
        ) : null}
        <label className="ms-field">Metric
          <select value={metric} onChange={(e) => setMetric(e.target.value)}>
            {METRICS.map((m) => <option key={m.key} value={m.key}>{m.label}</option>)}
          </select>
        </label>
        <label className="ms-field">Find store<input placeholder="Name or code" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
        <div className="ms-actions">
          <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
        </div>
      </div>

      {error ? <div className="ms-error" role="alert">{error}</div> : null}
      {loading && !data ? <div className="ms-note">Reading every store's monthly statistics… a 12-month run over many stores can take a little while.</div> : null}

      {data ? (
        <>
          <div className="ms-kpis">
            <Kpi label={`Total sales (${data.months.length} mo)`} value={fmtMoney(data.summary.TotalSales)} sub={`${data.summary.StoresIncluded} stores`} />
            <Kpi label={lastFull ? `Last full month · ${monthLabel(lastFull.Month)}` : 'Last full month'} value={fmtMoney(lastFull?.Sales)} sub={prevFull ? <>vs {monthLabel(prevFull.Month, true)} <Growth value={lastFull.MoMPercent} /></> : null} />
            <Kpi label="GP % (last full)" value={fmtPct(lastFull?.GPPercent)} sub={lastFull ? `GP ${fmtMoney(lastFull.GP)}` : null} />
            <Kpi label="Closing stock (latest)" value={fmtMoney(latest?.ClosingStock)} sub={`Pending ${fmtMoney(latest?.PendingAmount)}`} />
            <Kpi label="Top growers" value={<span className="ms-list">{data.summary.TopGrowers.map((g) => <span key={g.Store}>{g.Store} <Growth value={g.TrendPercent} /></span>)}</span>} />
            <Kpi label="Top decliners" value={<span className="ms-list">{data.summary.TopDecliners.map((g) => <span key={g.Store}>{g.Store} <Growth value={g.TrendPercent} /></span>)}</span>} />
          </div>

          <div className="ms-tablewrap ms-tablewrap--tall">
            <table className="ms-table">
              <thead>
                <tr>
                  <th className="ms-left ms-sticky" onClick={() => onSort('Store')}>Store{arrow('Store')}</th>
                  {data.months.map((m, i) => (
                    <th key={m} onClick={() => onSort(`m:${i}`)} title="Sort by this month">{monthLabel(m, true)}{totals[i]?.Partial ? '*' : ''}{arrow(`m:${i}`)}</th>
                  ))}
                  <th onClick={() => onSort('AvgMonthlySales')}>Avg / mo{arrow('AvgMonthlySales')}</th>
                  <th onClick={() => onSort('TrendPercent')}>Trend{arrow('TrendPercent')}</th>
                  <th onClick={() => onSort('SharePercent')}>Share{arrow('SharePercent')}</th>
                  <th>Shape</th>
                </tr>
              </thead>
              <tbody>
                {stores.map((s) => {
                  const vals = s.Months.map((c) => c[metric]);
                  return (
                    <tr key={s.StoreId} className="ms-row" onClick={() => setDrill(s)}>
                      <td className="ms-left ms-sticky">{s.Store} <span className="ms-muted">{s.StoreCode}</span></td>
                      {s.Months.map((c, i) => (
                        <td key={c.Month} style={heat(vals, c[metric], metricDef.good)} title={c.MoMPercent == null ? '' : `MoM ${c.MoMPercent}%`}>
                          {c.HasData ? fmtMetric(c[metric], metricDef) : <span className="ms-muted">-</span>}
                          {metric === 'Sales' && i > 0 && c.MoMPercent != null ? <small className={c.MoMPercent >= 0 ? 'ms-up' : 'ms-down'}>{c.MoMPercent >= 0 ? '+' : ''}{c.MoMPercent.toFixed(0)}%</small> : null}
                        </td>
                      ))}
                      <td>{fmtMoney(s.AvgMonthlySales)}</td>
                      <td><Growth value={s.TrendPercent} /></td>
                      <td>{fmtPct(s.SharePercent)}</td>
                      <td><Spark values={s.Months.map((c) => c.Sales)} /></td>
                    </tr>
                  );
                })}
              </tbody>
              <tfoot>
                <tr className="ms-foot">
                  <td className="ms-left ms-sticky">All stores</td>
                  {totals.map((t) => <td key={t.Month}>{fmtMetric(t[metric], metricDef)}{metric === 'Sales' && t.MoMPercent != null ? <small className={t.MoMPercent >= 0 ? 'ms-up' : 'ms-down'}>{t.MoMPercent >= 0 ? '+' : ''}{t.MoMPercent.toFixed(0)}%</small> : null}</td>)}
                  <td>{fmtMoney(totals.filter((t) => !t.Partial).reduce((a, t) => a + t.Sales, 0) / Math.max(completed.length, 1))}</td>
                  <td /><td>100%</td><td><Spark values={totals.map((t) => t.Sales)} /></td>
                </tr>
              </tfoot>
            </table>
          </div>
          <div className="ms-note">
            {totals.some((t) => t.Partial) ? '* Month still running - excluded from Avg, Trend, best/worst. ' : ''}
            Trend = average of the later half of months vs the earlier half. Click a store for its drill-down; click a header to sort.
          </div>
          {failed.length ? <div className="ms-error">Could not read: {failed.map((f) => `${f.Store} (${f.Error})`).join('; ')}</div> : null}
          {drill ? <StoreDrill store={drill} months={data.months} onClose={() => setDrill(null)} /> : null}
        </>
      ) : null}
    </>
  );
}

function CompareTab({ tenantId, source }) {
  const now = new Date();
  const key = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  const [a, setA] = useState(key(new Date(now.getFullYear(), now.getMonth() - 2, 1)));
  const [b, setB] = useState(key(new Date(now.getFullYear(), now.getMonth() - 1, 1)));
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sort, setSort] = useState('SalesGrowthPercent');
  const [exporting, setExporting] = useState(false);

  const quick = (type) => {
    const y = now.getFullYear();
    const m = now.getMonth();
    if (type === 'prev') { setA(key(new Date(y, m - 2, 1))); setB(key(new Date(y, m - 1, 1))); }
    if (type === 'mtd') { setA(key(new Date(y, m - 1, 1))); setB(key(now)); }
    if (type === 'yoy') { setA(key(new Date(y - 1, m - 1, 1))); setB(key(new Date(y, m - 1, 1))); }
  };

  const run = useCallback(async () => {
    if (!tenantId || !a || !b) return;
    setLoading(true);
    setError('');
    try {
      setData(await monthlySalesCompare(tenantId, a, b, source));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the comparison');
    } finally {
      setLoading(false);
    }
  }, [tenantId, a, b, source]);

  useEffect(() => { run(); }, [run]);

  const rows = useMemo(() => {
    const ok = (data?.stores || []).filter((s) => s.Status === 'Success');
    return [...ok].sort((x, y) => (y[sort] ?? 0) - (x[sort] ?? 0));
  }, [data, sort]);
  const sm = data?.summary;
  const bestGain = rows[0];
  const worstDrop = rows[rows.length - 1];

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await monthlySalesCompareExcel(tenantId, a, b, source), `Month_Compare_${a}_vs_${b}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <>
      <div className="ms-bar-controls">
        <label className="ms-field">Month A (base)<input type="month" value={a} onChange={(e) => setA(e.target.value)} /></label>
        <label className="ms-field">Month B (compare)<input type="month" value={b} onChange={(e) => setB(e.target.value)} /></label>
        <div className="ms-actions ms-actions--left">
          <button type="button" className="ms-chip" onClick={() => quick('prev')}>Last 2 full months</button>
          <button type="button" className="ms-chip" onClick={() => quick('mtd')}>This month vs last</button>
          <button type="button" className="ms-chip" onClick={() => quick('yoy')}>Same month last year</button>
        </div>
        <label className="ms-field">Rank by
          <select value={sort} onChange={(e) => setSort(e.target.value)}>
            <option value="SalesGrowthPercent">Sales growth %</option>
            <option value="AvgDailySalesGrowthPercent">Avg daily sales growth %</option>
            <option value="StockGrowthPercent">Stock growth %</option>
          </select>
        </label>
        <div className="ms-actions">
          <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
        </div>
      </div>
      {error ? <div className="ms-error" role="alert">{error}</div> : null}
      {sm ? (
        <div className="ms-kpis">
          <Kpi label={`Sales ${monthLabel(a, true)} → ${monthLabel(b, true)}`} value={fmtMoney(sm.SalesB)} sub={<>from {fmtMoney(sm.SalesA)} <Growth value={sm.SalesGrowthPercent} /></>} />
          <Kpi label="Avg daily sales" value={fmtMoney(sm.AvgDailySalesB)} sub={<>from {fmtMoney(sm.AvgDailySalesA)} <Growth value={sm.AvgDailySalesGrowthPercent} /></>} />
          <Kpi label="Closing stock" value={fmtMoney(sm.StockB)} sub={<>from {fmtMoney(sm.StockA)} <Growth value={sm.StockGrowthPercent} /></>} />
          <Kpi label="Pending (supplier)" value={fmtMoney(sm.PendingB)} sub={`from ${fmtMoney(sm.PendingA)}`} />
          <Kpi label="Working-capital impact" value={fmtMoney(sm.WorkingCapitalImpact)} sub="stock up + pending down = cash tied up" />
          <Kpi label="Biggest gain / drop" value={<span className="ms-list"><span>{bestGain?.Store} <Growth value={bestGain?.[sort]} /></span><span>{worstDrop?.Store} <Growth value={worstDrop?.[sort]} /></span></span>} />
        </div>
      ) : null}
      {data ? (
        <div className="ms-tablewrap ms-tablewrap--tall">
          <table className="ms-table">
            <thead>
              <tr>
                <th className="ms-left ms-sticky">Store</th>
                <th>Sales {monthLabel(a, true)}</th><th>Sales {monthLabel(b, true)}</th><th>Δ Sales</th><th>Growth</th>
                <th>Avg/day A</th><th>Avg/day B</th><th>Daily growth</th>
                <th>Stock A</th><th>Stock B</th><th>Stock growth</th>
                <th>Pending A</th><th>Pending B</th><th>Paid-up % B</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((s) => (
                <tr key={s.StoreId}>
                  <td className="ms-left ms-sticky">{s.Store} <span className="ms-muted">{s.StoreCode}</span></td>
                  <td>{fmtMoney(s.SalesA)}</td><td>{fmtMoney(s.SalesB)}</td>
                  <td>{fmtMoney(compareDelta(s.SalesA, s.SalesB))}</td>
                  <td><Growth value={s.SalesGrowthPercent} /></td>
                  <td>{fmtMoney(s.AvgDailySalesA)}</td><td>{fmtMoney(s.AvgDailySalesB)}</td>
                  <td><Growth value={s.AvgDailySalesGrowthPercent} /></td>
                  <td>{fmtMoney(s.StockA)}</td><td>{fmtMoney(s.StockB)}</td>
                  <td><Growth value={s.StockGrowthPercent} /></td>
                  <td>{fmtMoney(s.PendingA)}</td><td>{fmtMoney(s.PendingB)}</td>
                  <td>{fmtPct(s.PaidUpStockPercentB)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : (loading ? <div className="ms-note">Comparing stores…</div> : null)}
    </>
  );
}

export function MonthlySalesPage() {
  const { tenantId, tenants, changeTenant } = useAuth();
  const [tab, setTab] = useState('trend');
  const [source, setSource] = useState('NEXORA');
  const tenantName = (tenants || []).find((t) => String(t.tenant_id) === String(tenantId))?.tenant_name;

  return (
    <PageLayout
      title="Monthly Sales Analysis"
      description={`Month-by-month sales, margin and stock for every store${tenantName ? ` in ${tenantName}` : ''}.`}
      actions={(
        <>
          {(tenants || []).length > 1 ? (
            <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
              {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
            </select>
          ) : null}
          <select className="ms-select" value={source} onChange={(e) => setSource(e.target.value)} aria-label="Data source" title="NEXORA = synced HO data. Store DB = live read from each store, falls back to NEXORA.">
            <option value="NEXORA">Source: NEXORA (synced)</option>
            <option value="STORE_DB">Source: Store DB (live)</option>
          </select>
        </>
      )}
    >
      <div className="ms-screen">
        <div className="ms-tabs">
          <button type="button" className={`ms-chip${tab === 'trend' ? ' active' : ''}`} onClick={() => setTab('trend')}>Trend Matrix</button>
          <button type="button" className={`ms-chip${tab === 'compare' ? ' active' : ''}`} onClick={() => setTab('compare')}>Compare Months</button>
        </div>
        {!tenantId ? <div className="ms-note">Choose a tenant to run the report.</div> : (
          tab === 'trend' ? <TrendTab tenantId={tenantId} source={source} /> : <CompareTab tenantId={tenantId} source={source} />
        )}
      </div>
    </PageLayout>
  );
}

export default MonthlySalesPage;
