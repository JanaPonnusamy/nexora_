// Procurement rows ahead of the cursor, loaded before the operator gets there:
// Purchase / Sales / Trend, Why, Supplier Recommendation, other stores and the
// All Stores chart for the next AHEAD rows (and BEHIND rows back), a few
// products per call (CHUNKS) to GET /qty-check/{store}/details-bundle. Each answer is
// put into the cache its panel already reads, so moving onto a row shows it
// at once instead of "Loading…". Runs as detailQueue prefetch: the selected
// row's own calls always go first, and chunks not started yet are dropped when
// the cursor moves (and re-planned from the new position).
import { useEffect, useState } from 'react';
import { legacyDetailsBundle, legacyDetailsChanges } from '../../services/legacyOrderService.js';
import { DETAIL_GET, detailFetch } from './detailQueue.js';
import { forgetOrderIntelligence, seedOrderIntelligence } from './OwIntelligencePanel.jsx';
import { forgetProductPanels, seedProductPanels } from './suggestionPanel.jsx';
import { forgetStoreTrends, seedStoreTrends } from './storeTrends.jsx';
import { invalidateOrderWhy, seedOrderWhy } from './OrderWhy.jsx';

const AHEAD = 40;
const BEHIND = 3;
// Batch sizes: the rows right after the cursor come back first and fast.
const CHUNKS = [2, 4, 8];
const TTL_MS = 4 * 60 * 60 * 1000 - 60 * 1000; // a little under the panel caches' 4 h safety net
const CHANGES_EVERY_MS = 60 * 1000;

const loaded = new Map(); // `${store}|${row.key}` -> when it was preloaded (or asked for)
const canonical = (code) => String(code ?? '').replace(/\.0$/, '');

/** Forget what was preloaded for a store (reload / new order), or only for
 * some products (`codes`, a Set of canonical codes). */
export function forgetPreloaded(store, codes = null) {
  const prefix = `${store}|`;
  for (const k of [...loaded.keys()]) {
    if (k.startsWith(prefix) && (!codes || codes.has(canonical(k.slice(prefix.length))))) loaded.delete(k);
  }
}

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

/** Owner 2026-12-16: row details stay cached for the whole order, not a fixed
 * time. Once a minute HO says which products' figures moved (a sale, a GRN,
 * a transfer synced); only those are dropped here and loaded again by the
 * preload, and a new order drops the store's details. Returns a counter that
 * changes whenever something was dropped. */
export function useDetailChanges({ enabled, store, storeId }) {
  const [epoch, setEpoch] = useState(0);
  useEffect(() => {
    if (!enabled || !store) return undefined;
    let since = null;
    let stopped = false;
    const drop = (codes) => {
      forgetPreloaded(store, codes);
      forgetOrderIntelligence(store, codes);
      if (storeId) { forgetProductPanels(storeId, codes); forgetStoreTrends(storeId, codes); }
      if (!codes) invalidateOrderWhy();
      setEpoch((n) => n + 1);
    };
    const check = () => legacyDetailsChanges(store, since ?? undefined, DETAIL_GET)
      .then((res) => {
        if (stopped || !res) return;
        if (since != null && res.reset) drop(null);
        else if (since != null && res.changed?.length) drop(new Set(res.changed.map(canonical)));
        since = res.version;
      })
      .catch(() => {});
    check();
    const t = setInterval(check, CHANGES_EVERY_MS);
    return () => { stopped = true; clearInterval(t); };
  }, [enabled, store, storeId]);
  return epoch;
}

export function useDetailPreload({ enabled, store, tenantId, storeId, months, rows, index, epoch = 0 }) {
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
  }, [enabled, store, tenantId, storeId, months, rows, index, epoch]);
}
