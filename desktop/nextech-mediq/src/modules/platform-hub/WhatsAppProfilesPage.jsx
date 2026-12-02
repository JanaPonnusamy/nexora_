// WhatsApp profiles (owner request 2026-12-02): every store PC's and user's
// WhatsApp in the desktop apps, what each sent, and what happened to each
// order image. The Stock Client reports its profile + send log every minute
// (backend/modules/wa_clients); order images are queued per tenant
// (legacy_order/order_notice.py outbox). Super admin only. Signed in through
// the platform HO, every HO is read and each row names its HO.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { apiDelete, apiGet, apiPut } from '../../api/client.js';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { isPlatformSession, pinnedHo } from '../../services/hoRouting.js';
import './platformHub.css';
import './platformUsers.css';

const asArray = (v) => (Array.isArray(v) ? v : []);
const withHeaders = (headers) => (Object.keys(headers).length ? { headers } : {});
const SOURCES = { 'order-notice': 'Order image', 'day-summary': 'Day summary', '': 'Manual' };
const STATE_LABEL = { ready: 'Linked', qr: 'Needs QR scan', loading: 'Loading', starting: 'Starting', off: 'Off' };

function fmt(value) {
  if (!value) return '—';
  const d = new Date(value);
  return Number.isNaN(d.getTime()) ? value : d.toLocaleString('en-GB', { day: '2-digit', month: 'short', hour: 'numeric', minute: '2-digit', hour12: true });
}

function NoteDialog({ profile, onClose, onSaved }) {
  const [note, setNote] = useState(profile.note || '');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const save = async () => {
    setBusy(true); setError('');
    try { onSaved(await apiPut(`/api/wa-clients/profiles/${encodeURIComponent(profile.profile_key)}`, { note }, profile.opts)); } catch (err) { setError(err.message || 'Could not save'); setBusy(false); }
  };
  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label="Profile note">
      <div className="phub-dialog">
        <h3>Note — {profile.username || profile.machine_name}</h3>
        <label>Note (who owns this WhatsApp, which number, ...)<input value={note} onChange={(e) => setNote(e.target.value)} maxLength={300} /></label>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={save} disabled={busy}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      </div>
    </div>
  );
}

