// "All HOs" -- super-admin cross-HO federation view (backend:
// modules/ho_federation). Three tabs over /api/federation/*:
//   * Stores: every store across every registered HO in one directory.
//   * Stock & Rate: search a product by name, see who (HO/tenant/store)
//     has it and at what cost/PTR/MRP across the whole fleet.
//   * Health: backend reachability + sync health per HO.
// Each registered HO is a genuinely separate backend/database -- this is a
// read-only aggregation of their own existing APIs, not a merged database.
// A peer HO that is down/under maintenance just shows as unreachable; it
// never breaks the rest of the view.
import React, { useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { federationStores, federationStockSearch, federationHealth } from '../../services/hoFederationService.js';
import './hoFederation.css';

const TABS = [
  { id: 'stores', label: 'Stores' },
  { id: 'stock', label: 'Stock & Rate' },
  { id: 'health', label: 'Health' },
];

function HoBadge({ ho, reachable }) {
  return <span className={`hof-ho-badge${reachable === false ? ' hof-ho-badge--down' : ''}`}>{ho}</span>;
}

function ErrorStrip({ errors }) {
  if (!errors?.length) return null;
  return (
    <div className="hof-errors">
      {errors.map((e) => (
        <span key={e.ho} className="hof-error-chip" title={e.error}>⚠ {e.ho} unreachable</span>
      ))}
    </div>
  );
}

function StoresTab() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [data, setData] = useState(null);
  const [filter, setFilter] = useState('');

  const load = () => {
    setLoading(true); setError('');
    federationStores()
      .then(setData)
      .catch((err) => setError(err.message || 'Could not load federated stores'))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    const all = data?.stores || [];
    if (!q) return all;
    return all.filter((s) => [s.store_name, s.store_code, s.tenant_id, s.ho].some((v) => String(v || '').toLowerCase().includes(q)));
  }, [data, filter]);

  return (
    <>
      <div className="hof-bar">
        <input className="hof-filter" placeholder="Filter by store, tenant or HO…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <button type="button" className="ntm-button ntm-button--secondary" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
        {data && <span className="status-line">{data.ho_ok_count}/{data.ho_count} HOs reporting · {rows.length} store(s)</span>}
      </div>
      {error && <div className="status-line error">{error}</div>}
      {data && <ErrorStrip errors={data.errors} />}
      <div className="trp-tablewrap">
        <table className="trp-table">
          <thead><tr><th className="trp-left">HO</th><th className="trp-left">Tenant</th><th className="trp-left">Store</th><th className="trp-left">Code</th><th className="trp-center">Warehouse?</th><th className="trp-center">Active?</th></tr></thead>
          <tbody>
            {rows.map((s, i) => (
              <tr key={`${s.ho}-${s.store_id}-${i}`}>
                <td className="trp-left"><HoBadge ho={s.ho} /></td>
                <td className="trp-left">{s.tenant_id}</td>
                <td className="trp-left">{s.store_name}</td>
                <td className="trp-left">{s.store_code}</td>
                <td className="trp-center">{s.is_warehouse ? '✓' : ''}</td>
                <td className="trp-center">{s.is_active ? '✓' : <span className="rta-warn">inactive</span>}</td>
              </tr>
            ))}
            {!rows.length && !loading && <tr><td colSpan={6} className="ow-empty">No stores match.</td></tr>}
          </tbody>
        </table>
      </div>
    </>
  );
}

