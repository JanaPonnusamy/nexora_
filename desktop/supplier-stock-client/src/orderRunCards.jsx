// Owner 2026-12-16: the store PM follows the order from the trigger to the
// grid. While HO calculates the store's order the app shows a progress card
// (step, what it is doing, a heartbeat while HO keeps answering); when the
// order is ready it shows the same summary image the WhatsApp group got,
// full screen in the centre. Esc / Close continues to Procurement.
import { useEffect, useState } from 'react';
import { api } from './api/client.js';

const RUN_POLL_MS = 10 * 1000;
// HO queues the image only after the order is written, the store PCs are
// opened (20 s) and it is drawn: on 12-17 NMC's took ~50 s, so the old 1 min
// was too short. Up to 5 min.
const IMAGE_TRIES = 60;
const IMAGE_WAIT_MS = 5000;

/** The newest running order job of one of `storeCodes` (or null), from HO's
 * job list. `seenAt` changes on every answer so the card's heartbeat shows HO
 * is still answering. */
export function useOrderRun({ session, storeCodes }) {
  const [run, setRun] = useState(null);
  useEffect(() => {
    if (!session || !storeCodes.length) { setRun(null); return undefined; }
    let stopped = false;
    const check = () => api.legacyJobs(session, 30)
      .then((jobs) => {
        if (stopped) return;
        const job = (Array.isArray(jobs) ? jobs : []).find((j) => j?.kind === 'order' && j?.status === 'running'
          && storeCodes.includes(String(j.store_name || '').toUpperCase()));
        setRun(job ? { ...job, seenAt: Date.now() } : null);
      })
      .catch(() => {});
    check();
    const t = setInterval(check, RUN_POLL_MS);
    return () => { stopped = true; clearInterval(t); };
  }, [session, storeCodes]);
  return run;
}

function elapsed(from) {
  const s = Math.max(0, Math.floor((Date.now() - new Date(from).getTime()) / 1000));
  return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, '0')}`;
}

export function OrderRunCard({ run, onHide }) {
  const [, tick] = useState(0);
  useEffect(() => {
    const t = setInterval(() => tick((n) => n + 1), 1000);
    return () => clearInterval(t);
  }, []);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onHide(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onHide]);
  const total = Number(run.total_steps) || 0;
  const step = Math.min(Number(run.step) || 0, total || Infinity);
  const pct = total ? Math.round((step / total) * 100) : null;
  const fresh = Date.now() - run.seenAt < 25000;
  return (
    <div className="orc-backdrop" role="dialog" aria-modal="true" aria-label={`Order for ${run.store_name}`}>
      <div className="orc-card">
        <div className="orc-head">
          <span className={`orc-beat${fresh ? '' : ' is-stale'}`} title={fresh ? 'HO is working on it' : 'Waiting for HO to answer'} />
          <strong>Order being prepared · {run.store_name}</strong>
          <span className="orc-time">{run.started_at ? elapsed(run.started_at) : ''}</span>
        </div>
        <div className="orc-bar"><span style={{ width: `${pct ?? 5}%` }} /></div>
        <div className="orc-step">{total ? `Step ${step} of ${total}` : 'Working'}{pct != null ? ` · ${pct}%` : ''}</div>
        <div className="orc-msg">{run.message || 'Starting…'}</div>
        <p className="orc-note">The order opens here by itself when it is ready. Data sync from this PC waits until then.</p>
        <div className="orc-actions"><button type="button" onClick={onHide}>Hide (Esc)</button></div>
      </div>
    </div>
  );
}

/** The WhatsApp summary image of a finished order, waited for a little (HO
 * renders it right after the order). null while there is none. */
export function useOrderImage({ session, alert }) {
  const [url, setUrl] = useState(null);
  useEffect(() => {
    setUrl(null);
    if (!session || !alert?.store || !alert?.orderId) return undefined;
    let stopped = false;
    let made = null;
    (async () => {
      for (let i = 0; i < IMAGE_TRIES && !stopped; i += 1) {
        try {
          const blob = await api.legacyOrderNoticeImage(alert.store, alert.orderId, session);
          if (stopped) return;
          made = URL.createObjectURL(blob);
          setUrl(made);
          return;
        } catch { /* not rendered yet, or no group image for this order */ }
        await new Promise((r) => setTimeout(r, IMAGE_WAIT_MS));
      }
    })();
    return () => { stopped = true; if (made) URL.revokeObjectURL(made); };
  }, [session, alert?.store, alert?.orderId, alert?.nonce]);
  return url;
}

export function OrderImageCard({ alert, url, onClose }) {
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);
  return (
    <div className="orc-backdrop orc-backdrop--image" role="dialog" aria-modal="true" aria-label={`Order ${alert.orderNo || alert.orderId} for ${alert.store}`}>
      <div className="orc-image-card">
        <div className="orc-head">
          <strong>Order ready · {alert.store}{alert.orderNo ? ` #${alert.orderNo}` : ''}</strong>
          <span className="orc-time">Sent to the store's WhatsApp group</span>
          <button type="button" className="orc-close" onClick={onClose} aria-label="Close">Continue to order (Esc)</button>
        </div>
        <div className="orc-image-wrap"><img src={url} alt={`Order summary for ${alert.store}`} /></div>
      </div>
    </div>
  );
}
