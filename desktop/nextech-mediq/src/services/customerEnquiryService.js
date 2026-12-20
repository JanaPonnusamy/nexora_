// Backend: backend/modules/customer_enquiry/router.py (/api/customer-enquiry).
import { apiGet, apiPost, apiPut } from '../api/client.js';

function qs(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : '';
}

export function createEnquiry(payload) {
  return apiPost('/api/customer-enquiry', payload);
}

export function listEnquiries(params) {
  return apiGet(`/api/customer-enquiry${qs(params)}`).then((r) => r?.items || []);
}

export function enquiryReport(params) {
  return apiGet(`/api/customer-enquiry/report${qs(params)}`, { timeoutMs: 60000 });
}

export function updateEnquiry(id, body) {
  return apiPut(`/api/customer-enquiry/${encodeURIComponent(id)}`, body).then((r) => r?.enquiry);
}

export function assignEnquiryItem(itemId, body) {
  return apiPost(`/api/customer-enquiry/items/${encodeURIComponent(itemId)}/assign`, body).then((r) => r?.enquiry);
}

export function setEnquiryItemStatus(itemId, status) {
  return apiPost(`/api/customer-enquiry/items/${encodeURIComponent(itemId)}/status`, { status }).then((r) => r?.enquiry);
}

export function notifyEnquiryCustomer(id) {
  return apiPost(`/api/customer-enquiry/${encodeURIComponent(id)}/notify`, {}, { timeoutMs: 120000 });
}

// Own-tenant stores + every supplier's live stock (with margins) for one product.
export function checkEnquiryProduct(tenantId, { storeId, productName, productCode }) {
  return apiGet(
    `/api/customer-enquiry/check${qs({ tenant_id: tenantId, store_id: storeId, product_name: productName, product_code: productCode })}`,
    { timeoutMs: 90000 }
  );
}

// Default discount % + MRP from the product master for enquiry lines.
export function enquiryPricing(tenantId, storeId, items) {
  return apiPost('/api/customer-enquiry/pricing', { tenant_id: tenantId, store_id: storeId, items }).then((r) => r?.items || []);
}

// The customer's enquiries / orders at the tenant's other stores (same mobile), newest first.
export function otherStoreEnquiries(tenantId, mobile, storeId) {
  return apiGet(`/api/customer-enquiry/other-stores${qs({ tenant_id: tenantId, mobile, store_id: storeId })}`).then((r) => r?.items || []);
}

// WhatsApp messages sent to a customer's number (all their enquiries in the tenant).
export function enquiryMessageHistory(tenantId, mobile) {
  return apiGet(`/api/customer-enquiry/history${qs({ tenant_id: tenantId, mobile })}`).then((r) => r?.items || []);
}

export function sendEnquiryMessage(id, text) {
  return apiPost(`/api/customer-enquiry/${encodeURIComponent(id)}/message`, { text }, { timeoutMs: 120000 });
}

// Customer lookup by mobile (4+ digits) or name: our customer list + the
// store POS Customers master (Phone / CPPhone / WhatsApp), own tenant only.
export function searchEnquiryCustomers(tenantId, q, storeId) {
  return apiGet(`/api/customer-enquiry/customers${qs({ tenant_id: tenantId, q, store_id: storeId })}`).then((r) => r?.items || []);
}

// Put enquiry lines on the store's current order (Order Management). The
// result per line: added | inserted | linked | needs_confirm | already | no_code.
export function orderEnquiryItem(itemId, confirm = false) {
  return apiPost(`/api/customer-enquiry/items/${encodeURIComponent(itemId)}/order`, { confirm }, { timeoutMs: 60000 });
}

export function orderEnquiry(id, { confirm = false, itemIds } = {}) {
  return apiPost(`/api/customer-enquiry/${encodeURIComponent(id)}/order`, { confirm, item_ids: itemIds }, { timeoutMs: 60000 });
}

// Procurement filter: the store's enquiry lines on / ordered from its current order.
export function enquiryOrderLines(storeCode, tenantId) {
  return apiGet(`/api/customer-enquiry/order-lines${qs({ store_code: storeCode, tenant_id: tenantId })}`).then((r) => r?.items || []);
}

// Customer order tracking: stage, waiting time and step times per line.
export function enquiryTracking(params) {
  return apiGet(`/api/customer-enquiry/tracking${qs(params)}`, { timeoutMs: 90000 });
}
