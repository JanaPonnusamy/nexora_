// Ported verbatim (method names, URL paths, params, body shapes all
// unchanged) from desktop/supplier-stock-client/src/api/client.js's
// legacy-order / procurement / WhatsApp methods, which
// ProcurementWorkspace.jsx and its sibling panels (supplierCompare.jsx,
// storeTrends.jsx, abnormalSales.jsx, bulkAssign.jsx, harvestReview.jsx,
// siteCheckBar.jsx, storeWhatsApp.jsx, supplierWhatsApp.jsx) call as
// `api.<name>(...)`. Owner instruction: copy the logic unchanged, only
// adapt plumbing. The one mechanical difference every method below has
// from its source: the source's `request(path, { session, ... })` took an
// explicit `session` argument per call; this app's apiGet/apiPost/apiPut/
// apiPatch/apiDelete (src/api/client.js) pull the bearer token from
// sessionStore internally, so every `session` parameter is dropped and
// every call site in the copied components passes one argument fewer.
// Nothing about which endpoint is called, with which params, changes.
//
// Write-action methods (assign/export/finalize/harvest/portal/WhatsApp
// send/etc.) are kept here, fully implemented, exactly like the source —
// per the owner's read-only rule, the UI controls that would trigger them
// are disabled in the copied components, not the functions themselves.
import { apiGet, apiPost, apiPut, apiPatch, apiDelete, apiRequest } from '../api/client.js';
import { resolveApiBaseUrl } from './settingsStore.js';
import { getSession } from './sessionStore.js';
import { hoRoutingHeaders } from './hoRouting.js';

function qs(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : '';
}

function joinUrl(base, path) {
  return `${String(base || '').replace(/\/+$/, '')}/${String(path || '').replace(/^\/+/, '')}`;
}

// getStoreWhatsAppFile / getBlob in the source do a raw fetch for a binary
// response (not JSON) — same reason here: apiGet's response parsing only
// branches json/text, never blob.
async function fetchBlob(path) {
  const token = getSession()?.token || '';
  let response;
  try {
    response = await fetch(joinUrl(resolveApiBaseUrl(), path), {
      headers: { ...hoRoutingHeaders(), ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    });
  } catch {
    throw new Error('Unable to reach the server. Check that the API is running.');
  }
  if (!response.ok) {
    let detail = response.statusText || 'Download failed';
    try {
      const data = await response.json();
      detail = data?.detail || data?.message || detail;
    } catch {
      /* no JSON body */
    }
    throw new Error(detail);
  }
  return response.blob();
}

// Platform store list, same filtering as the source's api.listStores —
// kept here (not read from useAuth()'s own directory) so this port's
// platformStore/tenantId resolution logic matches the source exactly.
export function listStores() {
  return apiGet('/api/stores').then((rows) => (
    Array.isArray(rows) ? rows.filter((s) => s.is_active !== false) : rows
  ));
}

export function legacyStores(activeOnly = true) {
  return apiGet(`/api/legacy-order/stores${qs({ active_only: activeOnly })}`);
}

// ----- Order Workspace / Procurement Workspace (legacy VB-style ordering) -----

export function legacyQtyCheckRows(storeName) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}`);
}

export function legacyResetPendingQtyCheck(storeName) {
  return apiPost(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/reset-pending`, {});
}

export function legacyPendingOrderRows(storeName) {
  return apiGet(`/api/legacy-order/pending-order/${encodeURIComponent(storeName)}`);
}

// Local order cache (Order_Sync_Redesign_Plan.md section 3.3). Not wired
// into any screen yet -- added here so the app CAN read it once a screen
// is pointed at it; existing qty-check/orders calls above are untouched.
// { available: false } when no cache has been built for this store yet
// (LEGACY_ORDER_CACHE_ENABLED unset, or first order not yet processed with
// it on) -- callers should fall back to legacyQtyCheckRows/legacyOrders.
// have = the stamp this PC already holds: HO answers {unchanged: true} with
// meta only when nothing changed since (orderCacheLocal.jsx's sync).
export function legacyOrderCacheView(storeName, have) {
  return apiGet(`/api/legacy-order/order-cache/${encodeURIComponent(storeName)}/view${qs({ have })}`);
}

// {rows: [[ProductCode, Status, OrderQty, Qtycheck, Remarks, OrSupplierCode]]}
// -- live line states laid over the PC's order cache.
export function legacyOrderLineStates(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/line-states`);
}

export function legacySkipProduct(storeName, productCode, mode) {
  return apiPost(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}/skip`, { mode });
}

