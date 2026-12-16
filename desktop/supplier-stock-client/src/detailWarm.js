// Owner 2026-12-16: row details stay cached until the store's next order, not
// a fixed time. Once a minute HO says which products' figures moved (a sale,
// a GRN, a transfer synced: GET details-changes) and only those are dropped;
// a new order drops the store's details. The Supplier Recommendation and All
// Stores cards of the rows ahead are loaded in the background, a few rows per
// call (details-bundle), one call at a time, so moving down shows them at once.
import { useEffect, useState } from 'react';
import { api } from './api/client.js';
import { forgetOrderIntelligence } from './OwIntelligencePanel.jsx';
import { forgetProductPanels, hasProductSuggestions, seedProductSuggestions } from './suggestionPanel.jsx';
import { forgetStoreTrends, hasStoreTrends, seedStoreTrends } from './storeTrends.jsx';
import { invalidateOrderWhy } from './OrderWhy.jsx';

const CHANGES_EVERY_MS = 60 * 1000;
const AHEAD = 6;
const CHUNK = 3;
const canonical = (code) => String(code ?? '').replace(/\.0$/, '');

export function useDetailChanges({ enabled, store, storeId, session }) {
  const [epoch, setEpoch] = useState(0);
  useEffect(() => {
    if (!enabled || !store || !session) return undefined;
    let since = null;
    let stopped = false;
    const drop = (codes) => {
      forgetOrderIntelligence(store, codes);
      if (storeId) { forgetProductPanels(storeId, codes); forgetStoreTrends(storeId, codes); }
      if (!codes) invalidateOrderWhy();
      setEpoch((n) => n + 1);
    };
    const check = () => api.legacyDetailsChanges(store, since ?? undefined, session)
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
  }, [enabled, store, storeId, session]);
  return epoch;
}

export function useCardPreload({ enabled, store, tenantId, storeId, rows, index, session, epoch = 0 }) {
  useEffect(() => {
    if (!enabled || !store || !tenantId || !storeId || !rows?.length) return undefined;
    let stopped = false;
    const t = setTimeout(async () => {
      const want = [];
      for (let i = index + 1; i <= index + AHEAD && i < rows.length; i += 1) {
        const row = rows[i];
        if (!row || row.code == null) continue;
        const ids = { tenantId, storeId, productCode: row.key };
        if (!hasProductSuggestions(ids) || !hasStoreTrends(ids)) want.push(row);
      }
      for (let c = 0; c < want.length && !stopped; c += CHUNK) {
        const chunk = want.slice(c, c + CHUNK);
        try {
          const res = await api.legacyDetailsBundle(store, chunk.map((r) => r.code),
            { tenantId, storeId, parts: ['suggestions', 'trends'] }, session);
          chunk.forEach((row) => {
            const got = res?.items?.[canonical(row.code)];
            if (!got) return;
            const ids = { tenantId, storeId, productCode: row.key };
            seedProductSuggestions(ids, got.suggestions);
            seedStoreTrends(ids, got.trends);
          });
        } catch { return; } // HO busy or older: the row loads its own cards as before
      }
    }, 400);
    return () => { stopped = true; clearTimeout(t); };
  }, [enabled, store, tenantId, storeId, rows, index, session, epoch]);
}
