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

// Supplier-wise stock, margin and at-risk value. The query is heavy (~45 s on
// the live tenant), so the result is cached for the session for 30 minutes.
const SUPPLIER_TTL_MS = 30 * 60 * 1000;

function supplierCacheKey(tenantId) {
  return `ntm.dashboard.suppliers.${tenantId}`;
}

export function readCachedSuppliers(tenantId) {
  try {
    const raw = window.sessionStorage.getItem(supplierCacheKey(tenantId));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    return Date.now() - parsed.at < SUPPLIER_TTL_MS ? parsed : null;
  } catch {
    return null;
  }
}

export async function fetchSupplierSnapshot(tenantId, { force = false, ...options } = {}) {
  if (!force) {
    const cached = readCachedSuppliers(tenantId);
    if (cached) return cached;
  }
  const today = new Date();
  const from = `${today.getFullYear()}-${String(today.getMonth() + 1).padStart(2, '0')}-01`;
  const to = today.toISOString().slice(0, 10);
  const data = await apiGet(`/api/reports/supplier-overview?${qs({ tenant_id: tenantId, from, to })}`, { timeoutMs: 180000, ...options });
  const entry = { at: Date.now(), data };
  try {
    window.sessionStorage.setItem(supplierCacheKey(tenantId), JSON.stringify(entry));
  } catch {
    // Cache is a convenience only.
  }
  return entry;
}

// Latest audit-trail entries (administrators only; the server decides).
export function fetchRecentActivity(options) {
  return apiGet(`/api/audit-logs?${qs({ page_size: 8 })}`, options);
}
