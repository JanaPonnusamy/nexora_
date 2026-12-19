// Offer Purchase Report (Admin Reports, owner 2026-12-19): was each purchase bought with the offer that was
// available -- from ANY supplier, not only one? Offers known = free goods any store got from an outside supplier
// in the period, the schemes on the supplier stock lists (web portals / mail) and the supplier offer files.
// Items the warehouse bought with an offer and sent to the stores count as offer purchases ("Via central supply").
// backend: modules/supplier_offers/purchase_report.py. Super admin only.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AgGridReact } from 'ag-grid-react';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-quartz.css';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { offerPurchaseReport, offerPurchaseReportExcel } from '../../services/supplierOffersService.js';
import { downloadBlob } from '../../services/labelExportService.js';
import './supplierOffers.css';

const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const qty = (v) => (v == null || v === '' ? '' : num(v).toLocaleString('en-IN', { maximumFractionDigits: 1 }));
const money = (v) => (v == null || v === '' ? '' : num(v).toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }));
const rupees = (v) => `₹${num(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
const day = (v) => {
  if (!v) return '';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short', year: '2-digit' });
};
const offerText = (b, f) => (num(b) > 0 ? `${qty(b)}+${qty(f)}` : '');
const lossCell = (p) => (num(p.value) ? rupees(p.value) : '');
const PERIODS = [30, 60, 90, 180];

const LINE_COLS = [
  { field: 'status', headerName: 'Status', width: 120, pinned: 'left' },
  { field: 'store_code', headerName: 'Store', width: 75, pinned: 'left' },
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 210, pinned: 'left' },
  { field: 'grn_date', headerName: 'Bought', width: 95, valueFormatter: (p) => day(p.value) },
  { field: 'supplier_name', headerName: 'From', width: 190 },
  { headerName: 'Qty', width: 80, valueGetter: (p) => offerText(p.data.qty, p.data.free) },
  { field: 'net_rate', headerName: 'Our net', width: 90, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'mrp', headerName: 'MRP', width: 85, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'o_source', headerName: 'Offer seen on', width: 115 },
  { field: 'o_store', headerName: 'At', width: 70 },
  { field: 'o_supplier', headerName: 'Offer from', width: 190 },
  { headerName: 'Offer', width: 80, valueGetter: (p) => offerText(p.data.o_base, p.data.o_free) },
  { field: 'o_net', headerName: 'Offer net', width: 95, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'loss', headerName: 'Loss', width: 95, type: 'rightAligned', sort: 'desc', valueFormatter: lossCell },
];
const SVS_COLS = [
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 210, pinned: 'left' },
  { field: 'mrp', headerName: 'MRP', width: 85, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'o_store', headerName: 'Store with offer', width: 120 },
  { field: 'o_supplier', headerName: 'Offer from', width: 190 },
  { headerName: 'Offer', width: 80, valueGetter: (p) => offerText(p.data.o_base, p.data.o_free) },
  { field: 'o_net', headerName: 'Offer net', width: 95, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'o_date', headerName: 'Offer date', width: 100, valueFormatter: (p) => day(p.value) },
  { field: 'stores_without', headerName: 'Bought without it', width: 140 },
  { field: 'lines', headerName: 'Lines', width: 75, type: 'rightAligned' },
  { field: 'qty', headerName: 'Packs', width: 85, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'avg_net', headerName: 'Avg net paid', width: 105, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'loss', headerName: 'Loss', width: 95, type: 'rightAligned', sort: 'desc', valueFormatter: lossCell },
];
const CENTRAL_COLS = [
  { field: 'store_code', headerName: 'Store', width: 75, pinned: 'left' },
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 210, pinned: 'left' },
  { field: 'qty', headerName: 'Packs received', width: 115, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'value', headerName: 'Value', width: 100, type: 'rightAligned', sort: 'desc', valueFormatter: (p) => rupees(p.value) },
  { field: 'net_rate', headerName: 'Transfer net', width: 100, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'supplier_name', headerName: 'From', width: 200 },
  { field: 'w_supplier', headerName: 'Warehouse bought from', width: 200 },
  { headerName: 'Warehouse offer', width: 115, valueGetter: (p) => offerText(p.data.w_base, p.data.w_free) },
  { field: 'w_net', headerName: 'Warehouse net', width: 110, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'w_date', headerName: 'Warehouse GRN', width: 115, valueFormatter: (p) => day(p.value) },
];
const STORE_COLS = [
  { field: 'store_code', headerName: 'Store', width: 90, pinned: 'left', valueFormatter: (p) => `${p.value}${p.data.warehouse ? ' (warehouse)' : ''}` },
  { field: 'lines', headerName: 'Lines', width: 85, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'value', headerName: 'Value', width: 115, type: 'rightAligned', valueFormatter: (p) => rupees(p.value) },
  { field: 'outside_lines', headerName: 'Outside suppliers', width: 130, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'with_offer', headerName: 'With offer', width: 100, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'central_offer', headerName: 'Via central (offer)', width: 140, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'missed', headerName: 'Missed', width: 90, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'smaller', headerName: 'Smaller offer', width: 110, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'missed_loss', headerName: 'Missed loss', width: 110, type: 'rightAligned', valueFormatter: lossCell },
  { field: 'smaller_loss', headerName: 'Smaller loss', width: 110, type: 'rightAligned', valueFormatter: lossCell },
  { field: 'loss', headerName: 'Total loss', width: 105, type: 'rightAligned', sort: 'desc', valueFormatter: lossCell },
  { field: 'offer_share', headerName: 'Offer share %', width: 115, type: 'rightAligned' },
];
const SUPPLIER_COLS = [
  { field: 'supplier_name', headerName: 'Bought from', flex: 1, minWidth: 220, pinned: 'left' },
  { field: 'lines', headerName: 'Lines', width: 85, type: 'rightAligned' },
  { field: 'products', headerName: 'Products', width: 95, type: 'rightAligned' },
  { field: 'value', headerName: 'Value', width: 110, type: 'rightAligned', valueFormatter: (p) => rupees(p.value) },
  { field: 'loss', headerName: 'Loss', width: 100, type: 'rightAligned', sort: 'desc', valueFormatter: lossCell },
  { field: 'top_product', headerName: 'Biggest item', width: 230 },
];
const MONTH_COLS = [
  { field: 'month', headerName: 'Month', width: 100, pinned: 'left' },
  { field: 'lines', headerName: 'Lines', width: 90, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'value', headerName: 'Value', width: 120, type: 'rightAligned', valueFormatter: (p) => rupees(p.value) },
  { field: 'with_offer', headerName: 'With offer', width: 105, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'central_offer', headerName: 'Via central (offer)', width: 140, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'missed', headerName: 'Missed', width: 90, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'smaller', headerName: 'Smaller offer', width: 110, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'loss', headerName: 'Loss', width: 100, type: 'rightAligned', valueFormatter: lossCell },
];
const TABS = [
  { id: 'lines', label: 'Missed offers', cols: LINE_COLS },
  { id: 'store_vs_store', label: 'Store vs store', cols: SVS_COLS },
  { id: 'central', label: 'Via central supply', cols: CENTRAL_COLS },
  { id: 'by_store', label: 'By store', cols: STORE_COLS },
  { id: 'by_supplier', label: 'By supplier', cols: SUPPLIER_COLS },
  { id: 'by_month', label: 'By month', cols: MONTH_COLS },
];
const DEFAULT_COL = { resizable: true, sortable: true, filter: true };

export function OfferPurchaseReportPage() {
  const auth = useAuth();
  const [tenantId, setTenantId] = useState(auth.tenantId || '');
  const [days, setDays] = useState(90);
  const [tab, setTab] = useState('lines');
  const [search, setSearch] = useState('');
  const [report, setReport] = useState(null);
  const [status, setStatus] = useState({ state: 'idle', message: '' });
  const ticket = useRef(0);

  useEffect(() => { if (!tenantId && auth.tenantId) setTenantId(auth.tenantId); }, [auth.tenantId, tenantId]);

  function run() {
    if (!tenantId) return;
    const id = ++ticket.current;
    setStatus({ state: 'loading', message: 'Checking every purchase line against the offers known…' });
    offerPurchaseReport(tenantId, days).then((res) => {
      if (id !== ticket.current) return;
      setReport(res);
      setStatus({ state: 'idle', message: '' });
    }).catch((err) => {
      if (id !== ticket.current) return;
      setStatus({ state: 'error', message: err.message });
    });
  }

  useEffect(() => { setReport(null); run(); }, [tenantId, days]); // eslint-disable-line react-hooks/exhaustive-deps

  async function exportExcel() {
    setStatus({ state: 'loading', message: 'Preparing the Excel…' });
    try {
      const blob = await offerPurchaseReportExcel(tenantId, days);
      const code = (auth.tenants || []).find((t) => t.tenant_id === tenantId)?.tenant_code || 'tenant';
      downloadBlob(blob, `Offer Purchase Report ${code} ${days} days.xlsx`);
      setStatus({ state: 'idle', message: '' });
    } catch (err) {
      setStatus({ state: 'error', message: err.message });
    }
  }

  const current = TABS.find((t) => t.id === tab) || TABS[0];
  const rows = useMemo(() => {
    const all = report?.[tab] || [];
    const term = search.trim().toLowerCase();
    if (!term) return all;
    return all.filter((r) => ['product_name', 'supplier_name', 'o_supplier', 'store_code'].some((k) => String(r[k] || '').toLowerCase().includes(term)));
  }, [report, tab, search]);
  const s = report?.summary || {};
  const loading = status.state === 'loading';

  return (
    <PageLayout
      title="Offer Purchase Report"
      description="Purchases made without an offer that was available from any supplier, offers one store got and another missed, and items the warehouse bought with an offer and sent to the stores."
      dense
    >
      <div className="ntm-supplier-stock__toolbar">
        <label>
          Tenant
          <select value={tenantId} onChange={(e) => setTenantId(e.target.value)}>
            {!tenantId ? <option value="">Select tenant</option> : null}
            {(auth.tenants || []).map((t) => (
              <option key={t.tenant_id} value={t.tenant_id}>{(t.tenant_name || t.tenant_code || t.tenant_id).trim()}</option>
            ))}
          </select>
        </label>
        <label>
          Period
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {PERIODS.map((d) => <option key={d} value={d}>Last {d} days</option>)}
          </select>
        </label>
        <label>
          Search
          <input type="text" value={search} placeholder="Product, supplier or store" onChange={(e) => setSearch(e.target.value)} />
        </label>
        <button type="button" className="ntm-button ntm-button--secondary" disabled={!tenantId || loading} onClick={run}>Reload</button>
        <button type="button" className="ntm-button ntm-button--primary" disabled={!report || loading} onClick={exportExcel}>Export Excel</button>
      </div>

      {report ? (
        <div className="ntm-so-kpis">
          <div className="ntm-so-kpi is-bad"><b>{rupees(s.loss)}</b><span>loss: {qty(s.missed)} missed + {qty(s.smaller)} smaller offers on {qty(s.loss_products)} items, since {day(report.since)}</span></div>
          <div className="ntm-so-kpi is-bad"><b>{rupees(s.store_vs_store_loss)}</b><span>of it where another store got the offer ({qty(s.store_vs_store_products)} items)</span></div>
          <div className="ntm-so-kpi is-good"><b>{qty(s.with_offer)}</b><span>outside purchases with the offer ({rupees(s.with_offer_value)}); offer share {s.offer_share ?? '-'}% where an offer was known</span></div>
          <div className="ntm-so-kpi is-good"><b>{qty(s.central_offer)}</b><span>store lines via central supply of items the warehouse bought with an offer ({rupees(s.central_offer_value)})</span></div>
        </div>
      ) : null}

      <div className="ntm-so-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={`ntm-so-tab${tab === t.id ? ' is-active' : ''}`} onClick={() => setTab(t.id)}>
            {t.label}{report?.[t.id] ? ` (${qty(report[t.id].length)})` : ''}
          </button>
        ))}
      </div>

      {status.message ? <div className={`ntm-ssl-status is-${status.state}`}>{status.message}</div> : null}
      {tab === 'lines' && s.lines_total > s.lines_shown ? (
        <div className="ntm-ssl-status">Showing the {qty(s.lines_shown)} biggest of {qty(s.lines_total)} lines; the Excel has the same list.</div>
      ) : null}

      <div className="ntm-ssl-grid ag-theme-quartz">
        <AgGridReact
          rowData={rows}
          columnDefs={current.cols}
          defaultColDef={DEFAULT_COL}
          overlayNoRowsTemplate="<span>Nothing to show.</span>"
          animateRows={false}
          enableCellTextSelection
        />
      </div>

      <details className="ntm-so-rules">
        <summary>How it is worked out</summary>
        <p className="ntm-so-muted">
          Offers known: free goods any store got from an outside supplier in the period, schemes on the supplier stock lists
          and supplier offer files (Supplier Offer List). Same item = same name and MRP; a supplier-list offer without MRP needs our
          PTR within 0.85-1.18x of its PTR. Loss = (our net - offer net) x packs received; a gap above 1.5x is another pack and is
          left out. Purchases from the group's own suppliers are never a loss: when the warehouse bought the item with an offer in
          the 120 days before, the store line counts as an offer purchase (Via central supply).
        </p>
      </details>
    </PageLayout>
  );
}