function StockTab() {
  const [q, setQ] = useState('');
  const [onlyStock, setOnlyStock] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [data, setData] = useState(null);

  const search = () => {
    if (q.trim().length < 2) { setError('Type at least 2 letters.'); return; }
    setError(''); setLoading(true);
    federationStockSearch(q.trim(), onlyStock)
      .then(setData)
      .catch((err) => setError(err.message || 'Search failed'))
      .finally(() => setLoading(false));
  };

  const rows = data?.rows || [];
  // The lowest cost per (ho+tenant+store) is already the finest grain the
  // backend returns; flag the single cheapest row across the WHOLE result
  // so "which HO/store/supplier has this cheapest" is obvious at a glance.
  const lowestCost = rows.length ? Math.min(...rows.map((r) => Number(r.cost ?? r.rate ?? r.ptr)).filter((n) => Number.isFinite(n))) : null;

  return (
    <>
      <div className="hof-bar">
        <input className="hof-filter hof-filter-grow" placeholder="Product name — e.g. PANTOCID 40" value={q}
          onChange={(e) => setQ(e.target.value)} onKeyDown={(e) => { if (e.key === 'Enter') search(); }} />
        <label className="hof-check"><input type="checkbox" checked={onlyStock} onChange={(e) => setOnlyStock(e.target.checked)} /> In stock only</label>
        <button type="button" className="ntm-button ntm-button--primary" onClick={search} disabled={loading}>{loading ? 'Searching…' : 'Search across all HOs'}</button>
        {data && <span className="status-line">{data.ho_ok_count}/{data.ho_count} HOs reporting · {rows.length} match(es)</span>}
      </div>
      {error && <div className="status-line error">{error}</div>}
      {data && <ErrorStrip errors={data.errors} />}
      {data && (
        <div className="trp-tablewrap">
          <table className="trp-table">
            <thead><tr><th className="trp-left">HO</th><th className="trp-left">Tenant</th><th className="trp-left">Store</th><th className="trp-left">Product</th><th className="rta-num">Stock</th><th className="rta-num">Cost</th><th className="rta-num">PTR</th><th className="rta-num">MRP</th></tr></thead>
            <tbody>
              {rows.map((r, i) => {
                const cost = Number(r.cost ?? r.rate ?? r.ptr);
                const isBest = Number.isFinite(cost) && cost === lowestCost && rows.length > 1;
                return (
                  <tr key={i} className={isBest ? 'rta-table-best-row' : undefined}>
                    <td className="trp-left"><HoBadge ho={r.ho} /></td>
                    <td className="trp-left">{r.tenant_name || r.tenant_id}</td>
                    <td className="trp-left">{r.store_name || r.store_code}</td>
                    <td className="trp-left">{r.product_name || r.name}{isBest && <span className="rta-best-badge" style={{ marginLeft: 8 }}>Best rate</span>}</td>
                    <td className="rta-num">{r.stock ?? '—'}</td>
                    <td className="rta-num">{r.cost ?? '—'}</td>
                    <td className="rta-num">{r.ptr ?? '—'}</td>
                    <td className="rta-num">{r.mrp ?? '—'}</td>
                  </tr>
                );
              })}
              {!rows.length && !loading && <tr><td colSpan={8} className="ow-empty">Search a product to compare it across every HO.</td></tr>}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}

function HealthTab() {
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [data, setData] = useState(null);

  const load = () => {
    setLoading(true); setError('');
    federationHealth()
      .then(setData)
      .catch((err) => setError(err.message || 'Could not load federated health'))
      .finally(() => setLoading(false));
  };
  useEffect(load, []);

  const nodes = data?.nodes || [];
  return (
    <>
      <div className="hof-bar">
        <button type="button" className="ntm-button ntm-button--secondary" onClick={load} disabled={loading}>{loading ? 'Checking…' : 'Refresh'}</button>
      </div>
      {error && <div className="status-line error">{error}</div>}
      <div className="hof-health-grid">
        {nodes.map((n) => (
          <div key={n.ho} className={`hof-health-card${n.reachable ? '' : ' hof-health-card--down'}`}>
            <div className="hof-health-head">
              <HoBadge ho={n.ho} reachable={n.reachable} />
              {n.is_self && <span className="hof-self-tag">This node</span>}
            </div>
            {!n.reachable && <div className="rta-warn">Unreachable — {n.status_error || 'no response'}</div>}
            {n.reachable && (
              <div className="hof-health-body">
                <div><b>Version:</b> {n.status?.version || n.status?.commit || '—'}</div>
                <div><b>Sync health:</b> {n.sync_health ? (n.sync_health.ok === false ? <span className="rta-warn">Issues found</span> : 'OK') : (n.sync_health_error || '—')}</div>
              </div>
            )}
          </div>
        ))}
        {!nodes.length && !loading && <div className="empty-state">No HOs reachable.</div>}
      </div>
    </>
  );
}

export function HoFederationPage() {
  const [tab, setTab] = useState('stores');
  return (
    <PageLayout title="All HOs" description="Every store, product rate and health check across every registered HO in one screen. Each HO stays its own backend/database — this only merges their own APIs' results." dense>
      <div className="rta-tabs" role="tablist">
        {TABS.map((t) => (
          <button key={t.id} type="button" role="tab" aria-selected={tab === t.id} className={`rta-chip${tab === t.id ? ' active' : ''}`}
            onClick={() => setTab(t.id)}>{t.label}</button>
        ))}
      </div>
      {tab === 'stores' && <StoresTab />}
      {tab === 'stock' && <StockTab />}
      {tab === 'health' && <HealthTab />}
    </PageLayout>
  );
}
