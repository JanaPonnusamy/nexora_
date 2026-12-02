// Order image (owner request 2026-12-02): HO queues every announced order's
// summary image (backend/modules/legacy_order/order_notice.py outbox). When
// HO's own WhatsApp could not send it -- no group got one on 2026-12-02 --
// a signed-in PM's app claims it and sends it to the store's group from the
// PM's OWN WhatsApp, the same way the 8 PM day summary goes out
// (dailySummarySender.js). One PC per image: the claim is a 5-minute lease.
import { useEffect, useRef } from 'react';
import { api } from './api/client.js';
import { blobToBase64 } from './dailySummarySender.js';

const CHECK_MS = 30 * 1000;

export function useOrderNoticeSender({ session, storeCodes, enabled }) {
  const busy = useRef(false);
  const key = (storeCodes || []).join(',');

  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    const codes = key ? key.split(',') : [];
    if (!enabled || !wa?.send || !codes.length) return undefined;
    const check = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        for (const code of codes) {
          let item;
          try { item = (await api.legacyOrderNoticePending(code, session))?.pending; } catch { continue; }
          if (!item || !(item.targets || []).length) continue;
          const wsState = await wa.status().catch(() => null);
          if (wsState?.state !== 'ready') return; // not linked / still loading: next check
          let claimed;
          try { claimed = await api.legacyOrderNoticeClaim(code, item.order_id, session); } catch { continue; }
          const sent = [];
          const failed = [];
          try {
            const base64 = await blobToBase64(await api.legacyOrderNoticeImage(code, item.order_id, session));
            for (const target of claimed.targets || []) {
              const res = await wa.send({
                chat: target.name, text: '', source: 'order-notice',
                files: [{ name: `order_${code}_${item.order_id}.png`, base64 }],
              });
              if (res?.status === 'sent') sent.push(target.name);
              else failed.push(`${target.name}: ${res?.error || 'not sent'}`);
            }
          } catch (err) {
            failed.push(err?.message || String(err));
          }
          // A group that got it is never sent it again: any success closes the image.
          await api.legacyOrderNoticeResult(code, item.order_id, sent.length
            ? { status: 'sent', sent_to: sent.join(', '), error: failed.join('; ') || null }
            : { status: 'failed', error: failed.join('; ') || 'not sent' }, session).catch(() => {});
        }
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, CHECK_MS);
    return () => clearInterval(timer);
  }, [enabled, key, session]);
}
