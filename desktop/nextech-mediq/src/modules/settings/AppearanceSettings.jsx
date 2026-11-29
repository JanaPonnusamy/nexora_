import './appearance.css';
import React, { useEffect, useMemo, useState } from 'react';
import { useTheme } from '../../themes/ThemeContext.jsx';
import {
  THEME_IDS,
  themeById,
  specFromTheme,
  newCustomThemeId,
  contrastRatio,
  isHexColor,
  FONT_OPTIONS,
  WATERMARKS,
  WATERMARK_STRENGTHS,
  BACKDROPS,
  CUSTOM_THEME_LIMIT,
} from '../../themes/themeLogic.js';
import { GlassStatusBadge } from '../../ui/glass.jsx';
import wmPharmacy from '../../assets/ai/watermarks/watermark-pharmacy.webp';
import wmMolecular from '../../assets/ai/watermarks/watermark-molecular.webp';
import wmBotanical from '../../assets/ai/watermarks/watermark-botanical.webp';
import wmWaves from '../../assets/ai/watermarks/watermark-waves.webp';

const WM_ART = { pharmacy: wmPharmacy, molecular: wmMolecular, botanical: wmBotanical, waves: wmWaves };

// Thumbnails for the background picker, per light/dark mode.
const BD_ART = Object.fromEntries(
  Object.entries(import.meta.glob('../../assets/ai/backdrops/*.webp', { eager: true, import: 'default' }))
    .map(([path, url]) => [path.replace(/^.*backdrop-(.+).webp$/, '$1'), url])
);

const COLOR_FIELDS = [
  ['bg', 'Background', 'Window and page background'],
  ['surface', 'Panels & tables', 'Cards, grids and inputs'],
  ['accent', 'Main accent', 'Buttons, selection, links'],
  ['accent2', 'Second accent', 'Highlights, charts, watermark'],
  ['text', 'Text', 'Main text colour'],
];

function ThemeSwatch({ theme, active, onPick, children }) {
  return (
    <div className={`ntm-glass ntm-theme-swatch ntm-appear-swatch${active ? ' is-active' : ''}`}>
      <button type="button" className="ntm-appear-swatch__pick" onClick={onPick} aria-pressed={active}>
        <div className="ntm-theme-swatch__bar" aria-hidden="true">
          <span style={{ background: theme.bg }} />
          <span style={{ background: theme.surface || theme.tableBg }} />
          <span style={{ background: theme.accent }} />
          <span style={{ background: theme.cyan }} />
        </div>
        <strong>{theme.label}</strong>
        {active ? <GlassStatusBadge tone="info">Active</GlassStatusBadge> : <em>{theme.mode}</em>}
      </button>
      {children}
    </div>
  );
}

function contrastWarnings(spec) {
  if (!COLOR_FIELDS.every(([k]) => isHexColor(spec[k]))) return ['Every colour needs a 6-digit hex value like #1A2B3C.'];
  const out = [];
  if (contrastRatio(spec.text, spec.bg) < 4.5) out.push('Text is hard to read on the background — pick a lighter or darker text colour.');
  if (contrastRatio(spec.text, spec.surface) < 4.5) out.push('Text is hard to read on panels and tables.');
  if (contrastRatio(spec.accent, spec.surface) < 2) out.push('The main accent barely shows on panels — buttons and selection will be faint.');
  return out;
}

