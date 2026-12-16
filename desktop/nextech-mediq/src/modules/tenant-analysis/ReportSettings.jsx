// Report settings for Tenant Analysis: per report (section) its wording, rows in the
// PDF, period and rules, plus saved profiles (shared with the tenant or only mine).
// The fields come from the HO (/status section_fields), so a new engine option shows
// here without a MediQ change. Values left blank use the HO default shown as the hint.
import React, { useState } from 'react';

const BANDS = [['neg', 'Negative'], ['0-2', '0 - 2%'], ['2-5', '2 - 5%'], ['5-10', '5 - 10%']];

function isoDay(offset) {
  const d = new Date();
  d.setDate(d.getDate() + offset);
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function monthStart(back) {
  const d = new Date();
  d.setDate(1);
  d.setMonth(d.getMonth() - back);
  return d;
}

function iso(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

function ym(d) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}`;
}

const DATE_PRESETS = [
  ['Last 30 days', () => ({ from: isoDay(-29), to: isoDay(0) })],
  ['Last 90 days', () => ({ from: isoDay(-89), to: isoDay(0) })],
  ['This month', () => ({ from: iso(monthStart(0)), to: isoDay(0) })],
  ['Last month', () => {
    const s = monthStart(1);
    const e = new Date(s.getFullYear(), s.getMonth() + 1, 0);
    return { from: iso(s), to: iso(e) };
  }],
];

const MONTH_PRESETS = [
  ['Last 3 months', () => ({ from: ym(monthStart(3)), to: ym(monthStart(1)) })],
  ['Last 6 months', () => ({ from: ym(monthStart(6)), to: ym(monthStart(1)) })],
  ['This year', () => ({ from: `${new Date().getFullYear()}-01`, to: ym(monthStart(0)) })],
];

function hint(v) {
  if (v === null || v === undefined || v === '') return '';
  if (Array.isArray(v)) return v.join(', ');
  if (typeof v === 'object') return [v.from, v.to].filter(Boolean).join(' to ');
  return String(v);
}

function Field({ f, value, onChange }) {
  const v = value;
  if (f.kind === 'int' || f.kind === 'text') {
    return (
      <label className="ta-rs__field">{f.label}
        <input type={f.kind === 'int' ? 'number' : 'text'} min={f.kind === 'int' ? 0 : undefined} value={v ?? ''}
          placeholder={hint(f.default)} onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)} />
      </label>
    );
  }
  if (f.kind === 'month') {
    return (
      <label className="ta-rs__field">{f.label}
        <input type="month" value={v || ''} onChange={(e) => onChange(e.target.value || undefined)} />
      </label>
    );
  }
  if (f.kind === 'date_range' || f.kind === 'month_range') {
    const type = f.kind === 'date_range' ? 'date' : 'month';
    const presets = f.kind === 'date_range' ? DATE_PRESETS : MONTH_PRESETS;
    const cur = v || {};
    const set = (k, val) => {
      const next = { ...cur, [k]: val || undefined };
      onChange(next.from || next.to ? next : undefined);
    };
    return (
      <div className="ta-rs__field ta-rs__range">
        <span>{f.label}</span>
        <span className="ta-rs__inline">
          <input type={type} value={cur.from || ''} max={cur.to || undefined} onChange={(e) => set('from', e.target.value)} aria-label="From" />
          <span className="ms-note">to</span>
          <input type={type} value={cur.to || ''} min={cur.from || undefined} onChange={(e) => set('to', e.target.value)} aria-label="To" />
          {presets.map(([label, fn]) => (
            <button key={label} type="button" className="ms-chip" onClick={() => onChange(fn())}>{label}</button>
          ))}
          {cur.from || cur.to ? <button type="button" className="ms-chip" onClick={() => onChange(undefined)}>Clear</button> : null}
        </span>
      </div>
    );
  }
  if (f.kind === 'bands') {
    const cur = Array.isArray(v) ? v : (f.default || []);
    const flip = (key) => onChange(BANDS.map(([k]) => k).filter((k) => (k === key ? !cur.includes(k) : cur.includes(k))));
    return (
      <div className="ta-rs__field ta-rs__range">
        <span>{f.label}</span>
        <span className="ta-rs__inline">
          {BANDS.map(([key, label]) => (
            <label key={key} className="ta-check">
              <input type="checkbox" checked={cur.includes(key)} onChange={() => flip(key)} />
              <span>{label}</span>
            </label>
          ))}
          <button type="button" className="ms-chip" onClick={() => onChange(['neg', '0-2', '2-5'])}>Below 5%</button>
          <button type="button" className="ms-chip" onClick={() => onChange(['neg', '0-2', '2-5', '5-10'])}>Up to 10%</button>
        </span>
      </div>
    );
  }
  return null;
}

export function ReportSettings({ sectionList, chosen, fields, opts, setOpts, profiles, profileId, onPickProfile, onSave, onDelete, busy, message }) {
  const [saveAs, setSaveAs] = useState(null); // {name, scope, isDefault}
  const setOpt = (key, name, value) => setOpts((cur) => {
    const sec = { ...(cur[key] || {}) };
    if (value === undefined || value === '') delete sec[name]; else sec[name] = value;
    const next = { ...cur, [key]: sec };
    if (!Object.keys(sec).length) delete next[key];
    return next;
  });
  const current = profiles.find((p) => p.profile_id === profileId);
  const shown = sectionList.filter((s) => chosen.includes(s.key));

  return (
    <div className="ta-rs">
      <div className="ta-rs__bar">
        <span className="ta-hero__title">Report settings</span>
        <label className="ta-rs__field ta-rs__inline">Saved settings
          <select className="ms-select" value={profileId || ''} onChange={(e) => onPickProfile(e.target.value || null)}>
            <option value="">HO defaults</option>
            {profiles.map((p) => (
              <option key={p.profile_id} value={p.profile_id}>
                {p.name} · {p.scope === 'tenant' ? 'tenant' : 'only me'}{p.is_default ? ' · default' : ''}
              </option>
            ))}
          </select>
        </label>
        {current ? (
          <button type="button" className="ntm-button" disabled={busy}
            onClick={() => onSave({ name: current.name, scope: current.scope, isDefault: current.is_default, profileId: current.profile_id })}>
            Save
          </button>
        ) : null}
        <button type="button" className="ntm-button" disabled={busy}
          onClick={() => setSaveAs({ name: current ? `${current.name} copy` : '', scope: 'user', isDefault: false })}>Save as…</button>
        {current ? <button type="button" className="ntm-button" disabled={busy} onClick={() => onDelete(current)}>Delete</button> : null}
        <button type="button" className="ntm-button" onClick={() => setOpts({})}>Clear all</button>
        {message ? <span className="ms-note">{message}</span> : null}
      </div>
      {saveAs ? (
        <div className="ta-rs__saveas">
          <label className="ta-rs__field">Name
            <input value={saveAs.name} onChange={(e) => setSaveAs({ ...saveAs, name: e.target.value })} placeholder="e.g. Monthly MD review" />
          </label>
          <label className="ta-rs__field">For
            <select className="ms-select" value={saveAs.scope} onChange={(e) => setSaveAs({ ...saveAs, scope: e.target.value })}>
              <option value="user">Only me</option>
              <option value="tenant">Everyone on this tenant</option>
            </select>
          </label>
          <label className="ta-check">
            <input type="checkbox" checked={saveAs.isDefault} onChange={(e) => setSaveAs({ ...saveAs, isDefault: e.target.checked })} />
            <span>Load this when the page opens</span>
          </label>
          <button type="button" className="ntm-button ntm-button--primary" disabled={busy || !saveAs.name.trim()}
            onClick={() => { onSave(saveAs); setSaveAs(null); }}>Save</button>
          <button type="button" className="ntm-button" onClick={() => setSaveAs(null)}>Cancel</button>
        </div>
      ) : null}
      <div className="ms-note">
        Saved settings keep the ticked reports and every option below. Blank fields use the HO default (shown in grey). Title and intro replace the
        wording on the report's first page; its date or period is still added.
      </div>
      <div className="ta-rs__list">
        {shown.map((s) => {
          const o = opts[s.key] || {};
          return (
            <details key={s.key} className="ta-rs__sec" open={Object.keys(o).length > 0 || ['lowmargin', 'month', 'salesman'].includes(s.key)}>
              <summary>{s.label}{Object.keys(o).length ? <span className="ms-tag">customised</span> : null}</summary>
              <div className="ta-rs__grid">
                <label className="ta-rs__field ta-rs__wide">Title
                  <input value={o.title || ''} placeholder={`${s.label} (default title)`} onChange={(e) => setOpt(s.key, 'title', e.target.value || undefined)} />
                </label>
                <label className="ta-rs__field ta-rs__wide">Intro text
                  <textarea rows={2} value={o.intro || ''} placeholder="Default explanation" onChange={(e) => setOpt(s.key, 'intro', e.target.value || undefined)} />
                </label>
                {(fields[s.key] || []).map((f) => (
                  <Field key={f.name} f={f} value={o[f.name]} onChange={(val) => setOpt(s.key, f.name, val)} />
                ))}
              </div>
            </details>
          );
        })}
        {!shown.length ? <div className="ms-note">Tick a report above to set its options.</div> : null}
      </div>
    </div>
  );
}
