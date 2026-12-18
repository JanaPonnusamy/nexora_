// End-of-day order summary (owner request 2026-11-27): from 8 PM, while a PM
// is signed in, the app sends the store's day-summary image to the store's
// group from THE PM'S OWN WhatsApp (electron/whatsapp.cjs runs per signed-in
// user, see wa:setUser). HO builds the image and keeps the day log
// (backend/modules/legacy_order/daily_summary.py), so each store + product
// type is sent once a day, whichever PM's app gets there first.
import { useEffect, useRef } from 'react';
import { api } from './api/client.js';

const CHECK_MS = 60 * 1000;
const SEND_FROM_HOUR = 20;

export function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(reader.error || new Error('Could not read the image.'));
    reader.readAsDataURL(blob);
  });
}

export function useDailySummarySender({ session, storeCodes, productType, enabled }) {
  const busy = useRef(false);
  const key = (storeCodes || []).join(',');

  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    const codes = key ? key.split(',') : [];
    if (!enabled || !wa?.send || !codes.length) return undefined;
    const type = productType || 'all';
    const check = async () => {
      if (busy.current || new Date().getHours() < SEND_FROM_HOUR) return;
      busy.current = true;
      try {
        for (const code of codes) {
          let status;
          try { status = await api.legacyDailySummaryStatus(code, type, session); } catch { continue; }
          if (status.sent || !status.due || !(status.targets || []).length) continue;
          const wsState = await wa.status().catch(() => null);
          if (wsState?.state !== 'ready') continue; // not linked / still loading: try next minute
          const blob = await api.legacyDailySummaryImage(code, type, session);
          const base64 = await blobToBase64(blob);
          const chat = status.targets[0].name;
          const res = await wa.send({
            chat, text: '', source: 'day-summary',
            files: [{ name: `day_summary_${code}_${new Date().toISOString().slice(0, 10)}.png`, base64 }],
          });
          if (res?.status === 'sent') await api.legacyDailySummarySent(code, type, session);
        }
      } catch {
        /* retried next minute */
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, CHECK_MS);
    return () => clearInterval(timer);
  }, [enabled, key, productType, session]);
}
