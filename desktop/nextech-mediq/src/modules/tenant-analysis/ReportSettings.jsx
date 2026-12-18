// Report settings for Tenant Analysis: per report (section) its period, what it shows, rows in the PDF (sample), PDF / Excel
// switches and wording, plus saved settings (shared with the tenant or only mine; one loads when the page opens).
// The fields come from the HO (/status section_fields), so a new engine option shows here without a MediQ change.
// A period is saved as a preset ("Last 31 days", resolved on the run date) or as fixed dates / months.
import React, { useMemo, useState } from 'react';

const BANDS = [['neg', 'Negative'], ['0-2', '0 – 2%'], ['2-5', '2 – 5%'], ['5-10', '5 – 10%']];
const MONTHS = ['Jan', 'Feb', 'Mar', 'Apr', 'May', 'Jun', 'Jul', 'Aug', 'Sep', 'Oct', 'Nov', 'Dec'];

const PRESET_LABELS = {
  today: 'Today', yesterday: 'Yesterday', last_7_days: 'Last 7 days', last_30_days: 'Last 30 days', last_31_days: 'Last 31 days',
  last_90_days: 'Last 90 days', this_month: 'This month', last_month: 'Last month', last_3_months: 'Last 3 months',
  last_6_months: 'Last 6 months', last_12_months: 'Last 12 months', this_year: 'This year', last_year: 'Last year',
  this_fy: 'This FY (Apr–)', last_fy: 'Last FY',
};
const DATE_QUICK = ['last_7_days', 'last_30_days', 'last_31_days', 'last_90_days', 'this_month', 'last_month', 'last_3_months', 'this_fy', 'last_fy'];
const MONTH_QUICK = ['last_3_months', 'last_6_months', 'last_12_months', 'this_year', 'last_year', 'this_fy', 'last_fy'];

// ---------------------------------------------------------------- dates (same rules as engine.preset_range)
const pad = (n) => String(n).padStart(2, '0');
const isoD = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
const ymOf = (d) => `${d.getFullYear()}-${pad(d.getMonth() + 1)}`;
const parseD = (s) => { const [y, m, d] = String(s).slice(0, 10).split('-').map(Number); return new Date(y, (m || 1) - 1, d || 1); };
const fmtD = (s) => { const d = parseD(s); return `${pad(d.getDate())}-${pad(d.getMonth() + 1)}-${d.getFullYear()}`; };
const fmtM = (ym) => { const [y, m] = String(ym).split('-').map(Number); return `${MONTHS[m - 1]} ${y}`; };
const monthsBetween = (a, b) => { const [y1, m1] = a.split('-').map(Number); const [y2, m2] = b.split('-').map(Number); return (y2 - y1) * 12 + (m2 - m1) + 1; };
const daysBetween = (a, b) => Math.round((parseD(b) - parseD(a)) / 86400000) + 1;
const lastDay = (ym) => { const [y, m] = ym.split('-').map(Number); return isoD(new Date(y, m, 0)); };

function presetRange(key, today = new Date()) {
  const t = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const back = (n) => { const d = new Date(t); d.setDate(d.getDate() - n); return d; };
  const mStart = (n) => new Date(t.getFullYear(), t.getMonth() - n, 1);
  const fy = t.getMonth() >= 3 ? t.getFullYear() : t.getFullYear() - 1;
  const days = { today: 1, last_7_days: 7, last_30_days: 30, last_31_days: 31, last_90_days: 90 };
  if (days[key]) return { from: isoD(back(days[key] - 1)), to: isoD(t) };
  if (key === 'yesterday') return { from: isoD(back(1)), to: isoD(back(1)) };
  if (key === 'this_month') return { from: isoD(mStart(0)), to: isoD(t) };
  const full = { last_month: 1, last_3_months: 3, last_6_months: 6, last_12_months: 12 };
  if (full[key]) return { from: isoD(mStart(full[key])), to: isoD(new Date(t.getFullYear(), t.getMonth(), 0)) };
  if (key === 'this_year') return { from: `${t.getFullYear()}-01-01`, to: isoD(t) };
  if (key === 'last_year') return { from: `${t.getFullYear() - 1}-01-01`, to: `${t.getFullYear() - 1}-12-31` };
  if (key === 'this_fy') return { from: `${fy}-04-01`, to: isoD(t) };
  if (key === 'last_fy') return { from: `${fy - 1}-04-01`, to: `${fy}-03-31` };
  return null;
}

