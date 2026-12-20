// Sister Stock Control (Admin Reports, owner 2026-12-20): what the control did.
// Lines another store held unsold became transfer requests (by the control
// after each order run, or by the PM from the assign dialog); supplier orders
// placed anyway carry the PM's reason. backend: legacy_order/sister_stock_guard.py.
// The analysis of past purchases is the Tenant Analysis report "Bought while a
// sister store holds it unsold". Super admin only.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { AgGridReact } from 'ag-grid-react';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-quartz.css';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import {
  legacySaveSisterStockSettings, legacySisterStockOverrides, legacySisterStockSettings, legacySisterStockSummary,
} from '../../services/legacyOrderService.js';
import './sisterStock.css';

const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const rupees = (v) => `₹${num(v).toLocaleString('en-IN', { maximumFractionDigits: 0 })}`;
const when = (v) => {
  if (!v) return '';
  const d = new Date(`${v}`.endsWith('Z') ? v : `${v}Z`);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString('en-IN', { dateStyle: 'medium', timeStyle: 'short' });
};
const PERIODS = [7, 30, 90];
const count = (o, k) => num(o?.[k]?.count);

const OVERRIDE_COLS = [
  { field: 'created_at', headerName: 'When', width: 150, sort: 'desc', valueFormatter: (p) => when(p.value) },
  { field: 'store_name', headerName: 'Store', width: 75 },
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 200 },
  { field: 'supplier_name', headerName: 'Ordered from', width: 190 },
  { field: 'order_packs', headerName: 'Packs', width: 75, type: 'rightAligned' },
  { field: 'reason', headerName: 'Reason', width: 230 },
  { field: 'note', headerName: 'Note', width: 180 },
  { field: 'sister_stores', headerName: 'Unsold at (units)', width: 150 },
  { field: 'sister_value', headerName: 'Their value', width: 100, type: 'rightAligned', valueFormatter: (p) => rupees(p.value) },
  { field: 'created_by', headerName: 'By', width: 110 },
];
const DEFAULT_COL = { resizable: true, sortable: true, filter: true };

// Both off until the super admin switches them on (this HO's order database).
const SWITCHES = [
  {
    name: 'auto_transfer',
    label: 'Auto transfer',
    help: 'Open order lines another store holds unsold move to store transfers by themselves: after every order run, when Procurement opens an order, and on customer enquiry orders.',
  },
  {
    name: 'block_assign',
    label: 'Block supplier assign',
    help: 'Assigning such a line to a supplier asks the PM to transfer it or give a reason; Auto assign leaves those lines out.',
  },
];

