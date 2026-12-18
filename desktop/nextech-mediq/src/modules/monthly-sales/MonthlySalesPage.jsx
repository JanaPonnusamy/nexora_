// Monthly Sales Analysis -- tenant-wide store x month report (Pharmacy Reports,
// rebuilt natively for MediQ).
//   * Trend Matrix: every store for the last 6 / 12 months (or a custom range),
//     switchable metric, heat-shaded cells, MoM growth, sparkline, share,
//     best/worst month, run-rate projection for the running month.
//   * Compare Months: any two months side by side, per store, with deltas;
//     warehouse (NMW) listed separately and kept out of the network total.
//   * Control Report: store-wise sales / purchase / GP / stock / pending for a
//     range, with watch flags and a per-store monthly analysis (ControlReportTab).
//   * Store drill-down: click a store for its month chart and full metric table.
// Read-only. Data from /api/procurement/reports/{matrix,compare,dashboard,store-analysis}.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  monthlySalesMatrix, monthlySalesCompare,
  monthlySalesMatrixExcel, monthlySalesCompareExcel,
} from '../../services/legacyOrderService.js';
import {
  METRICS, PRESETS, presetRange, monthLabel, fmtMoney, fmtPct, fmtMetric, heat,
  sortStores, isInternalStore, compareRow, compareTotals, compareSummary, summaryToPng, compareReportToPng, growth, effectiveDays, defaultCustomRange,
} from './monthlySalesView.js';
import { Growth, Spark, Kpi, MonthPicker, saveBlob } from './monthlySalesParts.jsx';
import { ControlReportTab } from './ControlReportTab.jsx';
import './monthlySales.css';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';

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

function Delta({ value, bad = false }) {
  const n = Number(value) || 0;
  if (n === 0) return <span className="ms-muted">0</span>;
  const up = n > 0;
  const cls = up !== bad ? 'ms-up' : 'ms-down';
  return <span className={cls}>{up ? '+' : '−'}{fmtMoney(Math.abs(n))}</span>;
}

