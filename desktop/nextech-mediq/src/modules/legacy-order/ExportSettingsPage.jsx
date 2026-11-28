// Procurement > Export Settings (super admin): per store + supplier order-export
// shape. Rows per file, file format, and the columns with their header names.
// No saved row = the export uses the operator's own choices as before; a saved
// row is applied by the backend to every export for that store + supplier
// (legacy_order/supplier_export_settings.py), Excel and images alike.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import {
  legacyStores, legacySuppliers, exportSettingsList, exportSettingsSave, exportSettingsDelete,
} from '../../services/legacyOrderService.js';
import './legacyOrder.css';

const ALL = '*';
const FORMATS = [['', 'Not set (operator chooses)'], ['xls', 'Excel 97-2003 (.xls)'], ['xlsx', 'Excel (.xlsx)'], ['csv', 'CSV (.csv)']];
const DEFAULT_ON = ['product_code', 'product_name', 'order_qty', 'sale_unit', 'mrp', 'discount'];
const asArray = (v) => (Array.isArray(v) ? v : Array.isArray(v?.items) ? v.items : []);

export function ExportSettingsPage() {
  const [stores, setStores] = useState([]);
  const [suppliers, setSuppliers] = useState([]);
  const [catalog, setCatalog] = useState([]);
  const [saved, setSaved] = useState([]);
  const [store, setStore] = useState(ALL);
  const [supplier, setSupplier] = useState('');
  const [search, setSearch] = useState('');
  const [rows, setRows] = useState('');
  const [format, setFormat] = useState('');
  const [cols, setCols] = useState([]); // [{key, label, on}] in export order
  const [msg, setMsg] = useState(null);
  const [busy, setBusy] = useState(false);

  const labelOf = useMemo(() => Object.fromEntries(catalog.map((c) => [c.key, c.label])), [catalog]);
  const required = (key) => catalog.find((c) => c.key === key)?.required;

  const reload = useCallback(async () => {
    const res = await exportSettingsList();
    setSaved(asArray(res?.settings));
    setCatalog(asArray(res?.columns));
  }, []);

  useEffect(() => {
    legacyStores(true).then((r) => setStores(asArray(r))).catch(() => setStores([]));
    reload().catch((e) => setMsg({ bad: true, text: e?.message || 'Could not load export settings.' }));
  }, [reload]);

  // Suppliers come from a real store; "All stores" uses the first one's list.
  const lookupStore = store !== ALL ? store : stores[0]?.store_name;
  useEffect(() => {
    if (!lookupStore) return undefined;
    let live = true;
    const t = setTimeout(() => {
      legacySuppliers(lookupStore, search)
        .then((r) => { if (live) setSuppliers(asArray(r)); })
        .catch(() => { if (live) setSuppliers([]); });
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [lookupStore, search]);

  // Load the saved setting (or the default column set) for the picked pair.
  useEffect(() => {
    const hit = saved.find((s) => s.store_name === store && String(s.supplier_code) === String(supplier));
    setRows(hit?.rows_per_file ?? '');
    setFormat(hit?.file_format || '');
    const chosen = hit?.columns || [];
    const byLabel = Object.fromEntries(chosen.map((c) => [c.key, c.label || '']));
    const ordered = chosen.map((c) => c.key);
    const rest = catalog.map((c) => c.key).filter((k) => !ordered.includes(k));
    setCols([...ordered, ...rest].map((key) => ({
      key,
      label: byLabel[key] || '',
      on: chosen.length ? ordered.includes(key) : DEFAULT_ON.includes(key),
    })));
  }, [store, supplier, saved, catalog]);

  const patchCol = (key, patch) => setCols((cur) => cur.map((c) => (c.key === key ? { ...c, ...patch } : c)));
  const move = (i, d) => setCols((cur) => {
    const j = i + d;
    if (j < 0 || j >= cur.length) return cur;
    const next = cur.slice();
    [next[i], next[j]] = [next[j], next[i]];
    return next;
  });

  async function save() {
    if (!supplier) { setMsg({ bad: true, text: 'Pick a supplier first.' }); return; }
    setBusy(true); setMsg(null);
    try {
      await exportSettingsSave({
        store_name: store,
        supplier_code: supplier,
        rows_per_file: rows === '' ? null : Number(rows),
        file_format: format || null,
        columns: cols.filter((c) => c.on || required(c.key)).map((c) => ({ key: c.key, label: c.label })),
      });
      await reload();
      setMsg({ text: 'Saved. Exports for this store + supplier now use it.' });
    } catch (e) {
      setMsg({ bad: true, text: e?.message || 'Could not save.' });
    } finally {
      setBusy(false);
    }
  }

  async function remove(s) {
    const where = s.store_name === ALL ? 'all stores' : s.store_name;
    if (!window.confirm(`Remove the export settings for supplier ${s.supplier_code} (${where})? Exports go back to the default.`)) return;
    try {
      await exportSettingsDelete(s.store_name, s.supplier_code);
      await reload();
      setMsg({ text: 'Removed.' });
    } catch (e) {
      setMsg({ bad: true, text: e?.message || 'Could not remove.' });
    }
  }

  return (
    <div className="lgo-page" style={{ padding: 16, display: 'grid', gap: 16 }}>
      <h2 style={{ margin: 0 }}>Export Settings</h2>
      <p className="lgo-muted" style={{ margin: 0 }}>
        Per store + supplier. No setting = the export uses the operator&apos;s own choices. A saved setting is applied to every Excel and image export for that supplier.
      </p>

      <section style={{ display: 'grid', gap: 12 }}>
        <div style={{ display: 'flex', gap: 12, flexWrap: 'wrap', alignItems: 'end' }}>
          <label>Store<br />
            <select value={store} onChange={(e) => setStore(e.target.value)}>
              <option value={ALL}>All stores</option>
              {stores.map((s) => <option key={s.store_name} value={s.store_name}>{s.store_name}</option>)}
            </select>
          </label>
          <label>Find supplier<br />
            <input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Name or code" />
          </label>
          <label>Supplier<br />
            <select value={supplier} onChange={(e) => setSupplier(e.target.value)} style={{ minWidth: 260 }}>
              <option value="">Pick a supplier…</option>
              {supplier && !suppliers.some((s) => String(s.supplier_code) === String(supplier)) && <option value={supplier}>{supplier}</option>}
              {suppliers.map((s) => <option key={s.supplier_code} value={s.supplier_code}>{s.supplier_name} ({s.supplier_code})</option>)}
            </select>
          </label>
          <label>Rows per file<br />
            <input type="number" min="0" value={rows} onChange={(e) => setRows(e.target.value)} placeholder="not set" style={{ width: 90 }} />
          </label>
          <label>File type<br />
            <select value={format} onChange={(e) => setFormat(e.target.value)}>
              {FORMATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
            </select>
          </label>
        </div>

        <table className="lgo-table" style={{ maxWidth: 640 }}>
          <thead><tr><th>Export</th><th className="lgo-left">Column</th><th className="lgo-left">Header name in file</th><th>Order</th></tr></thead>
          <tbody>
            {cols.map((c, i) => (
              <tr key={c.key}>
                <td><input type="checkbox" checked={c.on || !!required(c.key)} disabled={!!required(c.key)} onChange={(e) => patchCol(c.key, { on: e.target.checked })} /></td>
                <td className="lgo-left">{labelOf[c.key] || c.key}{required(c.key) ? ' *' : ''}</td>
                <td className="lgo-left"><input value={c.label} placeholder={labelOf[c.key]} maxLength={40} onChange={(e) => patchCol(c.key, { label: e.target.value })} /></td>
                <td>
                  <button type="button" className="lgo-reset-btn" onClick={() => move(i, -1)} aria-label="Move up">↑</button>
                  <button type="button" className="lgo-reset-btn" onClick={() => move(i, 1)} aria-label="Move down">↓</button>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        <div className="lgo-muted">* Product code, name and order qty are always exported. Leave a header blank to keep the default name.</div>

        <div style={{ display: 'flex', gap: 10, alignItems: 'center' }}>
          <button type="button" className="ntm-button ntm-button--primary" disabled={busy || !supplier} onClick={save}>{busy ? 'Saving…' : 'Save settings'}</button>
          {msg && <span className={msg.bad ? 'lgo-bad' : 'lgo-ok'}>{msg.text}</span>}
        </div>
      </section>

      <section>
        <h3 style={{ margin: '0 0 8px' }}>Saved settings</h3>
        <table className="lgo-table">
          <thead><tr><th className="lgo-left">Store</th><th className="lgo-left">Supplier</th><th>Rows / file</th><th>Type</th><th className="lgo-left">Columns</th><th /></tr></thead>
          <tbody>
            {saved.map((s) => (
              <tr key={`${s.store_name}|${s.supplier_code}`} style={{ cursor: 'pointer' }}
                onClick={() => { setStore(s.store_name); setSupplier(String(s.supplier_code)); }}>
                <td className="lgo-left">{s.store_name === ALL ? 'All stores' : s.store_name}</td>
                <td className="lgo-left">{s.supplier_code}</td>
                <td>{s.rows_per_file ?? '—'}</td>
                <td>{s.file_format || '—'}</td>
                <td className="lgo-left lgo-muted">{s.columns.length ? s.columns.map((c) => c.label || labelOf[c.key] || c.key).join(', ') : 'default'}</td>
                <td><button type="button" className="lgo-reset-btn" onClick={(e) => { e.stopPropagation(); remove(s); }}>Remove</button></td>
              </tr>
            ))}
            {!saved.length && <tr><td colSpan={6} className="lgo-muted">No supplier has its own export settings yet.</td></tr>}
          </tbody>
        </table>
      </section>
    </div>
  );
}
