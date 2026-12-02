// Reports this app's WhatsApp to HO every minute (owner request 2026-12-02),
// so a super admin sees every store / user WhatsApp profile and every message
// from one place (backend/modules/wa_clients). The profile is the signed-in
// user's own WhatsApp (userProfile) or this PC's shared store WhatsApp. New
// entries of the local send log (electron/whatsapp.cjs) are uploaded; HO
// answers whether this profile may send automatically (an admin can stop it).
import { useEffect, useState } from 'react';
import { api } from './api/client.js';

const REPORT_MS = 60 * 1000;

export function useWhatsAppReporter({ session, storeCodes, userProfile }) {
  const [sendingEnabled, setSendingEnabled] = useState(true);
  const username = session?.user?.username || '';
  const codesKey = (storeCodes || []).join(',');

  useEffect(() => {
    const desktop = window.nexoraDesktop;
    const wa = desktop?.whatsapp;
    if (!session || !wa?.status) return undefined;
    const identity = {
      machine_name: desktop.machineName,
      fingerprint: desktop.fingerprint,
      user_profile: Boolean(userProfile),
      store_codes: codesKey ? codesKey.split(',') : [],
    };
    const markerKey = `nexora.waLogUploaded.${userProfile ? username.toLowerCase() : 'store'}`;
    let stopped = false;
    const report = async () => {
      try {
        const st = await wa.status();
        const hb = await api.waClientHeartbeat({
          ...identity, app_name: 'stock-client', app_version: __APP_VERSION__,
          state: st?.state || 'off', enabled: Boolean(st?.enabled), account: st?.account || null,
        }, session);
        if (!stopped) setSendingEnabled(hb?.sending_enabled !== false);
        let last = '';
        try { last = localStorage.getItem(markerKey) || ''; } catch { /* storage blocked */ }
        const fresh = ((await wa.log()) || []).filter((e) => e?.at && e.at > last).slice(0, 200);
        if (fresh.length) {
          await api.waClientUploadMessages({ ...identity, entries: fresh }, session);
          try { localStorage.setItem(markerKey, fresh[0].at); } catch { /* storage blocked */ }
        }
      } catch {
        /* HO unreachable: next minute */
      }
    };
    report();
    const timer = setInterval(report, REPORT_MS);
    return () => { stopped = true; clearInterval(timer); };
  }, [session, username, userProfile, codesKey]);

  return sendingEnabled;
}
