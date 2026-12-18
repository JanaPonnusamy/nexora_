// HO's own WhatsApp can be logged out (owner request 2026-12-13): its
// distribution Excel / RG sheet / manual sends then wait in HO's desktop outbox
// (backend/modules/whatsapp/desktop_outbox.py). The super admin's MediQ claims
// one at a time and sends it from this app's WhatsApp; the Stock Client does the
// same (orderNoticeSender.js), and the claim lease keeps them from both sending.
import { useEffect, useRef } from 'react';
import { apiGet, apiPost } from '../../api/client.js';
import { resolveApiBaseUrl } from '../../services/settingsStore.js';
import { getSession } from '../../services/sessionStore.js';
import { hoRoutingHeaders } from '../../services/hoRouting.js';

const CHECK_MS = 30 * 1000;
const BASE = '/api/whatsapp/desktop-outbox';

function blobToBase64(blob) {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result).split(',')[1] || '');
    reader.onerror = () => reject(reader.error || new Error('Could not read the file.'));
    reader.readAsDataURL(blob);
  });
}

async function outboxFile(outboxId, fileNo) {
  const token = getSession()?.token || '';
  const res = await fetch(`${resolveApiBaseUrl()}${BASE}/${outboxId}/files/${fileNo}`, { headers: { ...hoRoutingHeaders(), ...(token ? { Authorization: `Bearer ${token}` } : {}) } });
  if (!res.ok) throw new Error(`Could not load the file (${res.status}).`);
  return res.blob();
}

async function sendOne(wa) {
  let item;
  try { item = (await apiGet(`${BASE}/pending`))?.pending; } catch { return false; }
  if (!item?.chat) return false;
  let claimed;
  try { claimed = await apiPost(`${BASE}/${item.outbox_id}/claim`, {}); } catch { return false; }
  let res;
  try {
    const files = [];
    for (const f of claimed.files || []) {
      files.push({ name: f.name, base64: await blobToBase64(await outboxFile(item.outbox_id, f.file_no)) });
    }
    res = await wa.send({ chat: claimed.chat, text: claimed.text || '', source: `ho-${claimed.source || 'send'}`, files });
  } catch (err) {
    res = { status: 'failed', error: err?.message || String(err) };
  }
  await apiPost(`${BASE}/${item.outbox_id}/result`, res?.status === 'sent'
    ? { status: 'sent' }
    : { status: 'failed', error: res?.error || 'not sent' }).catch(() => {});
  return true;
}

export function useHoOutboxSender({ enabled }) {
  const busy = useRef(false);
  useEffect(() => {
    const wa = window.nexoraDesktop?.whatsapp;
    if (!enabled || !wa?.send) return undefined;
    const check = async () => {
      if (busy.current) return;
      busy.current = true;
      try {
        const state = await wa.status().catch(() => null);
        if (state?.state !== 'ready') return; // not linked / still loading: next check
        while (await sendOne(wa)) { /* drain what is waiting, one at a time */ }
      } finally {
        busy.current = false;
      }
    };
    check();
    const timer = setInterval(check, CHECK_MS);
    return () => clearInterval(timer);
  }, [enabled]);
}
