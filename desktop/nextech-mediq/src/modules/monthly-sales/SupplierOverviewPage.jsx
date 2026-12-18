// Supplier Overview -- the key supplier report: per supplier, stock value,
// sales, margin on sale, supplier outstanding (SupplierTrans closing balance)
// and stock aging: non-moving, expiring within N days, already expired.
// Stock and aging are at cost (Stock x ItemCost). Sales/margin cover the chosen
// period. All stores of the tenant, or one store. Read-only.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { supplierOverview, supplierOverviewExcel } from '../../services/legacyOrderService.js';
import { fmtMoney, fmtPct } from './monthlySalesView.js';
import './monthlySales.css';
import { useBusyCard } from '../../ui/pulse/busyCard.jsx';

const iso = (d) => `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
const monthStart = () => { const d = new Date(); d.setDate(1); return iso(d); };

function saveBlob(blob, filename) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = filename;
  link.click();
  URL.revokeObjectURL(url);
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

// Stock split: healthy / non-moving / expiring soon / expired. A batch can be
// both non-moving and expiring, so the segments are drawn against stock value
// and capped at 100% - the exact figures are in the columns beside it.
function AgingBar({ row }) {
  const stock = row.StockValue || 0;
  if (!stock) return <div className="ds-stack ds-stack--empty" />;
  const seg = [
    ['NonMovingValue', 'var(--ntm-warning)', 'Non-moving'],
    ['ExpiringValue', '#d98a2f', 'Expiring'],
    ['ExpiredValue', 'var(--ntm-error)', 'Expired'],
  ];
  let used = 0;
  return (
    <div className="ds-stack" role="img" aria-label={`${row.Supplier} stock aging`}>
      {seg.map(([k, color, label]) => {
        const w = Math.min((row[k] / stock) * 100, 100 - used);
        if (w <= 0) return null;
        used += w;
        return <span key={k} style={{ width: `${w}%`, background: color }} title={`${label}: ${fmtMoney(row[k])}`} />;
      })}
    </div>
  );
}

export function SupplierOverviewPage() {
  const { tenantId, tenants, changeTenant, stores } = useAuth();
  const [scope, setScope] = useState('');
  const [from, setFrom] = useState(monthStart);
  const [to, setTo] = useState(() => iso(new Date()));
  const [nmDays, setNmDays] = useState(90);
  const [expDays, setExpDays] = useState(90);
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [risk, setRisk] = useState(false);
  const [sort, setSort] = useState({ key: 'StockValue', dir: -1 });
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting supplier overview…');

  const storeOptions = (stores || []).filter((s) => String(s.tenant_id) === String(tenantId));
  useEffect(() => { setScope(''); }, [tenantId]);

  const params = useMemo(() => ({ tenantId, storeId: scope, from, to, nmDays, expDays }), [tenantId, scope, from, to, nmDays, expDays]);

  const run = useCallback(async () => {
    if (!tenantId || !from || !to) return;
    setLoading(true);
    setError('');
    try {
      setData(await supplierOverview(params));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the report');
    } finally {
      setLoading(false);
    }
  }, [tenantId, from, to, params]);

  useEffect(() => { run(); }, [run]);

  const rows = useMemo(() => {
    if (!data) return [];
    const q = filter.trim().toLowerCase();
    const list = data.rows.filter((r) => (!q || r.Supplier.toLowerCase().includes(q)) && (!risk || r.AtRiskValue > 0));
    return [...list].sort((a, b) => {
      const x = sort.key === 'Supplier' ? a.Supplier.toLowerCase() : (a[sort.key] ?? -1);
      const y = sort.key === 'Supplier' ? b.Supplier.toLowerCase() : (b[sort.key] ?? -1);
      const dir = sort.key === 'Supplier' ? -sort.dir : sort.dir;
      return x < y ? -dir : x > y ? dir : 0;
    });
  }, [data, filter, risk, sort]);

  const onSort = (key) => setSort((s) => (s.key === key ? { key, dir: -s.dir } : { key, dir: -1 }));
  const th = (key, label, left) => (
    <th className={left ? 'ms-left' : undefined} onClick={() => onSort(key)}>{label}{sort.key === key ? (sort.dir > 0 ? ' ▲' : ' ▼') : ''}</th>
  );
  const t = data?.totals;

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await supplierOverviewExcel(params), `Supplier_Overview_${from}_${to}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <PageLayout
      title="Supplier Overview"
      description="Supplier-wise stock, sales, margin on sale, outstanding, and stock at risk (non-moving, expiring, expired)."
      actions={(tenants || []).length > 1 ? (
        <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
          {tenants.map((x) => <option key={x.tenant_id} value={x.tenant_id}>{x.tenant_name}</option>)}
        </select>
      ) : null}
    >
      <div className="ms-screen">
        <div className="ms-bar-controls">
          <label className="ms-field">Scope
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="">All stores</option>
              {storeOptions.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_name}</option>)}
            </select>
          </label>
          <label className="ms-field">Sales from<input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="ms-field">Sales to<input type="date" value={to} min={from} max={iso(new Date())} onChange={(e) => setTo(e.target.value)} /></label>
          <label className="ms-field">Non-moving after (days)<input type="number" min="1" value={nmDays} onChange={(e) => setNmDays(Math.max(1, Number(e.target.value) || 90))} /></label>
          <label className="ms-field">Expiring within (days)<input type="number" min="1" value={expDays} onChange={(e) => setExpDays(Math.max(1, Number(e.target.value) || 90))} /></label>
          <label className="ms-field">Find supplier<input placeholder="Name" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
          <label className="ms-field ms-check"><span>At-risk only</span><input type="checkbox" checked={risk} onChange={(e) => setRisk(e.target.checked)} /></label>
          <div className="ms-actions">
            <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
            <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
          </div>
        </div>

        {error ? <div className="ms-error" role="alert">{error}</div> : null}
        {loading && !data ? <div className="ms-note">Reading batches, sales and supplier balances…</div> : null}

        {t ? (
          <>
            <div className="ds-tiles">
              <Tile label="Stock value (cost)" value={fmtMoney(t.StockValue)} sub={`${t.Items} product lines · ${rows.length} suppliers shown`} tone="primary" />
              <Tile label="Sales" value={fmtMoney(t.Sales)} sub={`margin ${fmtMoney(t.Margin)} · ${fmtPct(t.MarginPercent)} on sale`} />
              <Tile label="Supplier outstanding" value={fmtMoney(t.Outstanding)} sub={`${t.PendingInvoices} pending invoices · paid-up stock ${fmtMoney(t.PaidUpStock)}`} tone={t.Outstanding > t.StockValue ? 'warn' : undefined} />
              <Tile label={`Non-moving (${data.nm_days}d)`} value={fmtMoney(t.NonMovingValue)} sub={`${fmtPct(t.NonMovingPercent)} of stock`} tone={t.NonMovingValue ? 'warn' : undefined} />
              <Tile label={`Expiring in ${data.expiry_days}d`} value={fmtMoney(t.ExpiringValue)} sub={`${fmtPct(t.ExpiringPercent)} of stock`} tone={t.ExpiringValue ? 'warn' : undefined} />
              <Tile label="Already expired" value={fmtMoney(t.ExpiredValue)} sub={`${fmtPct(t.ExpiredPercent)} of stock`} tone={t.ExpiredValue ? 'warn' : undefined} />
            </div>

            <div className="ms-tablewrap ms-tablewrap--tall">
              <table className="ms-table">
                <thead>
                  <tr>
                    {th('Supplier', 'Supplier', true)}
                    {th('StockValue', 'Stock')}
                    {th('Sales', 'Sales')}
                    {th('Margin', 'Margin')}
                    {th('MarginPercent', 'Margin % on sale')}
                    {th('Outstanding', 'Outstanding')}
                    {th('PaidUpStock', 'Paid-up stock')}
                    {th('NonMovingValue', `Non-moving ${data.nm_days}d`)}
                    {th('ExpiringValue', `Expiring ${data.expiry_days}d`)}
                    {th('ExpiredValue', 'Expired')}
                    {th('AtRiskPercent', 'At risk %')}
                    <th className="ms-left">Stock aging</th>
                    {th('StockToSalesDays', 'Stock : sales days')}
                  </tr>
                </thead>
                <tbody>
                  {rows.map((r) => (
                    <tr key={r.Supplier}>
                      <td className="ms-left">{r.Supplier}<small className="ms-muted">{r.Items} lines</small></td>
                      <td>{fmtMoney(r.StockValue)}</td>
                      <td>{fmtMoney(r.Sales)}</td>
                      <td className={r.Margin < 0 ? 'ms-down' : undefined}>{fmtMoney(r.Margin)}</td>
                      <td className={r.MarginPercent < 0 ? 'ms-down' : undefined}>{r.Sales ? fmtPct(r.MarginPercent) : '-'}</td>
                      <td className={r.Outstanding > 0 ? 'so-out' : undefined}>{r.Outstanding ? fmtMoney(r.Outstanding) : <span className="ms-muted">-</span>}{r.PendingInvoices ? <small className="ms-muted">{r.PendingInvoices} inv</small> : null}</td>
                      <td className={r.PaidUpStock < 0 ? 'ms-down' : undefined}>{fmtMoney(r.PaidUpStock)}</td>
                      <td className={r.NonMovingValue ? 'ds-corr' : undefined}>{r.NonMovingValue ? fmtMoney(r.NonMovingValue) : <span className="ms-muted">-</span>}{r.NonMovingValue ? <small>{fmtPct(r.NonMovingPercent)}</small> : null}</td>
                      <td className={r.ExpiringValue ? 'ds-corr' : undefined}>{r.ExpiringValue ? fmtMoney(r.ExpiringValue) : <span className="ms-muted">-</span>}{r.ExpiringValue ? <small>{fmtPct(r.ExpiringPercent)}</small> : null}</td>
                      <td className={r.ExpiredValue ? 'ms-down' : undefined}>{r.ExpiredValue ? fmtMoney(r.ExpiredValue) : <span className="ms-muted">-</span>}{r.ExpiredValue ? <small>{fmtPct(r.ExpiredPercent)}</small> : null}</td>
                      <td>{r.StockValue ? fmtPct(r.AtRiskPercent) : '-'}</td>
                      <td className="ms-left ds-splitcell"><AgingBar row={r} /></td>
                      <td>{r.StockToSalesDays == null ? '-' : r.StockToSalesDays}</td>
                    </tr>
                  ))}
                </tbody>
                <tfoot>
                  <tr className="ms-foot">
                    <td className="ms-left">Total</td>
                    <td>{fmtMoney(t.StockValue)}</td><td>{fmtMoney(t.Sales)}</td><td>{fmtMoney(t.Margin)}</td><td>{fmtPct(t.MarginPercent)}</td>
                    <td>{fmtMoney(t.Outstanding)}</td><td>{fmtMoney(t.PaidUpStock)}</td>
                    <td>{fmtMoney(t.NonMovingValue)}</td><td>{fmtMoney(t.ExpiringValue)}</td><td>{fmtMoney(t.ExpiredValue)}</td>
                    <td>{fmtPct(t.AtRiskPercent)}</td><td /><td />
                  </tr>
                </tfoot>
              </table>
            </div>
            <div className="ms-note">
              Stock, non-moving, expiring and expired are at cost (stock x item cost) on batches still in stock, with the supplier taken from the batch.
              Non-moving = not sold for over {data.nm_days} days (or never) and last received 10+ days ago. Sales and margin are for {data.from} to {data.to} and follow
              the batch each sale came from; margin % is on sale value. Outstanding is the latest SupplierTrans closing balance; paid-up stock is stock less outstanding.
              Stock : sales days = stock value / sales x days in the period. At risk = non-moving + expiring + expired (a batch can fall in more than one, so it may overstate slightly).
            </div>
            <div className="ds-legend">
              <span><i style={{ background: 'var(--ntm-warning)' }} />Non-moving</span>
              <span><i style={{ background: '#d98a2f' }} />Expiring soon</span>
              <span><i style={{ background: 'var(--ntm-error)' }} />Expired</span>
            </div>
          </>
        ) : null}
      </div>
    </PageLayout>
  );
}

export default SupplierOverviewPage;
