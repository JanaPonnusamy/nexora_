// Control Report -- store-wise control figures for a month range (the web
// Pharmacy Reports "Trend" summary, rebuilt for MediQ):
//   * Sales, purchase, purchase return, GP, closing stock, supplier pending and
//     pending invoices per store, with purchase/sales, paid-up stock %, stock
//     cover days and watch flags.
//   * Network total excludes the warehouse (NMW), which is listed on its own.
//   * Click a store for its month-by-month analysis.
// Read-only. Data from /api/procurement/reports/{dashboard,store-analysis}.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  monthlySalesControl, monthlySalesControlExcel,
  monthlySalesStoreAnalysis, monthlySalesStoreAnalysisExcel,
} from '../../services/legacyOrderService.js';
import {
  CONTROL_PRESETS, controlRange, monthLabel, monthKeyOf, fmtMoney, fmtPct,
  isInternalStore, rangeDays, effectiveDays, controlTotals, controlRow, controlFlags,
  growth, paidUpPct, defaultCustomRange,
} from './monthlySalesView.js';
import { Growth, Kpi, MonthBars, MonthPicker, saveBlob } from './monthlySalesParts.jsx';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';

const COLUMNS = [
  { key: 'Sales', label: 'Sales' },
  { key: 'TOInSales', label: 'of which TO', title: 'Transfer-out (TO) despatches already included in Sales. GP and GP % leave TO out.', toOnly: true },
  { key: 'AvgDailySales', label: 'Avg / day' },
  { key: 'SharePercent', label: 'Share', pct: true },
  { key: 'Purchase', label: 'Purchase' },
  { key: 'PurchaseReturn', label: 'Pur. return' },
  { key: 'PurchaseSalesRatio', label: 'Pur / Sales', ratio: true, title: 'Purchase ÷ sales. Above 1 = buying more than selling.' },
  { key: 'GP', label: 'GP' },
  { key: 'GPPercent', label: 'GP %', pct: true },
  { key: 'ClosingStock', label: 'Closing stock' },
  { key: 'StockDays', label: 'Stock days', days: true, title: 'Closing stock ÷ average daily sales (approximate cover).' },
  { key: 'PendingAmount', label: 'Supplier pending' },
  { key: 'PendingNMW', label: 'Owed to NMW', title: 'Part of supplier pending that is payable to the NMW warehouse (internal - the warehouse already booked that purchase).' },
  { key: 'PendingInvoices', label: 'Pend. inv.' },
  { key: 'PaidUpPercent', label: 'Paid-up %', pct: true, title: '(Closing stock − supplier pending) ÷ closing stock.' },
];

function cell(col, row) {
  const v = row[col.key];
  if (col.pct) return fmtPct(v);
  if (col.ratio) return v ? Number(v).toFixed(2) : '-';
  if (col.days) return v == null ? '-' : Math.round(v).toString();
  return fmtMoney(v);
}

function sortRows(rows, sort) {
  const dir = sort.dir;
  return [...rows].sort((a, b) => {
    if (sort.key === 'Store') return String(a.Store).localeCompare(String(b.Store)) * -dir;
    const x = a[sort.key] ?? -Infinity;
    const y = b[sort.key] ?? -Infinity;
    return x < y ? -dir : x > y ? dir : 0;
  });
}

function Flags({ flags }) {
  if (!flags.length) return <span className="ms-muted">-</span>;
  return (
    <span className="cr-flags">
      {flags.map((f) => <span key={f.key} className={`cr-flag cr-flag--${f.tone}`}>{f.label}</span>)}
    </span>
  );
}