export function legacyUpdateQtyCheck(storeName, productCode, orderQty) {
  return apiPatch(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}`, { order_qty: orderQty });
}

export function legacyUpdateRemarks(storeName, productCode, remarks) {
  return apiPatch(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}/remarks`, { remarks });
}

export function legacyOrders(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}`);
}

export function legacyUpdateOrderQty(storeName, productCode, orderQty) {
  return apiPatch(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}`, { order_qty: orderQty });
}

export function legacyOrderWorkflow(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/workflow`);
}

// Per-user preferences (default Pharma / Non-Pharma filter) -- /api/user-prefs.
export function userPrefsMe() {
  return apiGet('/api/user-prefs/me');
}

export function legacyOrderHeader(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/header`);
}

export function legacyFinalizeOrder(storeName, note) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/workflow/finalize`, { note: note || null });
}

export function legacyReopenOrder(storeName, note) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/workflow/reopen`, { note: note || null });
}

export function legacyAbnormalSales(storeName) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/abnormal-sales`, { timeoutMs: 120000 });
}

export function legacySetDontConsider(storeName, body) {
  return apiPatch(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/sales/dont-consider`, body);
}

export function legacyOrderHistory(storeName, productCode) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}/order-history`);
}

export function legacyPurchaseDetails(storeName, productCode, mode, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}/purchase-details${qs({ mode })}`, options);
}

export function legacyPurchaseInvoice(storeName, params) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/purchase-invoice${qs(params)}`);
}

export function legacySaleBill(storeName, params) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/sale-bill${qs(params)}`);
}

export function legacySalesDetails(storeName, productCode, mode, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}/sales-details${qs({ mode })}`, options);
}

export function legacyMonthlyStats(storeName, productCode, mode, months, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${productCode}/monthly-stats${qs({ mode, months })}`, options);
}

export function legacySuppliers(storeName, search) {
  return apiGet(`/api/legacy-order/suppliers/${encodeURIComponent(storeName)}${qs({ search: search || '' })}`);
}

// Why this product is in the order: engine steps + 90-day sales (order_reason.py).
export function legacyProductWhy(storeName, productCode, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/${encodeURIComponent(productCode)}/why`, options);
}

// Can this supplier's order be mailed? { ready, to: [...], reason }.
export function legacySupplierMailStatus(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supplier-mail/status${qs({ supplier_code: supplierCode })}`);
}

export function legacyOrdersBySupplier(storeName, supplierCode, mode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/by-supplier${qs({ supplier_code: supplierCode, mode })}`);
}

export function legacyAllOpenOrders(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/all-open`);
}

export function legacySupplierStockCompare(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supplier-stock-compare`);
}

export function legacyAssignedOrders(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/assigned${qs({ supplier_code: supplierCode })}`);
}

export function legacyRemoveUnavailable(storeName, supplierCode) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/unavailable/remove`, { supplier_code: supplierCode });
}

export function legacyUnassignAll(storeName, supplierCode) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/assigned/unassign-all`, { supplier_code: supplierCode });
}

export function legacyAutoAssignPreview(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/auto-assign`);
}

export function legacyAutoAssign(storeName, productCodes) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/auto-assign`, { product_codes: productCodes });
}

export function legacyWhatsAppContacts(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/whatsapp/contacts`);
}

export function legacySaveWhatsAppContact(storeName, payload) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/whatsapp/contacts`, payload);
}

export function legacyWhatsAppStatus(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/whatsapp/status${qs({ supplier_code: supplierCode })}`);
}

export function legacyMarkWhatsAppSent(storeName, supplierCode, productCodes, kind) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/whatsapp/sent`, {
    supplier_code: supplierCode,
    product_codes: productCodes,
    kind,
  });
}

export function legacySupplierPortal(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/portal`);
}

// Every supplier with a saved web portal (any store), this store's first.
// Each item's store_name is the store the portal + login are saved under.
export function legacySupplierPortals(storeName) {
  return apiGet(`/api/legacy-order/supplier-portals${qs({ store: storeName || '' })}`).then((r) => r?.items || []);
}

export function legacySupplierPortalLogin(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/portal/login`);
}

export function legacySaveSupplierPortal(storeName, supplierCode, payload) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/portal`, payload);
}

export function legacyHarvestSupplierStock(storeName, supplierCode, rows, complete) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/harvest`, {
    rows,
    complete: complete !== false,
  });
}

