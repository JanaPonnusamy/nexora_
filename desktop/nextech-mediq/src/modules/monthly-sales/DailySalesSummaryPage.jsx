// Daily Sales Summary -- previous-day sales for every store in the tenant,
// split series-wise, with the day's stock-correction (series SA) value.
// Figures are final from 09:30 the next morning; before that the page says so
// and re-reads itself at 09:30. Read-only. /api/procurement/reports/daily-summary.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { dailySalesSummary, dailySalesSummaryExcel } from '../../services/legacyOrderService.js';
import { fmtMoney, fmtPct } from './monthlySalesView.js';
import './monthlySales.css';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';

const SERIES_COLORS = ['#2f9e8f', '#4c7bd9', '#d98a2f', '#9b5fd0', '#d9534f', '#5aa469', '#c2578f', '#7a8794'];
const PUBLISH_HOUR = 9;
const PUBLISH_MINUTE = 30;

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const yesterday = () => { const d = new Date(); d.setDate(d.getDate() - 1); return iso(d); };
const shift = (day, delta) => { const d = new Date(`${day}T00:00:00`); d.setDate(d.getDate() + delta); return iso(d); };
const dayLabel = (day) => new Date(`${day}T00:00:00`).toLocaleDateString('en-IN', { weekday: 'long', day: '2-digit', month: 'short', year: 'numeric' });

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
}

function Delta({ value }) {
  if (value === null || value === undefined) return <span className="ms-muted">-</span>;
  const cls = value > 0 ? 'ms-up' : value < 0 ? 'ms-down' : 'ms-muted';
  return <span className={cls}>{value > 0 ? '▲' : value < 0 ? '▼' : ''} {Math.abs(value).toFixed(1)}%</span>;
}

function Tile({ label, value, sub, tone }) {
  return (
    <div className={`ds-tile${tone ? ` ds-tile--${tone}` : ''}`}>
      <div className="ms-kpi__label">{label}</div>
      <div className="ds-tile__value">{value}</div>
      {sub ? <div className="ms-kpi__sub">{sub}</div> : null}
    </div>
  );
}

function SeriesBar({ store, series, colorOf }) {
  const total = store.Sales || 0;
  if (!total) return <div className="ds-stack ds-stack--empty" />;
  return (
    <div className="ds-stack" role="img" aria-label={`${store.Store} series split`}>
      {series.map((k) => {
        const amt = store.Series[k]?.Amount || 0;
        if (amt <= 0) return null;
        return <span key={k} style={{ width: `${(amt / total) * 100}%`, background: colorOf(k) }} title={`${k}: ${fmtMoney(amt)} (${((amt / total) * 100).toFixed(0)}%)`} />;
      })}
    </div>
  );
}

