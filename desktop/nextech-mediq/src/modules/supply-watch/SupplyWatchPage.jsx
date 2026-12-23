// Not-Supplied Watch (owner 2026-12-20): products a supplier did not supply.
// Items sent to a supplier 2+ days ago, still at 0 stock and not received, join
// the list by themselves; the PM can add more. Every day HO checks the list
// against the supplier stock lists (web portals harvested at night) and marks
// an item "In stock at supplier" -- the PM orders it and closes it, keeps
// watching (that supplier is of no use), or removes it with a reason. A
// purchase or stock at the store closes it by itself. backend: legacy_order/supply_watch.py.
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useSearchParams } from 'react-router-dom';
import { AgGridReact } from 'ag-grid-react';
import 'ag-grid-community/styles/ag-grid.css';
import 'ag-grid-community/styles/ag-theme-quartz.css';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import {
  legacyStores, supplyWatchAdd, supplyWatchCheck, supplyWatchClose, supplyWatchConfirmMatch, supplyWatchKeep,
  supplyWatchList, supplyWatchProducts,
} from '../../services/legacyOrderService.js';
import { PortalCheckButton } from '../../components/portal-check/PortalCheck.jsx';
import './supplyWatch.css';

const asArray = (v) => (Array.isArray(v) ? v : []);
const num = (v) => (Number.isFinite(Number(v)) ? Number(v) : 0);
const day = (v) => {
  if (!v) return '';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleDateString('en-IN', { day: '2-digit', month: 'short' });
};
const when = (v) => {
  if (!v) return '—';
  const d = new Date(v);
  return Number.isNaN(d.getTime()) ? String(v) : d.toLocaleString('en-IN', { day: '2-digit', month: 'short', hour: '2-digit', minute: '2-digit' });
};
const stockText = (s) => (num(s) > 1 ? `${num(s).toLocaleString('en-IN')}` : 'available');
const STATUS = {
  AVAILABLE: ['In stock at supplier', 'is-good'],
  WATCHING: ['Watching', 'is-wait'],
  CLOSED: ['Closed', 'is-closed'],
};
const HOW = { linked: 'Linked', mapped: 'Mapped', 'same name': 'Same name', 'close name': 'Close name', possible: 'Possible' };

function foundText(list) {
  return asArray(list).slice(0, 3).map((f) => `${f.supplier_name || f.supplier_code} ${stockText(f.stock)}`).join(' · ');
}

const COLS = [
  {
    field: 'status', headerName: 'Status', width: 150, pinned: 'left',
    cellRenderer: (p) => { const [t, c] = STATUS[p.value] || [p.value, '']; return <span className={`sw-pill ${c}`}>{t}</span>; },
  },
  { field: 'product_name', headerName: 'Product', flex: 1, minWidth: 220, pinned: 'left' },
  { field: 'supplier_name', headerName: 'Not supplied by', width: 200, valueFormatter: (p) => p.value || '—' },
  { field: 'ordered_at', headerName: 'Sent on', width: 90, valueFormatter: (p) => day(p.value) },
  { field: 'days_waiting', headerName: 'Days', width: 70, type: 'rightAligned' },
  { headerName: 'In stock at', width: 300, valueGetter: (p) => foundText(p.data.found) || (asArray(p.data.possible).length ? `${p.data.possible.length} possible — check` : '') },
  { field: 'source', headerName: 'Added', width: 80, valueFormatter: (p) => (p.value === 'MANUAL' ? 'By PM' : 'Auto') },
  { field: 'checked_at', headerName: 'Checked', width: 120, valueFormatter: (p) => when(p.value) },
  { field: 'close_reason_label', headerName: 'Closed as', width: 170, hide: true },
];
const DEFAULT_COL = { resizable: true, sortable: true, filter: true };