export function legacySupplierHarvestStatus(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/harvest`);
}

export function legacySupplierMatchReview(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/match-review`);
}

export function legacySupplierMatchCodes(storeName, supplierCode) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/match-codes`);
}

export function legacyConfirmSupplierMatch(storeName, supplierCode, payload) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/match-review/confirm`, payload);
}

// override: { override_reason, override_note } when a sister store holds the
// product unsold (the first call answers 409 SISTER_STOCK; see sisterStock.jsx).
export function legacyAssignSupplier(storeName, productCode, supplierCode, supplierName, override = {}) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}/assign`, {
    supplier_code: supplierCode,
    supplier_name: supplierName,
    ...override,
  });
}

// Sister-stock control: move what the other stores can spare of this line to transfer requests.
export function legacySisterTransfer(storeName, productCode) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}/sister-transfer`, {});
}

// The sister-stock pass on the store's current order: start it (once per
// order unless force) and read how the last one went.
export function legacySisterStockApply(storeName, once = true) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/sister-stock/apply${qs({ once })}`, {});
}

export function legacySisterStockRun(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/sister-stock/run`);
}

// Sister-stock control switches: { auto_transfer, block_assign } (both off by default).
export function legacySisterStockSettings() {
  return apiGet('/api/legacy-order/sister-stock/settings');
}

export function legacySaveSisterStockSettings(values) {
  return apiPut('/api/legacy-order/sister-stock/settings', values);
}

export function legacySisterStockSummary(days = 30) {
  return apiGet(`/api/legacy-order/sister-stock/summary${qs({ days })}`);
}

export function legacySisterStockOverrides(storeName, days = 30) {
  return apiGet(`/api/legacy-order/sister-stock/overrides${qs({ store_name: storeName || '', days })}`).then((r) => r?.items || []);
}

// The supplier's own order WhatsApp number (one per supplier, all stores).
export function legacySaveSupplierWhatsAppNumber(storeName, supplierCode, number, allStores = true) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/suppliers/${encodeURIComponent(supplierCode)}/whatsapp-number`,
    { number, all_stores: allStores });
}

// Export endpoints return the generated workbook itself (binary
// Content-Disposition attachment + X-Exported-Count header), not JSON — so
// unlike every other method in this file they cannot go through apiPost
// (src/api/client.js only ever branches on `application/json` vs `.text()`;
// routed through it, the binary body was read as text and the `{ blob, ... }`
// shape callers destructure never existed, so `blob` was `undefined` — the
// actual cause of the `readAsDataURL(): parameter 1 is not of type 'Blob'`
// export crash traced from OwExportKit.js's blobToBase64 back through
// ProcurementWorkspace.jsx's runExport/runPendingExport to here). Ported from
// supplier-stock-client/src/api/client.js's own legacyExportOrder /
// legacyExportPendingOrder, which fetch + `response.blob()` directly for
// exactly this reason — restoring that pattern instead of apiPost.
async function legacyExportFetch(path, body) {
  const token = getSession()?.token || '';
  let response;
  try {
    response = await fetch(`${String(resolveApiBaseUrl() || '').replace(/\/+$/, '')}/${String(path).replace(/^\/+/, '')}`, {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...hoRoutingHeaders(),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error('Unable to reach the server. Check that the API is running.');
  }
  if (!response.ok) {
    let detail = response.statusText || 'Export failed';
    try {
      const parsed = await response.json();
      const d = parsed?.detail ?? parsed?.message ?? parsed?.error;
      detail = (typeof d === 'string' && d) || detail;
    } catch { /* no JSON body */ }
    throw new Error(detail);
  }
  const blob = await response.blob();
  const disposition = response.headers.get('Content-Disposition') || '';
  const match = /filename="?([^"]+)"?/.exec(disposition);
  const mailStatus = response.headers.get('X-Mail-Status');
  return {
    blob,
    filename: match?.[1] || null,
    exportedCount: Number(response.headers.get('X-Exported-Count') || 0),
    billValue: Number(response.headers.get('X-Bill-Value') || 0),
    // Only when email_supplier was asked: { status: SENT|SKIPPED|FAILED, to, files, message }.
    mail: mailStatus ? {
      status: mailStatus,
      to: response.headers.get('X-Mail-To') || '',
      files: Number(response.headers.get('X-Mail-Files') || 0),
      message: response.headers.get('X-Mail-Message') || '',
    } : null,
  };
}

export async function legacyExportOrder(storeName, supplierCode, supplierName, mode, splitSize, options = {}) {
  const body = {
    supplier_code: supplierCode,
    supplier_name: supplierName,
    mode,
    split_size: splitSize || 0,
    ...(options.columns ? { columns: options.columns } : {}),
    ...(options.fileFormat ? { file_format: options.fileFormat } : {}),
    ...(options.orderNo ? { order_no: options.orderNo } : {}),
    ...(options.productCodes ? { product_codes: options.productCodes } : {}),
    ...(options.allProducts ? { all_products: true } : {}),
    ...(options.images ? { images: true } : {}),
    ...(options.onlyCodes ? { only_codes: options.onlyCodes } : {}),
    ...(options.imageHeader ? { image_header: true } : {}),
    ...(options.excelHeader ? { excel_header: true } : {}),
    ...(options.orgName ? { org_name: options.orgName } : {}),
    ...(options.billsDays ? { bills_days: options.billsDays } : {}),
    ...(options.nameSuffix ? { name_suffix: options.nameSuffix } : {}),
    ...(options.remarks && Object.keys(options.remarks).length ? { remarks: options.remarks } : {}),
    ...(options.emailSupplier ? { email_supplier: true } : {}),
  };
  const result = await legacyExportFetch(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/export`, body);
  return { ...result, filename: result.filename || `${supplierName || storeName} export.xlsx` };
}

