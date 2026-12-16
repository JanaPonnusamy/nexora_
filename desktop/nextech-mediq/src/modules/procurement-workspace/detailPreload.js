// Procurement rows ahead of the cursor, loaded before the operator gets there:
// Purchase / Sales / Trend, Why, Supplier Recommendation, other stores and the
// All Stores chart for the next AHEAD rows (and BEHIND rows back), a few
// products per call (CHUNKS) to GET /qty-check/{store}/details-bundle. Each answer is
// put into the cache its panel already reads, so moving onto a row shows it
// at once instead of "Loading…". Runs as detailQueue prefetch: the selected
// row's own calls always go first, and chunks not started yet are dropped when
// the cursor moves (and re-planned from the new position).
import { useEffect } from 'react';
import { legacyDetailsBundle } from '../../services/legacyOrderService.js';
import { DETAIL_GET, detailFetch } from './detailQueue.js';
import { seedOrderIntelligence } from './OwIntelligencePanel.jsx';
import { seedProductPanels } from './suggestionPanel.jsx';
import { seedStoreTrends } from './storeTrends.jsx';
import { seedOrderWhy } from './OrderWhy.jsx';

const AHEAD = 40;
const BEHIND = 3;
// Batch sizes: the rows right after the cursor come back first and fast.
const CHUNKS = [2, 4, 8];
const TTL_MS = 29 * 60 * 1000; // a little under the panel caches' 30 min

const loaded = new Map(); // `${store}|${row.key}` -> when it was preloaded (or asked for)

/** Forget what was preloaded for a store (reload / new order). */
export function forgetPreloaded(store) {
  const prefix = `${store}|`;
  for (const k of [...loaded.keys()]) if (k.startsWith(prefix)) loaded.delete(k);
}

const canonical = (code) => String(code ?? '').replace(/\.0$/, '');

function seed({ store, tenantId, storeId, months }, rows, items) {
  for (const row of rows) {
    const got = items?.[canonical(row.code)];
    if (!got) continue;
    if (got.purchase && got.sales && got.monthly) {
      seedOrderIntelligence(store, 'local', months, row.code, got);
    }
    if (got.why) seedOrderWhy(store, row.code, got.why);
    if (tenantId && storeId) {
      const ids = { tenantId, storeId, productCode: row.key };
      if (got.suggestions || got.network) seedProductPanels(ids, got);
      if (got.trends) seedStoreTrends(ids, got.trends);
    }
  }
}

export function useDetailPreload({ enabled, store, tenantId, storeId, months, rows, index }) {
  useEffect(() => {
    if (!enabled || !store || !rows?.length) return undefined;
    const from = index >= 0 ? index : -1;
    const t = setTimeout(() => {
      const now = Date.now();
      const order = [];
      for (let d = 1; d <= AHEAD; d += 1) order.push(from + d);
      for (let d = 1; d <= BEHIND; d += 1) order.push(from - d);
      const pick = [];
      for (const i of order) {
        const row = rows[i];
        if (!row || row.code == null) continue;
        const at = loaded.get(`${store}|${row.key}`);
        if (at && now - at < TTL_MS) continue;
        pick.push(row);
      }
      const ctx = { store, tenantId, storeId, months };
      for (let c = 0, n = 0; c < pick.length; n += 1) {
        const size = CHUNKS[Math.min(n, CHUNKS.length - 1)];
        const chunk = pick.slice(c, c + size);
        const rank = n + 1;
        c += size;
        chunk.forEach((row) => loaded.set(`${store}|${row.key}`, now));
        const codes = chunk.map((row) => row.code);
        detailFetch(`bundle|${store}|${codes.join(',')}`,
          () => legacyDetailsBundle(store, codes, { tenantId, storeId, months }, DETAIL_GET),
          'later', rank)
          .then((res) => seed(ctx, chunk, res?.items))
          // Dropped (cursor moved) or failed: plan these rows again next time.
          .catch(() => chunk.forEach((row) => loaded.delete(`${store}|${row.key}`)));
      }
    }, 250);
    return () => clearTimeout(t);
  }, [enabled, store, tenantId, storeId, months, rows, index]);
}