export function DailySalesSummaryPage() {
  const { tenantId, tenants, changeTenant } = useAuth();
  const [day, setDay] = useState(yesterday);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [sort, setSort] = useState({ key: 'Sales', dir: -1 });
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting daily sales…');

  const run = useCallback(async () => {
    if (!tenantId) return;
    setLoading(true);
    setError('');
    try {
      setData(await dailySalesSummary(tenantId, day));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the daily summary');
    } finally {
      setLoading(false);
    }
  }, [tenantId, day]);

  useEffect(() => { run(); }, [run]);

  // Re-read once when the 09:30 publish time passes while the page is open.
  useEffect(() => {
    if (!data || data.final) return undefined;
    const at = new Date();
    at.setHours(PUBLISH_HOUR, PUBLISH_MINUTE, 5, 0);
    const wait = at.getTime() - Date.now();
    if (wait <= 0 || wait > 2147483647) return undefined;
    const timer = setTimeout(run, wait);
    return () => clearTimeout(timer);
  }, [data, run]);

  const series = data?.series || [];
  const colorOf = useCallback((k) => SERIES_COLORS[Math.max(series.indexOf(k), 0) % SERIES_COLORS.length], [series]);

  const rows = useMemo(() => {
    if (!data) return [];
    const q = filter.trim().toLowerCase();
    const list = data.stores.filter((s) => !q || `${s.Store} ${s.StoreCode}`.toLowerCase().includes(q));
    const val = (s) => {
      if (sort.key === 'Store') return s.Store.toLowerCase();
      if (sort.key.startsWith('s:')) return s.Series[sort.key.slice(2)]?.Amount || 0;
      if (sort.key === 'Correction') return s.Correction.Value;
      return s[sort.key] ?? 0;
    };
    return [...list].sort((a, b) => {
      const x = val(a);
      const y = val(b);
      const dir = sort.key === 'Store' ? -sort.dir : sort.dir;
      return x < y ? -dir : x > y ? dir : 0;
    });
  }, [data, filter, sort]);

  const onSort = (key) => setSort((s) => (s.key === key ? { key, dir: -s.dir } : { key, dir: -1 }));
  const arrow = (key) => (sort.key === key ? (sort.dir > 0 ? ' ▲' : ' ▼') : '');
  const sm = data?.summary;
  const missing = data ? data.stores.filter((s) => !s.HasData) : [];
  const isToday = day >= iso(new Date());

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await dailySalesSummaryExcel(tenantId, day), `Daily_Summary_${day}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  const tenantName = (tenants || []).find((t) => String(t.tenant_id) === String(tenantId))?.tenant_name;

  return (
    <PageLayout
      title="Daily Sales Summary"
      description={`Previous-day sales for every store${tenantName ? ` in ${tenantName}` : ''}, split series-wise, with stock corrections.`}
      actions={(tenants || []).length > 1 ? (
        <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
          {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
        </select>
      ) : null}
    >
      <div className="ms-screen ds-screen">
        <div className="ds-hero">
          <div className="ds-hero__day">
            <button type="button" className="ms-chip" onClick={() => setDay(shift(day, -1))} aria-label="Previous day">‹</button>
            <div>
              <div className="ds-hero__date">{dayLabel(day)}</div>
              <div className="ms-note">
                {data ? (data.final
                  ? <span className="ds-pill ds-pill--ok">Final · published after 9:30 AM</span>
                  : <span className="ds-pill ds-pill--wait">Provisional · final figures after 9:30 AM</span>) : null}
              </div>
            </div>
            <button type="button" className="ms-chip" onClick={() => setDay(shift(day, 1))} disabled={isToday} aria-label="Next day">›</button>
          </div>
          <div className="ms-actions">
            <input type="date" className="ms-select" value={day} max={iso(new Date())} onChange={(e) => e.target.value && setDay(e.target.value)} aria-label="Report date" />
            <button type="button" className="ms-chip" onClick={() => setDay(yesterday())}>Yesterday</button>
            <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
            <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
          </div>
        </div>

        {error ? <div className="ms-error" role="alert">{error}</div> : null}

        {sm ? (
          <>
            <div className="ds-tiles">
              <Tile label="Total sales" value={fmtMoney(sm.Sales)} sub={<><Delta value={sm.VsPrevPercent} /> vs previous day · <Delta value={sm.VsWeekPercent} /> vs last week</>} tone="primary" />
              <Tile label="Gross profit" value={fmtMoney(sm.GP)} sub={`${fmtPct(sm.GPPercent)} margin`} />
              <Tile label="Bills" value={fmtMoney(sm.Bills)} sub={sm.Bills ? `avg bill ${fmtMoney(sm.Sales / sm.Bills)}` : null} />
              <Tile label="Stock correction" value={fmtMoney(sm.CorrectionValue)} sub={`cost ${fmtMoney(sm.CorrectionCost)}`} tone={sm.CorrectionValue ? 'warn' : undefined} />
              <Tile label="Stores reporting" value={`${sm.StoresReporting} / ${sm.StoresTotal}`} sub={missing.length ? `${missing.length} without data` : 'all stores in'} tone={missing.length ? 'warn' : undefined} />
            </div>

            <div className="ds-series">
              {series.map((k) => {
                const t = data.series_totals[k];
                return (
                  <div key={k} className="ds-series__card" style={{ borderTopColor: colorOf(k) }}>
                    <div className="ds-series__name"><i style={{ background: colorOf(k) }} />Series {k}</div>
                    <div className="ds-series__value">{fmtMoney(t.Amount)}</div>
                    <div className="ms-kpi__sub">{sm.Sales ? `${((t.Amount / sm.Sales) * 100).toFixed(1)}% of sales` : '-'} · {t.Bills} bills</div>
                  </div>
                );
              })}
            </div>

            <div className="ms-bar-controls">
              <label className="ms-field">Find store<input placeholder="Name or code" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
              <div className="ds-legend">{series.map((k) => <span key={k}><i style={{ background: colorOf(k) }} />{k}</span>)}</div>
            </div>

            <div className="ms-tablewrap ms-tablewrap--tall">
              <table className="ms-table">
                <thead>
                  <tr>
                    <th className="ms-left ms-sticky" onClick={() => onSort('Store')}>Store{arrow('Store')}</th>
                    <th onClick={() => onSort('Sales')}>Total sales{arrow('Sales')}</th>
                    <th className="ms-left">Series split</th>
                    {series.map((k) => <th key={k} onClick={() => onSort(`s:${k}`)}>{k}{arrow(`s:${k}`)}</th>)}
                    <th onClick={() => onSort('Bills')}>Bills{arrow('Bills')}</th>
                    <th onClick={() => onSort('GPPercent')}>GP %{arrow('GPPercent')}</th>
                    <th onClick={() => onSort('VsPrevPercent')}>vs prev day{arrow('VsPrevPercent')}</th>
                    <th onClick={() => onSort('VsWeekPercent')}>vs last wk{arrow('VsWeekPercent')}</th>
                    <th onClick={() => onSort('Correction')}>Stock correction{arrow('Correction')}</th>
                  </tr>
                </thead>
                <tbody>
                  {rows.map((s) => (
                    <tr key={s.StoreId} className={s.HasData ? undefined : 'ds-nodata'}>
                      <td className="ms-left ms-sticky">{s.Store} <span className="ms-muted">{s.StoreCode}</span></td>
                      <td><strong>{s.HasData ? fmtMoney(s.Sales) : '-'}</strong>{s.HasData ? <small className="ms-muted">{fmtPct(s.SharePercent)}</small> : null}</td>
                      <td className="ms-left ds-splitcell"><SeriesBar store={s} series={series} colorOf={colorOf} /></td>
                      {series.map((k) => <td key={k}>{s.Series[k] ? fmtMoney(s.Series[k].Amount) : <span className="ms-muted">-</span>}</td>)}
                      <td>{s.Bills || '-'}</td>
                      <td>{s.HasData ? fmtPct(s.GPPercent) : '-'}</td>
                      <td><Delta value={s.HasData ? s.VsPrevPercent : null} /></td>
                      <td><Delta value={s.HasData ? s.VsWeekPercent : null} /></td>
                      <td className={s.Correction.Value ? 'ds-corr' : undefined} title={s.Correction.Lines ? `${s.Correction.Lines} adjustment bills · qty ${s.Correction.Qty} · cost ${fmtMoney(s.Correction.Cost)}` : ''}>
                        {s.Correction.Value ? fmtMoney(s.Correction.Value) : <span className="ms-muted">-</span>}
                      </td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="ms-foot">
                    <td className="ms-left ms-sticky">All stores</td>
                    <td>{fmtMoney(sm.Sales)}</td>
                    <td className="ms-left">{sm.Sales ? <SeriesBar store={{ Store: 'All', Sales: sm.Sales, Series: data.series_totals }} series={series} colorOf={colorOf} /> : null}</td>
                    {series.map((k) => <td key={k}>{fmtMoney(data.series_totals[k].Amount)}</td>)}
                    <td>{sm.Bills}</td><td>{fmtPct(sm.GPPercent)}</td>
                    <td><Delta value={sm.VsPrevPercent} /></td><td><Delta value={sm.VsWeekPercent} /></td>
                    <td>{fmtMoney(sm.CorrectionValue)}</td>
                  </tr>
                </tfoot>
              </table>
            </div>
            <div className="ms-note">
              Series = the bill series on each sale line (cancelled lines, series N and ER are left out). Stock correction is the value booked on series SA
              (stock adjustment) that day - it is shown separately and not counted in sales. Compared with {dayLabel(data.prev_date)} and {dayLabel(data.week_date)}.
            </div>
          </>
        ) : (loading ? <div className="ms-note">Reading every store's bills for the day…</div> : null)}
      </div>
    </PageLayout>
  );
}

export default DailySalesSummaryPage;
