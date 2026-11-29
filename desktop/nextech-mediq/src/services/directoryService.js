// Existing directory endpoints. Both are GET and already scoped by the
// server: a non-broad user receives only their own tenant and that
// tenant's stores (backend/controllers/tenant_controller.py,
// backend/controllers/store_controller.py). Inactive rows are hidden
// in the client the same way supplier-stock-client hides them.
import { apiGet } from '../api/client.js';

function activeRows(rows) {
  return Array.isArray(rows) ? rows.filter((row) => row && row.is_active !== false) : [];
}

export function listTenants() {
  return apiGet('/api/tenants').then(activeRows);
}

export function listStores() {
  return apiGet('/api/stores').then(activeRows);
}

// Platform HO only (super admin): every tenant and store across every HO,
// each tagged with the HO that owns it (ho_id / ho_label). Always served by
// the platform HO itself -- never routed (backend/modules/platform_hub).
export function platformDirectory() {
  return apiGet('/api/platform-hub/directory', { timeoutMs: 45000 }).then((data) => ({
    tenants: activeRows(data?.tenants),
    stores: activeRows(data?.stores),
    hos: Array.isArray(data?.hos) ? data.hos : [],
    errors: Array.isArray(data?.errors) ? data.errors : [],
  }));
}
