import React, { useEffect, useMemo, useState } from 'react';
import { Link } from 'react-router-dom';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { Icon } from '../../ui/icons.jsx';
import { Icon3D } from '../../ui/icons3d.jsx';
import { isNavItemEnabled } from '../../navigation/navConfig.js';
import { visibleNavGroups } from '../../navigation/access.js';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { formatDate } from '../../utilities/format.js';
import {
  fetchMonthlyKpis, fetchDailySummary, fetchStockStores, fetchStockHealth,
  fetchSupplierSnapshot, readCachedSuppliers, fetchRecentActivity,
} from '../../services/dashboardService.js';
import { usePanel } from './usePanel.js';
import {
  formatCompactInr, formatPercent, monthKey, percentOf, summarizeStockStores, topSuppliers, withShares, barWidths,
} from './dashboardModel.js';
import {
  Panel, KpiTile, PairedBars, ShareBars, StockMix, TrendChart, ChangeChip, Timeline, OnDemandPrompt,
} from './DashboardPanels.jsx';
import './dashboard.css';
import './dashboardPolish.css';

const monthLabel = (ym) => {
  const [y, m] = String(ym).split('-');
  return new Date(Number(y), Number(m) - 1, 1).toLocaleDateString('en-IN', { month: 'short', year: '2-digit' });
};

