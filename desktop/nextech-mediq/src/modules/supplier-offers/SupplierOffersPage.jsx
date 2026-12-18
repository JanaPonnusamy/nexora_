// Supplier Offer List (owner 2026-12-18): one list of free-goods offers kept beside Supplier Stock --
// offers our stores got on their purchases, schemes on the harvested supplier stock lists (web portals),
// and offer files a supplier sends (txt / csv / Excel). Two working views on top:
//   * Central offer list -- the offer lot (buy + free) sells within N days across the stores, and the
//     warehouse has not handled the item in the last 3 months: buy the lot centrally with the offer;
//   * Missed offers -- a store bought without the offer another purchase got (same item + MRP).
// Works for any tenant; the warehouse is the store flagged is_warehouse.
import React, { useEffect, useMemo, useRef, useState } from 'react';
import { AgGridReact } from 'ag-grid-react';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-quartz.css';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import {
  centralOfferList, importOfferFile, listOffers, missedOffers, offerSuppliers, previewOfferFile, refreshOffers, saveOfferSettings,
} from '../../services/supplierOffersService.js';
import { isSuperAdmin } from '../../navigation/access.js';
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
const SOURCE_LABEL = { PURCHASE: 'Our purchase', PORTAL: 'Supplier list', FILE: 'Offer file' };

const OFFER_COLS = [
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 230, pinned: 'left' },
  { field: 'source', headerName: 'From', width: 120, valueFormatter: (p) => SOURCE_LABEL[p.value] || p.value },
  { field: 'supplier_name', headerName: 'Supplier', width: 220 },
  { headerName: 'Offer', width: 90, valueGetter: (p) => offerText(p.data.base_qty, p.data.free_qty) },
  { field: 'mrp', headerName: 'MRP', width: 90, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'ptr', headerName: 'PTR', width: 90, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'net_rate', headerName: 'Net rate', width: 95, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'supplier_stock', headerName: 'Supplier stock', width: 110, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'offer_date', headerName: 'Seen', width: 100, valueFormatter: (p) => day(p.value) },
  { field: 'valid_to', headerName: 'Valid till', width: 100, valueFormatter: (p) => day(p.value) },
  { field: 'source_ref', headerName: 'Reference', width: 170 },
];
const CENTRAL_COLS = [
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 220, pinned: 'left' },
  { field: 'supplier_name', headerName: 'Offer from', width: 200 },
  { field: 'source', headerName: 'Seen on', width: 110, valueFormatter: (p) => SOURCE_LABEL[p.value] || p.value },
  { headerName: 'Offer', width: 80, valueGetter: (p) => offerText(p.data.base_qty, p.data.free_qty) },
  { field: 'net_rate', headerName: 'Offer net', width: 95, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'avg_net', headerName: 'Our plain net', width: 110, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'packs', headerName: 'Packs sold', width: 100, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'lots', headerName: 'Lots', width: 70, type: 'rightAligned' },
  { field: 'store_list', headerName: 'Stores selling', width: 130 },
  { field: 'supplier_stock', headerName: 'Supplier stock', width: 110, type: 'rightAligned', valueFormatter: (p) => qty(p.value) },
  { field: 'gain', headerName: 'Saving', width: 100, type: 'rightAligned', sort: 'desc', valueFormatter: (p) => (num(p.value) ? rupees(p.value) : '') },
];
const MISSED_COLS = [
  { field: 'store_code', headerName: 'Store', width: 80, pinned: 'left' },
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 210, pinned: 'left' },
  { field: 'grn_date', headerName: 'Bought', width: 95, valueFormatter: (p) => day(p.value) },
  { field: 'supplier_name', headerName: 'From', width: 190 },
  { headerName: 'Qty', width: 80, valueGetter: (p) => offerText(p.data.qty, p.data.free) },
  { field: 'net_rate', headerName: 'Net', width: 90, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'o_store', headerName: 'Offer at', width: 85 },
  { field: 'o_supplier', headerName: 'Offer from', width: 190 },
  { headerName: 'Offer', width: 80, valueGetter: (p) => offerText(p.data.o_base, p.data.o_free) },
  { field: 'o_net', headerName: 'Offer net', width: 95, type: 'rightAligned', valueFormatter: (p) => money(p.value) },
  { field: 'extra', headerName: 'Paid extra', width: 105, type: 'rightAligned', sort: 'desc', valueFormatter: (p) => rupees(p.value) },
];
const DEFAULT_COL = { resizable: true, sortable: true, filter: true };
const TABS = [
  { id: 'offers', label: 'Offer list' },
  { id: 'central', label: 'Central offer list' },
  { id: 'missed', label: 'Missed offers' },
];