export async function legacyExportPendingOrder(storeName, splitSize, options = {}) {
  const body = {
    split_size: splitSize || 0,
    ...(options.columns ? { columns: options.columns } : {}),
    ...(options.fileFormat ? { file_format: options.fileFormat } : {}),
    ...(options.orderNo ? { order_no: options.orderNo } : {}),
    ...(options.images ? { images: true } : {}),
    ...(options.remarks && Object.keys(options.remarks).length ? { remarks: options.remarks } : {}),
  };
  // Backend registers POST /orders/{store}/export-pending (see
  // backend/modules/legacy_order/router.py) — the prior /pending-order/export
  // path 404'd on every call; this was broken independently of the Blob bug.
  const result = await legacyExportFetch(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/export-pending`, body);
  return { ...result, filename: result.filename || `${storeName} pending export.xlsx` };
}

// ----- Procurement (the newer platform-native engine) -----

// Several products' Procurement row details in one call (legacy_order/detail_bundle.py).
export function legacyDetailsBundle(storeName, codes, { tenantId, storeId, months } = {}, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/details-bundle${qs({ codes: codes.join(','), tenant_id: tenantId, store_id: storeId, months })}`, options);
}

export function procurementStoreTrends(tenantId, storeId, productCode, options) {
  return apiGet(`/api/procurement/stores/${encodeURIComponent(storeId)}/products/${encodeURIComponent(productCode)}/store-trends${qs({ tenant_id: tenantId })}`, options);
}

// By Supplier price check: for every listed product, the picked supplier's
// last purchase cost vs the cheapest other supplier's (pm_router
// POST /stores/{store_id}/price-check). Returns {tolerance_pct, products:
// {code: {verdict: loss|best|only|none, current_cost, best_cost,
// best_supplier_name, diff_pct, ...}}}.
export function procurementPriceCheck(tenantId, storeId, supplierCodes, productCodes) {
  return apiPost(`/api/procurement/stores/${encodeURIComponent(storeId)}/price-check`, {
    tenant_id: tenantId, supplier_codes: supplierCodes, product_codes: productCodes,
  });
}

export function procurementProductSuggestions(tenantId, storeId, productCode, options) {
  return apiGet(`/api/procurement/stores/${encodeURIComponent(storeId)}/products/${encodeURIComponent(productCode)}/suggestions${qs({ tenant_id: tenantId })}`, options);
}

export function procurementOrderItem(tenantId, orderItemId) {
  return apiGet(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}${qs({ tenant_id: tenantId })}`);
}

export function procurementSetFinalQty(tenantId, orderItemId, finalQty, reason, by) {
  return apiPut(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/final-qty${qs({ tenant_id: tenantId })}`, {
    final_qty: finalQty,
    override_reason: reason || null,
    reviewed_by: by || null,
  });
}

export function procurementRestoreSuggested(tenantId, orderItemId, by) {
  return apiPost(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/restore-suggested${qs({ tenant_id: tenantId })}`, {
    reviewed_by: by || null,
  });
}

export function procurementSkip(tenantId, orderItemId, reason, by) {
  return apiPost(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/skip${qs({ tenant_id: tenantId })}`, {
    skip_reason: reason,
    reviewed_by: by || null,
  });
}

