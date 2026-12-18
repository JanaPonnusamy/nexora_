// Supplier Stock & Sales -- per supplier: stock value, total sales, margin on
// sales (amount and %), and its share of total sales. Whole tenant, one store,
// or both (whole + every store as its own table). Abstract = supplier rows;
// Details = each supplier also split store-wise (and the suppliers inside
// "Others"). Beyond the top 30 suppliers, or at/below 1% of sales, suppliers
// fold into one "Others (n suppliers)" row unless "Show all suppliers" is
// ticked. Stock is at cost (Stock x ItemCost). Read-only.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { supplierStockSales, supplierStockSalesExcel } from '../../services/legacyOrderService.js';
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

// Same rule as the server's group_others(): keep a supplier on its own row only
// if it is in the top N and above the minimum share of sales.
function groupOthers(rows, topN, minShare, showAll) {
  if (showAll) return rows;
  const keep = rows.filter((r) => r.Rank <= topN && r.SalesShare > minShare);
  const rest = rows.filter((r) => !keep.includes(r));
  if (!rest.length) return keep;
  const sum = (k) => rest.reduce((a, r) => a + r[k], 0);
  const sales = sum('Sales');
  const margin = sum('Margin');
  return [...keep, {
    Supplier: `Others (${rest.length} suppliers)`, Items: sum('Items'), StockValue: sum('StockValue'),
    Sales: sales, Margin: margin, MarginPercent: sales ? (margin / sales) * 100 : 0,
    SalesShare: sum('SalesShare'), Rank: null, IsOthers: true, members: rest,
  }];
}

function ShareCell({ value }) {
  return (
    <td>
      <span className="sss-share">
        <span className="sss-share__bar"><i style={{ width: `${Math.min(value, 100)}%` }} /></span>
        {fmtPct(value)}
      </span>
    </td>
  );
}

function SubRow({ r, label }) {
  return (
    <tr className="sss-sub">
      <td />
      <td className="ms-left sss-sub__name">{label ?? r.Supplier}</td>
      <td>{fmtMoney(r.StockValue)}</td>
      <td>{fmtMoney(r.Sales)}</td>
      <td className={r.Margin < 0 ? 'ms-down' : undefined}>{fmtMoney(r.Margin)}</td>
      <td className={r.MarginPercent < 0 ? 'ms-down' : undefined}>{r.Sales ? fmtPct(r.MarginPercent) : '-'}</td>
      <ShareCell value={r.SalesShare} />
    </tr>
  );
}

function ViewTable({ view, data, mode, showAll, filter }) {
  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const list = groupOthers(view.rows, data.top_n, data.others_min_share, showAll);
    return q ? list.filter((r) => r.Supplier.toLowerCase().includes(q)) : list;
  }, [view, data, showAll, filter]);
  const t = view.totals;
  const details = mode === 'details';

  return (
    <div className="ms-tablewrap ms-tablewrap--tall">
      <table className="ms-table">
        <thead>
          <tr>
            <th>#</th>
            <th className="ms-left">Supplier</th>
            <th>Total stock value</th>
            <th>Total sales</th>
            <th>Margin on sales</th>
            <th>Margin %</th>
            <th>Sales contribution %</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <React.Fragment key={r.Supplier}>
              <tr className={r.IsOthers ? 'sss-others' : undefined}>
                <td>{r.Rank ?? ''}</td>
                <td className="ms-left">{r.Supplier}<small className="ms-muted">{r.Items} lines</small></td>
                <td>{fmtMoney(r.StockValue)}</td>
                <td>{fmtMoney(r.Sales)}</td>
                <td className={r.Margin < 0 ? 'ms-down' : undefined}>{fmtMoney(r.Margin)}</td>
                <td className={r.MarginPercent < 0 ? 'ms-down' : undefined}>{r.Sales ? fmtPct(r.MarginPercent) : '-'}</td>
                <ShareCell value={r.SalesShare} />
              </tr>
              {details && (r.stores || []).map((s) => <SubRow key={`${r.Supplier}|${s.StoreId}`} r={s} />)}
              {details && (r.members || []).map((m) => <SubRow key={`${r.Supplier}|${m.Supplier}`} r={m} />)}
            </React.Fragment>
          ))}
        </tbody>
        <tfoot>
          <tr className="ms-foot">
            <td />
            <td className="ms-left">Total</td>
            <td>{fmtMoney(t.StockValue)}</td>
            <td>{fmtMoney(t.Sales)}</td>
            <td>{fmtMoney(t.Margin)}</td>
            <td>{fmtPct(t.MarginPercent)}</td>
            <td>{fmtPct(t.SalesShare)}</td>
          </tr>
        </tfoot>
      </table>
    </div>
  );
}