// The value a field runs with: the chosen one, else the HO default.
const effective = (f, v) => (v === undefined || v === null || v === '' ? f.default : v);

function rangeSummary(f, v) {
  const val = effective(f, v);
  if (!val || typeof val !== 'object') return f.kind === 'month_range' ? 'Default months' : 'Default period';
  const isMonth = f.kind === 'month_range';
  let r = val.preset ? presetRange(val.preset) : val;
  if (!r || (!r.from && !r.to)) return 'Default period';
  if (isMonth) {
    const a = String(r.from || r.to).slice(0, 7); const b = String(r.to || r.from).slice(0, 7);
    const lab = val.preset ? `${PRESET_LABELS[val.preset] || val.preset}: ` : '';
    return `${lab}${fmtM(a)} → ${fmtM(b)} · ${monthsBetween(a, b)} month${monthsBetween(a, b) > 1 ? 's' : ''}`;
  }
  r = { from: r.from || r.to, to: r.to || r.from };
  const lab = val.preset ? `${PRESET_LABELS[val.preset] || val.preset}: ` : '';
  return `${lab}${fmtD(r.from)} → ${fmtD(r.to)} · ${daysBetween(r.from, r.to)} days`;
}

// ---------------------------------------------------------------- month grid (two years side by side)
function MonthGrid({ from, to, single, onPick }) {
  const now = new Date();
  const curYm = ymOf(now);
  const startYear = Number(String(to || from || curYm).slice(0, 4));
  const [year, setYear] = useState(startYear);
  const [anchor, setAnchor] = useState(null);
  const lo = from && to && from > to ? to : from;
  const hi = from && to && from > to ? from : to;
  const click = (ym) => {
    if (single) { onPick(ym); return; }
    if (!anchor) { setAnchor(ym); onPick({ from: ym, to: ym }); return; }
    onPick(anchor <= ym ? { from: anchor, to: ym } : { from: ym, to: anchor });
    setAnchor(null);
  };
  const yearBlock = (y) => (
    <div className="ta-mg__year" key={y}>
      <div className="ta-mg__ylabel">{y}</div>
      <div className="ta-mg__months">
        {MONTHS.map((m, i) => {
          const ym = `${y}-${pad(i + 1)}`;
          const future = ym > curYm;
          const inRange = lo && hi && ym >= lo && ym <= hi;
          const edge = ym === lo || ym === hi;
          return (
            <button key={ym} type="button" disabled={future}
              className={`ta-mg__m${inRange ? ' is-in' : ''}${edge ? ' is-edge' : ''}${anchor === ym ? ' is-anchor' : ''}`}
              onClick={() => click(ym)}>{m}</button>
          );
        })}
      </div>
    </div>
  );
  return (
    <div className="ta-mg">
      <button type="button" className="ta-mg__nav" onClick={() => setYear(year - 1)} aria-label="Earlier years">‹</button>
      {single ? yearBlock(year) : [yearBlock(year - 1), yearBlock(year)]}
      <button type="button" className="ta-mg__nav" onClick={() => setYear(year + 1)} disabled={year >= now.getFullYear()} aria-label="Later years">›</button>
      {!single ? <div className="ta-mg__hint">{anchor ? `From ${fmtM(anchor)} – now click the last month` : 'Click the first month, then the last month (any year)'}</div> : null}
    </div>
  );
}

