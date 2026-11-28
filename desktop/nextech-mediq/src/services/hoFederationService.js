// Cross-HO federation API (super admin only) -- /api/federation/* on this
// app's own configured HO (normally .80, the federation "home" node; see
// backend/modules/ho_federation). Each call fans out server-side to every
// peer HO registered there (NEXORA_HO_PEERS) and returns one merged result
// tagged per-row with which HO it came from -- this client never talks to
// .32/.73 directly, it only ever calls its own configured base URL.
import { apiGet } from '../api/client.js';

function qs(params) {
  const search = new URLSearchParams();
  Object.entries(params || {}).forEach(([key, value]) => {
    if (value === undefined || value === null || value === '') return;
    search.set(key, String(value));
  });
  const text = search.toString();
  return text ? `?${text}` : '';
}

/** Every store across every registered HO, each tagged with its HO label. */
export function federationStores() {
  return apiGet('/api/federation/stores');
}

/** Product search across every tenant on every registered HO. */
export function federationStockSearch(q, onlyStock = false) {
  return apiGet(`/api/federation/stock-search${qs({ q, only_stock: onlyStock ? 1 : 0 })}`);
}

/** Backend + sync health across every registered HO. */
export function federationHealth() {
  return apiGet('/api/federation/health');
}
