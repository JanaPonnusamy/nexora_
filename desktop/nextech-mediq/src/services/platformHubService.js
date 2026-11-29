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