function ThemeMaker({ initial, onSave, onCancel, preview }) {
  const [spec, setSpec] = useState(initial);
  const [baseId, setBaseId] = useState('');
  const warnings = useMemo(() => contrastWarnings(spec), [spec]);
  const valid = COLOR_FIELDS.every(([k]) => isHexColor(spec[k])) && spec.label.trim();

  // Repaint the whole app as the colours change, so the person sees the
  // theme on real screens before saving. Restored on cancel/unmount.
  useEffect(() => {
    if (COLOR_FIELDS.every(([k]) => isHexColor(spec[k]))) preview(spec);
  }, [spec, preview]);
  useEffect(() => () => preview(null), [preview]);

  const set = (patch) => setSpec((s) => ({ ...s, ...patch }));
  const startFrom = (id) => {
    setBaseId(id);
    if (id) set(specFromTheme(themeById(id)));
  };

  return (
    <div className="ntm-card ntm-theme-maker">
      <div className="ntm-theme-maker__head">
        <h3>{initial.id ? 'Edit theme' : 'Create a theme'}</h3>
        <span className="ntm-form__hint">The whole app shows your colours while you edit.</span>
      </div>
      <div className="ntm-theme-maker__row">
        <div className="ntm-field">
          <label htmlFor="ntm-tm-name">Theme name</label>
          <input id="ntm-tm-name" type="text" maxLength={40} value={spec.label} onChange={(e) => set({ label: e.target.value })} placeholder="e.g. Store Night" />
        </div>
        <div className="ntm-field">
          <label htmlFor="ntm-tm-base">Start from</label>
          <select id="ntm-tm-base" value={baseId} onChange={(e) => startFrom(e.target.value)}>
            <option value="">Keep current colours</option>
            {THEME_IDS.map((id) => <option key={id} value={id}>{themeById(id).label}</option>)}
          </select>
        </div>
        <div className="ntm-field">
          <span className="ntm-field__label">Style</span>
          <div className="ntm-seg" role="radiogroup" aria-label="Light or dark">
            {['dark', 'light'].map((m) => (
              <button key={m} type="button" role="radio" aria-checked={spec.mode === m} className={spec.mode === m ? 'is-on' : ''} onClick={() => set({ mode: m })}>
                {m === 'dark' ? 'Dark' : 'Light'}
              </button>
            ))}
          </div>
        </div>
      </div>
      <div className="ntm-theme-maker__colors">
        {COLOR_FIELDS.map(([key, label, hint]) => (
          <label key={key} className="ntm-color-field">
            <input type="color" value={isHexColor(spec[key]) ? spec[key] : '#000000'} onChange={(e) => set({ [key]: e.target.value.toUpperCase() })} aria-label={label} />
            <span>
              <b>{label}</b>
              <small>{hint}</small>
              <input
                type="text"
                className="ntm-color-field__hex"
                value={spec[key]}
                maxLength={7}
                spellCheck={false}
                onChange={(e) => set({ [key]: e.target.value.trim().toUpperCase() })}
                aria-label={`${label} hex value`}
              />
            </span>
          </label>
        ))}
      </div>
      {warnings.length > 0 && (
        <ul className="ntm-theme-maker__warn">
          {warnings.map((w) => <li key={w}>⚠ {w}</li>)}
        </ul>
      )}
      <div className="ntm-form__actions">
        <button type="button" className="ntm-button ntm-button--primary" disabled={!valid} onClick={() => onSave(spec)}>
          Save &amp; use theme
        </button>
        <button type="button" className="ntm-button" onClick={onCancel}>Cancel</button>
      </div>
    </div>
  );
}

