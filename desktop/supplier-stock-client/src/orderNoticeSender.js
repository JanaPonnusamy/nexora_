// Order image (owner request 2026-12-02): HO queues every announced order's
// summary image (backend/modules/legacy_order/order_notice.py outbox). HO's own
// WhatsApp cannot send it, so the super admin's app claims it and sends it to
// the store's group from the super admin's WhatsApp. Owner ruling 2026-12-03:
// legacy order messages go out ONLY from the super admin's WhatsApp, for every
// store -- store PMs never send them. One image at a time: the claim is a
// 5-minute lease.
//
// Owner request 2026-12-09: the same WhatsApp also sends for other HOs named
// in Settings (e.g. http://192.168.10.32:8000 = .32 SMS). The app signs in to
// each one with the user's own credentials at sign-in, so that HO's images and
// morning alerts are read and marked sent on that HO itself, never copied into
// this HO's tenants. Morning alerts (morning_alert.py) are plain text to the
// schedule's alert chat.
//
// HO tokens last 12 hours, and the SMS morning orders (07:45-09:00) come long
// after an evening sign-in, so the credentials are kept DPAPI-sealed by the
// main process and a peer is signed in to again when its session is old or
// was refused (2026-12-10: that morning's images waited unsent).
import { useEffect, useRef } from 'react';
import { api, isPeerUrl } from './api/client.js';
import { loadPeerSessions, loadSettings, savePeerSession } from './state/session.js';
import { blobToBase64 } from './dailySummarySender.js';

const CHECK_MS = 30 * 1000;
// Sign in to a peer again after this (tokens last 12 h).
const PEER_SESSION_MAX_MS = 10 * 60 * 60 * 1000;

/** '' (this HO) plus every HO URL / code in Settings > "Also send WhatsApp for HOs". */
export function senderHos(settings = loadSettings()) {
  const extra = String(settings.whatsappPeerHos || '').split(/[\s,;]+/).map((s) => s.trim()).filter(Boolean);
  return ['', ...new Set(extra)];
}

/** At sign-in: the same credentials on every peer HO given by URL. Never blocks
 *  or fails the sign-in; a peer that refuses just gets no messages sent. */
export async function signInPeerHos(credentials) {
  const peers = senderHos().filter(isPeerUrl);
  if (!peers.length) return;
  window.nexoraDesktop?.peerCredentials?.save?.(credentials).catch(() => {});
  for (const peer of peers) {
    try {
      const res = await api.login(credentials, peer);
      savePeerSession(peer, { ...res, user: res.user || res.data?.user || res });
    } catch { /* retried from the saved credentials by ensurePeerSession */ }
  }
}

/** A usable session on a URL peer: signs in again from the saved credentials
 *  when there is none, it is old, or the peer refused it last time. */
export function peerSessionFresh(peerSession, now = Date.now()) {
  return Boolean(peerSession?.savedAt) && now - peerSession.savedAt < PEER_SESSION_MAX_MS;
}

async function ensurePeerSession(peer) {
  if (peerSessionFresh(loadPeerSessions()[peer])) return true;
  const credentials = await window.nexoraDesktop?.peerCredentials?.load?.().catch(() => null);
  if (!credentials) return false;
  try {
    const res = await api.login(credentials, peer);
    savePeerSession(peer, { ...res, user: res.user || res.data?.user || res });
    return true;
  } catch {
    return false;
  }
}

async function sendOrderImage(wa, session, ho) {
  let item;
  try {
    item = (await api.legacyOrderNoticePendingAny(session, ho))?.pending;
  } catch {
    if (isPeerUrl(ho)) savePeerSession(ho, null); // refused / expired: sign in again next check
    return false;
  }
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

// Owner request 2026-12-13: when HO's own WhatsApp is logged out, its
// distribution Excel / RG sheet / manual sends wait in HO's desktop outbox
// (backend/modules/whatsapp/desktop_outbox.py) and go out from this WhatsApp.
async function sendHoOutbox(wa, session, ho) {
  let item;
  try { item = (await api.hoWaOutboxPending(session, ho))?.pending; } catch { return false; }
  if (!item?.chat) return false;
  let claimed;
  try { claimed = await api.hoWaOutboxClaim(item.outbox_id, session, ho); } catch { return false; }
  let res;
  try {
    const files = [];
    for (const f of claimed.files || []) {
      files.push({ name: f.name, base64: await blobToBase64(await api.hoWaOutboxFile(item.outbox_id, f.file_no, session, ho)) });
    }
    res = await wa.send({ chat: claimed.chat, text: claimed.text || '', source: `ho-${claimed.source || 'send'}`, files });
  } catch (err) {
    res = { status: 'failed', error: err?.message || String(err) };
  }
  await api.hoWaOutboxResult(item.outbox_id, res?.status === 'sent'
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
          if (isPeerUrl(ho) && !(await ensurePeerSession(ho))) continue;
          if (await sendOrderImage(wa, session, ho)) return;
          if (await sendMorningAlert(wa, session, ho)) return;
          if (await sendHoOutbox(wa, session, ho)) return;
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