// ---------------------------------------------------------------- period fields
function PeriodField({ f, value, onChange }) {
  const isMonth = f.kind === 'month_range';
  const val = effective(f, value);
  const startMode = val?.preset ? 'quick' : (isMonth ? 'months' : (val?.from ? 'dates' : 'quick'));
  const [mode, setMode] = useState(startMode);
  const quick = isMonth ? MONTH_QUICK : DATE_QUICK;
  const isDefault = value === undefined;
  const cur = val && !val.preset ? val : (val?.preset ? presetRange(val.preset) : {});
  const asMonths = { from: cur.from ? String(cur.from).slice(0, 7) : undefined, to: cur.to ? String(cur.to).slice(0, 7) : undefined };
  const today = isoD(new Date());
  return (
    <div className="ta-pf">
      <div className="ta-pf__head">
        <span className="ta-pf__label">{f.label}</span>
        <span className="ta-seg">
          <button type="button" className={mode === 'quick' ? 'is-on' : ''} onClick={() => setMode('quick')}>Quick</button>
          {!isMonth ? <button type="button" className={mode === 'dates' ? 'is-on' : ''} onClick={() => setMode('dates')}>Dates</button> : null}
          <button type="button" className={mode === 'months' ? 'is-on' : ''} onClick={() => setMode('months')}>{isMonth ? 'Pick months' : 'Whole months'}</button>
        </span>
        {!isDefault ? <button type="button" className="ta-link" onClick={() => onChange(undefined)}>Use default</button> : null}
      </div>
      {mode === 'quick' ? (
        <div className="ta-chips">
          {quick.map((k) => (
            <button key={k} type="button" className={`ta-chip${val?.preset === k ? ' is-on' : ''}`} onClick={() => onChange({ preset: k })}>
              {PRESET_LABELS[k]}{isDefault && val?.preset === k ? <small> default</small> : null}
            </button>
          ))}
        </div>
      ) : null}
      {mode === 'dates' ? (
        <div className="ta-pf__dates">
          <label>From <input type="date" value={cur.from || ''} max={cur.to || today}
            onChange={(e) => onChange({ from: e.target.value || undefined, to: cur.to || today })} /></label>
          <label>To <input type="date" value={cur.to || ''} min={cur.from || undefined} max={today}
            onChange={(e) => onChange({ from: cur.from || e.target.value, to: e.target.value || undefined })} /></label>
        </div>
      ) : null}
      {mode === 'months' ? (
        <MonthGrid from={asMonths.from} to={asMonths.to}
          onPick={(r) => onChange(isMonth ? r : { from: `${r.from}-01`, to: lastDay(r.to) > today ? today : lastDay(r.to) })} />
      ) : null}
      <div className={`ta-pf__sum${isDefault ? ' is-default' : ''}`}>{rangeSummary(f, value)}{isDefault ? (f.fromCommon ? ' (from All reports)' : ' (default)') : ''}</div>
    </div>
  );
}

function MonthField({ f, value, onChange }) {
  return (
    <div className="ta-pf">
      <div className="ta-pf__head">
        <span className="ta-pf__label">{f.label}</span>
        <span className="ta-pf__sum">{value ? fmtM(value) : (f.name === 'month_a' ? 'Default: last full month' : 'Default: the month before')}</span>
        {value ? <button type="button" className="ta-link" onClick={() => onChange(undefined)}>Use default</button> : null}
      </div>
      <MonthGrid single from={value} to={value} onPick={(ym) => onChange(ym)} />
    </div>
  );
}

function StoresField({ f, value, onChange, storeList }) {
  const cur = Array.isArray(value) ? value : null;
  const inherited = !cur && Array.isArray(f.default) ? f.default : null;
  const shown = cur || inherited;
  const flip = (code) => {
    const base = shown || [];
    const next = base.includes(code) ? base.filter((x) => x !== code) : [...base, code];
    onChange(next.length && next.length < storeList.length ? storeList.map((s) => s.store_code).filter((c) => next.includes(c)) : undefined);
  };
  return (
    <div className="ta-pf">
      <div className="ta-pf__head">
        <span className="ta-pf__label">{f.label}</span>
        <span className={`ta-pf__sum${cur ? '' : ' is-default'}`}>
          {shown ? `${shown.length} of ${storeList.length} stores` : 'All stores'}{!cur ? (inherited ? ' (from All reports)' : ' (default)') : ''}
        </span>
        {cur ? <button type="button" className="ta-link" onClick={() => onChange(undefined)}>Use default</button> : null}
      </div>
      <div className="ta-chips">
        <button type="button" className={`ta-chip${!shown ? ' is-on' : ''}`} onClick={() => onChange(f.fromCommon ? storeList.map((s) => s.store_code) : undefined)}>All stores</button>
        <span className="ta-chips__sep" />
        {storeList.map((s) => (
          <button key={s.store_code} type="button" title={s.store_name} className={`ta-chip${shown && shown.includes(s.store_code) ? ' is-on' : ''}`}
            onClick={() => flip(s.store_code)}>{s.store_code}</button>
        ))}
      </div>
    </div>
  );
}

