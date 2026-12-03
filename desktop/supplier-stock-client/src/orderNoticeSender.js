// Order image (owner request 2026-12-02): HO queues every announced order's
// summary image (backend/modules/legacy_order/order_notice.py outbox). HO's own
// WhatsApp cannot send it, so the super admin's app claims it and sends it to
// the store's group from the super admin's WhatsApp. Owner ruling 2026-12-03:
// legacy order messages go out ONLY from the super admin's WhatsApp, for every
// store -- store PMs never send them. One image at a time: the claim is a
// 5-minute lease.
import { useEffect, useRef } from 'react';
import { api } from './api/client.js';
import { blobToBase64 } from './dailySummarySender.js';

const CHECK_MS = 30 * 1000;

export function useOrderNoticeSender({ session, enabled }) {
  const busy = useRef(false);

  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    if (!enabled || !wa?.send) return undefined;
    const check = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        let item;
        try { item = (await api.legacyOrderNoticePendingAny(session))?.pending; } catch { return; }
        if (!item || !(item.targets || []).length) return;
        const code = item.store_name;
        const wsState = await wa.status().catch(() => null);
        if (wsState?.state !== 'ready') return; // not linked / still loading: next check
        let claimed;
        try { claimed = await api.legacyOrderNoticeClaim(code, item.order_id, session); } catch { return; }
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
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, CHECK_MS);
    return () => clearInterval(timer);
  }, [enabled, session]);
}