function ImportDialog({ tenantId, suppliers, onClose, onDone }) {
  const [file, setFile] = useState(null);
  const [supplierCode, setSupplierCode] = useState('');
  const [preview, setPreview] = useState(null);
  const [mapping, setMapping] = useState({});
  const [state, setState] = useState({ busy: false, message: '' });

  async function pick(f) {
    setFile(f);
    setPreview(null);
    if (!f) return;
    setState({ busy: true, message: 'Reading the file…' });
    try {
      const data = await previewOfferFile(tenantId, f);
      setPreview(data);
      setMapping(data.mapping || {});
      setState({ busy: false, message: `${data.row_count} rows found (header on row ${data.header_row || 1}). Check the columns below.` });
    } catch (err) {
      setState({ busy: false, message: err.message });
    }
  }

  async function run() {
    const sup = suppliers.find((s) => String(s.supplier_code) === String(supplierCode));
    setState({ busy: true, message: 'Importing…' });
    try {
      const res = await importOfferFile({ tenantId, supplierCode, supplierName: sup?.supplier_name || '', mapping, file });
      onDone(`${res.imported} offers imported${res.skipped ? `, ${res.skipped} rows without an offer skipped` : ''}.`);
    } catch (err) {
      setState({ busy: false, message: err.message });
    }
  }

  const fields = preview?.fields || [];
  return (
    <div className="ntm-so-modal" role="dialog" aria-modal="true">
      <div className="ntm-so-modal__card">
        <div className="ntm-so-modal__head">
          <strong>Import a supplier offer list</strong>
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose}>Close</button>
        </div>
        <p className="ntm-so-muted">A txt, csv or Excel file from the supplier. The supplier's earlier offer file is replaced.</p>
        <div className="ntm-supplier-stock__toolbar">
          <label>
            Supplier
            <select value={supplierCode} onChange={(e) => setSupplierCode(e.target.value)}>
              <option value="">Select supplier</option>
              {suppliers.map((s) => (
                <option key={s.supplier_code} value={s.supplier_code}>{(s.supplier_name || s.supplier_code).trim()} ({s.supplier_code})</option>
              ))}
            </select>
          </label>
          <label>
            File
            <input type="file" accept=".txt,.csv,.tsv,.xlsx,.xls" onChange={(e) => pick(e.target.files?.[0] || null)} />
          </label>
        </div>
        {state.message ? <div className="ntm-ssl-status">{state.message}</div> : null}
        {preview ? (
          <>
            <div className="ntm-so-map">
              {fields.map((f) => (
                <label key={f.value}>
                  {f.label}{f.mandatory ? ' *' : ''}
                  <select value={mapping[f.value] ?? ''} onChange={(e) => setMapping((m) => ({ ...m, [f.value]: e.target.value === '' ? undefined : Number(e.target.value) }))}>
                    <option value="">—</option>
                    {preview.headers.map((h, i) => <option key={`${h}-${i}`} value={i}>{h}</option>)}
                  </select>
                </label>
              ))}
            </div>
            <div className="ntm-so-preview">
              <table>
                <thead><tr>{preview.headers.map((h, i) => <th key={`${h}-${i}`}>{h}</th>)}</tr></thead>
                <tbody>{preview.rows.slice(0, 8).map((r, i) => <tr key={i}>{r.map((c, j) => <td key={j}>{c}</td>)}</tr>)}</tbody>
              </table>
            </div>
          </>
        ) : null}
        <div className="ntm-so-modal__foot">
          <button type="button" className="ntm-button ntm-button--primary" disabled={!preview || !supplierCode || state.busy || mapping.product_name == null} onClick={run}>
            {state.busy ? 'Working…' : 'Import offers'}
          </button>
        </div>
      </div>
    </div>
  );
}