function Field({ f, value, onChange, disabled, storeList = [] }) {
  const v = value;
  if (f.kind === 'stores') return <StoresField f={f} value={v} onChange={onChange} storeList={storeList} />;
  if (f.kind === 'date_range' || f.kind === 'month_range') return <PeriodField f={f} value={v} onChange={onChange} />;
  if (f.kind === 'month') return <MonthField f={f} value={v} onChange={onChange} />;
  if (f.kind === 'bool') {
    const on = effective(f, v) !== false;
    return (
      <label className="ta-switch">
        <input type="checkbox" checked={on} onChange={(e) => onChange(e.target.checked === Boolean(f.default) ? undefined : e.target.checked)} />
        <span className="ta-switch__track" aria-hidden="true" />
        <span>{f.label}</span>
      </label>
    );
  }
  if (f.kind === 'int' || f.kind === 'text') {
    return (
      <label className={`ta-num${disabled ? ' is-off' : ''}`}>
        <span>{f.label}</span>
        <input type={f.kind === 'int' ? 'number' : 'text'} min={f.kind === 'int' ? 0 : undefined} value={v ?? ''} disabled={disabled}
          placeholder={f.default === null || f.default === undefined ? '' : String(f.default)}
          onChange={(e) => onChange(e.target.value === '' ? undefined : e.target.value)} />
      </label>
    );
  }
  if (f.kind === 'bands') {
    const cur = Array.isArray(v) ? v : (f.default || []);
    const flip = (key) => onChange(BANDS.map(([k]) => k).filter((k) => (k === key ? !cur.includes(k) : cur.includes(k))));
    return (
      <div className="ta-pf">
        <div className="ta-pf__head"><span className="ta-pf__label">{f.label}</span></div>
        <div className="ta-chips">
          {BANDS.map(([key, label]) => (
            <button key={key} type="button" className={`ta-chip${cur.includes(key) ? ' is-on' : ''}`} onClick={() => flip(key)}>{label}</button>
          ))}
          <span className="ta-chips__sep" />
          <button type="button" className="ta-chip" onClick={() => onChange(['neg', '0-2', '2-5'])}>Below 5%</button>
          <button type="button" className="ta-chip" onClick={() => onChange(['neg', '0-2', '2-5', '5-10'])}>Up to 10%</button>
          <button type="button" className="ta-chip" onClick={() => onChange(['neg'])}>Negative only</button>
        </div>
      </div>
    );
  }
  return null;
}

// One report's editor: fields in groups (a group's first yes/no switches the rest), outputs, wording.
function SectionEditor({ s, fields, o, setOpt, resetSection, common, storeList }) {
  const groups = [];
  const isCommon = s.key === 'common';
  fields.map((f) => (!isCommon && ['period', 'stores'].includes(f.name) && common?.[f.name] !== undefined
    ? { ...f, default: common[f.name], fromCommon: true } : f)).forEach((f) => {
    const g = f.group || (['date_range', 'month_range', 'month'].includes(f.kind) ? 'Period' : f.kind === 'stores' ? 'Stores' : 'Rows and rules');
    let grp = groups.find((x) => x.name === g);
    if (!grp) { grp = { name: g, fields: [] }; groups.push(grp); }
    grp.fields.push(f);
  });
  const rank = (n) => (n === 'Period' ? 0 : n === 'Stores' ? 1 : 2);
  groups.sort((a, b) => rank(a.name) - rank(b.name));
  const outOn = (k) => o[k] !== false;
  return (
    <div className="ta-ed">
      <div className="ta-ed__head">
        <div>
          <div className="ta-ed__title">{s.label}</div>
          <div className="ms-note">{isCommon
            ? 'One period and one store choice for every report. A report uses its own period or stores only when you set them there.'
            : 'Blank values use All reports, then the HO default. Periods saved as Quick choices move with the date.'}</div>
        </div>
        {!isCommon ? <div className="ta-ed__out">
          <span className="ms-note">Include in</span>
          {[['in_pdf', 'PDF'], ['in_xlsx', 'Excel']].map(([k, lab]) => (
            <label key={k} className={`ta-chip ta-chip--check${outOn(k) ? ' is-on' : ''}`}>
              <input type="checkbox" checked={outOn(k)} onChange={(e) => setOpt(s.key, k, e.target.checked ? undefined : false)} />{lab}
            </label>
          ))}
          {Object.keys(o).length ? <button type="button" className="ta-link" onClick={() => resetSection(s.key)}>Reset this report</button> : null}
        </div> : null}
      </div>
      {groups.map((g) => {
        const lead = g.fields[0]?.kind === 'bool' && g.name !== 'Rows and rules' ? g.fields[0] : null;
        const on = lead ? effective(lead, o[lead.name]) !== false : true;
        return (
          <fieldset key={g.name} className={`ta-grp${on ? '' : ' is-off'}`}>
            <legend>{g.name}</legend>
            {lead ? <Field f={lead} value={o[lead.name]} onChange={(val) => setOpt(s.key, lead.name, val)} /> : null}
            <div className="ta-grp__body">
              {g.fields.filter((f) => f !== lead).map((f) => (
                <div key={f.name} className={['date_range', 'month_range', 'month', 'bands', 'stores'].includes(f.kind) ? 'ta-grp__wide' : ''}>
                  <Field f={f} value={o[f.name]} disabled={!on} storeList={storeList} onChange={(val) => setOpt(s.key, f.name, val)} />
                </div>
              ))}
            </div>
          </fieldset>
        );
      })}
      {!fields.length ? <div className="ms-note">This report has no period or rules to set; it uses the run date.</div> : null}
      {!isCommon ? <details className="ta-grp ta-grp--wording" open={Boolean(o.title || o.intro)}>
        <summary>Wording on the report {o.title || o.intro ? <span className="ms-tag">custom</span> : <span className="ms-note">(optional)</span>}</summary>
        <div className="ta-grp__body">
          <label className="ta-num ta-grp__wide"><span>Title (the date or period is added after it)</span>
            <input value={o.title || ''} placeholder={`${s.label} (default title)`} onChange={(e) => setOpt(s.key, 'title', e.target.value || undefined)} />
          </label>
          <label className="ta-num ta-grp__wide"><span>Intro text on the first page</span>
            <textarea rows={3} value={o.intro || ''} placeholder="Default explanation" onChange={(e) => setOpt(s.key, 'intro', e.target.value || undefined)} />
          </label>
        </div>
      </details> : null}
    </div>
  );
}