export function procurementRestore(tenantId, orderItemId, by) {
  return apiPost(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/restore${qs({ tenant_id: tenantId })}`, {
    reviewed_by: by || null,
  });
}

export function procurementDecision(tenantId, orderItemId) {
  return apiGet(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/decision${qs({ tenant_id: tenantId })}`);
}

export function procurementSupplierQueue(tenantId, orderItemId, limit = 5) {
  return apiGet(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/supplier-queue${qs({ tenant_id: tenantId, limit })}`);
}

export function procurementItemAssignments(tenantId, orderItemId) {
  return apiGet(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/assignments${qs({ tenant_id: tenantId })}`).then((r) => r?.items || []);
}

export function procurementAssign(tenantId, orderItemId, supplierCode, qty, by) {
  return apiPost(`/api/procurement/order-items/${encodeURIComponent(orderItemId)}/assignments${qs({ tenant_id: tenantId })}`, {
    supplier_code: supplierCode,
    qty,
    created_by: by || null,
  });
}

export function procurementRemoveAssignment(tenantId, assignmentId, by) {
  return apiDelete(`/api/procurement/assignments/${encodeURIComponent(assignmentId)}${qs({ tenant_id: tenantId, deleted_by: by })}`);
}

export function procurementExportDefaults(tenantId) {
  return apiGet(`/api/procurement/export-defaults${qs({ tenant_id: tenantId })}`);
}

export function procurementSaveExportDefaults(tenantId, body) {
  return apiPut(`/api/procurement/export-defaults${qs({ tenant_id: tenantId })}`, body);
}

// ----- Store-level / HO WhatsApp -----

export function getStoreWhatsAppOutbox(tenantId, storeId) {
  return apiGet(`/api/procurement/distribution/store-outbox${qs({ tenant_id: tenantId, store_id: storeId })}`);
}

export function claimStoreWhatsAppItem(runItemId) {
  return apiPost(`/api/procurement/distribution/store-outbox/${encodeURIComponent(runItemId)}/claim`, {});
}

export function getStoreWhatsAppFile(runItemId) {
  return fetchBlob(`/api/procurement/distribution/store-outbox/${encodeURIComponent(runItemId)}/file`);
}

export function reportStoreWhatsAppResult(runItemId, sent, error) {
  return apiPost(`/api/procurement/distribution/store-outbox/${encodeURIComponent(runItemId)}/result`, { sent, error: error || null });
}

export function hoWhatsAppState() {
  return apiGet('/api/whatsapp/state');
}

export function hoWhatsAppStatus(profileId) {
  return apiGet(`/api/whatsapp/profiles/${encodeURIComponent(profileId)}/status`, { timeoutMs: 90000 });
}

// The HO profile's login QR while it is logged out (scan it to link HO's WhatsApp).
export function hoWhatsAppQr(profileId) {
  return apiGet(`/api/whatsapp/profiles/${encodeURIComponent(profileId)}/qr`, { timeoutMs: 90000 });
}

export function hoWhatsAppChats(profileId) {
  return apiGet(`/api/whatsapp/profiles/${encodeURIComponent(profileId)}/chats`, { timeoutMs: 120000 });
}

export function hoWhatsAppSendFiles(payload) {
  return apiPost('/api/whatsapp/send/chat-files', payload, { timeoutMs: 300000 });
}

export function hoWhatsAppSendText(payload) {
  return apiPost('/api/whatsapp/send/chat', payload, { timeoutMs: 180000 });
}

export function hoWhatsAppLog() {
  return apiGet('/api/whatsapp/send-log?limit=100');
}

export function getBlob(path) {
  return fetchBlob(path);
}

// ----- Non-Moving Stock Analysis (Store DB + HO SQL, read-only) -----

export function nonMoving(section, params, { signal } = {}) {
  return apiGet(`/api/non-moving-analysis/${section}${qs(params)}`, { timeoutMs: 300000, signal });
}

