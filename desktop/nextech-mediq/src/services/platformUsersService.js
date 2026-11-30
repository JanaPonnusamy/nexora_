// Platform users (super admin only): created once on the platform HO and pushed
// to the HO that owns the user's tenant. Backend: modules/platform_hub/users.py.
import { apiGet, apiPost, apiPatch } from '../api/client.js';

/** Every tenant and store across every HO, each tagged with its HO. */
export function platformDirectory() {
  return apiGet('/api/platform-hub/directory');
}

export function listPlatformUsers() {
  return apiGet('/api/platform-hub/users');
}

export function platformUserRoles(tenantId) {
  return apiGet(`/api/platform-hub/user-roles?tenant_id=${encodeURIComponent(tenantId)}`);
}

/** Create or update (by user_id/username); returns { user, created, initial_password }. */
export function savePlatformUser(body) {
  return apiPost('/api/platform-hub/users', body);
}

/** Blank password = the HO generates one; returns { user_id, password }. */
export function setPlatformUserPassword(userId, tenantId, password, forceChange = true) {
  return apiPost(`/api/platform-hub/users/${encodeURIComponent(userId)}/password`, {
    tenant_id: tenantId, password: password || null, force_password_change: forceChange,
  });
}

export function setPlatformUserActive(userId, tenantId, isActive) {
  return apiPatch(`/api/platform-hub/users/${encodeURIComponent(userId)}/status`, { tenant_id: tenantId, is_active: isActive });
}
