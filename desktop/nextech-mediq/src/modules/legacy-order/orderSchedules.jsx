// Order schedules: every automatic order mode on one screen.
//   Weekly plan  -- Mon..Sun grid of all modes; click a day to switch it.
//   Morning      -- per tenant (morning_order.py): store online + a bill from today.
//   Evening      -- clock (evening_order.py): second order of the day.
//   Saturday     -- clock window (saturday_order.py): the regular Saturday order.
// The grid and the tabs edit the same drafts; "Save all" writes every mode
// that changed. The host passes the API calls (legacyApi in LegacyOrderPage).
import React, { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { TenantCard, morningPayload, morningView } from './morningOrder.jsx';

// datetime.weekday() numbers, as the backend stores them.
const DAYS = [['Mon', 0], ['Tue', 1], ['Wed', 2], ['Thu', 3], ['Fri', 4], ['Sat', 5], ['Sun', 6]];
const EVENING_DEFAULT_DAYS = [0, 1, 2, 3, 4, 5];
const SATURDAY_DEFAULT_DAYS = [5];
const TABS = [['week', '🗓 Weekly plan'], ['morning', '🌅 Morning'], ['evening', '🌆 Evening'], ['saturday', '🛒 Saturday']];

const TRIGGER = {
  morning: 'Store comes online (heartbeat) and a sale bill from today is in; retried until the last start.',
  evening: 'Clock: every ticked store runs one after another from the start time, compared with its earlier order today.',
  saturday: 'Clock window: the regular order for the ticked stores, in the numbered order, between start and last start.',
};

function fmtWhen(value) {
  if (!value) return '—';
  const d = value instanceof Date ? value : new Date(value);
  if (Number.isNaN(d.getTime())) return '—';
  const time = d.toLocaleTimeString('en-GB', { hour: 'numeric', minute: '2-digit', hour12: true }).replace(/\b([ap])m\b/gi, (s) => s.toUpperCase());
  const today = new Date();
  const tomorrow = new Date();
  tomorrow.setDate(today.getDate() + 1);
  if (d.toDateString() === today.toDateString()) return `today ${time}`;
  if (d.toDateString() === tomorrow.toDateString()) return `tomorrow ${time}`;
  return `${d.toLocaleDateString('en-GB', { weekday: 'short', day: '2-digit', month: 'short' })} ${time}`;
}

// JS getDay() (Sun=0) -> datetime.weekday() (Mon=0)
const weekday = (date) => (date.getDay() + 6) % 7;

/** Next start of a daily window on the given weekdays (clock time, this PC). */
function nextWindow(enabled, days, runAt, until) {
  if (!enabled || !days?.size || !runAt) return null;
  const [h, m] = runAt.split(':').map(Number);
  const [uh, um] = (until || runAt).split(':').map(Number);
  const now = new Date();
  for (let i = 0; i < 8; i += 1) {
    const d = new Date(now);
    d.setDate(now.getDate() + i);
    if (!days.has(weekday(d))) continue; // eslint-disable-line no-continue
    const start = new Date(d);
    start.setHours(h, m, 0, 0);
    const end = new Date(d);
    end.setHours(uh, um, 0, 0);
    if (i > 0 || now < start) return start;
    if (now <= end) return now; // inside today's window
  }
  return null;
}

function eveningView(sch) {
  return {
    enabled: Boolean(sch?.enabled),
    run_at: sch?.run_at || '18:15',
    days: new Set(sch?.days || EVENING_DEFAULT_DAYS),
    stores: sch?.stores ? sch.stores.map((s) => String(s).toUpperCase()) : null, // null = every store
  };
}

function saturdayView(sch, available) {
  return {
    enabled: Boolean(sch?.enabled),
    run_at: sch?.run_at || '15:00',
    until: sch?.until || '16:00',
    days: new Set(sch?.days || SATURDAY_DEFAULT_DAYS),
    stores: (sch?.stores || available).map((s) => String(s).toUpperCase()), // ordered = run order
  };
}

function DayPicker({ days, onToggle, disabled }) {
  return (
    <div className="osd-days" role="group" aria-label="Days">
      {DAYS.map(([label, d]) => (
        <label key={d} className={`mao-chip${days.has(d) ? ' mao-chip--on' : ''}`}>
          <input type="checkbox" checked={days.has(d)} disabled={disabled} onChange={() => onToggle(d)} /> {label}
        </label>
      ))}
    </div>
  );
}

function LastRunLine({ run }) {
  if (!run) return <span className="lgo-muted">No run yet.</span>;
  const tone = { completed: 'lgo-ok', running: 'lgo-run', skipped: 'lgo-warn' };
  return (
    <span className="osd-lastrun">
      <span className="lgo-muted">Last run {fmtWhen(run.started_at)}{run.trigger === 'manual' ? ' (run now)' : ''}:</span>
      {(run.stores || []).map((e) => (
        <span key={e.store_name} className={`lgo-tag lgo-run-chip ${tone[e.status] || 'lgo-bad'}`} title={e.error || ''}>
          {e.store_name}{e.rows != null ? ` ${e.rows}` : ''}
        </span>
      ))}
    </span>
  );
}

// Ticked stores in run order, then the unticked ones (shared by Saturday).
function OrderedStores({ available, stores, onChange }) {
  const nameOf = (key) => available.find((s) => s.toUpperCase() === key) || key;
  const ticked = (s) => stores.includes(s.toUpperCase());
  const move = (i, delta) => {
    const next = [...stores];
    const to = i + delta;
    if (to < 0 || to >= next.length) return;
    [next[i], next[to]] = [next[to], next[i]];
    onChange(next);
  };
  const all = available.length > 0 && available.every(ticked);
  return (
    <div className="mao-stores">
      <label className="mao-chip mao-chip--all">
        <input type="checkbox" checked={all}
          onChange={(e) => onChange(e.target.checked ? [...stores, ...available.map((s) => s.toUpperCase()).filter((s) => !stores.includes(s))] : [])} />
        All stores
      </label>
      {stores.map((key, i) => (
        <span key={key} className="mao-chip mao-chip--on" title="Run order: the first store runs first">
          <b className="mao-order">{i + 1}</b>
          <label><input type="checkbox" checked onChange={() => onChange(stores.filter((s) => s !== key))} /> {nameOf(key)}</label>
          <button type="button" className="mao-move" disabled={i === 0} aria-label={`Run ${nameOf(key)} earlier`} onClick={() => move(i, -1)}>◀</button>
          <button type="button" className="mao-move" disabled={i === stores.length - 1} aria-label={`Run ${nameOf(key)} later`} onClick={() => move(i, 1)}>▶</button>
        </span>
      ))}
      {available.filter((s) => !ticked(s)).map((s) => (
        <label key={s} className="mao-chip">
          <input type="checkbox" checked={false} onChange={() => onChange([...stores, s.toUpperCase()])} /> {s}
        </label>
      ))}
    </div>
  );
}

export default function OrderSchedulesDialog({ api, eveningStores, saturdayStores, initialTab = 'week', onClose, onEveningSaved }) {
  const [tab, setTab] = useState(initialTab);
  const [evening, setEvening] = useState(null);
  const [saturday, setSaturday] = useState(null);
  const [morning, setMorning] = useState(null);
  const [eveningDraft, setEveningDraft] = useState(null);
  const [saturdayDraft, setSaturdayDraft] = useState(null);
  const [morningDrafts, setMorningDrafts] = useState({}); // tenant_key -> draft
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [note, setNote] = useState('');
  const dialogRef = useRef(null);

  const refresh = useCallback(() => Promise.all([
    api.eveningSchedule().then(setEvening).catch((err) => setError(err.message)),
    api.saturdaySchedule().then(setSaturday).catch((err) => setError(err.message)),
    api.morningSchedules().then(setMorning).catch((err) => setError(err.message)),
  ]), [api]);

  // Saved state keeps refreshing (live status); drafts are left alone.
  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 10000);
    return () => clearInterval(t);
  }, [refresh]);

  useEffect(() => {
    dialogRef.current?.focus();
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const ev = eveningDraft || eveningView(evening);
  const sat = saturdayDraft || saturdayView(saturday, saturdayStores);
  const tenants = useMemo(() => (morning?.schedules || []).filter((s) => !s.error), [morning]);
  const mView = (sch) => morningDrafts[sch.tenant_key] || morningView(sch);
  const setMorningDraft = (key) => (draft) => setMorningDrafts((cur) => {
    const next = { ...cur };
    if (draft) next[key] = draft; else delete next[key];
    return next;
  });

  const editEvening = (patch) => { setNote(''); setEveningDraft({ ...ev, ...patch }); };
  const editSaturday = (patch) => { setNote(''); setSaturdayDraft({ ...sat, ...patch }); };
  const editMorning = (sch, patch) => { setNote(''); setMorningDraft(sch.tenant_key)({ ...mView(sch), ...patch }); };
  const flip = (days, d) => { const next = new Set(days); if (next.has(d)) next.delete(d); else next.add(d); return next; };

  const dirty = [
    ...tenants.filter((s) => morningDrafts[s.tenant_key]).map((s) => `Morning · ${s.tenant_name || 'Default'}`),
    ...(eveningDraft ? ['Evening'] : []),
    ...(saturdayDraft ? ['Saturday'] : []),
  ];

  const saveAll = async () => {
    setBusy('save');
    setError('');
    try {
      for (const sch of tenants) {
        const draft = morningDrafts[sch.tenant_key];
        if (draft) {
          await api.saveMorningSchedule(sch.tenant_key, morningPayload(sch, draft)); // eslint-disable-line no-await-in-loop
          setMorningDraft(sch.tenant_key)(null);
        }
      }
      if (eveningDraft) {
        const saved = await api.saveEveningSchedule({
          enabled: ev.enabled, run_at: ev.run_at, days: [...ev.days].sort(),
          stores: ev.stores ? eveningStores.filter((s) => ev.stores.includes(s.toUpperCase())) : null,
        });
        setEvening(saved);
        setEveningDraft(null);
        onEveningSaved?.(saved);
      }
      if (saturdayDraft) {
        const nameOf = (key) => saturdayStores.find((s) => s.toUpperCase() === key) || key;
        setSaturday(await api.saveSaturdaySchedule({
          enabled: sat.enabled, run_at: sat.run_at, until: sat.until, days: [...sat.days].sort(),
          stores: sat.stores.map(nameOf),
        }));
        setSaturdayDraft(null);
      }
      setNote('Saved.');
      refresh();
    } catch (err) {
      setError(err.message || 'Could not save the schedules.');
    } finally {
      setBusy('');
    }
  };

  const discard = () => { setEveningDraft(null); setSaturdayDraft(null); setMorningDrafts({}); setNote(''); setError(''); };

  const runNow = async (mode) => {
    const names = mode === 'evening'
      ? (ev.stores ? eveningStores.filter((s) => ev.stores.includes(s.toUpperCase())) : eveningStores)
      : sat.stores;
    // eslint-disable-next-line no-alert
    if (!window.confirm(`Run the ${mode} order now for ${names.length} store${names.length === 1 ? '' : 's'}?\n\n${names.join(', ')}\n\nThis counts as today's ${mode} run.`)) return;
    setBusy(mode);
    setError('');
    try {
      if (mode === 'evening') await api.runEveningNow(); else await api.runSaturdayNow();
      setNote(`${mode === 'evening' ? 'Evening' : 'Saturday'} order started.`);
      refresh();
    } catch (err) {
      setError(err.message || `Could not start the ${mode} order.`);
    } finally {
      setBusy('');
    }
  };

  const onRetryMorning = async (key, store) => {
    try { await api.retryMorningStore(key, store); refresh(); } catch (err) { setError(err.message || 'Could not reset.'); }
  };

  // ----- Weekly plan rows: one per mode (morning per tenant) -----
  const rows = [
    ...tenants.map((sch) => {
      const v = mView(sch);
      return {
        key: `m-${sch.tenant_key}`, mode: 'morning', icon: '🌅', name: `Morning · ${sch.tenant_name || 'Default'}`,
        view: v, window: `${v.run_at}–${v.until}`, stores: v.stores.length,
        next: nextWindow(v.enabled, v.days, v.run_at, v.until),
        setEnabled: (on) => editMorning(sch, { enabled: on }),
        toggleDay: (d) => editMorning(sch, { days: flip(v.days, d) }),
      };
    }),
    {
      key: 'evening', mode: 'evening', icon: '🌆', name: 'Evening', view: ev, window: ev.run_at,
      stores: ev.stores ? ev.stores.length : eveningStores.length,
      next: eveningDraft ? nextWindow(ev.enabled, ev.days, ev.run_at) : (evening?.next_run ? new Date(evening.next_run) : null),
      setEnabled: (on) => editEvening({ enabled: on }),
      toggleDay: (d) => editEvening({ days: flip(ev.days, d) }),
    },
    {
      key: 'saturday', mode: 'saturday', icon: '🛒', name: 'Saturday regular', view: sat, window: `${sat.run_at}–${sat.until}`,
      stores: sat.stores.length,
      next: nextWindow(sat.enabled, sat.days, sat.run_at, sat.until),
      setEnabled: (on) => editSaturday({ enabled: on }),
      toggleDay: (d) => editSaturday({ days: flip(sat.days, d) }),
    },
  ];
  const todayIdx = weekday(new Date());

  return (
    <div className="lgo-modal-backdrop" onMouseDown={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <div className="lgo-modal osd-modal" role="dialog" aria-modal="true" aria-labelledby="osd-title" tabIndex={-1} ref={dialogRef}>
        <header className="lgo-modal-head">
          <h3 id="osd-title">🗓 Order schedules</h3>
          <button type="button" className="lgo-modal-x" aria-label="Close" onClick={onClose}>×</button>
        </header>

        <div className="osd-tabs" role="tablist" aria-label="Schedule">
          {TABS.map(([id, label]) => (
            <button key={id} type="button" role="tab" aria-selected={tab === id} className={`osd-tab${tab === id ? ' is-active' : ''}`} onClick={() => setTab(id)}>
              {label}
              {((id === 'evening' && eveningDraft) || (id === 'saturday' && saturdayDraft)
                || (id === 'morning' && tenants.some((s) => morningDrafts[s.tenant_key]))) && <span className="osd-dot" aria-label="unsaved" />}
            </button>
          ))}
        </div>

        <div className="osd-body">
          {tab === 'week' && (
            <>
              <p className="osd-hint">Click a day to switch that mode on or off for the day. Times are HO server time.</p>
              <div className="osd-weekwrap">
                <table className="lgo-table osd-week">
                  <thead>
                    <tr>
                      <th className="lgo-left">Mode</th>
                      <th>On</th>
                      <th>Time</th>
                      {DAYS.map(([label, d]) => <th key={d} className={d === todayIdx ? 'osd-today' : ''}>{label}</th>)}
                      <th>Stores</th>
                      <th className="lgo-left">Next run</th>
                    </tr>
                  </thead>
                  <tbody>
                    {rows.map((r) => (
                      <tr key={r.key} className={r.view.enabled ? '' : 'osd-off'}>
                        <td className="lgo-left">
                          <button type="button" className="osd-modelink" onClick={() => setTab(r.mode)} title={TRIGGER[r.mode]}>
                            {r.icon} <strong>{r.name}</strong>
                          </button>
                          <div className="osd-trigger">{TRIGGER[r.mode]}</div>
                        </td>
                        <td><input type="checkbox" aria-label={`${r.name} on`} checked={r.view.enabled} onChange={(e) => r.setEnabled(e.target.checked)} /></td>
                        <td className="osd-time">{r.window}</td>
                        {DAYS.map(([label, d]) => {
                          const on = r.view.days.has(d);
                          return (
                            <td key={d} className={d === todayIdx ? 'osd-today' : ''}>
                              <button type="button" className={`osd-cell${on ? ' is-on' : ''}`} aria-pressed={on}
                                aria-label={`${r.name} on ${label}`} onClick={() => r.toggleDay(d)}>
                                {on ? '✓' : '—'}
                              </button>
                            </td>
                          );
                        })}
                        <td>{r.stores}</td>
                        <td className="lgo-left">{r.view.enabled ? fmtWhen(r.next) : <span className="lgo-muted">off</span>}</td>
                      </tr>
                    ))}
                    {!morning && <tr><td colSpan={12} className="lgo-muted">Loading…</td></tr>}
                  </tbody>
                </table>
              </div>
              {(morning?.schedules || []).filter((s) => s.error).map((s) => (
                <div key={s.tenant_key} className="lgo-status lgo-bad">Morning · {s.tenant_name}: {s.error}</div>
              ))}
            </>
          )}

          {tab === 'morning' && (
            <div className="mao-body">
              {!morning ? <p className="lgo-muted">Loading…</p> : morning.schedules.map((sch) => (
                <TenantCard key={sch.tenant_key} sch={sch} running={morning.running}
                  draft={morningDrafts[sch.tenant_key] || null} setDraft={setMorningDraft(sch.tenant_key)}
                  onSave={async (key, payload) => { await api.saveMorningSchedule(key, payload); await refresh(); }}
                  onRetry={onRetryMorning} />
              ))}
            </div>
          )}

          {tab === 'evening' && (
            <section className={`mao-card${ev.enabled ? ' is-on' : ''}`}>
              <header className="mao-head">
                <h4>🌆 Evening order <small>second order of the day</small></h4>
                <label className="mao-switch">
                  <input type="checkbox" checked={ev.enabled} onChange={(e) => editEvening({ enabled: e.target.checked })} />
                  Run the evening order automatically
                </label>
              </header>
              <div className="mao-row">
                <label>Start at <input type="time" value={ev.run_at} onChange={(e) => editEvening({ run_at: e.target.value })} /></label>
                <span className="osd-next">Next run: <strong>{ev.enabled ? fmtWhen(rows.find((r) => r.mode === 'evening').next) : 'off'}</strong></span>
                <button type="button" className="ntm-button" disabled={Boolean(busy) || Boolean(eveningDraft) || evening?.running}
                  title={eveningDraft ? 'Save first' : evening?.running ? 'Already running' : ''} onClick={() => runNow('evening')}>
                  {busy === 'evening' ? 'Starting…' : evening?.running ? 'Running…' : 'Run evening order now'}
                </button>
              </div>
              <DayPicker days={ev.days} onToggle={(d) => editEvening({ days: flip(ev.days, d) })} />
              <div className="mao-stores">
                <label className="mao-chip mao-chip--all">
                  <input type="checkbox" checked={!ev.stores} onChange={(e) => editEvening({ stores: e.target.checked ? null : [] })} />
                  Every store (new stores included)
                </label>
                {eveningStores.map((s) => {
                  const on = !ev.stores || ev.stores.includes(s.toUpperCase());
                  return (
                    <label key={s} className={`mao-chip${on ? ' mao-chip--on' : ''}`}>
                      <input type="checkbox" checked={on}
                        onChange={() => {
                          const base = ev.stores || eveningStores.map((x) => x.toUpperCase());
                          editEvening({ stores: on ? base.filter((x) => x !== s.toUpperCase()) : [...base, s.toUpperCase()] });
                        }} /> {s}
                    </label>
                  );
                })}
              </div>
              <p className="mao-hint">{TRIGGER.evening} Order Process warnings are confirmed automatically. Per-store engine, source,
                Min/Max and compare mode come from ⚙ Settings. Saving after today&apos;s start time begins tomorrow.</p>
              <div className="osd-status"><LastRunLine run={evening?.last_run} /></div>
            </section>
          )}

          {tab === 'saturday' && (
            <section className={`mao-card${sat.enabled ? ' is-on' : ''}`}>
              <header className="mao-head">
                <h4>🛒 Saturday regular order <small>no compare · regular order</small></h4>
                <label className="mao-switch">
                  <input type="checkbox" checked={sat.enabled} onChange={(e) => editSaturday({ enabled: e.target.checked })} />
                  Run the Saturday order automatically
                </label>
              </header>
              <div className="mao-row">
                <label>From <input type="time" value={sat.run_at} onChange={(e) => editSaturday({ run_at: e.target.value })} /></label>
                <label>Last start <input type="time" value={sat.until} onChange={(e) => editSaturday({ until: e.target.value })} /></label>
                <span className="osd-next">Next run: <strong>{sat.enabled ? fmtWhen(rows.find((r) => r.mode === 'saturday').next) : 'off'}</strong></span>
                <button type="button" className="ntm-button" disabled={Boolean(busy) || Boolean(saturdayDraft) || saturday?.running}
                  title={saturdayDraft ? 'Save first' : saturday?.running ? 'Already running' : ''} onClick={() => runNow('saturday')}>
                  {busy === 'saturday' ? 'Starting…' : saturday?.running ? 'Running…' : 'Run Saturday order now'}
                </button>
              </div>
              <DayPicker days={sat.days} onToggle={(d) => editSaturday({ days: flip(sat.days, d) })} />
              <OrderedStores available={saturdayStores} stores={sat.stores} onChange={(stores) => editSaturday({ stores })} />
              <p className="mao-hint">{TRIGGER.saturday} Runs once per day, against HO&apos;s main order database. A store that cannot
                start (a job already running, branch unreachable) is marked skipped and the next one runs.</p>
              <div className="osd-status"><LastRunLine run={saturday?.last_run} /></div>
            </section>
          )}
        </div>

        <footer className="lgo-modal-foot">
          <span className={error ? 'lgo-bad lgo-foot-msg' : 'lgo-ok lgo-foot-msg'}>
            {error || note || (dirty.length ? `Unsaved: ${dirty.join(', ')}` : '')}
          </span>
          <button type="button" className="ntm-button" disabled={!dirty.length || Boolean(busy)} onClick={discard}>Discard</button>
          <button type="button" className="ntm-button" onClick={onClose}>Close</button>
          <button type="button" className="ntm-button ntm-button--primary" disabled={!dirty.length || Boolean(busy)} onClick={saveAll}>
            {busy === 'save' ? 'Saving…' : `Save all${dirty.length ? ` (${dirty.length})` : ''}`}
          </button>
        </footer>
      </div>
    </div>
  );
}