export async function nonMovingExcel(section, params, body) {
  const token = getSession()?.token || '';
  const q = qs(body ? params : { ...params, format: 'xlsx' });
  const response = await fetch(joinUrl(resolveApiBaseUrl(), `/api/non-moving-analysis/${section}${q}`), {
    method: body ? 'POST' : 'GET',
    headers: {
      ...hoRoutingHeaders(),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    ...(body ? { body: JSON.stringify(body) } : {}),
  });
  if (!response.ok) {
    let detail = response.statusText || 'Export failed';
    try {
      const data = await response.json();
      detail = data?.detail || detail;
    } catch {
      /* not json */
    }
    throw new Error(detail);
  }
  const cd = response.headers.get('content-disposition') || '';
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const name = m ? m[1] : `non_moving_${String(section).replace(/\//g, '_')}.xlsx`;
  return { blob: await response.blob(), filename: name, fileName: name };
}

// ----- Rate Analysis (supplier purchase-rate tools) -----
// Ported from desktop/supplier-stock-client/src/api/client.js's rate* /
// rateEngine* methods (same endpoints, params, body shapes). The source
// took an explicit `session` argument per call; dropped here the same way
// as every other method in this file, since apiGet/apiPost/apiRequest pull
// the bearer token from sessionStore internally.

async function fetchBlobPost(path, body) {
  const token = getSession()?.token || '';
  let response;
  try {
    response = await fetch(joinUrl(resolveApiBaseUrl(), path), {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json',
        ...hoRoutingHeaders(),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
      },
      body: JSON.stringify(body),
    });
  } catch {
    throw new Error('Unable to reach the server. Check that the API is running.');
  }
  if (!response.ok) {
    let detail = response.statusText || 'Export failed';
    try {
      const data = await response.json();
      detail = data?.detail || detail;
    } catch {
      /* not json */
    }
    throw new Error(detail);
  }
  const cd = response.headers.get('content-disposition') || '';
  const m = /filename="?([^";]+)"?/i.exec(cd);
  const name = m ? m[1] : 'rate_analysis.xlsx';
  return { blob: await response.blob(), filename: name, fileName: name };
}

export function rateSuppliers(tenantId, days = 90) {
  return apiGet(`/api/rate-analysis/suppliers${qs({ tenant_id: tenantId, days })}`, { timeoutMs: 120000 });
}

export function rateQuoteMatch(body) {
  return apiPost('/api/rate-analysis/quote/match', body, { timeoutMs: 120000 });
}

// kind: 'quote/compare' | 'fast-movers' | 'rate-difference'.
export function rateReport(kind, body) {
  return apiPost(`/api/rate-analysis/${kind}`, body, { timeoutMs: 300000 });
}

export function rateReportExcel(kind, body) {
  return fetchBlobPost(`/api/rate-analysis/${kind}?format=xlsx`, body);
}

export async function rateEngineVariantsUpload(file, days = 90) {
  const form = new FormData();
  form.append('file', file);
  return apiRequest(`/api/supplier-rate-engine/variants/upload${qs({ days })}`, {
    method: 'POST',
    body: form,
    timeoutMs: 120000,
  });
}

export function rateEngineProductsSuggest(q) {
  return apiGet(`/api/supplier-rate-engine/products/suggest${qs({ q })}`, { timeoutMs: 15000 });
}

export function rateEngineVariantsSearch(q, days = 90) {
  return apiGet(`/api/supplier-rate-engine/variants/search${qs({ q, days })}`, { timeoutMs: 60000 });
}

export function rateEngineNmwActivity(days = 90) {
  return apiGet(`/api/supplier-rate-engine/nmw/activity-90d${qs({ days })}`, { timeoutMs: 120000 });
}

export function rateEngineNmwActivityExcel(days = 90) {
  return fetchBlob(`/api/supplier-rate-engine/nmw/activity-90d${qs({ days, format: 'xlsx' })}`);
}

export function rateEngineVarianceReport(body) {
  return apiPost('/api/supplier-rate-engine/variance-report', body, { timeoutMs: 300000 });
}

export function rateEngineVarianceReportExcel(body) {
  return fetchBlobPost('/api/supplier-rate-engine/variance-report?format=xlsx', body);
}


// ----- Monthly Sales Analysis (Pharmacy Reports) -----
// Tenant-wide store x month matrix + two-month compare, over
// /api/procurement/reports/*.
export function monthlySalesMatrix(tenantId, fromMonth, toMonth, source = 'NEXORA') {
  return apiGet(`/api/procurement/reports/matrix${qs({ tenant_id: tenantId, from_month: fromMonth, to_month: toMonth, source })}`, { timeoutMs: 180000 });
}

export function monthlySalesCompare(tenantId, monthA, monthB, source = 'NEXORA') {
  return apiGet(`/api/procurement/reports/compare${qs({ tenant_id: tenantId, month_a: monthA, month_b: monthB, source })}`, { timeoutMs: 180000 });
}

