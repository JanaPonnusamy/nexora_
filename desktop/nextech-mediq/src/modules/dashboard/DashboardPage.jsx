import React, { useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { Icon } from '../../ui/icons.jsx';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { formatDate } from '../../utilities/format.js';
import {
  fetchMonthlyKpis, fetchDailySummary, fetchStockStores, fetchStockHealth,
  fetchRecentActivity,
} from '../../services/dashboardService.js';
import { usePanel } from './usePanel.js';
import {
  formatCompactInr, formatPercent, monthKey, percentOf, summarizeStockStores, withShares,
} from './dashboardModel.js';
import {
  Panel, KpiTile, StoreColumns, ShareBars, StockMix, TrendChart, ChangeChip, Timeline,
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
  const month = useMemo(() => monthKey(), []);
  const hasTenant = Boolean(tenantId);

  // Every panel keeps its last result on this PC (per user + tenant) and shows
  // it at once when the dashboard opens; it refreshes in the background when
  // older than freshMs. The slow reports therefore never leave the page empty.
  const who = user?.user_id || user?.id || user?.username || 'user';
  const ck = (name, extra = '') => (hasTenant ? `${name}.${who}.${tenantId}${extra ? `.${extra}` : ''}` : '');
  const MIN = 60 * 1000;

  const kpis = usePanel(({ signal }) => fetchMonthlyKpis(tenantId, month, { signal }), [tenantId, month],
    { enabled: hasTenant, cacheKey: ck('kpis', month), freshMs: 5 * MIN });
  const daily = usePanel(({ signal }) => fetchDailySummary(tenantId, { signal }), [tenantId],
    { enabled: hasTenant, cacheKey: ck('daily'), freshMs: 15 * MIN });
  const storeList = usePanel(({ signal }) => fetchStockStores(tenantId, { signal }), [tenantId],
    { enabled: hasTenant, cacheKey: ck('stores'), freshMs: 12 * 60 * MIN });

  const stores = (storeList.data?.stores || []).filter((s) => !s.is_warehouse);
  const [pickedStore, setPickedStore] = useState('');
  useEffect(() => { setPickedStore(''); }, [tenantId]);
  const healthStore = pickedStore || (stores.find((s) => s.store_id === storeId) || stores[0])?.store_id || '';

  const health = usePanel(
    ({ signal }) => fetchStockHealth(tenantId, healthStore, { signal }),
    [tenantId, healthStore],
    {
      enabled: hasTenant && Boolean(healthStore),
      cacheKey: healthStore ? ck('health', healthStore) : '',
      freshMs: 15 * MIN,
      // expiry_top (product lists) is not drawn here; keep the saved copy small.
      toCache: (d) => (d ? { ...d, expiry_top: undefined } : d),
    },
  );

  const activity = usePanel(({ signal }) => fetchRecentActivity({ signal }), [],
    { enabled: true, cacheKey: `activity.${who}`, freshMs: 0 });
  const [storeView, setStoreView] = useState('chart');

  const stock = useMemo(() => summarizeStockStores(health.data?.stores), [health.data]);
  const kpi = kpis.data?.kpi;
  const kpiStores = kpis.data?.stores || [];
  const dailyStores = (daily.data?.stores || []).filter((s) => s.HasData);
  const mixRows = withShares((health.data?.by_class || []).map((c) => ({
    key: c.key, label: c.label, value: c.cost_value, products: c.products,
  })));
  const monthly = (health.data?.monthly || []).map((m) => ({ label: monthLabel(m.ym), value: m.stock_value }));
  const healthStatus = health.status === 'idle' ? 'loading' : health.status;
  const dayOfMonth = new Date().getDate();

  return (
    <PageLayout title="Dashboard" dense>
      <div className="ntm-dash__scroll">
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
            <Panel title="Sales, purchase & stock by store" icon="chart" live={kpis}
              hint={`Sales and purchase month to date (${monthLabel(month)}); closing stock at cost`}
              status={kpis.status} error={kpis.error} onRetry={kpis.reload}
              actions={kpiStores.length ? (
                <div className="ntm-dash__seg" role="group" aria-label="Chart or table">
                  <button type="button" className={storeView === 'chart' ? 'is-on' : ''} aria-pressed={storeView === 'chart'} onClick={() => setStoreView('chart')}>Chart</button>
                  <button type="button" className={storeView === 'table' ? 'is-on' : ''} aria-pressed={storeView === 'table'} onClick={() => setStoreView('table')}>Table</button>
                </div>
              ) : null}>
              {kpiStores.length ? (
                <StoreColumns view={storeView} daysElapsed={dayOfMonth}
                  rows={kpiStores.map((s) => ({ label: s.StoreCode, title: s.Store, sales: s.Sales, purchase: s.Purchase, stock: s.ClosingStock, gp: s.GP }))} />
              ) : null}
            </Panel>
            <div className="ntm-dash__stack">
            <Panel title="Yesterday's sales" icon="orders" live={daily} hint={daily.data?.date ? `${formatDate(daily.data.date)} vs the day before` : ''} status={daily.status} error={daily.error} onRetry={daily.reload}>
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
              {daily.status === 'ready' && !dailyStores.length ? <p className="ntm-dash__note">No sales recorded for that day yet.</p> : null}
            </Panel>
            <Panel title="Recent activity" icon="bolt" live={activity} hint="Latest audit entries" status={activity.status} error={activity.error} onRetry={activity.reload}>
              {activity.data?.items?.length ? <Timeline items={activity.data.items.slice(0, 5)} /> : null}
              {activity.status === 'ready' && !activity.data?.items?.length ? <p className="ntm-dash__note">No recent activity.</p> : null}
            </Panel>
            </div>
          </div>

          <div className="ntm-dash__row ntm-dash__row--thirds">
            <Panel title="Stock value by store" icon="boxes" live={health} hint="At cost; red part is non-moving" status={healthStatus} error={health.error} onRetry={health.reload}>
              {health.data?.stores?.length ? (
                <ShareBars rows={health.data.stores.map((s) => ({
                  label: s.store_code,
                  value: s.stock_value,
                  share: (percentOf(s.non_moving_value, s.stock_value) || 0) / 100,
                  tip: `${s.store_name}\nStock ${formatCompactInr(s.stock_value)}\nNon-moving ${formatCompactInr(s.non_moving_value)} (${formatPercent(percentOf(s.non_moving_value, s.stock_value))})\nExpiry risk ${formatCompactInr(s.expiry_risk_value)}`,
                }))} />
              ) : null}
            </Panel>
            <Panel title="Stock by movement" icon="pause" live={health} hint={health.data?.store?.store_name || ''} status={healthStatus} error={health.error} onRetry={health.reload}
              actions={stores.length > 1 ? (
                <select className="ntm-dash__select" value={healthStore} onChange={(e) => setPickedStore(e.target.value)} aria-label="Store for stock charts">
                  {stores.map((s) => <option key={s.store_id} value={s.store_id}>{s.store_code}</option>)}
                </select>
              ) : null}>
              {mixRows.length ? <StockMix rows={mixRows} /> : null}
            </Panel>
            <Panel title="Stock value trend" icon="trend" live={health} hint={health.data?.store?.store_code ? `${health.data.store.store_code}, last ${monthly.length} months` : ''} status={healthStatus} error={health.error} onRetry={health.reload}>
              {monthly.length ? <TrendChart points={monthly} /> : null}
            </Panel>
          </div>
        </>
      )}

      </div>
    </PageLayout>
  );
}
