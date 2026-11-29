// Platform Hub API (super admin only) -- the HO registry kept on the platform
// HO (.80). MediQ only ever talks to its own configured HO; the platform HO
// fans out to the registered HOs and returns their stores/devices tagged by HO.
import { apiGet, apiPost, apiPut, apiDelete } from '../api/client.js';

export function platformStatus() {
  return apiGet('/api/platform-hub/status');
}

export function listHoNodes() {
  return apiGet('/api/platform-hub/ho-nodes');
}

export function createHoNode(body) {
  return apiPost('/api/platform-hub/ho-nodes', body);
}

export function updateHoNode(hoId, body) {
  return apiPut(`/api/platform-hub/ho-nodes/${encodeURIComponent(hoId)}`, body);
}

export function deleteHoNode(hoId) {
  return apiDelete(`/api/platform-hub/ho-nodes/${encodeURIComponent(hoId)}`);
}

export function testHoNode(hoId) {
  return apiPost(`/api/platform-hub/ho-nodes/${encodeURIComponent(hoId)}/test`, {});
}

/** Tenants registered on a remote HO (read from that HO), with link state. */
export function hoRemoteTenants(hoId) {
  return apiGet(`/api/platform-hub/ho-nodes/${encodeURIComponent(hoId)}/remote-tenants`);
}

export function listTenantLinks() {
  return apiGet('/api/platform-hub/tenants');
}

export function saveTenantLink(tenantId, body) {
  return apiPut(`/api/platform-hub/tenants/${encodeURIComponent(tenantId)}`, body);
}

/** Every Device Controller PC across every registered HO, tagged by HO. */
export function federationDevices() {
  return apiGet('/api/federation/devices');
}

export function deleteTenantLink(tenantId) {
  return apiDelete(`/api/platform-hub/tenants/${encodeURIComponent(tenantId)}`);
}

/** Link tenants an HO already holds (code/name/DB names are read from it). */
export function importTenants(hoId, tenantIds) {
  return apiPost('/api/platform-hub/tenants/import', { ho_id: hoId, tenant_ids: tenantIds });
}

/** Try DB settings. With tenant_id and no db_password, the stored password is used.
 *  The password is never sent back. */
export function testTenantDb(body) {
  return apiPost('/api/platform-hub/tenants/test-db', body, { timeoutMs: 30000 });
}

// The tenant record itself lives on the HO that serves it (dbo.tenants there).
// These go through the platform gateway to that HO: X-Nexora-HO names it
// explicitly, overriding the HO of whatever tenant is selected in the top bar.
function onHo(hoId) {
  return { headers: { 'X-Nexora-HO': hoId } };
}

/** Create a brand-new tenant on the given HO; returns it with its new tenant_id. */
export function createTenantOnHo(hoId, body) {
  return apiPost('/api/tenants', body, onHo(hoId));
}

export function getTenantOnHo(hoId, tenantId) {
  return apiGet(`/api/tenants/${encodeURIComponent(tenantId)}`, onHo(hoId));
}

export function updateTenantOnHo(hoId, tenantId, body) {
  return apiPut(`/api/tenants/${encodeURIComponent(tenantId)}`, body, onHo(hoId));
}