export function monthlySalesMatrixExcel(tenantId, fromMonth, toMonth, metric, source = 'NEXORA') {
  return fetchBlob(`/api/procurement/reports/matrix/export.xlsx${qs({ tenant_id: tenantId, from_month: fromMonth, to_month: toMonth, metric, source })}`);
}

export function monthlySalesCompareExcel(tenantId, monthA, monthB, source = 'NEXORA') {
  return fetchBlob(`/api/procurement/reports/compare/export.xlsx${qs({ tenant_id: tenantId, month_a: monthA, month_b: monthB, source })}`);
}

// ----- Daily Sales Summary (previous-day, series-wise, stock correction) -----
export function dailySalesSummary(tenantId, date) {
  return apiGet(`/api/procurement/reports/daily-summary${qs({ tenant_id: tenantId, date })}`, { timeoutMs: 120000 });
}

export function dailySalesSummaryExcel(tenantId, date) {
  return fetchBlob(`/api/procurement/reports/daily-summary/export.xlsx${qs({ tenant_id: tenantId, date })}`);
}

// ----- Store Reports (legacy Reports screen, one store) -----
export function storeReportCatalog() {
  return apiGet('/api/reports');
}

export function runStoreReport(key, params) {
  return apiGet(`/api/reports/${encodeURIComponent(key)}${qs({ ...params, live: true })}`, { timeoutMs: 180000 });
}

export function storeReportSuppliers(tenantId, storeId, q) {
  return apiGet(`/api/reports/suppliers${qs({ tenant_id: tenantId, store_id: storeId, q })}`);
}

// ----- Supplier Overview (supplier-wise stock / sales / margin / outstanding / aging) -----
function supplierOverviewQuery({ tenantId, storeId, from, to, nmDays, expDays }) {
  return qs({ tenant_id: tenantId, store_id: storeId, from, to, nm_days: nmDays, expiry_days: expDays });
}

export function supplierOverview(params) {
  return apiGet(`/api/reports/supplier-overview${supplierOverviewQuery(params)}`, { timeoutMs: 180000 });
}

export function supplierOverviewExcel(params) {
  return fetchBlob(`/api/reports/supplier-overview/export.xlsx${supplierOverviewQuery(params)}`);
}

// ----- Supplier Stock & Sales (stock value, sales, margin, sales contribution; whole / store / both) -----
function supplierStockSalesQuery({ tenantId, storeId, from, to, scope, mode, showAll }, withShowAll) {
  return qs({
    tenant_id: tenantId, store_id: scope === 'store' ? storeId : '', from, to, scope, mode,
    ...(withShowAll ? { show_all: showAll ? 'true' : 'false' } : {}),
  });
}

export function supplierStockSales(params) {
  return apiGet(`/api/reports/supplier-stock-sales${supplierStockSalesQuery(params)}`, { timeoutMs: 240000 });
}

export function supplierStockSalesExcel(params) {
  return fetchBlob(`/api/reports/supplier-stock-sales/export.xlsx${supplierStockSalesQuery(params, true)}`);
}

// ---- Supplier export settings (per store + supplier; super admin) ----
export function exportSettingsList() {
  return apiGet('/api/legacy-order/export-settings');
}

export function exportSettingsSave(body) {
  return apiPut('/api/legacy-order/export-settings', body);
}

export function exportSettingsDelete(storeName, supplierCode) {
  return apiDelete(`/api/legacy-order/export-settings${qs({ store_name: storeName, supplier_code: supplierCode })}`);
}

// ---- Fast-mover cover rule + store transfers (2026-11-29) -------------------
// Deep non-moving check of a product at every other store of the tenant
// (procurement/nonmoving_network.py): class, expiry, value, free qty.
export function procurementNetworkStock(tenantId, storeId, productCode, coverDays = 18, options) {
  return apiGet(`/api/procurement/stores/${encodeURIComponent(storeId)}/products/${encodeURIComponent(productCode)}/network-stock${qs({ tenant_id: tenantId, cover_days: coverDays })}`, options);
}

// The current order's fast-mover lines (normal 13/18 vs fast 8/10 qty).
export function legacyOrderCover(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/cover`);
}

export function legacySetCoverRule(storeName, productCode, rule) {
  return apiPut(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}/cover`, { rule });
}

export function legacyFastRule(storeName) {
  return apiGet(`/api/legacy-order/engine/${encodeURIComponent(storeName)}/fast-rule`);
}

export function legacySetFastRule(storeName, settings) {
  return apiPut(`/api/legacy-order/engine/${encodeURIComponent(storeName)}/fast-rule`, settings);
}