export function AppearanceSettings() {
  const {
    preference, theme, setPreference, customThemes, saveCustomTheme, deleteCustomTheme,
    previewCustomTheme, appearance, setAppearance, effectiveTheme,
  } = useTheme();
  const [editing, setEditing] = useState(null);
  const [confirmDelete, setConfirmDelete] = useState(null);

  const startNew = () => setEditing({ ...specFromTheme(theme), id: '', label: `${theme.label} copy`.slice(0, 40) });
  const startEdit = (spec) => setEditing({ ...spec });
  const save = (spec) => {
    const ok = saveCustomTheme({ ...spec, id: spec.id || newCustomThemeId() });
    if (ok) setEditing(null);
  };

  return (
    <section className="ntm-appearance" aria-labelledby="ntm-appearance-title">
      <h2 className="ntm-section-title" id="ntm-appearance-title">
        Appearance <span className="ntm-form__hint">Saved to your login — loads on any PC you sign in to</span>
      </h2>
      <div className="ntm-appearance__cols">
        <div className="ntm-appearance__col">
          <h3 className="ntm-appearance__sub">Theme</h3>
          <div className="ntm-theme-grid">
            {THEME_IDS.map((id) => (
              <ThemeSwatch key={id} theme={themeById(id)} active={preference === id} onPick={() => setPreference(id)} />
            ))}
          </div>

          <h3 className="ntm-appearance__sub">
            Your themes <span className="ntm-form__hint">{customThemes.length}/{CUSTOM_THEME_LIMIT} · saved to your login</span>
          </h3>
          <div className="ntm-theme-grid">
            {customThemes.map((spec) => (
              <ThemeSwatch key={spec.id} theme={themeById(spec.id)} active={preference === spec.id} onPick={() => setPreference(spec.id)}>
                <div className="ntm-appear-swatch__tools">
                  {confirmDelete === spec.id ? (
                    <>
                      <button type="button" className="is-danger" onClick={() => { deleteCustomTheme(spec.id); setConfirmDelete(null); }}>Delete</button>
                      <button type="button" onClick={() => setConfirmDelete(null)}>Keep</button>
                    </>
                  ) : (
                    <>
                      <button type="button" onClick={() => startEdit(spec)}>Edit</button>
                      <button type="button" onClick={() => setConfirmDelete(spec.id)}>Remove</button>
                    </>
                  )}
                </div>
              </ThemeSwatch>
            ))}
            {customThemes.length < CUSTOM_THEME_LIMIT && !editing && (
              <button type="button" className="ntm-appear-new" onClick={startNew}>
                <span aria-hidden="true">＋</span>
                Create theme
                <small>Pick your own colours</small>
              </button>
            )}
          </div>
          {editing && (
            <ThemeMaker
              key={editing.id || 'new'}
              initial={editing}
              preview={previewCustomTheme}
              onSave={save}
              onCancel={() => setEditing(null)}
            />
          )}
        </div>

        <div className="ntm-appearance__col">
          <h3 className="ntm-appearance__sub">Background</h3>
          <div className="ntm-bd-grid" role="radiogroup" aria-label="Window background">
            {BACKDROPS.map((bd) => {
              const art = BD_ART[`${bd.id}-${effectiveTheme === 'light' ? 'light' : 'dark'}`];
              return (
                <button
                  key={bd.id}
                  type="button"
                  role="radio"
                  aria-checked={appearance.backdrop === bd.id}
                  className={`ntm-bd-option${appearance.backdrop === bd.id ? ' is-active' : ''}`}
                  onClick={() => setAppearance({ backdrop: bd.id })}
                >
                  <span className="ntm-bd-option__art" aria-hidden="true">
                    {art && <img src={art} alt="" loading="lazy" />}
                  </span>
                  <span className="ntm-bd-option__label">{bd.label}</span>
                </button>
              );
            })}
          </div>
          <label className="ntm-depth-toggle">
            <input type="checkbox" checked={appearance.depth} onChange={(e) => setAppearance({ depth: e.target.checked })} />
            <span className="ntm-depth-toggle__track" aria-hidden="true"><span /></span>
            <span>
              <b>3D effect</b>
              <small>Raised panels, lit edges, shadows on logos, icons, banner and buttons</small>
            </span>
          </label>

          <h3 className="ntm-appearance__sub">Font</h3>
          <div className="ntm-font-grid" role="radiogroup" aria-label="App font">
            {FONT_OPTIONS.map((f) => (
              <button
                key={f.id}
                type="button"
                role="radio"
                aria-checked={appearance.font === f.id}
                className={`ntm-font-option${appearance.font === f.id ? ' is-active' : ''}`}
                onClick={() => setAppearance({ font: f.id })}
              >
                <span className="ntm-font-option__name" style={{ fontFamily: f.stack }}>{f.label}</span>
                <span className="ntm-font-option__sample" style={{ fontFamily: f.stack }}>PARACETAMOL 650 · ₹1,234.50</span>
                <small>{f.note}</small>
              </button>
            ))}
          </div>

          <h3 className="ntm-appearance__sub">Screen watermark</h3>
          <div className="ntm-wm-grid" role="radiogroup" aria-label="Watermark design">
            {WATERMARKS.map((w) => (
              <button
                key={w.id}
                type="button"
                role="radio"
                aria-checked={appearance.watermark === w.id}
                className={`ntm-wm-option${appearance.watermark === w.id ? ' is-active' : ''}`}
                onClick={() => setAppearance({ watermark: w.id })}
              >
                <span
                  className={`ntm-wm-option__art${w.id === 'none' ? ' is-none' : ''}`}
                  style={WM_ART[w.id] ? {
                    WebkitMaskImage: `url(${WM_ART[w.id]})`,
                    maskImage: `url(${WM_ART[w.id]})`,
                    WebkitMaskSize: w.id === 'waves' ? 'cover' : '150px',
                    maskSize: w.id === 'waves' ? 'cover' : '150px',
                  } : undefined}
                  aria-hidden="true"
                />
                <span className="ntm-wm-option__label">{w.label}</span>
              </button>
            ))}
          </div>
          <div className="ntm-wm-strength">
            <span className="ntm-field__label">Strength</span>
            <div className="ntm-seg" role="radiogroup" aria-label="Watermark strength">
              {WATERMARK_STRENGTHS.map((s) => (
                <button
                  key={s.id}
                  type="button"
                  role="radio"
                  aria-checked={appearance.watermarkStrength === s.id}
                  disabled={appearance.watermark === 'none'}
                  className={appearance.watermarkStrength === s.id ? 'is-on' : ''}
                  onClick={() => setAppearance({ watermarkStrength: s.id })}
                >
                  {s.label}
                </button>
              ))}
            </div>
            <span className="ntm-form__hint">Coloured with the theme&apos;s accents, so it suits every theme.</span>
          </div>
        </div>
      </div>
    </section>
  );
}