function TrendTab({ tenantId, source }) {
  const [preset, setPreset] = useState('LAST_6');
  const [custom, setCustom] = useState(defaultCustomRange);
  const [metric, setMetric] = useState('Sales');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState({ key: 'TotalSales', dir: -1 });
  const [drill, setDrill] = useState(null);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting monthly sales…');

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
            <label className="ms-field">From<MonthPicker ariaLabel="From" value={custom.from} onChange={(v) => setCustom((c) => ({ ...c, from: v }))} /></label>
            <label className="ms-field">To<MonthPicker ariaLabel="To" value={custom.to} onChange={(v) => setCustom((c) => ({ ...c, to: v }))} /></label>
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

const SUMMARY_ROWS = [
                      ['Closing stock — stores', 'stockStores'],
                      ['Closing stock — warehouse (NMW)', 'stockWh'],
                      ['Total stock', 'stock', true],
                      ['Supplier pending — stores (NMW dues treated as paid)', 'pendStores', false, true],
                      ['Supplier pending — warehouse (NMW)', 'pendWh', false, true],
                      ['Total supplier pending', 'pending', true, true],
                      ['Net position (stock − pending)', 'net', true],
                    ];

function CompareTab({ tenantId, source, tenantName }) {
  const now = new Date();
  const key = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
  const [a, setA] = useState(key(new Date(now.getFullYear(), now.getMonth() - 2, 1)));
  const [b, setB] = useState(key(new Date(now.getFullYear(), now.getMonth() - 1, 1)));
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [sort, setSort] = useState('SalesGrowthPercent');
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting…');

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

  const [filter, setFilter] = useState('');
  const [view, setView] = useState('sales');

  // Daily rates re-based on elapsed days for a running month; the warehouse
  // is split out so the network total compares like with like.
  const { network, internal, failed } = useMemo(() => {
    const all = (data?.stores || []).map((s) => compareRow(s, data.month_a, data.month_b));
    const ok = all.filter((s) => s.Status === 'Success');
    return {
      network: ok.filter((s) => !isInternalStore(s)),
      internal: ok.filter((s) => isInternalStore(s)),
      failed: all.filter((s) => s.Status !== 'Success'),
    };
  }, [data]);
  const sm = useMemo(() => (data ? compareTotals(network, data.month_a, data.month_b) : null), [data, network]);
  const summary = useMemo(() => (data ? compareSummary(network, internal) : null), [data, network, internal]);
  const ranked = useMemo(() => [...network].sort((x, y) => (y[sort] ?? 0) - (x[sort] ?? 0)), [network, sort]);
  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return q ? ranked.filter((s) => `${s.Store} ${s.StoreCode}`.toLowerCase().includes(q)) : ranked;
  }, [ranked, filter]);
  const bestGain = ranked[0];
  const worstDrop = ranked[ranked.length - 1];
  const growers = network.filter((s) => s.SalesGrowthPercent > 0).length;
  // Labels follow the loaded data, not the inputs being edited.
  const ma = data?.month_a || a;
  const mb = data?.month_b || b;
  const running = data && (effectiveDays(ma) < new Date(Number(ma.slice(0, 4)), Number(ma.slice(5, 7)), 0).getDate()
    || effectiveDays(mb) < new Date(Number(mb.slice(0, 4)), Number(mb.slice(5, 7)), 0).getDate());

  // Each group = one metric: month A, month B, then the difference (shaded).
  const money = (k) => (s) => fmtMoney(s[k]);
  const signed = (k, bad) => (s) => <Delta value={s[k]} bad={bad} />;
  const pctPts = (k) => (s) => <Growth value={s[k]} suffix=" pts" />;
  const la = monthLabel(ma, true);
  const lb = monthLabel(mb, true);
  // Each column carries its raw value + kind too, so the A4 report image
  // (compareReportToPng) is drawn from the same definition as the grid.
  const mcol = (h, k, b) => ({ h, v: money(k), raw: (s) => s[k], kind: 'money', b });
  const dcol = (k, bad) => ({ h: 'Difference', v: signed(k, bad), raw: (s) => s[k], kind: 'delta', bad, d: true });
  const gcol = (k) => ({ h: 'Growth', v: (s) => <Growth value={s[k]} />, raw: (s) => s[k], kind: 'growth', d: true });
  const GROUPS = [
    { key: 'sales', label: 'Sales', colors: ['#1d4ed8', '#dbeafe', '#bfdbfe'], cols: [
      mcol(la, 'SalesA'), mcol(lb, 'SalesB', true), dcol('SalesDelta'), gcol('SalesGrowthPercent')] },
    { key: 'avg', label: 'Avg sales / day', colors: ['#0f766e', '#ccfbf1', '#99f6e4'], cols: [
      mcol(la, 'AvgDailySalesA'), mcol(lb, 'AvgDailySalesB', true),
      { h: 'Difference', v: (s) => <Delta value={s.AvgDailySalesB - s.AvgDailySalesA} />, raw: (s) => s.AvgDailySalesB - s.AvgDailySalesA, kind: 'delta', d: true },
      gcol('AvgDailySalesGrowthPercent')] },
    { key: 'stock', label: 'Closing stock', colors: ['#6d28d9', '#ede9fe', '#ddd6fe'], cols: [
      mcol(la, 'StockA'), mcol(lb, 'StockB', true), dcol('StockDelta'), gcol('StockGrowthPercent')] },
    { key: 'pending', label: 'Supplier pending', colors: ['#b45309', '#fef3c7', '#fde68a'], cols: [
      mcol(la, 'PendingA'), mcol(lb, 'PendingB', true), dcol('PendingDelta', true)] },
    { key: 'paid', label: 'Paid-up stock %', colors: ['#15803d', '#dcfce7', '#bbf7d0'], cols: [
      { h: la, v: (s) => fmtPct(s.PaidUpStockPercentA), raw: (s) => s.PaidUpStockPercentA, kind: 'pct' },
      { h: lb, v: (s) => fmtPct(s.PaidUpStockPercentB), raw: (s) => s.PaidUpStockPercentB, kind: 'pct', b: true },
      { h: 'Change', v: pctPts('PaidUpDelta'), raw: (s) => s.PaidUpDelta, kind: 'pts', d: true }] },
  ];
  const shown = GROUPS.filter((g) => view === 'all' || g.key === view);

  const compareBody = (list) => list.map((s) => (
    <tr key={s.StoreId}>
      <td className="ms-left ms-sticky">{s.Store} <span className="ms-muted">{s.StoreCode}</span></td>
      {shown.map((g) => g.cols.map((c, i) => (
        <td key={`${g.key}${c.h}`} className={`${c.d ? 'ms-diff' : ''}${c.b ? ' ms-bval' : ''}${i === 0 ? ' ms-gstart' : ''}`}>{c.v(s)}</td>
      )))}
    </tr>
  ));

  const compareHead = (
    <thead>
      <tr>
        <th className="ms-left ms-sticky" rowSpan={2}>Store</th>
        {shown.map((g) => <th key={g.key} className="ms-grp ms-gstart" colSpan={g.cols.length}>{g.label}</th>)}
      </tr>
      <tr>
        {shown.map((g) => g.cols.map((c, i) => (
          <th key={`${g.key}${c.h}`} className={`ms-sub${c.d ? ' ms-diff' : ''}${i === 0 ? ' ms-gstart' : ''}`}>{c.h}</th>
        )))}
      </tr>
    </thead>
  );

  const totalRow = sm ? {
    ...sm,
    Store: 'Network total',
    StoreId: 'total',
    PaidUpDelta: sm.PaidUpDelta,
  } : null;

  // Everything on the screen as one A4-landscape image (every metric group,
  // whatever the Show filter), for print or WhatsApp.
  const downloadReportImage = async () => {
    if (!sm) return;
    const blob = await compareReportToPng({
      title: `Store comparison — ${monthLabel(ma)} vs ${monthLabel(mb)}`,
      subtitle: `${tenantName ? `${tenantName} · ` : ''}${network.length} stores + warehouse · source ${source === 'STORE_DB' ? 'Store DB (live)' : 'NEXORA (synced)'} · shaded columns are the difference`,
      footer: `Generated ${new Date().toLocaleString('en-GB', { day: '2-digit', month: 'short', year: 'numeric', hour: 'numeric', minute: '2-digit', hourCycle: 'h12' })} · NexTech MediQ · closing stock and pending are month-end balances`,
      kpis: [
        { label: `Sales ${la} → ${lb}`, value: fmtMoney(sm.SalesB), sub: `from ${fmtMoney(sm.SalesA)}`, growth: sm.SalesGrowthPercent },
        { label: 'Avg daily sales', value: fmtMoney(sm.AvgDailySalesB), sub: `from ${fmtMoney(sm.AvgDailySalesA)}`, growth: sm.AvgDailySalesGrowthPercent },
        { label: 'Closing stock', value: fmtMoney(sm.StockB), sub: `from ${fmtMoney(sm.StockA)}`, growth: sm.StockGrowthPercent },
        { label: 'Pending (supplier)', value: fmtMoney(sm.PendingB), sub: `from ${fmtMoney(sm.PendingA)} · NMW ${fmtMoney(sm.PendingNMWB)}` },
        { label: 'Working-capital impact', value: fmtMoney(sm.WorkingCapitalImpact), sub: 'stock up + pending down' },
        { label: `Growing ${growers} / ${network.length} stores`, value: bestGain?.Store || '-', sub: `best ${bestGain?.[sort] != null ? `${Number(bestGain[sort]).toFixed(1)}` : '-'} · lowest ${worstDrop?.Store || '-'}` },
      ],
      groups: GROUPS,
      network: ranked,
      total: totalRow,
      internal,
      labels: { a: la, b: lb },
      summary: summary ? {
        head: ['Position', `${la} (opening)`, lb, 'Change', 'Growth'],
        rows: [
          ...SUMMARY_ROWS.map(([label, k, bold, bad]) => ({ label, a: summary.a[k], b: summary.b[k], bold, bad })),
          { label: 'Profit / growth in net position', a: summary.a.net, b: summary.b.net, bold: true },
        ],
      } : null,
    });
    if (blob) saveBlob(blob, `Store_Comparison_${a}_vs_${b}_A4.png`);
  };

  const downloadSummaryImage = async () => {
    const blob = await summaryToPng(summary, SUMMARY_ROWS, { a: la, b: lb });
    if (blob) saveBlob(blob, `Stock_Pending_Summary_${a}_vs_${b}.png`);
  };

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
        <label className="ms-field">Month A (base)<MonthPicker ariaLabel="Month A" value={a} onChange={setA} /></label>
        <label className="ms-field">Month B (compare)<MonthPicker ariaLabel="Month B" value={b} onChange={setB} /></label>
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
            <option value="SalesDelta">Δ Sales (value)</option>
            <option value="SalesB">Sales month B</option>
          </select>
        </label>
        <label className="ms-field">Find store<input placeholder="Name or code" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
        <div className="ms-actions">
          <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
          <button type="button" className="ntm-button" onClick={downloadReportImage} disabled={!sm} title="The whole comparison (cards, every store and metric, warehouse, summary) as one A4-landscape image, ready to print">Download report image (A4)</button>
        </div>
      </div>
      <div className="ms-views">
        <span className="ms-views__lbl">Show</span>
        {[['sales', 'Sales'], ['avg', 'Avg / day'], ['stock', 'Stock'], ['pending', 'Pending'], ['paid', 'Paid-up %'], ['all', 'Everything']].map(([k, l]) => (
          <button key={k} type="button" className={`ms-chip${view === k ? ' active' : ''}`} onClick={() => setView(k)}>{l}</button>
        ))}
        <span className="ms-note">{monthLabel(ma)} → {monthLabel(mb)} · the shaded columns are the difference</span>
      </div>
      {error ? <div className="ms-error" role="alert">{error}</div> : null}
      {sm ? (
        <div className="ms-kpis">
          <Kpi label={`Sales ${monthLabel(ma, true)} → ${monthLabel(mb, true)}`} value={fmtMoney(sm.SalesB)} sub={<>from {fmtMoney(sm.SalesA)} <Growth value={sm.SalesGrowthPercent} /></>} />
          <Kpi label="Avg daily sales" value={fmtMoney(sm.AvgDailySalesB)} sub={<>from {fmtMoney(sm.AvgDailySalesA)} <Growth value={sm.AvgDailySalesGrowthPercent} /></>} />
          <Kpi label="Closing stock" value={fmtMoney(sm.StockB)} sub={<>from {fmtMoney(sm.StockA)} <Growth value={sm.StockGrowthPercent} /></>} />
          <Kpi label="Pending (supplier)" value={fmtMoney(sm.PendingB)} sub={`from ${fmtMoney(sm.PendingA)} · incl. owed to NMW ${fmtMoney(sm.PendingNMWB)} (was ${fmtMoney(sm.PendingNMWA)})`} />
          <Kpi label="Working-capital impact" value={fmtMoney(sm.WorkingCapitalImpact)} sub="stock up + pending down = cash tied up" />
          <Kpi label={`Growing ${growers} / ${network.length} stores`} value={<span className="ms-list"><span>{bestGain?.Store} <Growth value={bestGain?.[sort]} /></span><span>{worstDrop?.Store} <Growth value={worstDrop?.[sort]} /></span></span>} sub="biggest gain / drop" />
        </div>
      ) : null}
      {data ? (
        <>
          <div className="ms-tablewrap ms-tablewrap--tall">
            <table className="ms-table ms-table--cmp">
              {compareHead}
              <tbody>{compareBody(rows)}</tbody>
              {totalRow ? (
                <tfoot>
                  <tr className="ms-foot">
                    <td className="ms-left ms-sticky">Network total</td>
                    {shown.map((g) => g.cols.map((c, i) => (
                      <td key={`${g.key}${c.h}`} className={`${c.d ? 'ms-diff' : ''}${i === 0 ? ' ms-gstart' : ''}`}>{c.v(totalRow)}</td>
                    )))}
                  </tr>
                </tfoot>
              ) : null}
            </table>
          </div>
          {internal.length ? (
            <>
              <div className="cr-section">Warehouse (internal) — sells to the stores at cost, so it is kept out of the network total</div>
              <div className="ms-tablewrap">
                <table className="ms-table ms-table--cmp">
                  {compareHead}
                  <tbody>{compareBody(internal)}</tbody>
                </table>
              </div>
            </>
          ) : null}
          {summary ? (
            <>
              <div className="cr-section">Summary — stock less supplier pending, warehouse included
                <button type="button" className="ntm-button" style={{ marginLeft: 12 }} onClick={downloadSummaryImage}>Download image</button>
              </div>
              <div className="ms-tablewrap">
                <table className="ms-table ms-table--cmp">
                  <thead>
                    <tr>
                      <th className="ms-left">Position</th>
                      <th>{la} (opening)</th>
                      <th>{lb}</th>
                      <th className="ms-diff">Change</th>
                      <th className="ms-diff">Growth</th>
                    </tr>
                  </thead>
                  <tbody>
                    {SUMMARY_ROWS.map(([label, k, bold, bad]) => {
                      const x = summary.a[k];
                      const y = summary.b[k];
                      return (
                        <tr key={k} className={bold ? 'ms-foot' : ''}>
                          <td className="ms-left">{label}</td>
                          <td>{fmtMoney(x)}</td>
                          <td>{fmtMoney(y)}</td>
                          <td className="ms-diff"><Delta value={y - x} bad={bad} /></td>
                          <td className="ms-diff"><Growth value={growth(x, y)} /></td>
                        </tr>
                      );
                    })}
                    <tr className="ms-foot">
                      <td className="ms-left">Profit / growth in net position</td>
                      <td colSpan={2}>{fmtMoney(summary.a.net)} → {fmtMoney(summary.b.net)}</td>
                      <td className="ms-diff"><Delta value={summary.profit} /></td>
                      <td className="ms-diff"><Growth value={summary.profitPercent} /></td>
                    </tr>
                  </tbody>
                </table>
              </div>
              <div className="ms-note">
                Net position = all stock (stores + warehouse) less real supplier dues. What the stores owe the warehouse is internal and counted as paid. Growth in net position is the profit retained in the business over the period.
              </div>
            </>
          ) : null}
          <div className="ms-note">
            Closing stock and pending are month-end balances.{running ? ' A running month uses the days elapsed so far for its daily rate, so compare Avg/day rather than total sales.' : ''}
          </div>
          {failed.length ? <div className="ms-error">Could not read: {failed.map((f) => `${f.Store} (${f.Error || 'failed'})`).join('; ')}</div> : null}
        </>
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
          <button type="button" className={`ms-chip${tab === 'control' ? ' active' : ''}`} onClick={() => setTab('control')}>Control Report</button>
        </div>
        {!tenantId ? <div className="ms-note">Choose a tenant to run the report.</div> : (
          tab === 'trend' ? <TrendTab tenantId={tenantId} source={source} />
            : tab === 'compare' ? <CompareTab tenantId={tenantId} source={source} tenantName={tenantName} />
              : <ControlReportTab tenantId={tenantId} source={source} />
        )}
      </div>
    </PageLayout>
  );
}

export default MonthlySalesPage;
