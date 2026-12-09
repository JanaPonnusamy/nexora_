// Order image (owner request 2026-12-02): HO queues every announced order's
// summary image (backend/modules/legacy_order/order_notice.py outbox). HO's own
// WhatsApp cannot send it, so the super admin's app claims it and sends it to
// the store's group from the super admin's WhatsApp. Owner ruling 2026-12-03:
// legacy order messages go out ONLY from the super admin's WhatsApp, for every
// store -- store PMs never send them. One image at a time: the claim is a
// 5-minute lease.
//
// Owner request 2026-12-09: the same WhatsApp also sends for other HOs named
// in Settings (e.g. HO32 = .32 SMS): each call is forwarded to that HO by the
// platform HO (X-Nexora-HO), so its images and morning alerts are read and
// marked sent on that HO itself, never copied into this HO's tenants. Morning
// alerts (morning_alert.py) are plain text to the schedule's alert chat.
import { useEffect, useRef } from 'react';
import { api } from './api/client.js';
import { loadSettings } from './state/session.js';
import { blobToBase64 } from './dailySummarySender.js';

const CHECK_MS = 30 * 1000;

/** '' (this HO) plus every HO code in Settings > "Also send WhatsApp for HOs". */
export function senderHos(settings = loadSettings()) {
  const extra = String(settings.whatsappPeerHos || '').split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
  return ['', ...new Set(extra)];
}

async function sendOrderImage(wa, session, ho) {
  let item;
  try { item = (await api.legacyOrderNoticePendingAny(session, ho))?.pending; } catch { return false; }
  if (!item || !(item.targets || []).length) return false;
  const code = item.store_name;
  let claimed;
  try { claimed = await api.legacyOrderNoticeClaim(code, item.order_id, session, ho); } catch { return false; }
  const sent = [];
  const failed = [];
  try {
    const base64 = await blobToBase64(await api.legacyOrderNoticeImage(code, item.order_id, session, ho));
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
    : { status: 'failed', error: failed.join('; ') || 'not sent' }, session, ho).catch(() => {});
  return true;
}

async function sendMorningAlert(wa, session, ho) {
  let item;
  try { item = (await api.morningAlertPendingAny(session, ho))?.pending; } catch { return false; }
  if (!item?.chat) return false;
  try { await api.morningAlertClaim(item.tenant_key, item.alert_id, session, ho); } catch { return false; }
  let res;
  try {
    res = await wa.send({ chat: item.chat, text: item.text, source: 'morning-alert' });
  } catch (err) {
    res = { status: 'failed', error: err?.message || String(err) };
  }
  await api.morningAlertResult(item.tenant_key, item.alert_id, res?.status === 'sent'
    ? { status: 'sent' }
    : { status: 'failed', error: res?.error || 'not sent' }, session, ho).catch(() => {});
  return true;
}

export function useOrderNoticeSender({ session, enabled }) {
  const busy = useRef(false);

  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    if (!enabled || !wa?.send) return undefined;
    const check = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        const wsState = await wa.status().catch(() => null);
        if (wsState?.state !== 'ready') return; // not linked / still loading: next check
        // One message per check: an HO with nothing waiting lets the next one go.
        for (const ho of senderHos()) {
          if (await sendOrderImage(wa, session, ho)) return;
          if (await sendMorningAlert(wa, session, ho)) return;
        }
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, CHECK_MS);
    return () => clearInterval(timer);
  }, [enabled, session]);
}