function navSummary(fields, o, common) {
  const per = fields.find((f) => f.kind === 'date_range' || f.kind === 'month_range');
  const parts = [];
  if (per) parts.push(rangeSummary(common?.period !== undefined ? { ...per, default: common.period } : per, o[per.name]).replace(/ · .*$/, ''));
  const st = o.stores || common?.stores;
  if (st) parts.push(`${st.length} stores`);
  const outs = [o.in_pdf === false ? null : 'PDF', o.in_xlsx === false ? null : 'Excel'].filter(Boolean);
  parts.push(outs.length ? outs.join(' + ') : 'not in PDF / Excel');
  return parts.join(' · ');
}

export function ReportSettings({ sectionList, chosen, fields, opts, setOpts, profiles, profileId, onPickProfile, onSave, onDelete, busy, message, storeList = [] }) {
  const [saveAs, setSaveAs] = useState(null); // {name, scope, isDefault}
  const [sel, setSel] = useState(null);
  const setOpt = (key, name, value) => setOpts((cur) => {
    const sec = { ...(cur[key] || {}) };
    if (value === undefined || value === '') delete sec[name]; else sec[name] = value;
    const next = { ...cur, [key]: sec };
    if (!Object.keys(sec).length) delete next[key];
    return next;
  });
  const resetSection = (key) => setOpts((cur) => { const n = { ...cur }; delete n[key]; return n; });
  const current = profiles.find((p) => p.profile_id === profileId);
  const commonSec = fields?.common ? [{ key: 'common', label: 'All reports – common period & stores' }] : [];
  const shown = [...commonSec, ...chosen.map((k) => sectionList.find((s) => s.key === k)).filter(Boolean)];
  const active = shown.find((s) => s.key === sel) || shown[0];
  const supported = Object.keys(fields || {}).length > 0;
  const ordered = useMemo(() => [...profiles.filter((p) => p.scope === 'tenant'), ...profiles.filter((p) => p.scope !== 'tenant')], [profiles]);
  const nameOf = (k) => (sectionList.find((x) => x.key === k) || { label: k }).label;

  if (!supported) {
    return (
      <div className="ta-rs">
        <div className="ta-rs__notice">
          <b>Report settings are not available on this head office yet.</b> It runs an older Tenant Analysis version, so runs use its
          built-in periods and rules. Update this HO (HO backend release) or switch MediQ to the HO that has the new version.
        </div>
      </div>
    );
  }

  return (
    <div className="ta-rs">
      <div className="ta-rs__bar">
        <span className="ta-rs__title">Saved settings</span>
        <span className="ms-note">Pick one to load its reports, order, periods and filters; change anything below and run, or save.</span>
      </div>
      <div className="ta-pc">
        <button type="button" className={`ta-pc__card${!profileId ? ' is-on' : ''}`} onClick={() => onPickProfile(null)}>
          <span className="ta-pc__name">HO defaults</span>
          <span className="ta-pc__sub">Nothing saved · the HO's own periods and rules</span>
        </button>
        {ordered.map((p) => (
          <button key={p.profile_id} type="button" className={`ta-pc__card${p.profile_id === profileId ? ' is-on' : ''}`} onClick={() => onPickProfile(p.profile_id)}>
            <span className="ta-pc__name">{p.name}{p.is_default ? <span className="ta-pc__star" title="Loads when the page opens">★ default</span> : null}</span>
            <span className="ta-pc__sub">{p.scope === 'tenant' ? 'Everyone on this tenant' : 'Only me'} · {(p.body?.sections || []).length} reports</span>
            <span className="ta-pc__list">{(p.body?.sections || []).slice(0, 6).map(nameOf).join(', ')}{(p.body?.sections || []).length > 6 ? ' …' : ''}</span>
          </button>
        ))}
      </div>
      <div className="ta-rs__bar">
        {current ? (
          <button type="button" className="ntm-button ntm-button--primary" disabled={busy}
            onClick={() => onSave({ name: current.name, scope: current.scope, isDefault: current.is_default, profileId: current.profile_id })}>
            Save changes
          </button>
        ) : null}
        <button type="button" className="ntm-button" disabled={busy}
          onClick={() => setSaveAs({ name: current ? `${current.name} copy` : '', scope: 'user', isDefault: false })}>Save as new…</button>
        {current && !current.is_default ? (
          <button type="button" className="ntm-button" disabled={busy}
            onClick={() => onSave({ name: current.name, scope: current.scope, isDefault: true, profileId: current.profile_id })}>Make default</button>
        ) : null}
        {current ? <button type="button" className="ntm-button" disabled={busy} onClick={() => onDelete(current)}>Delete</button> : null}
        <button type="button" className="ntm-button" onClick={() => setOpts({})}>Reset all to HO defaults</button>
        {message ? <span className="ta-rs__msg">{message}</span> : null}
      </div>
      {current ? (
        <div className="ms-note">
          “{current.name}” · {current.scope === 'tenant' ? 'shared with everyone on this tenant' : 'only you'}
          {current.is_default ? ' · loads when the page opens' : ''}{current.updated_by ? ` · last saved by ${current.updated_by}` : ''}. Changes apply to the next run; Save changes keeps them.
        </div>
      ) : null}
      {saveAs ? (
        <div className="ta-rs__saveas">
          <label className="ta-num"><span>Name</span>
            <input value={saveAs.name} onChange={(e) => setSaveAs({ ...saveAs, name: e.target.value })} placeholder="e.g. Monthly MD review" autoFocus />
          </label>
          <label className="ta-num"><span>Who can use it</span>
            <select className="ms-select" value={saveAs.scope} onChange={(e) => setSaveAs({ ...saveAs, scope: e.target.value })}>
              <option value="user">Only me</option>
              <option value="tenant">Everyone on this tenant</option>
            </select>
          </label>
          <label className="ta-switch">
            <input type="checkbox" checked={saveAs.isDefault} onChange={(e) => setSaveAs({ ...saveAs, isDefault: e.target.checked })} />
            <span className="ta-switch__track" aria-hidden="true" /><span>Load it when the page opens</span>
          </label>
          <button type="button" className="ntm-button ntm-button--primary" disabled={busy || !saveAs.name.trim()}
            onClick={() => { onSave(saveAs); setSaveAs(null); }}>Save</button>
          <button type="button" className="ntm-button" onClick={() => setSaveAs(null)}>Cancel</button>
        </div>
      ) : null}
      {shown.length ? (
        <div className="ta-rs__body">
          <nav className="ta-rs__nav" aria-label="Reports">
            {shown.map((s) => {
              const o = opts[s.key] || {};
              return (
                <button key={s.key} type="button" className={`ta-rs__item${active?.key === s.key ? ' is-on' : ''}`} onClick={() => setSel(s.key)}>
                  <span className="ta-rs__name">{s.label}{Object.keys(o).length ? <i className="ta-rs__dot" title="Changed from the HO default" /> : null}</span>
                  <span className="ta-rs__sub">{s.key === 'common' ? navSummary(fields.common || [], o) : navSummary(fields[s.key] || [], o, opts.common)}</span>
                </button>
              );
            })}
          </nav>
          {active ? (
            <SectionEditor key={active.key} s={active} fields={fields[active.key] || []} o={opts[active.key] || {}} setOpt={setOpt} resetSection={resetSection}
              common={opts.common} storeList={storeList} />
          ) : null}
        </div>
      ) : <div className="ms-note">Tick a report above to set its options.</div>}
    </div>
  );
}
