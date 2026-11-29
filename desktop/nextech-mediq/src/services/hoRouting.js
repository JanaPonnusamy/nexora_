// HO routing for the platform HO (.80) gateway.
//
// MediQ connects only to the platform HO. Each request names the HO that
// owns the data in `X-Nexora-HO`, and the platform forwards it there
// (backend/modules/platform_hub/gateway.py):
//   * a tenant user (pinned at sign-in to their own HO) always names that HO;
//     their token is valid nowhere else, so they cannot reach another tenant
//     even with a hand-edited request;
//   * a super admin names the HO of the tenant picked in the top bar;
//   * a login on a plain (non-platform) HO sends nothing, so the header is
//     harmless when MediQ points straight at .73 / .32.
// This header is routing only, not authorization: the platform refuses to
// forward anyone but a super admin across HOs, and each HO still checks its
// own tenant scope.
import { getSession } from './sessionStore.js';
import { loadSettings } from './settingsStore.js';

export const HO_HEADER = 'X-Nexora-HO';

function isSuperAdminUser(user) {
  if (user?.is_platform_user) return true;
  return (user?.roles || []).some((role) => {
    const name = String(role?.role_name || role?.role || '').toLowerCase().replace(/[^a-z]/g, '');
    return name.includes('superadmin') || name.includes('platformowner');
  });
}

/** The HO id this request should be served by, or '' for "the platform HO itself". */
export function activeHoId() {
  const session = getSession();
  if (!session) return '';
  if (session.pinnedHo?.ho_id) return String(session.pinnedHo.ho_id);
  if (!session.platform || !isSuperAdminUser(session.user)) return '';
  return String(loadSettings().hoId || '');
}

/** Headers to merge into any fetch to the backend. `skip` drops routing (e.g. a
 *  super admin's sign-out belongs to the platform HO, not the selected HO). */
export function hoRoutingHeaders({ skip = false } = {}) {
  if (skip) {
    const pinned = getSession()?.pinnedHo?.ho_id;
    return pinned ? { [HO_HEADER]: String(pinned) } : {};
  }
  const id = activeHoId();
  return id ? { [HO_HEADER]: id } : {};
}

export function isPlatformSession() {
  return Boolean(getSession()?.platform);
}

export function pinnedHo() {
  return getSession()?.pinnedHo || null;
}
