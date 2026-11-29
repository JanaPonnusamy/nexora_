// End-of-day order summary (owner request 2026-11-27), MediQ copy of the Stock
// Client's dailySummarySender.js: from 8 PM a signed-in PURCHASE MANAGER whose
// default is Pharma (the head PM; the Non-Pharma PM works under them) sends the
// store's whole-day summary image to the store group from their OWN WhatsApp.
// HO builds the image and keeps the once-a-day log.
import { useEffect, useRef } from 'react';
import { apiGet, apiPost } from '../../api/client.js';
import { resolveApiBaseUrl } from '../../services/settingsStore.js';
import { getSession } from '../../services/sessionStore.js';
import { hoRoutingHeaders } from '../../services/hoRouting.js';

const CHECK_MS = 60 * 1000;
const SEND_FROM_HOUR = 20;
const base = (store) => `/api/legacy-order/orders/${encodeURIComponent(store)}/daily-summary`;

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(reader.error || new Error('Could not read the image.'));
    reader.readAsDataURL(blob);
  });
}

async function summaryImage(store) {
  const token = getSession()?.token || '';
  const res = await fetch(`${resolveApiBaseUrl()}${base(store)}.png?product_type=all`, { headers: { ...hoRoutingHeaders(), ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
  if (!res.ok) throw new Error(`Could not build the day summary (${res.status}).`);
  return res.blob();
}

export function useDailySummarySender({ storeCodes, enabled }) {
  const busy = useRef(false);
  const key = (storeCodes || []).join(',');
  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    const codes = key ? key.split(',') : [];
    if (!enabled || !wa?.send || !codes.length) return undefined;
    const check = async () => {
      if (busy.current || new Date().getHours() < SEND_FROM_HOUR) return;
      busy.current = true;
      try {
        for (const code of codes) {
          let status;
          try { status = await apiGet(`${base(code)}/status?product_type=all`); } catch { continue; }
          if (status.sent || !status.due || !(status.targets || []).length) continue;
          const state = await wa.status().catch(() => null);
          if (state?.state !== 'ready') continue;
          const base64 = await blobToBase64(await summaryImage(code));
          const res = await wa.send({
            chat: status.targets[0].name, text: '', source: 'day-summary',
            files: [{ name: `day_summary_${code}_${new Date().toISOString().slice(0, 10)}.png`, base64 }],
          });
          if (res?.status === 'sent') await apiPost(`${base(code)}/sent`, { product_type: 'all' });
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
  }, [enabled, key]);
}
