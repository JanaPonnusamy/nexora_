// Warehouse bill notices (owner request 2026-12-02, backend
// nmw_sales_report/bill_check.py). When the godown dispatches checked NMW
// bills, HO queues one text per store; the godown login's app sends it to the
// store's group from that login's OWN WhatsApp, then keeps watching the group
// for the store's answer (a message carrying the notice reference, typed or
// quoted). The answer unlocks the bills' Excel download (or, for a shortage,
// waits for NMW to modify the bill). One PC per notice: the claim is a lease.
import { useEffect, useRef } from 'react';
import { api } from './api/client.js';

const SEND_CHECK_MS = 30 * 1000;
const WATCH_EVERY_MS = 2 * 60 * 1000;

export function useWarehouseBillNotices({ session, tenantId, enabled }) {
  const busy = useRef(false);
  const lastWatch = useRef(0);

  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    if (!enabled || !tenantId || !wa?.send) return undefined;
    const check = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        const st = await wa.status().catch(() => null);
        if (st?.state !== 'ready') return; // not linked / still loading: next check
        let pending = [];
        try { pending = (await api.nmwNoticesPending(tenantId, session))?.notices || []; } catch { pending = []; }
        for (const item of pending) {
          if (!(item.targets || []).length) continue;
          let claimed;
          try { claimed = await api.nmwNoticeClaim(tenantId, item.notice_id, session); } catch { continue; }
          const sent = [];
          const failed = [];
          for (const target of claimed.targets || []) {
            const res = await wa.send({ chat: target.name, text: claimed.message_text, source: 'warehouse-bill' });
            if (res?.status === 'sent') sent.push(target.name);
            else failed.push(`${target.name}: ${res?.error || 'not sent'}`);
          }
          await api.nmwNoticeResult(tenantId, item.notice_id, sent.length
            ? { status: 'sent', sent_to: sent.join(', '), error: failed.join('; ') || null }
            : { status: 'failed', error: failed.join('; ') || 'not sent' }, session).catch(() => {});
        }
        if (!wa.readIncoming || Date.now() - lastWatch.current < WATCH_EVERY_MS) return;
        lastWatch.current = Date.now();
        let watching = [];
        try { watching = (await api.nmwNoticesWatch(tenantId, session))?.notices || []; } catch { watching = []; }
        // One read per group covers every notice waiting on it.
        const byChat = new Map();
        for (const n of watching) {
          for (const chat of (n.sent_to || '').split(',').map((c) => c.trim()).filter(Boolean)) {
            if (!byChat.has(chat)) byChat.set(chat, []);
            byChat.get(chat).push(n);
          }
        }
        for (const [chat, notices] of byChat) {
          const res = await wa.readIncoming({ chat, needles: notices.map((n) => n.ref_code) }).catch(() => null);
          for (const hit of res?.found || []) {
            const notice = notices.find((n) => n.ref_code === hit.needle);
            if (!notice) continue;
            await api.nmwNoticeWatchReply(tenantId, notice.notice_id, { text: hit.text, by: hit.by || chat }, session).catch(() => {});
          }
        }
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, SEND_CHECK_MS);
    // A dispatch on this PC sends at once instead of waiting for the timer.
    const now = () => { check(); };
    window.addEventListener('nexora:warehouse-bill-dispatched', now);
    return () => { clearInterval(timer); window.removeEventListener('nexora:warehouse-bill-dispatched', now); };
  }, [enabled, tenantId, session]);
}