function ControlTable({ rows, network, sort, onSort, onOpen, total, totalLabel, showShare, showTO }) {
  const cols = COLUMNS.filter((c) => (showShare || c.key !== 'SharePercent') && (showTO || !c.toOnly));
  const arrow = (key) => (sort.key === key ? (sort.dir > 0 ? ' ▲' : ' ▼') : '');
  return (
    <div className="ms-tablewrap ms-tablewrap--tall">
      <table className="ms-table">
        <thead>
          <tr>
            <th className="ms-left ms-sticky" onClick={() => onSort('Store')}>Store{arrow('Store')}</th>
            {cols.map((c) => <th key={c.key} title={c.title} onClick={() => onSort(c.key)}>{c.label}{arrow(c.key)}</th>)}
            <th className="ms-left">Watch</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={r.StoreId} className="ms-row" onClick={() => onOpen(r)} title="Open monthly analysis">
              <td className="ms-left ms-sticky">{r.Store} <span className="ms-muted">{r.StoreCode}</span>{r.Source === 'NEXORA' && r.RequestedSource === 'STORE_DB' ? <span className="ms-tag" title="Store DB unreachable - NEXORA synced data shown">synced</span> : null}</td>
              {cols.map((c) => <td key={c.key} className={c.key === 'PurchaseSalesRatio' && r.PurchaseSalesRatio > 1.1 ? 'cr-warn' : c.key === 'PaidUpPercent' && r.PaidUpPercent < 0 ? 'cr-bad' : undefined}>{cell(c, r)}</td>)}
              <td className="ms-left"><Flags flags={controlFlags(r, network)} /></td>
            </tr>
          ))}
        </tbody>
        {total ? (
          <tfoot>
            <tr className="ms-foot">
              <td className="ms-left ms-sticky">{totalLabel}</td>
              {cols.map((c) => (
                <td key={c.key}>
                  {c.key === 'SharePercent' ? '100%' : c.key === 'StockDays'
                    ? (total.AvgDailySales > 0 ? Math.round(total.ClosingStock / total.AvgDailySales) : '-')
                    : c.key === 'PaidUpPercent' ? fmtPct(total.PaidUpPercent) : cell(c, total)}
                </td>
              ))}
              <td />
            </tr>
          </tfoot>
        ) : null}
      </table>
    </div>
  );
}