export function SupplierOffersPage() {
  const auth = useAuth();
  const superAdmin = isSuperAdmin(auth.user);
  const [tenantId, setTenantId] = useState(auth.tenantId || '');
  const [tab, setTab] = useState('offers');
  const [source, setSource] = useState('');
  const [search, setSearch] = useState('');
  const [data, setData] = useState({ offers: null, central: null, missed: null });
  const [status, setStatus] = useState({ state: 'idle', message: '' });
  const [suppliers, setSuppliers] = useState([]);
  const [importing, setImporting] = useState(false);
  const [rules, setRules] = useState(null);
  const ticket = useRef(0);

  useEffect(() => { if (!tenantId && auth.tenantId) setTenantId(auth.tenantId); }, [auth.tenantId, tenantId]);

  function load(which = tab) {
    if (!tenantId) return;
    const id = ++ticket.current;
    const call = which === 'central' ? centralOfferList(tenantId) : which === 'missed' ? missedOffers(tenantId) : listOffers(tenantId);
    setStatus({ state: 'loading', message: which === 'offers' ? 'Loading offers…' : 'Working it out from the stores’ sales and purchases…' });
    call.then((res) => {
      if (id !== ticket.current) return;
      setData((d) => ({ ...d, [which]: res }));
      if (res?.settings) setRules(res.settings);
      setStatus({ state: 'idle', message: '' });
    }).catch((err) => {
      if (id !== ticket.current) return;
      setStatus({ state: 'error', message: err.message });
    });
  }

  useEffect(() => {
    setData({ offers: null, central: null, missed: null });
    if (!tenantId) return;
    load(tab);
    offerSuppliers(tenantId).then(setSuppliers).catch(() => setSuppliers([]));
  }, [tenantId]); // eslint-disable-line react-hooks/exhaustive-deps

  useEffect(() => { if (tenantId && !data[tab]) load(tab); }, [tab]); // eslint-disable-line react-hooks/exhaustive-deps

  async function rebuild() {
    setStatus({ state: 'loading', message: 'Reading offers from our purchases and the supplier stock lists…' });
    try {
      const res = await refreshOffers(tenantId);
      setStatus({ state: 'idle', message: `${res.purchase_offers} offers from our purchases, ${res.portal_offers} from supplier stock lists.` });
      setData({ offers: null, central: null, missed: null });
      load(tab);
    } catch (err) {
      setStatus({ state: 'error', message: err.message });
    }
  }

  async function saveRules() {
    try {
      const saved = await saveOfferSettings(tenantId, {
        lot_days: num(rules.lot_days), exclude_days: num(rules.exclude_days), purchase_days: num(rules.purchase_days),
        own_supplier_pattern: rules.own_supplier_pattern || '',
      });
      setRules(saved);
      setData((d) => ({ ...d, central: null, missed: null }));
      setStatus({ state: 'idle', message: 'Offer rules saved.' });
    } catch (err) {
      setStatus({ state: 'error', message: err.message });
    }
  }

  const offers = data.offers?.items || [];
  const shownOffers = useMemo(() => {
    const term = search.trim().toLowerCase();
    return offers.filter((r) => (!source || r.source === source)
      && (!term || String(r.product_name || '').toLowerCase().includes(term) || String(r.supplier_name || '').toLowerCase().includes(term)));
  }, [offers, source, search]);
  const rows = tab === 'offers' ? shownOffers : (data[tab]?.items || []).filter((r) => !search.trim()
    || String(r.product_name || '').toLowerCase().includes(search.trim().toLowerCase()));
  const cols = tab === 'central' ? CENTRAL_COLS : tab === 'missed' ? MISSED_COLS : OFFER_COLS;
  const canEdit = data.offers?.can_edit ?? true;
  const counts = Object.fromEntries((data.offers?.counts || []).map((c) => [c.source, c]));
  const cs = data.central?.summary;
  const ms = data.missed?.summary;
  const loading = status.state === 'loading';

  return (
    <PageLayout title="Supplier Offer List" description="Free-goods offers from our purchases, supplier web portals and supplier offer files, the central offer list and the offers a store missed." dense>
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
          Search
          <input type="text" value={search} placeholder="Product or supplier" onChange={(e) => setSearch(e.target.value)} />
        </label>
        {tab === 'offers' ? (
          <label>
            From
            <select value={source} onChange={(e) => setSource(e.target.value)}>
              <option value="">All sources</option>
              {Object.entries(SOURCE_LABEL).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
        ) : null}
        <button type="button" className="ntm-button ntm-button--secondary" disabled={!tenantId || loading} onClick={() => load(tab)}>Reload</button>
        {canEdit ? (
          <>
            <button type="button" className="ntm-button ntm-button--secondary" disabled={!tenantId || loading} onClick={rebuild}>Refresh offers</button>
            <button type="button" className="ntm-button ntm-button--primary" disabled={!tenantId} onClick={() => setImporting(true)}>Import offer file</button>
          </>
        ) : null}
      </div>

      <div className="ntm-so-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={`ntm-so-tab${tab === t.id ? ' is-active' : ''}`} onClick={() => setTab(t.id)}>
            {t.label}
          </button>
        ))}
      </div>

      <div className="ntm-so-kpis">
        {tab === 'offers' ? Object.entries(SOURCE_LABEL).map(([k, v]) => (
          <div key={k} className="ntm-so-kpi"><b>{qty(counts[k]?.offers || 0)}</b><span>{v}: offers on {qty(counts[k]?.items || 0)} items{counts[k]?.last_update ? ` · ${day(counts[k].last_update)}` : ''}</span></div>
        )) : null}
        {tab === 'central' && cs ? (
          <>
            <div className="ntm-so-kpi"><b>{qty(cs.items)}</b><span>items whose offer lot sells within {rules?.lot_days} days across the stores</span></div>
            <div className="ntm-so-kpi is-good"><b>{rupees(cs.gain)}</b><span>saving every {rules?.lot_days} days if the warehouse buys them with the offer</span></div>
            <div className="ntm-so-kpi"><b>{qty(cs.warehouse_items_left_out)}</b><span>items left to the warehouse (bought or sold there in {rules?.exclude_days} days)</span></div>
          </>
        ) : null}
        {tab === 'missed' && ms ? (
          <>
            <div className="ntm-so-kpi is-bad"><b>{qty(ms.lines)}</b><span>purchases without the offer another purchase got ({qty(ms.items)} items)</span></div>
            <div className="ntm-so-kpi is-bad"><b>{rupees(ms.extra)}</b><span>paid extra against the offer rate ({rules?.purchase_days} days)</span></div>
            <div className="ntm-so-kpi"><b>{rupees(ms.other_store_extra)}</b><span>of it where another store had the offer</span></div>
          </>
        ) : null}
      </div>

      {status.message ? <div className={`ntm-ssl-status is-${status.state}`}>{status.message}</div> : null}

      <div className="ntm-ssl-grid ag-theme-quartz">
        <AgGridReact
          rowData={rows}
          columnDefs={cols}
          defaultColDef={DEFAULT_COL}
          overlayNoRowsTemplate={tab === 'offers' ? '<span>No offers yet. Use "Refresh offers" or import a supplier offer file.</span>' : '<span>Nothing to show.</span>'}
          animateRows={false}
          enableCellTextSelection
        />
      </div>

      {superAdmin && rules ? (
        <details className="ntm-so-rules">
          <summary>Offer rules for this tenant</summary>
          <div className="ntm-supplier-stock__toolbar">
            <label>Lot sells within (days)<input type="text" value={rules.lot_days} onChange={(e) => setRules({ ...rules, lot_days: e.target.value })} /></label>
            <label>Leave to the warehouse if handled within (days)<input type="text" value={rules.exclude_days} onChange={(e) => setRules({ ...rules, exclude_days: e.target.value })} /></label>
            <label>Purchases read (days)<input type="text" value={rules.purchase_days} onChange={(e) => setRules({ ...rules, purchase_days: e.target.value })} /></label>
            <label>Own-group suppliers (pattern)<input type="text" value={rules.own_supplier_pattern || ''} onChange={(e) => setRules({ ...rules, own_supplier_pattern: e.target.value })} /></label>
            <button type="button" className="ntm-button ntm-button--primary" onClick={saveRules}>Save rules</button>
          </div>
        </details>
      ) : null}

      {importing ? (
        <ImportDialog
          tenantId={tenantId}
          suppliers={suppliers}
          onClose={() => setImporting(false)}
          onDone={(msg) => { setImporting(false); setStatus({ state: 'idle', message: msg }); setData({ offers: null, central: null, missed: null }); load(tab); }}
        />
      ) : null}
    </PageLayout>
  );
}
