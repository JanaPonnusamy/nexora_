// Supplier Offer List -- backend/modules/supplier_offers/router.py:
//   GET  /offers   -> {items, counts, settings, can_edit}
//   GET  /suppliers -> {suppliers}  the tenant's supplier master (for the file import)
//   POST /refresh  -> rebuild offers from our purchases + supplier stock lists
//   GET  /central  -> {items, summary, settings}   offer lot sells within N days across the stores
//   GET  /missed   -> {items, summary, settings}   bought without the offer another purchase got
//   POST /import/preview, /import (multipart)      supplier offer file (txt / csv / Excel)
//   PUT  /settings (super admin)
//   GET  /purchase-report, /purchase-report/export.xlsx (super admin)  Admin Reports > Offer Purchase Report
import { apiGet, apiPost, apiPut, apiRequest } from '../api/client.js';
import { getSession } from './sessionStore.js';
import { resolveApiBaseUrl } from './settingsStore.js';
import { hoRoutingHeaders } from './hoRouting.js';

const SLOW_MS = 240000;

function qs(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : '';
}

export function listOffers(tenantId, source = '', search = '') {
  return apiGet(`/api/supplier-offers/offers${qs({ tenant_id: tenantId, source, search })}`, { timeoutMs: SLOW_MS });
}

export function offerSuppliers(tenantId) {
  return apiGet(`/api/supplier-offers/suppliers${qs({ tenant_id: tenantId })}`).then((d) => d?.suppliers || []);
}

export function refreshOffers(tenantId) {
  return apiPost(`/api/supplier-offers/refresh${qs({ tenant_id: tenantId })}`, {}, { timeoutMs: SLOW_MS });
}

export function centralOfferList(tenantId) {
  return apiGet(`/api/supplier-offers/central${qs({ tenant_id: tenantId })}`, { timeoutMs: SLOW_MS });
}

export function missedOffers(tenantId) {
  return apiGet(`/api/supplier-offers/missed${qs({ tenant_id: tenantId })}`, { timeoutMs: SLOW_MS });
}

export function previewOfferFile(tenantId, file) {
  const form = new FormData();
  form.append('tenant_id', tenantId);
  form.append('file', file);
  return apiRequest('/api/supplier-offers/import/preview', { method: 'POST', body: form, timeoutMs: 120000 });
}

export function importOfferFile({ tenantId, supplierCode, supplierName, mapping, file }) {
  const form = new FormData();
  form.append('tenant_id', tenantId);
  form.append('supplier_code', supplierCode);
  form.append('supplier_name', supplierName || '');
  form.append('mapping_json', JSON.stringify(mapping));
  form.append('file', file);
  return apiRequest('/api/supplier-offers/import', { method: 'POST', body: form, timeoutMs: 180000 });
}

export function saveOfferSettings(tenantId, settings) {
  return apiPut(`/api/supplier-offers/settings${qs({ tenant_id: tenantId })}`, settings);
}

export function offerPurchaseReport(tenantId, days) {
  return apiGet(`/api/supplier-offers/purchase-report${qs({ tenant_id: tenantId, days })}`, { timeoutMs: SLOW_MS });
}

export async function offerPurchaseReportExcel(tenantId, days) {
  const token = getSession()?.token || '';
  const base = String(resolveApiBaseUrl() || '').replace(/\/+$/, '');
  const response = await fetch(`${base}/api/supplier-offers/purchase-report/export.xlsx${qs({ tenant_id: tenantId, days })}`, {
    headers: { ...hoRoutingHeaders(), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
  });
  if (!response.ok) {
    let message = `Request failed with status ${response.status}`;
    try {
      const data = await response.json();
      message = data?.detail || data?.message || message;
    } catch {
      // body wasn't JSON
    }
    throw new Error(message);
  }
  return response.blob();
}