function StoreAnalysis({ tenantId, store, range, source, onClose }) {
  const [data, setData] = useState(null);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting store analysis…');

  useEffect(() => {
    let live = true;
    setData(null);
    setError('');
    monthlySalesStoreAnalysis(tenantId, store.StoreId, range.from, range.to, source)
      .then((res) => { if (live) setData(res); })
      .catch((e) => { if (live) setError(e?.message || 'Could not load the store analysis'); });
    return () => { live = false; };
  }, [tenantId, store.StoreId, range.from, range.to, source]);

  const rows = useMemo(() => [...(data?.rows || [])]
    .sort((a, b) => monthKeyOf(a.MonthOfStatistics).localeCompare(monthKeyOf(b.MonthOfStatistics)))
    .map((r, i, all) => {
      const m = monthKeyOf(r.MonthOfStatistics);
      const prev = all[i - 1];
      const avg = (Number(r.Sales) || 0) / effectiveDays(m);
      const prevAvg = prev ? (Number(prev.Sales) || 0) / effectiveDays(monthKeyOf(prev.MonthOfStatistics)) : null;
      return {
        ...r,
        Month: m,
        Partial: effectiveDays(m) < new Date(Number(m.slice(0, 4)), Number(m.slice(5, 7)), 0).getDate(),
        AvgDailySales: avg,
        DailyGrowth: prevAvg ? growth(prevAvg, avg) : null,
        StockGrowth: prev && Number(prev.ClosingStock) ? growth(prev.ClosingStock, r.ClosingStock) : null,
        PaidUp: (Number(r.ClosingStock) || 0) - (Number(r.PendingAmount) || 0),
        PaidUpPercent: paidUpPct(r.ClosingStock, r.PendingAmount),
      };
    }), [data]);

  const summary = useMemo(() => {
    if (!rows.length) return null;
    const first = rows[0];
    const last = rows[rows.length - 1];
    const sales = rows.reduce((t, r) => t + (Number(r.Sales) || 0), 0);
    const gp = rows.reduce((t, r) => t + (Number(r.GP) || 0), 0);
    const days = rows.reduce((t, r) => t + effectiveDays(r.Month), 0);
    const best = rows.reduce((b, r) => ((Number(r.Sales) || 0) > (Number(b.Sales) || 0) ? r : b), rows[0]);
    return {
      sales,
      purchase: rows.reduce((t, r) => t + (Number(r.Purchase) || 0), 0),
      gpPercent: sales ? (gp / sales) * 100 : 0,
      avgDaily: sales / Math.max(days, 1),
      opening: first.OpeningStock,
      closing: last.ClosingStock,
      pending: last.PendingAmount,
      paidUpPercent: last.PaidUpPercent,
      best,
      workingCapital: ((Number(last.ClosingStock) || 0) - (Number(first.OpeningStock) || 0))
        + ((Number(first.PendingAmount) || 0) - (Number(last.PendingAmount) || 0)),
    };
  }, [rows]);

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await monthlySalesStoreAnalysisExcel(tenantId, store.StoreId, range.from, range.to, source), `${store.StoreCode}_Monthly_Analysis_${range.from}_${range.to}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="ms-drill">
      <div className="ms-drill__head">
        <div>
          <strong>{store.Store}</strong> <span className="ms-muted">({store.StoreCode})</span>
          <div className="ms-note">Monthly analysis · {monthLabel(range.from)} to {monthLabel(range.to)}{data ? ` · ${data.source === 'STORE_DB' ? 'Store DB' : 'NEXORA synced'}` : ''}</div>
        </div>
        <div className="ms-actions">
          <button type="button" className="ntm-button" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Excel'}</button>
          <button type="button" className="ntm-button" onClick={onClose}>Close</button>
        </div>
      </div>
      {error ? <div className="ms-error" role="alert">{error}</div> : null}
      {!data && !error ? <div className="ms-note">Loading the store's months…</div> : null}
      {summary ? (
        <>
          <div className="ms-kpis">
            <Kpi label="Total sales" value={fmtMoney(summary.sales)} sub={`Avg ${fmtMoney(summary.avgDaily)} / day`} />
            <Kpi label="Purchase" value={fmtMoney(summary.purchase)} sub={summary.sales ? `${((summary.purchase / summary.sales) * 100).toFixed(1)}% of sales` : null} />
            <Kpi label="GP %" value={fmtPct(summary.gpPercent)} sub={`Best month ${monthLabel(summary.best.Month)}`} />
            <Kpi label="Stock opening → closing" value={fmtMoney(summary.closing)} sub={<>from {fmtMoney(summary.opening)} <Growth value={growth(summary.opening, summary.closing)} /></>} />
            <Kpi label="Supplier pending (latest)" value={fmtMoney(summary.pending)} sub={`Paid-up stock ${fmtPct(summary.paidUpPercent)}`} />
            <Kpi label="Working-capital movement" value={fmtMoney(summary.workingCapital)} sub="stock increase + pending reduction (not profit)" />
          </div>
          <MonthBars cells={rows.map((r) => ({
            key: r.Month, value: Number(r.Sales) || 0, partial: r.Partial,
            valueLabel: fmtMoney(r.Sales, true), label: monthLabel(r.Month, true),
            title: `${monthLabel(r.Month)}: ${fmtMoney(r.Sales)}`,
          }))} />
          <div className="ms-tablewrap">
            <table className="ms-table">
              <thead>
                <tr>
                  <th className="ms-left">Month</th>
                  {['Sales', 'Avg / day', 'Daily-rate growth', 'Purchase', 'Pur. return', 'Opening stock', 'Closing stock', 'Stock growth', 'Supplier pending', 'Paid-up stock', 'Paid-up %', 'GP', 'GP %'].map((h) => <th key={h}>{h}</th>)}
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <tr key={r.Month}>
                    <td className="ms-left">{monthLabel(r.Month)}{r.Partial ? <span className="ms-tag">running</span> : null}</td>
                    <td>{fmtMoney(r.Sales)}</td>
                    <td>{fmtMoney(r.AvgDailySales)}</td>
                    <td><Growth value={r.DailyGrowth} /></td>
                    <td>{fmtMoney(r.Purchase)}</td>
                    <td>{fmtMoney(r.PurchaseReturn)}</td>
                    <td>{fmtMoney(r.OpeningStock)}</td>
                    <td>{fmtMoney(r.ClosingStock)}</td>
                    <td><Growth value={r.StockGrowth} /></td>
                    <td>{fmtMoney(r.PendingAmount)}</td>
                    <td>{fmtMoney(r.PaidUp)}</td>
                    <td className={r.PaidUpPercent < 0 ? 'cr-bad' : undefined}>{fmtPct(r.PaidUpPercent)}</td>
                    <td>{fmtMoney(r.GP)}</td>
                    <td>{fmtPct(r.GPPercent)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <div className="ms-note">Daily-rate growth compares sales per day, so a running month is judged on the days elapsed so far.</div>
        </>
      ) : (data ? <div className="ms-note">No monthly statistics for this store in the selected range.</div> : null)}
    </div>
  );
}

export function ControlReportTab({ tenantId, source }) {
  const [preset, setPreset] = useState('THIS_MONTH');
  const [custom, setCustom] = useState(defaultCustomRange);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [flaggedOnly, setFlaggedOnly] = useState(false);
  const [sort, setSort] = useState({ key: 'Sales', dir: -1 });
  const [open, setOpen] = useState(null);
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting control report…');

  const range = useMemo(() => controlRange(preset, custom), [preset, custom]);
  const days = useMemo(() => rangeDays(range.from, range.to), [range.from, range.to]);

  const run = useCallback(async () => {
    if (!tenantId || !range.from || !range.to) return;
    setLoading(true);
    setError('');
    setOpen(null);
    try {
      setData(await monthlySalesControl(tenantId, range.from, range.to, source));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the control report');
    } finally {
      setLoading(false);
    }
  }, [tenantId, range.from, range.to, source]);

  useEffect(() => { run(); }, [run]);

  const { failed, networkRows, internalRows } = useMemo(() => {
    const all = (data?.stores || []).map((r) => ({ ...controlRow(r, days), RequestedSource: data.source }));
    const ok = all.filter((r) => r.Status === 'Success');
    return {
      failed: all.filter((r) => r.Status !== 'Success'),
      networkRows: ok.filter((r) => !isInternalStore(r)),
      internalRows: ok.filter((r) => isInternalStore(r)),
    };
  }, [data, days]);
  const network = useMemo(() => controlTotals(networkRows, days), [networkRows, days]);
  const internal = useMemo(() => controlTotals(internalRows, days), [internalRows, days]);

  const visible = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const withShare = networkRows.map((r) => ({ ...r, SharePercent: network.Sales ? ((Number(r.Sales) || 0) / network.Sales) * 100 : 0 }));
    const rows = withShare.filter((r) => (!q || `${r.Store} ${r.StoreCode}`.toLowerCase().includes(q))
      && (!flaggedOnly || controlFlags(r, network).length));
    return sortRows(rows, sort);
  }, [networkRows, network, filter, flaggedOnly, sort]);

  // A purchase NMW makes from an outside supplier is pending in NMW's books;
  // when NMW then despatches it, the store shows the same money as pending to
  // NMW. Only the outside-supplier pending is real group debt.
  const groupExternal = network.PendingExternal + internal.PendingAmount;

  const flaggedCount = networkRows.filter((r) => controlFlags(r, network).length).length;
  const onSort = (key) => setSort((s) => (s.key === key ? { key, dir: -s.dir } : { key, dir: -1 }));

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await monthlySalesControlExcel(tenantId, range.from, range.to, source), `Control_Report_${range.from}_to_${range.to}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const onOpen = (r) => {
    setOpen(r);
    window.setTimeout(() => document.getElementById('cr-store-analysis')?.scrollIntoView({ behavior: 'smooth', block: 'start' }), 60);
  };

  return (
    <>
      <div className="ms-bar-controls">
        <label className="ms-field">Period
          <select value={preset} onChange={(e) => setPreset(e.target.value)}>
            {CONTROL_PRESETS.map((p) => <option key={p.key} value={p.key}>{p.label}</option>)}
          </select>
        </label>
        {preset === 'CUSTOM' ? (
          <>
            <label className="ms-field">From<MonthPicker ariaLabel="From" value={custom.from} onChange={(v) => setCustom((c) => ({ ...c, from: v }))} /></label>
            <label className="ms-field">To<MonthPicker ariaLabel="To" value={custom.to} onChange={(v) => setCustom((c) => ({ ...c, to: v }))} /></label>
          </>
        ) : null}
        <label className="ms-field">Find store<input placeholder="Name or code" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
        <label className="ms-field ms-check"><input type="checkbox" checked={flaggedOnly} onChange={(e) => setFlaggedOnly(e.target.checked)} />Watch list only ({flaggedCount})</label>
        <div className="ms-actions">
          <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
        </div>
      </div>

      {error ? <div className="ms-error" role="alert">{error}</div> : null}
      {loading && !data ? <div className="ms-note">Reading every store's control figures…</div> : null}

      {data ? (
        <>
          <div className="ms-kpis">
            <Kpi label={`Sales · ${range.from === range.to ? monthLabel(range.from) : `${monthLabel(range.from, true)} – ${monthLabel(range.to, true)}`}`} value={fmtMoney(network.Sales)} sub={`Avg ${fmtMoney(network.AvgDailySales)} / day · ${network.Stores} stores`} />
            <Kpi label="Purchase" value={fmtMoney(network.Purchase)} sub={network.Sales ? `${(network.PurchaseSalesRatio * 100).toFixed(1)}% of sales · return ${fmtMoney(network.PurchaseReturn)}` : null} tone={network.PurchaseSalesRatio > 1.1 ? 'warn' : undefined} />
            <Kpi label="Gross profit" value={fmtPct(network.GPPercent)} sub={`GP ${fmtMoney(network.GP)}`} />
            <Kpi label="Closing stock" value={fmtMoney(network.ClosingStock)} sub={`Paid-up ${fmtPct(network.PaidUpPercent)} · ~${network.AvgDailySales > 0 ? Math.round(network.ClosingStock / network.AvgDailySales) : '-'} days cover`} />
            <Kpi label="Supplier pending (external)" value={fmtMoney(groupExternal)} sub={`Stores owe NMW ${fmtMoney(network.PendingNMW)} - counted once, see below`} />
            <Kpi label="Watch list" value={`${flaggedCount} store${flaggedCount === 1 ? '' : 's'}`} sub="buying > sales, pending > stock, low GP, stock > 90 days" tone={flaggedCount ? 'warn' : undefined} />
          </div>

          <ControlTable rows={visible} network={network} sort={sort} onSort={onSort} onOpen={onOpen}
            total={network} totalLabel="Network total" showShare />

          {internalRows.length ? (
            <>
              <div className="cr-section">Warehouse (internal) — sells to the stores at cost, so it is kept out of the network total. Sales include its transfer-out (TO) despatches</div>
              <ControlTable rows={sortRows(internalRows, sort)} network={null} sort={sort} onSort={onSort} onOpen={onOpen}
                total={internalRows.length > 1 ? internal : null} totalLabel="Warehouse total" showTO />
            </>
          ) : null}

          {internalRows.length ? (
            <div className="ms-recon">
              <h4>Supplier pending - each purchase counted once</h4>
              <table>
                <tbody>
                  <tr><td>All stores - supplier pending as booked</td><td>{fmtMoney(network.PendingAmount)}</td></tr>
                  <tr className="is-sub is-internal"><td>of which payable to NMW (internal - NMW already carries the original purchase)</td><td>− {fmtMoney(network.PendingNMW)}</td></tr>
                  <tr className="is-sub"><td>Stores - owed to outside suppliers</td><td>{fmtMoney(network.PendingExternal)}</td></tr>
                  <tr><td>NMW warehouse - owed to outside suppliers</td><td>+ {fmtMoney(internal.PendingAmount)}</td></tr>
                  <tr className="is-total"><td>Group pending to outside suppliers</td><td>{fmtMoney(groupExternal)}</td></tr>
                </tbody>
              </table>
              <div className="ms-note">Adding the stores' pending and NMW's pending together would count the same purchase twice: once as NMW owing its supplier, and again as the store owing NMW.{' '}
                Payable to NMW is matched on the NMW supplier account in each store (GST 33AAMFN9491J1ZM, incl. the "(NG)" account).</div>
            </div>
          ) : null}

          <div className="ms-note">
            Sales, purchase and GP are summed over the period; closing stock, supplier pending and pending invoices are the balances at the end of {monthLabel(range.to)}.
            {range.to && effectiveDays(range.to) < new Date(Number(range.to.slice(0, 4)), Number(range.to.slice(5, 7)), 0).getDate() ? ' The running month uses days elapsed so far for the daily rate.' : ''}
            {' '}Click a store for its monthly analysis; click a header to sort.
          </div>
          {failed.length ? <div className="ms-error">Could not read: {failed.map((f) => `${f.Store} (${f.Error || 'failed'})`).join('; ')}</div> : null}
          {open ? (
            <div id="cr-store-analysis">
              <StoreAnalysis tenantId={tenantId} store={open} range={range} source={source} onClose={() => setOpen(null)} />
            </div>
          ) : null}
        </>
      ) : null}
    </>
  );
}

export default ControlReportTab;