export function WhatsAppProfilesPage() {
  const { hos, tenants } = useAuth();
  const crossHo = isPlatformSession() && !pinnedHo() && asArray(hos).length > 0;
  // Where to read: one entry per HO (profiles, messages) and per tenant (order images).
  const targets = useMemo(() => {
    if (!crossHo) return { hos: [{ label: '', opts: {} }], tenants: [{ label: '', opts: {} }] };
    const self = new Set(asArray(hos).filter((h) => h.is_self).map((h) => String(h.ho_id)));
    const route = (ho) => (ho && !self.has(String(ho)) ? { 'X-Nexora-HO': String(ho) } : {});
    const hoIds = [...new Set(asArray(tenants).map((t) => String(t.ho_id || '')))];
    return {
      hos: hoIds.map((id) => ({ label: asArray(hos).find((h) => String(h.ho_id) === id)?.label || 'HO', opts: withHeaders(route(id)) })),
      tenants: asArray(tenants).map((t) => ({
        label: t.tenant_name, opts: withHeaders({ ...route(t.ho_id), 'X-Nexora-Tenant': String(t.tenant_id).toUpperCase() }),
      })),
    };
  }, [crossHo, hos, tenants]);

  const [tab, setTab] = useState('profiles');
  const [profiles, setProfiles] = useState([]);
  const [messages, setMessages] = useState([]);
  const [outbox, setOutbox] = useState([]);
  const [warnings, setWarnings] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [status, setStatus] = useState('');
  const [days, setDays] = useState(7);
  const [noteFor, setNoteFor] = useState(null);

  const readAll = useCallback(async (list, path) => {
    const warn = [];
    const rows = await Promise.all(list.map((t) => apiGet(path, t.opts)
      .then((r) => asArray(r).map((row) => ({ ...row, ho: t.label, opts: t.opts })))
      .catch((err) => { warn.push(`${t.label || 'HO'}: ${err.message}`); return []; })));
    return { rows: rows.flat(), warn };
  }, []);

  const load = useCallback(async () => {
    setLoading(true); setError('');
    try {
      const [p, m, o] = await Promise.all([
        readAll(targets.hos, '/api/wa-clients/profiles'),
        readAll(targets.hos, `/api/wa-clients/messages?days=${days}&limit=1000${status ? `&status=${status}` : ''}`),
        readAll(targets.tenants, `/api/legacy-order/order-notice/outbox?days=${days}`),
      ]);
      setProfiles(p.rows);
      setMessages(m.rows.sort((a, b) => String(b.sent_at).localeCompare(String(a.sent_at))));
      setOutbox(o.rows.sort((a, b) => String(b.created_at).localeCompare(String(a.created_at))));
      setWarnings([...new Set([...p.warn, ...m.warn, ...o.warn])]);
    } catch (err) {
      setError(err.message || 'Could not load WhatsApp profiles');
    } finally {
      setLoading(false);
    }
  }, [targets, days, status, readAll]);
  useEffect(() => { load(); }, [load]);

  const q = filter.trim().toLowerCase();
  const match = (...parts) => !q || parts.join(' ').toLowerCase().includes(q);
  const shownProfiles = profiles.filter((p) => match(p.username, p.machine_name, p.store_codes.join(' '), p.wa_account, p.note));
  const shownMessages = messages.filter((m) => match(m.username, m.machine_name, m.chat, m.store_codes.join(' '), m.source, m.error));
  const shownOutbox = outbox.filter((o) => match(o.store_name, o.sent_by, o.claimed_by, o.last_error, o.status)
    && (!status || (status === 'sent' ? o.status === 'SENT' : o.status !== 'SENT')));

  const patchProfile = async (p, body, confirmText) => {
    if (confirmText && !window.confirm(confirmText)) return;
    try {
      const res = await apiPut(`/api/wa-clients/profiles/${encodeURIComponent(p.profile_key)}`, body, p.opts);
      setProfiles((cur) => cur.map((x) => (x.profile_key === p.profile_key && x.ho === p.ho ? { ...x, ...res } : x)));
    } catch (err) { setError(err.message || 'Could not change the profile'); }
  };
  const forget = async (p) => {
    if (!window.confirm(`Forget ${p.username || p.machine_name}? Its messages stay in the log; it comes back if the app reports again.`)) return;
    try { await apiDelete(`/api/wa-clients/profiles/${encodeURIComponent(p.profile_key)}`, p.opts); load(); } catch (err) { setError(err.message || 'Could not remove'); }
  };

  const pendingImages = outbox.filter((o) => o.status === 'PENDING' || o.status === 'CLAIMED').length;
  return (
    <PageLayout title="WhatsApp profiles" description="Every store and user WhatsApp in the desktop apps, the messages they sent, and each order image. Super admin only." dense>
      <div className="phub-bar">
        <div className="pusr-chips" role="tablist">
          {[['profiles', `Profiles (${profiles.length})`], ['messages', `Messages (${messages.length})`], ['outbox', `Order images${pendingImages ? ` · ${pendingImages} waiting` : ''}`]].map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} className={`ntm-button ${tab === id ? 'ntm-button--primary' : 'ntm-button--secondary'}`} onClick={() => setTab(id)}>{label}</button>
          ))}
        </div>
        <input className="pusr-search" placeholder="Search store, user, PC, chat…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        {tab !== 'profiles' && (
          <>
            <select value={status} onChange={(e) => setStatus(e.target.value)} aria-label="Status">
              <option value="">All</option><option value="sent">Sent</option><option value="failed">Not sent</option>
            </select>
            <select value={days} onChange={(e) => setDays(Number(e.target.value))} aria-label="Days">
              {[1, 3, 7, 14, 30].map((d) => <option key={d} value={d}>{d === 1 ? 'Today' : `${d} days`}</option>)}
            </select>
          </>
        )}
        <span className="phub-spacer" />
        <button type="button" className="ntm-button ntm-button--secondary" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
      </div>
      {error && <div className="status-line error">{error}</div>}
      {warnings.map((w) => <div key={w} className="rta-warn">{w}</div>)}

      {tab === 'profiles' && (
        <div className="trp-tablewrap">
          <table className="trp-table">
            <thead><tr>
              {crossHo && <th className="trp-left">HO</th>}
              <th className="trp-left">Profile</th><th className="trp-left">PC</th><th className="trp-left">Stores</th>
              <th className="trp-left">WhatsApp</th><th className="trp-left">Number</th><th className="trp-left">Last seen</th>
              <th className="trp-center">Sent 24h</th><th className="trp-center">Failed 24h</th><th className="trp-left">Last sent</th>
              <th className="trp-center">Auto send</th><th className="trp-left">Note</th><th />
            </tr></thead>
            <tbody>
              {shownProfiles.map((p) => (
                <tr key={`${p.ho}|${p.profile_key}`}>
                  {crossHo && <td className="trp-left">{p.ho}</td>}
                  <td className="trp-left"><span className="phub-tag">{p.scope === 'USER' ? 'User' : 'Store PC'}</span> <b>{p.username || '—'}</b></td>
                  <td className="trp-left">{p.machine_name}<div className="status-line">{p.app_name} {p.app_version}</div></td>
                  <td className="trp-left">{p.store_codes.map((c) => <span key={c} className="phub-tag">{c}</span>)}</td>
                  <td className="trp-left">
                    {!p.online ? <span className="rta-warn">offline</span>
                      : p.wa_state === 'ready' ? <span className="phub-ok">{STATE_LABEL.ready}</span>
                        : <span className="rta-warn">{STATE_LABEL[p.wa_state] || p.wa_state || '—'}</span>}
                    {!p.wa_enabled && <div className="status-line">WhatsApp switched off in the app</div>}
                  </td>
                  <td className="trp-left">{p.wa_account || '—'}</td>
                  <td className="trp-left">{fmt(p.last_seen_at)}</td>
                  <td className="trp-center">{p.sent_24h}</td>
                  <td className="trp-center">{p.failed_24h ? <span className="rta-warn">{p.failed_24h}</span> : 0}</td>
                  <td className="trp-left">{fmt(p.last_sent_at)}</td>
                  <td className="trp-center">{p.sending_enabled ? <span className="phub-ok">on</span> : <span className="rta-warn">off</span>}</td>
                  <td className="trp-left">{p.note || '—'}</td>
                  <td className="pusr-actions">
                    <button type="button" className="ntm-button ntm-button--secondary"
                      onClick={() => patchProfile(p, { sending_enabled: !p.sending_enabled }, p.sending_enabled ? `Stop automatic sends (order image, day summary) from ${p.username || p.machine_name}?` : null)}>
                      {p.sending_enabled ? 'Stop auto send' : 'Allow auto send'}
                    </button>
                    <button type="button" className="ntm-button ntm-button--secondary" onClick={() => setNoteFor(p)}>Note</button>
                    <button type="button" className="ntm-button ntm-button--secondary" onClick={() => { setFilter(p.username || p.machine_name); setTab('messages'); }}>Messages</button>
                    <button type="button" className="ntm-button ntm-button--secondary" onClick={() => forget(p)}>Forget</button>
                  </td>
                </tr>
              ))}
              {!shownProfiles.length && <tr><td colSpan={crossHo ? 13 : 12} className="ow-empty">{loading ? 'Loading…' : 'No WhatsApp profiles reported yet. A Stock Client (0.1.83 or newer) reports within a minute of sign-in.'}</td></tr>}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'messages' && (
        <div className="trp-tablewrap">
          <table className="trp-table">
            <thead><tr>
              {crossHo && <th className="trp-left">HO</th>}
              <th className="trp-left">Time</th><th className="trp-left">From</th><th className="trp-left">Stores</th>
              <th className="trp-left">To</th><th className="trp-left">What</th><th className="trp-left">File / text</th><th className="trp-left">Result</th>
            </tr></thead>
            <tbody>
              {shownMessages.map((m) => (
                <tr key={`${m.ho}|${m.message_id}`}>
                  {crossHo && <td className="trp-left">{m.ho}</td>}
                  <td className="trp-left">{fmt(m.sent_at)}</td>
                  <td className="trp-left"><b>{m.username || 'Store PC'}</b><div className="status-line">{m.machine_name}</div></td>
                  <td className="trp-left">{m.store_codes.map((c) => <span key={c} className="phub-tag">{c}</span>)}</td>
                  <td className="trp-left">{m.chat || '—'}</td>
                  <td className="trp-left">{SOURCES[m.source || ''] || m.source}</td>
                  <td className="trp-left">{m.files || m.text || '—'}</td>
                  <td className="trp-left">{m.status === 'sent' ? <span className="phub-ok">sent</span> : <span className="rta-warn">failed{m.error ? `: ${m.error}` : ''}</span>}</td>
                </tr>
              ))}
              {!shownMessages.length && <tr><td colSpan={crossHo ? 8 : 7} className="ow-empty">{loading ? 'Loading…' : 'No messages in this period.'}</td></tr>}
            </tbody>
          </table>
        </div>
      )}

      {tab === 'outbox' && (
        <div className="trp-tablewrap">
          <table className="trp-table">
            <thead><tr>
              {crossHo && <th className="trp-left">Tenant</th>}
              <th className="trp-left">Order</th><th className="trp-left">Store</th><th className="trp-left">Group</th><th className="trp-left">Status</th>
              <th className="trp-left">Sent by</th><th className="trp-left">Sent at</th><th className="trp-center">Tries</th><th className="trp-left">Problem</th>
            </tr></thead>
            <tbody>
              {shownOutbox.map((o) => (
                <tr key={`${o.ho}|${o.store_name}|${o.order_id}`}>
                  {crossHo && <td className="trp-left">{o.ho}</td>}
                  <td className="trp-left">{o.order_id}<div className="status-line">{fmt(o.created_at)}</div></td>
                  <td className="trp-left"><b>{o.store_name}</b></td>
                  <td className="trp-left">{o.targets.map((t) => t.name).join(', ') || '—'}</td>
                  <td className="trp-left">
                    {o.status === 'SENT' ? <span className="phub-ok">sent</span>
                      : o.status === 'SKIPPED' ? <span className="status-line">replaced</span>
                        : <span className="rta-warn">{o.status === 'CLAIMED' ? `sending (${o.claimed_by})` : o.status.toLowerCase()}</span>}
                  </td>
                  <td className="trp-left">{o.sent_by ? `${o.sent_by}${o.sent_via === 'HO' ? ' (HO)' : ''}` : '—'}</td>
                  <td className="trp-left">{fmt(o.sent_at)}</td>
                  <td className="trp-center">{o.attempts}</td>
                  <td className="trp-left">{o.last_error || (o.status === 'PENDING' ? 'Waiting for a PM app with WhatsApp linked' : '—')}</td>
                </tr>
              ))}
              {!shownOutbox.length && <tr><td colSpan={crossHo ? 9 : 8} className="ow-empty">{loading ? 'Loading…' : 'No order images in this period.'}</td></tr>}
            </tbody>
          </table>
        </div>
      )}

      {noteFor && (
        <NoteDialog
          profile={noteFor}
          onClose={() => setNoteFor(null)}
          onSaved={(res) => {
            setProfiles((cur) => cur.map((x) => (x.profile_key === noteFor.profile_key && x.ho === noteFor.ho ? { ...x, ...res } : x)));
            setNoteFor(null);
          }}
        />
      )}
    </PageLayout>
  );
}