export function legacyFastPins(storeName) {
  return apiGet(`/api/legacy-order/engine/${encodeURIComponent(storeName)}/fast-pins`);
}

/** pin: 'FAST' (always fast), 'NEVER' (never fast) or null (automatic). */
export function legacySetFastPin(storeName, productCode, pin, productName = null) {
  return apiPut(`/api/legacy-order/engine/${encodeURIComponent(storeName)}/fast-pins/${productCode}`, { pin, product_name: productName });
}

export function legacyCreateTransfer(storeName, productCode, body) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/${productCode}/transfer`, body);
}

export function legacyTransfers(params = {}) {
  return apiGet(`/api/legacy-order/transfers${qs(params)}`);
}

/** status: 'DONE' (sent) or 'CANCELLED' (packs go back to the order line). */
export function legacySetTransferStatus(transferId, status) {
  return apiPost(`/api/legacy-order/transfers/${transferId}/status`, { status });
}

// Products whose row details moved since `since` (or reset = a new order):
// GET /qty-check/{store}/details-changes (detail_bundle.changes).
export function legacyDetailsChanges(storeName, since, options) {
  return apiGet(`/api/legacy-order/qty-check/${encodeURIComponent(storeName)}/details-changes${qs({ since })}`, options);
}

// Check in portal (backend legacy_order/portal_live_check.py): HO signs in to
// every saved supplier portal of the store's tenant and searches ONE product
// now -- stock / availability, rate, MRP and offer per supplier. Portals
// answer in parallel; a slow one is cut off at 45 s, hence the long timeout.
export function portalCheck(storeName, { name, code, supplier } = {}) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/portal-check${qs({ name, code, supplier })}`,
    { timeoutMs: 90000 });
}

// Portal carts (backend legacy_order/portal_order.py): the PM adds portal
// products from Qty Check; a supplier's cart is ordered on its portal at its
// line count or before its cutoff time (supplier setting), or by Submit now.
// The HO sends for real only when PORTAL_ORDER_SUBMIT=1 (else a dry run).
const cartPath = (storeName) => `/api/legacy-order/orders/${encodeURIComponent(storeName)}/portal-cart`;
export function portalCart(storeName) {
  return apiGet(cartPath(storeName));
}
export function portalCartAdd(storeName, payload) {
  return apiPost(cartPath(storeName), payload, { timeoutMs: 60000 });
}
export function portalCartQty(storeName, lineId, qty) {
  return apiPatch(`${cartPath(storeName)}/${lineId}`, { qty });
}
export function portalCartRemove(storeName, lineId) {
  return apiDelete(`${cartPath(storeName)}/${lineId}`);
}
export function portalCartSubmit(storeName, host) {
  return apiPost(`${cartPath(storeName)}/submit${qs({ host })}`, {}, { timeoutMs: 180000 });
}
export function portalOrderSettings(storeName) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/portal-order-settings`);
}
export function portalOrderSettingsSave(storeName, payload) {
  return apiPut(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/portal-order-settings`, payload);
}

// Not-supplied watch list (backend legacy_order/supply_watch.py): items sent
// to a supplier but not supplied, checked daily against the supplier stock
// lists (web portals); the PM orders or removes them once a supplier has them.
export function supplyWatchList(storeName, closedDays = 7) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch${qs({ closed_days: closedDays })}`);
}

export function supplyWatchProducts(storeName, q) {
  return apiGet(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch/products${qs({ q })}`).then((r) => r?.items || []);
}

export function supplyWatchAdd(storeName, productCode, note) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch`, { product_code: productCode, note: note || null });
}

export function supplyWatchCheck(storeName) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch/check`, {}, { timeoutMs: 120000 });
}

export function supplyWatchClose(storeName, itemId, reason, note) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch/${itemId}/close`, { reason, note: note || null });
}

export function supplyWatchKeep(storeName, itemId) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch/${itemId}/keep`, {});
}

export function supplyWatchConfirmMatch(storeName, itemId, row) {
  return apiPost(`/api/legacy-order/orders/${encodeURIComponent(storeName)}/supply-watch/${itemId}/match`, {
    supplier_code: row.supplier_code, supplier_product_code: row.supplier_product_code, supplier_product_name: row.name,
  });
}

export function supplyWatchAlerts() {
  return apiGet('/api/legacy-order/supply-watch/alerts', { transientRetries: 0 }).then((r) => r?.items || []);
}