export function DashboardPage() {
  const { user, tenantId, storeId } = useAuth();
  const greeting = user?.first_name || user?.username || 'Operator';
  const groups = visibleNavGroups(user);
  const month = useMemo(() => monthKey(), []);
  const hasTenant = Boolean(tenantId);

  const kpis = usePanel(({ signal }) => fetchMonthlyKpis(tenantId, month, { signal }), [tenantId, month], { enabled: hasTenant });
  const daily = usePanel(({ signal }) => fetchDailySummary(tenantId, { signal }), [tenantId], { enabled: hasTenant });
  const storeList = usePanel(({ signal }) => fetchStockStores(tenantId, { signal }), [tenantId], { enabled: hasTenant });

  const stores = (storeList.data?.stores || []).filter((s) => !s.is_warehouse);
  const [pickedStore, setPickedStore] = useState('');
  useEffect(() => { setPickedStore(''); }, [tenantId]);
  const healthStore = pickedStore || (stores.find((s) => s.store_id === storeId) || stores[0])?.store_id || '';

  const health = usePanel(
    ({ signal }) => fetchStockHealth(tenantId, healthStore, { signal }),
    [tenantId, healthStore],
    { enabled: hasTenant && Boolean(healthStore) },
  );

  const supplierCached = hasTenant ? readCachedSuppliers(tenantId) : null;
  // The supplier report is the heaviest query (~45 s on the live tenant), so it
  // runs only when asked for (or served from the 30-minute session cache) and
  // never on a plain dashboard visit.
  const [supplierRequested, setSupplierRequested] = useState(false);
  const suppliers = usePanel(
    ({ signal, force }) => fetchSupplierSnapshot(tenantId, { signal, force }),
    [tenantId],
    { enabled: hasTenant && (supplierRequested || Boolean(supplierCached)) },
  );
  const activity = usePanel(({ signal }) => fetchRecentActivity({ signal }), [], { enabled: true });

  const stock = useMemo(() => summarizeStockStores(health.data?.stores), [health.data]);
  const kpi = kpis.data?.kpi;
  const kpiStores = kpis.data?.stores || [];
  const dailyStores = (daily.data?.stores || []).filter((s) => s.HasData);
  const mixRows = withShares((health.data?.by_class || []).map((c) => ({
    key: c.key, label: c.label, value: c.cost_value, products: c.products,
  })));
  const monthly = (health.data?.monthly || []).map((m) => ({ label: monthLabel(m.ym), value: m.stock_value }));
  const supplierRows = topSuppliers(suppliers.data?.data?.rows, 8);
  const supplierBars = barWidths(supplierRows.map((r) => r.StockValue));
  const healthStatus = health.status === 'idle' ? 'loading' : health.status;
  const supplierAge = suppliers.data?.at ? Math.max(1, Math.round((Date.now() - suppliers.data.at) / 60000)) : null;

  return (
    <PageLayout title="Dashboard" dense>
      <section className="ntm-dashboard__banner ntm-dashboard__banner--slim">
        <div>
          <p className="ntm-dashboard__ai"><Icon name="spark" size={12} /> AI-Powered Workspace</p>
          <h2 className="ntm-dashboard__hello">Welcome back, {greeting}.</h2>
        </div>
        <p className="ntm-dashboard__sub">
          {daily.data?.date ? `Sales as of ${formatDate(daily.data.date)} · ` : ''}month to date {monthLabel(month)}
        </p>
      </section>

      {!hasTenant ? (
        <p className="ntm-dash__note">Choose a tenant in the top bar to load the dashboard.</p>
      ) : (
        <>
          <div className="ntm-dash__kpis">
            <KpiTile label="Sales (MTD)" icon="chart" status={kpis.status} error={kpis.error} tone="accent"
              value={formatCompactInr(kpi?.Sales)} sub={`GP ${formatCompactInr(kpi?.GP)} · ${formatPercent(kpi?.GPPercent)}`} />
            <KpiTile label="Purchase (MTD)" icon="procurement" status={kpis.status} error={kpis.error} tone="teal"
              value={formatCompactInr(kpi?.Purchase)} sub={`${formatPercent(percentOf(kpi?.Purchase, kpi?.Sales), 0)} of sales`} />
            <KpiTile label="Closing stock" icon="boxes" status={kpis.status} error={kpis.error} tone="accent"
              value={formatCompactInr(kpi?.ClosingStock)} sub="All stores, at cost" />
            <KpiTile label="Pending payables" icon="inbox" status={kpis.status} error={kpis.error} tone="warning"
              value={formatCompactInr(kpi?.PendingAmount)} sub={`${(kpi?.PendingInvoices ?? 0).toLocaleString('en-IN')} invoices`} />
            <KpiTile label="Non-moving stock" icon="pause" status={healthStatus} error={health.error} tone="warning"
              value={formatCompactInr(stock.nonMovingValue)} sub={`${formatPercent(stock.nonMovingShare)} of stock · ${stock.nonMovingProducts.toLocaleString('en-IN')} items`} />
            <KpiTile label="Expiry risk" icon="bell" status={healthStatus} error={health.error} tone="danger"
              value={formatCompactInr(stock.expiryRiskValue)} sub={`Dead stock ${formatCompactInr(stock.deadValue)}`} />
          </div>

          <div className="ntm-dash__row ntm-dash__row--wide">
            <Panel title="Sales vs purchase by store" icon="chart" hint={`Month to date, ${monthLabel(month)}`} status={kpis.status} error={kpis.error} onRetry={kpis.reload}
              actions={<span className="ntm-dash__legend"><i className="a" />Sales<i className="b" />Purchase</span>}>
              {kpiStores.length ? <PairedBars rows={kpiStores.map((s) => ({ label: s.StoreCode, title: s.Store, a: s.Sales, b: s.Purchase }))} /> : null}
            </Panel>
            <Panel title="Yesterday's sales" icon="orders" hint={daily.data?.date ? `${formatDate(daily.data.date)} vs the day before` : ''} status={daily.status} error={daily.error} onRetry={daily.reload}>
              {dailyStores.length ? (
                <table className="ntm-dash__table">
                  <thead><tr><th>Store</th><th>Sales</th><th>Prev. day</th><th>Bills</th><th>Change</th></tr></thead>
                  <tbody>
                    {dailyStores.map((s) => (
                      <tr key={s.StoreCode}>
                        <td data-tip={`${s.Store}\nGross profit ${formatCompactInr(s.GP)} · ${formatPercent(s.GPPercent)}\nSame day last week ${formatCompactInr(s.WeekSales)}`}>{s.StoreCode}</td>
                        <td><b>{formatCompactInr(s.Sales)}</b></td>
                        <td className="muted">{formatCompactInr(s.PrevSales)}</td>
                        <td>{(s.Bills ?? 0).toLocaleString('en-IN')}</td>
                        <td><ChangeChip value={s.VsPrevPercent} /></td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : null}
            </Panel>
          </div>

          <div className="ntm-dash__row ntm-dash__row--thirds">
            <Panel title="Stock value by store" icon="boxes" hint="At cost; red part is non-moving" status={healthStatus} error={health.error} onRetry={health.reload}>
              {health.data?.stores?.length ? (
                <ShareBars rows={health.data.stores.map((s) => ({
                  label: s.store_code,
                  value: s.stock_value,
                  share: (percentOf(s.non_moving_value, s.stock_value) || 0) / 100,
                  tip: `${s.store_name}\nStock ${formatCompactInr(s.stock_value)}\nNon-moving ${formatCompactInr(s.non_moving_value)} (${formatPercent(percentOf(s.non_moving_value, s.stock_value))})\nExpiry risk ${formatCompactInr(s.expiry_risk_value)}`,
                }))} />
              ) : null}
            </Panel>
            <Panel title="Stock by movement" icon="pause" hint={health.data?.store?.store_name || ''} status={healthStatus} error={health.error} onRetry={health.reload}
              actions={stores.length > 1 ? (
                <select className="ntm-dash__select" value={healthStore} onChange={(e) => setPickedStore(e.target.value)} aria-label="Store for stock charts">
                  {stores.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_code}</option>)}
                </select>
              ) : null}>
              {mixRows.length ? <StockMix rows={mixRows} /> : null}
            </Panel>
            <Panel title="Stock value trend" icon="chart" hint={health.data?.store?.store_code ? `${health.data.store.store_code}, last ${monthly.length} months` : ''} status={healthStatus} error={health.error} onRetry={health.reload}>
              {monthly.length ? <TrendChart points={monthly} /> : null}
            </Panel>
          </div>

          <div className="ntm-dash__row ntm-dash__row--wide ntm-dash__row--loose">
            <Panel title="Supplier snapshot" icon="supplier"
              hint={supplierRows.length ? `Top suppliers by stock value${supplierAge ? ` · updated ${supplierAge} min ago` : ''}` : 'Stock, margin and risk by supplier'}
              status={suppliers.status === 'idle' ? 'ready' : suppliers.status}
              error={suppliers.error} onRetry={suppliers.reload}
              actions={suppliers.status === 'ready' ? <button type="button" className="ntm-dash__btn" onClick={suppliers.reload}>Refresh</button> : null}>
              {suppliers.status === 'idle' ? <OnDemandPrompt onLoad={() => setSupplierRequested(true)} /> : null}
              {suppliers.status === 'loading' && !supplierRows.length ? (
                <div className="ntm-dash__loadingnote">
                  <div className="ntm-dash__spinner" aria-hidden="true" />
                  <p>Building the supplier report. This takes about a minute; you can keep working.</p>
                </div>
              ) : null}
              {supplierRows.length ? (
                <table className="ntm-dash__table ntm-dash__table--rank">
                  <thead><tr><th>#</th><th>Supplier</th><th className="bar">Stock value</th><th>Margin</th><th>Non-moving</th><th>Outstanding</th></tr></thead>
                  <tbody>
                    {supplierRows.map((r, i) => (
                      <tr key={r.Supplier}>
                        <td className="rank">{i + 1}</td>
                        <td title={r.Supplier}>{r.Supplier}</td>
                        <td className="bar">
                          <span className="ntm-dash__inline-bar"><i style={{ width: `${supplierBars[i]}%` }} /></span>
                          <b>{formatCompactInr(r.StockValue)}</b>
                        </td>
                        <td>{formatPercent(r.MarginPercent)}</td>
                        <td><span className={`ntm-dash__risk ${r.NonMovingPercent >= 30 ? 'is-high' : r.NonMovingPercent >= 15 ? 'is-mid' : 'is-low'}`}>{formatPercent(r.NonMovingPercent)}</span></td>
                        <td>{formatCompactInr(r.Outstanding)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              ) : null}
            </Panel>
            <Panel title="Recent activity" icon="bolt" hint="Latest audit entries" status={activity.status} error={activity.error} onRetry={activity.reload}>
              {activity.data?.items?.length ? <Timeline items={activity.data.items.slice(0, 7)} /> : null}
              {activity.status === 'ready' && !activity.data?.items?.length ? <p className="ntm-dash__note">No recent activity.</p> : null}
            </Panel>
          </div>
        </>
      )}

      <h2 className="ntm-section-title">Quick access</h2>
      <div className="ntm-dash__quick">
        {groups.map((group) => {
          const ready = group.items.filter(isNavItemEnabled);
          if (!ready.length || group.id === 'dashboard') return null;
          return (
            <section key={group.id} className="ntm-dash__quick-group">
              <header><Icon3D name={group.icon} size={22} /><h3>{group.label}</h3></header>
              <div>
                {ready.slice(0, 6).map((item) => <Link key={item.id} to={item.path}>{item.label}</Link>)}
                {ready.length > 6 ? <span className="ntm-dash__more">+{ready.length - 6} more in the sidebar</span> : null}
              </div>
            </section>
          );
        })}
      </div>
    </PageLayout>
  );
}