export function SupplierStockSalesPage() {
  const { tenantId, tenants, changeTenant, stores } = useAuth();
  const [scope, setScope] = useState('whole');
  const [storeId, setStoreId] = useState('');
  const [mode, setMode] = useState('abstract');
  const [showAll, setShowAll] = useState(false);
  const [from, setFrom] = useState(monthStart);
  const [to, setTo] = useState(() => iso(new Date()));
  const [filter, setFilter] = useState('');
  const [data, setData] = useState(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [exporting, setExporting] = useState(false);
  useBusyCard(exporting, 'Exporting supplier stock & sales…');

  const storeOptions = (stores || []).filter((s) => String(s.tenant_id) === String(tenantId));
  useEffect(() => { setStoreId(storeOptions[0]?.store_id || ''); }, [tenantId]); // eslint-disable-line react-hooks/exhaustive-deps

  // Show-all and the Others grouping are applied locally, so only these refetch.
  const params = useMemo(() => ({ tenantId, storeId, from, to, scope, mode, showAll }), [tenantId, storeId, from, to, scope, mode, showAll]);

  const run = useCallback(async () => {
    if (!tenantId || !from || !to || (scope === 'store' && !storeId)) return;
    setLoading(true);
    setError('');
    try {
      setData(await supplierStockSales({ tenantId, storeId, from, to, scope, mode }));
    } catch (e) {
      setData(null);
      setError(e?.message || 'Could not load the report');
    } finally {
      setLoading(false);
    }
  }, [tenantId, storeId, from, to, scope, mode]);

  useEffect(() => { run(); }, [run]);

  const exportExcel = async () => {
    setExporting(true);
    try {
      saveBlob(await supplierStockSalesExcel(params), `Supplier_Stock_Sales_${from}_${to}.xlsx`);
    } catch (e) {
      setError(e?.message || 'Export failed');
    } finally {
      setExporting(false);
    }
  };

  return (
    <PageLayout
      title="Supplier Stock & Sales"
      description="Supplier-wise stock value, sales, margin and share of sales. Whole tenant, store-wise or both; abstract or details."
      actions={(tenants || []).length > 1 ? (
        <select className="ms-select" value={tenantId} onChange={(e) => changeTenant(e.target.value)} aria-label="Tenant">
          {tenants.map((x) => <option key={x.tenant_id} value={x.tenant_id}>{x.tenant_name}</option>)}
        </select>
      ) : null}
    >
      <div className="ms-screen">
        <div className="ms-bar-controls">
          <label className="ms-field">Report for
            <select value={scope} onChange={(e) => setScope(e.target.value)}>
              <option value="whole">Whole tenant</option>
              <option value="store">Single store</option>
              <option value="both">Both (whole + each store)</option>
            </select>
          </label>
          {scope === 'store' ? (
            <label className="ms-field">Store
              <select value={storeId} onChange={(e) => setStoreId(e.target.value)}>
                {storeOptions.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_name}</option>)}
              </select>
            </label>
          ) : null}
          <label className="ms-field">Mode
            <select value={mode} onChange={(e) => setMode(e.target.value)}>
              <option value="abstract">Abstract</option>
              <option value="details">Details (store-wise split)</option>
            </select>
          </label>
          <label className="ms-field">Sales from<input type="date" value={from} max={to} onChange={(e) => setFrom(e.target.value)} /></label>
          <label className="ms-field">Sales to<input type="date" value={to} min={from} max={iso(new Date())} onChange={(e) => setTo(e.target.value)} /></label>
          <label className="ms-field">Find supplier<input placeholder="Name" value={filter} onChange={(e) => setFilter(e.target.value)} /></label>
          <label className="ms-field ms-check" title="Unticked: top 30 suppliers above 1% of sales; the rest go under Others">
            <span>Show all suppliers</span>
            <input type="checkbox" checked={showAll} onChange={(e) => setShowAll(e.target.checked)} />
          </label>
          <div className="ms-actions">
            <button type="button" className="ntm-button" onClick={run} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
            <button type="button" className="ntm-button ntm-button--primary" onClick={exportExcel} disabled={!data || exporting}>{exporting ? 'Preparing…' : 'Download Excel'}</button>
          </div>
        </div>

        {error ? <div className="ms-error" role="alert">{error}</div> : null}
        {loading && !data ? <div className="ms-note">Reading batches and sales… the whole-tenant view can take up to a minute.</div> : null}

        {data ? data.views.map((view, i) => {
          const body = <ViewTable view={view} data={data} mode={mode} showAll={showAll} filter={filter} />;
          const head = `${view.label} · sales ${fmtMoney(view.totals.Sales)} · stock ${fmtMoney(view.totals.StockValue)}`;
          return data.views.length > 1 ? (
            <details key={view.key} open={i === 0} className="sss-section">
              <summary>{head}</summary>
              {body}
            </details>
          ) : (
            <React.Fragment key={view.key}>
              <div className="ms-note sss-head">{head}</div>
              {body}
            </React.Fragment>
          );
        }) : null}

        {data ? (
          <div className="ms-note">
            Stock is at cost (stock x item cost) on batches still in stock, with the supplier taken from the batch. A batch received as a warehouse transfer
            (no supplier on the batch) is credited to the supplier carrying the warehouse's GST number. Sales and margin are for {data.from} to {data.to} and follow
            the batch each sale came from; margin = sales less cost of sales, and margin % is on sales. Sales contribution is the supplier's share of total sales in that table.
            Unticked "Show all suppliers": only the top {data.top_n} suppliers above {data.others_min_share}% of sales are listed and the rest are totalled under Others.
          </div>
        ) : null}
      </div>
    </PageLayout>
  );
}

export default SupplierStockSalesPage;
