// Read-only data for the Dashboard. Every call is an existing endpoint; the
// dashboard never writes. Each panel loads independently so one slow or
// forbidden report cannot blank the rest of the page.
import { apiGet } from '../api/client.js';

function qs(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  return search.toString();
}

// Month-to-date sales, purchase, gross profit, closing stock and pending
// payables (company KPI plus one row per store).
export function fetchMonthlyKpis(tenantId, month, options) {
  return apiGet(`/api/procurement/reports/dashboard?${qs({ tenant_id: tenantId, from_month: month, to_month: month })}`, { timeoutMs: 90000, ...options });
}

// Previous day's sales per store with the vs-previous-day / vs-last-week change.
export function fetchDailySummary(tenantId, options) {
  // Cold, this report can take 20-40 s on the live tenant, longer than the default timeout.
  return apiGet(`/api/procurement/reports/daily-summary?${qs({ tenant_id: tenantId })}`, { timeoutMs: 120000, ...options });
}

export function fetchStockStores(tenantId, options) {
  return apiGet(`/api/non-moving-analysis/stores?${qs({ tenant_id: tenantId })}`, options);
}

// Stock value, non-moving, dead stock and expiry risk: one row per store in
// `stores`, plus the chosen store's classification split and monthly trend.
export function fetchStockHealth(tenantId, storeId, options) {
  return apiGet(`/api/non-moving-analysis/dashboard?${qs({ tenant_id: tenantId, store_id: storeId })}`, { timeoutMs: 120000, ...options });
}

// Supplier-wise stock (current, every store), plus margin on sales for the
// month to date. The query is heavy, so the dashboard keeps the last result on
// this PC and refreshes it in the background at most every 30 minutes (see
// usePanel's cacheKey / freshMs) instead of running it on every visit.
export function fetchSupplierSnapshot(tenantId, options) {
  const today = new Date();
  // Local date, not toISOString() (UTC): before 05:30 IST that was yesterday.
  const ym = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}`;
  const from = `${ym}-01`;
  const to = `${ym}-${String(today.getDate()).padStart(2, '0')}`;
  return apiGet(`/api/reports/supplier-overview?${qs({ tenant_id: tenantId, from, to })}`, { timeoutMs: 180000, ...options })
    .then((data) => ({ ...data, from, to }));
}

// Latest audit-trail entries (administrators only; the server decides).
export function fetchRecentActivity(options) {
  return apiGet(`/api/audit-logs?${qs({ page_size: 8 })}`, options);
}