export function SisterStockControlPage() {
  const [days, setDays] = useState(30);
  const [summary, setSummary] = useState(null);
  const [rows, setRows] = useState([]);
  const [status, setStatus] = useState({ state: 'idle', text: '' });
  const [settings, setSettings] = useState(null);
  const [saving, setSaving] = useState('');

  useEffect(() => {
    legacySisterStockSettings().then(setSettings).catch((e) => setStatus({ state: 'error', text: e?.message || 'Could not read the settings.' }));
  }, []);
  const toggle = (name) => {
    setSaving(name);
    legacySaveSisterStockSettings({ [name]: !settings?.[name] })
      .then(setSettings)
      .catch((e) => setStatus({ state: 'error', text: e?.message || 'Could not save.' }))
      .finally(() => setSaving(''));
  };

  const load = useCallback(() => {
    setStatus({ state: 'loading', text: 'Loading…' });
    Promise.all([legacySisterStockSummary(days), legacySisterStockOverrides('', days)])
      .then(([s, o]) => { setSummary(s); setRows(o); setStatus({ state: 'ok', text: '' }); })
      .catch((e) => setStatus({ state: 'error', text: e?.message || 'Could not load.' }));
  }, [days]);
  useEffect(() => { load(); }, [load]);

  const stores = summary?.stores || [];
  const tot = useMemo(() => stores.reduce((t, s) => ({
    auto: t.auto + count(s.auto, 'OPEN') + count(s.auto, 'DONE') + count(s.auto, 'CANCELLED'),
    autoDone: t.autoDone + count(s.auto, 'DONE'),
    pm: t.pm + count(s.pm, 'OPEN') + count(s.pm, 'DONE') + count(s.pm, 'CANCELLED'),
    open: t.open + count(s.auto, 'OPEN') + count(s.pm, 'OPEN'),
    overrides: t.overrides + num(s.overrides),
    overrideValue: t.overrideValue + num(s.override_value),
  }), { auto: 0, autoDone: 0, pm: 0, open: 0, overrides: 0, overrideValue: 0 }), [stores]);

  return (
    <PageLayout
      title="Sister Stock Control"
      description={`Order lines another store holds unsold (no sale ${summary?.guard_days ?? 60}+ days, spare stock worth ₹${summary?.min_value ?? 200}+) go to a store transfer, not a supplier. Supplier orders placed anyway need a reason.`}
      dense
    >
      <div className="ssc-toolbar">
        <label>
          Period
          <select value={days} onChange={(e) => setDays(Number(e.target.value))}>
            {PERIODS.map((d) => <option key={d} value={d}>Last {d} days</option>)}
          </select>
        </label>
        <button type="button" className="ntm-button ntm-button--secondary" disabled={status.state === 'loading'} onClick={load}>Reload</button>
        {status.text && <span className={status.state === 'error' ? 'ssc-error' : 'ssc-muted'}>{status.text}</span>}
      </div>

      {settings && (
        <div className="ssc-switches">
          {SWITCHES.map((s) => (
            <label key={s.name} className={`ssc-switch${settings[s.name] ? ' is-on' : ''}`}>
              <input type="checkbox" checked={!!settings[s.name]} disabled={saving === s.name} onChange={() => toggle(s.name)} />
              <span><b>{s.label}: {settings[s.name] ? 'ON' : 'OFF'}</b><small>{s.help}</small></span>
            </label>
          ))}
        </div>
      )}

      {summary && (
        <div className="ssc-kpis">
          <div className="ssc-kpi is-good"><b>{tot.auto}</b><span>transfers made by the control after order runs ({tot.autoDone} sent)</span></div>
          <div className="ssc-kpi is-good"><b>{tot.pm}</b><span>transfers chosen by PMs when assigning</span></div>
          <div className="ssc-kpi"><b>{tot.open}</b><span>transfers still open (not sent yet)</span></div>
          <div className="ssc-kpi is-bad"><b>{tot.overrides}</b><span>ordered from a supplier anyway, with a reason ({rupees(tot.overrideValue)} unsold at the other stores)</span></div>
        </div>
      )}

      {stores.length > 0 && (
        <table className="ssc-table" style={{ margin: '10px 0' }}>
          <thead>
            <tr><th>Store</th><th className="r">Control: open</th><th className="r">sent</th><th className="r">cancelled</th>
              <th className="r">PM transfers</th><th className="r">Supplier anyway</th><th>Reasons</th></tr>
          </thead>
          <tbody>
            {stores.map((s) => (
              <tr key={s.store_name}>
                <td>{s.store_name}</td>
                <td className="r">{count(s.auto, 'OPEN')}</td>
                <td className="r">{count(s.auto, 'DONE')}</td>
                <td className="r">{count(s.auto, 'CANCELLED')}</td>
                <td className="r">{count(s.pm, 'OPEN') + count(s.pm, 'DONE') + count(s.pm, 'CANCELLED')}</td>
                <td className="r">{s.overrides}</td>
                <td>{Object.entries(s.reasons || {}).map(([k, v]) => `${k}: ${v}`).join(' · ') || '–'}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}

      <h3 style={{ margin: '12px 0 6px' }}>Supplier orders placed anyway</h3>
      <div className="ag-theme-quartz" style={{ height: 'calc(100vh - 430px)', minHeight: 260 }}>
        <AgGridReact rowData={rows} columnDefs={OVERRIDE_COLS} defaultColDef={DEFAULT_COL} animateRows={false}
          overlayNoRowsTemplate="No supplier order was placed against sister stock in this period." />
      </div>
    </PageLayout>
  );
}