export function SupplyWatchPage() {
  const [params, setParams] = useSearchParams();
  const [stores, setStores] = useState([]);
  const store = params.get('store') || '';
  const [showClosed, setShowClosed] = useState(false);
  const [data, setData] = useState(null);
  const [status, setStatus] = useState({ state: 'idle', text: '' });
  const [selectedId, setSelectedId] = useState(null);
  const gridRef = useRef(null);

  useEffect(() => {
    legacyStores(true).then((r) => {
      const list = asArray(r);
      setStores(list);
      if (!params.get('store') && list.length) setParams({ store: list[0].store_name }, { replace: true });
    }).catch(() => setStores([]));
  }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const load = useCallback(() => {
    if (!store) return;
    setStatus({ state: 'loading', text: 'Loading…' });
    supplyWatchList(store, showClosed ? 7 : 0)
      .then((r) => { setData(r); setStatus({ state: 'ok', text: '' }); })
      .catch((e) => setStatus({ state: 'error', text: e?.message || 'Could not load the watch list.' }));
  }, [store, showClosed]);
  useEffect(() => { load(); }, [load]);

  const items = asArray(data?.items);
  const selected = items.find((i) => i.id === selectedId) || null;
  const counts = useMemo(() => ({
    available: items.filter((i) => i.status === 'AVAILABLE').length,
    watching: items.filter((i) => i.status === 'WATCHING').length,
    possible: items.filter((i) => i.status === 'WATCHING' && asArray(i.possible).length).length,
    closed: items.filter((i) => i.status === 'CLOSED').length,
  }), [items]);

  const run = async (label, fn) => {
    setStatus({ state: 'loading', text: label });
    try {
      await fn();
      load();
    } catch (e) {
      setStatus({ state: 'error', text: e?.message || 'That did not work.' });
    }
  };

  const checkNow = () => run('Checking the supplier stock…', () => supplyWatchCheck(store));

  return (
    <PageLayout
      title="Not-Supplied Watch"
      description={`Products a supplier did not supply. Items sent ${data?.watch_after_days ?? 2}+ days ago, still at 0 stock and not received, join by themselves. Every day they are checked against the supplier stock lists (web portals); when a supplier has one, order it and close it here.`}
      dense
    >
      <div className="sw-toolbar">
        <label>
          Store
          <select value={store} onChange={(e) => { setSelectedId(null); setParams({ store: e.target.value }); }}>
            {stores.map((s) => <option key={s.store_name} value={s.store_name}>{s.store_name}</option>)}
          </select>
        </label>
        <label className="sw-check">
          <input type="checkbox" checked={showClosed} onChange={(e) => setShowClosed(e.target.checked)} />
          Show closed (7 days)
        </label>
        <button type="button" className="ntm-button ntm-button--secondary" disabled={!store || status.state === 'loading'} onClick={checkNow}>
          Check now
        </button>
        <AddProduct store={store} onAdded={(r) => { setData(r); setStatus({ state: 'ok', text: 'Added to the watch list.' }); }} />
        <span className={status.state === 'error' ? 'sw-error' : 'sw-muted'}>
          {status.text || (data ? `Last check ${when(data.last_check)} · supplier lists newer than ${data.fresh_days} days count` : '')}
        </span>
      </div>

      <div className="sw-kpis">
        <div className="sw-kpi is-good"><b>{counts.available}</b><span>in stock at a supplier now — order them</span></div>
        <div className="sw-kpi"><b>{counts.watching}</b><span>still not available anywhere</span></div>
        <div className="sw-kpi is-warn"><b>{counts.possible}</b><span>have a possible match to confirm</span></div>
        {showClosed && <div className="sw-kpi"><b>{counts.closed}</b><span>closed in the last 7 days</span></div>}
      </div>

      <div className="sw-body">
        <div className="ag-theme-quartz sw-grid">
          <AgGridReact
            ref={gridRef}
            rowData={items}
            columnDefs={COLS.map((c) => (c.field === 'close_reason_label' ? { ...c, hide: !showClosed } : c))}
            defaultColDef={DEFAULT_COL}
            getRowId={(p) => String(p.data.id)}
            rowSelection="single"
            onRowClicked={(e) => setSelectedId(e.data.id)}
            rowClassRules={{ 'sw-row-available': (p) => p.data.status === 'AVAILABLE' }}
            animateRows={false}
            overlayNoRowsTemplate="Nothing on the watch list for this store."
          />
        </div>
        <ItemPanel
          store={store}
          item={selected}
          reasons={data?.reasons || {}}
          suppliers={asArray(data?.supplier_lists)}
          onDone={(text) => { setStatus({ state: 'ok', text }); load(); }}
          onError={(text) => setStatus({ state: 'error', text })}
        />
      </div>
    </PageLayout>
  );
}

function AddProduct({ store, onAdded }) {
  const [q, setQ] = useState('');
  const [hits, setHits] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  useEffect(() => {
    if (!store || q.trim().length < 2) { setHits([]); return undefined; }
    const t = setTimeout(() => {
      supplyWatchProducts(store, q.trim()).then(setHits).catch(() => setHits([]));
    }, 250);
    return () => clearTimeout(t);
  }, [store, q]);

  const add = async (p) => {
    setBusy(true);
    setError('');
    try {
      const r = await supplyWatchAdd(store, p.product_code);
      setQ('');
      setHits([]);
      onAdded(r);
    } catch (e) {
      setError(e?.message || 'Could not add.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="sw-add">
      <input
        type="search"
        placeholder="Add a product (name or code)…"
        value={q}
        disabled={!store || busy}
        onChange={(e) => { setQ(e.target.value); setError(''); }}
      />
      {error && <span className="sw-error">{error}</span>}
      {hits.length > 0 && (
        <ul className="sw-add-list">
          {hits.map((p) => (
            <li key={p.product_code}>
              <button type="button" onClick={() => add(p)} disabled={busy}>
                <span>{p.product_name}</span>
                <small>{p.product_code} · stock {num(p.stock).toLocaleString('en-IN')}</small>
              </button>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}

function ItemPanel({ store, item, reasons, suppliers, onDone, onError }) {
  const [reason, setReason] = useState('ORDERED');
  const [note, setNote] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => { setReason('ORDERED'); setNote(''); }, [item?.id]);

  if (!item) {
    return (
      <aside className="sw-panel">
        <h3>Pick a product</h3>
        <p className="sw-muted">Click a row to see which suppliers have it, and to order, keep watching or remove it.</p>
        <h4>Supplier stock lists</h4>
        <table className="sw-table">
          <thead><tr><th>Supplier</th><th className="r">Rows</th><th>Read</th></tr></thead>
          <tbody>
            {suppliers.map((s) => (
              <tr key={s.supplier_code}><td>{s.supplier_name}</td><td className="r">{num(s.rows).toLocaleString('en-IN')}</td><td>{when(s.as_of)}</td></tr>
            ))}
          </tbody>
        </table>
      </aside>
    );
  }

  const act = async (fn, text) => {
    setBusy(true);
    try {
      await fn();
      onDone(text);
    } catch (e) {
      onError(e?.message || 'That did not work.');
    } finally {
      setBusy(false);
    }
  };
  const open = item.status !== 'CLOSED';

  return (
    <aside className="sw-panel">
      <h3>{item.product_name}</h3>
      <div className="sw-portal-check">
        <PortalCheckButton store={store} name={item.product_name} code={item.product_code} compact />
        <span className="sw-muted">live from the supplier websites, not last night's lists</span>
      </div>
      <p className="sw-muted">
        {item.supplier_name ? `Sent to ${item.supplier_name} on ${day(item.ordered_at)}` : 'Added by hand'}
        {item.days_waiting != null ? ` · waiting ${item.days_waiting} days` : ''}
        {item.note ? ` · ${item.note}` : ''}
      </p>

      <h4>In stock at</h4>
      {asArray(item.found).length ? (
        <table className="sw-table">
          <thead><tr><th>Supplier</th><th>Their name</th><th className="r">Stock</th><th className="r">Rate</th><th>Read</th></tr></thead>
          <tbody>
            {item.found.map((f) => (
              <tr key={f.key}>
                <td>{f.supplier_name || f.supplier_code}</td>
                <td title={HOW[f.how] || f.how}>{f.name}</td>
                <td className="r">{stockText(f.stock)}</td>
                <td className="r">{f.rate ? num(f.rate).toFixed(2) : ''}</td>
                <td>{day(f.as_of)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : <p className="sw-muted">No supplier list shows it in stock.</p>}

      {asArray(item.possible).length > 0 && (
        <>
          <h4>Possible matches</h4>
          <table className="sw-table">
            <tbody>
              {item.possible.map((f) => (
                <tr key={f.key}>
                  <td>{f.supplier_name || f.supplier_code}</td>
                  <td>{f.name}</td>
                  <td className="r">{stockText(f.stock)}</td>
                  <td className="r">
                    <button type="button" className="ntm-button ntm-button--secondary sw-mini" disabled={busy || !open}
                      onClick={() => act(() => supplyWatchConfirmMatch(store, item.id, f), 'Match saved; it counts from now on.')}>
                      Same product
                    </button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </>
      )}

      {open ? (
        <div className="sw-actions">
          <label>
            Close as
            <select value={reason} onChange={(e) => setReason(e.target.value)}>
              {Object.entries(reasons).map(([k, v]) => <option key={k} value={k}>{v}</option>)}
            </select>
          </label>
          <input type="text" placeholder={reason === 'OTHER' ? 'Note (needed)' : 'Note (optional)'} value={note} maxLength={300}
            onChange={(e) => setNote(e.target.value)} />
          <div className="sw-buttons">
            <button type="button" className="ntm-button ntm-button--primary" disabled={busy || (reason === 'OTHER' && !note.trim())}
              onClick={() => act(() => supplyWatchClose(store, item.id, reason, note), 'Closed.')}>
              Close
            </button>
            {item.status === 'AVAILABLE' && (
              <button type="button" className="ntm-button ntm-button--secondary" disabled={busy}
                onClick={() => act(() => supplyWatchKeep(store, item.id), 'Kept on the list; these suppliers are ignored now.')}>
                Keep watching
              </button>
            )}
          </div>
        </div>
      ) : (
        <p className="sw-muted">Closed {when(item.closed_at)} by {item.closed_by || '—'}: {item.close_reason_label}{item.close_note ? ` — ${item.close_note}` : ''}</p>
      )}
    </aside>
  );
}
