// Procurement ⚙ > Screen: Windows resolution, app zoom and layout density for
// this PC. The largest resolution is always the recommended one (most rows on
// screen). A resolution change goes back by itself after 15 s unless the
// operator keeps it, like Windows' own Display settings, so a mode the monitor
// cannot show never leaves a black screen.
// Same component in desktop/nextech-mediq/src/modules/procurement-workspace/ScreenFitSettings.jsx.
import { useEffect, useRef, useState } from 'react';
import { readDensity, saveDensity, useCompactView } from './viewFit.js';

const ZOOMS = [['auto', 'Auto'], [1, '100%'], [0.9, '90%'], [0.8, '80%'], [0.75, '75%']];
const DENSITIES = [['auto', 'Auto'], ['compact', 'Compact'], ['normal', 'Comfortable']];
const KEEP_SECONDS = 15;

const resKey = (m) => (m ? `${m.width}x${m.height}` : '');
const resLabel = (m) => `${m.width} × ${m.height}`;

export default function ScreenFitSettings() {
  const desktop = typeof window !== 'undefined' ? window.nexoraDesktop : null;
  const canDisplay = Boolean(desktop?.display?.modes);
  const canZoom = Boolean(desktop?.view?.setZoom);
  const compact = useCompactView();

  const [info, setInfo] = useState(null);
  const [pick, setPick] = useState('');
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState('');
  const [pending, setPending] = useState(null); // { previous, left }
  const pendingRef = useRef(null);
  pendingRef.current = pending;
  const [zoom, setZoom] = useState(() => (canZoom ? desktop.view.getZoom() : null));
  const [density, setDensity] = useState(readDensity);
  // Auto zoom follows the window size; keep the "now NN%" label current.
  useEffect(() => {
    if (!canZoom) return undefined;
    const onResize = () => setZoom(desktop.view.getZoom());
    window.addEventListener('resize', onResize);
    return () => window.removeEventListener('resize', onResize);
  }, [canZoom]); // eslint-disable-line react-hooks/exhaustive-deps

  const load = () => {
    if (!canDisplay) return;
    desktop.display.modes().then((r) => {
      setInfo(r);
      setPick((cur) => cur || resKey(r?.current));
    }).catch((e) => setInfo({ supported: false, modes: [], error: e.message }));
  };
  useEffect(load, []); // eslint-disable-line react-hooks/exhaustive-deps

  const apply = async (key, { revert = false } = {}) => {
    const [w, h] = key.split('x').map(Number);
    setBusy(true);
    setMsg('');
    const previous = resKey(info?.current);
    const r = await desktop.display.setMode(w, h).catch((e) => ({ ok: false, error: e.message }));
    setBusy(false);
    if (!r?.ok) {
      setMsg(r?.error || 'Windows did not change the resolution.');
      return;
    }
    setPick(key);
    setPending(revert ? null : { previous, left: KEEP_SECONDS });
    setMsg(r.restart ? 'Windows will use it after a restart.' : '');
    load();
  };

  // Keep-or-revert countdown after a change.
  useEffect(() => {
    if (!pending) return undefined;
    if (pending.left <= 0) {
      apply(pending.previous, { revert: true }).then(() => setMsg('Not kept - went back to the previous resolution.'));
      setPending(null);
      return undefined;
    }
    const t = setTimeout(() => setPending((p) => (p ? { ...p, left: p.left - 1 } : p)), 1000);
    return () => clearTimeout(t);
  }, [pending]); // eslint-disable-line react-hooks/exhaustive-deps

  const current = resKey(info?.current);
  const recommended = resKey(info?.recommended);
  const scale = Math.round((info?.scaleFactor || window.devicePixelRatio / (zoom?.factor || 1) || 1) * 100);

  return (
    <div className="pw-settings-pane pw-screenfit">
      <span className="pw-section-label">Screen <small>(this PC)</small></span>
      {canDisplay && (
        <>
          <label className="ow-export-field">
            <span>Resolution</span>
            <select className="pw-select" value={pick} disabled={!info?.supported || busy || Boolean(pending)}
              onChange={(e) => setPick(e.target.value)} aria-label="Screen resolution">
              {!info && <option value="">Loading…</option>}
              {info && !info.supported && <option value="">Not available</option>}
              {(info?.modes || []).map((m) => {
                const k = resKey(m);
                const tags = [k === recommended ? 'Recommended' : '', k === current ? 'current' : ''].filter(Boolean).join(', ');
                return <option key={k} value={k}>{resLabel(m)}{tags ? ` (${tags})` : ''}</option>;
              })}
            </select>
          </label>
          {pending ? (
            <div className="pw-screenfit-keep" role="alert">
              <span>Keep this resolution? Going back in {pending.left} s.</span>
              <button type="button" className="ow-btn ow-btn-sm" onClick={() => setPending(null)}>Keep</button>
              <button type="button" className="ow-btn ow-btn-sm" onClick={() => { const prev = pending.previous; setPending(null); apply(prev, { revert: true }); }}>Go back</button>
            </div>
          ) : (
            <div className="pw-screenfit-row">
              <button type="button" className="ow-btn ow-btn-sm" disabled={busy || !pick || pick === current} onClick={() => apply(pick)}>
                {busy ? 'Changing…' : 'Apply'}
              </button>
              {recommended && current !== recommended && (
                <button type="button" className="ow-btn ow-btn-sm" disabled={busy} onClick={() => apply(recommended)}>
                  Use recommended {resLabel(info.recommended)}
                </button>
              )}
            </div>
          )}
          <span className="pw-settings-hint">
            {info?.error ? `Could not read the display modes: ${info.error}`
              : recommended && current === recommended ? 'On the recommended (largest) resolution.'
                : 'The largest resolution is recommended: it shows the most rows and panels.'}
            {scale > 100 ? ` Windows scale is ${scale}% - 100% gives more room (Windows Settings > Display).` : ''}
          </span>
          {msg && <span className="pw-settings-hint pw-screenfit-msg">{msg}</span>}
        </>
      )}
      {canZoom && (
        <>
          <span className="pw-section-label">App zoom <small>{zoom ? `(now ${Math.round(zoom.factor * 100)}%)` : ''}</small></span>
          <div className="ow-tabs" role="radiogroup" aria-label="App zoom">
            {ZOOMS.map(([key, label]) => (
              <button key={key} type="button" role="radio" aria-checked={zoom?.mode === key} className={zoom?.mode === key ? 'active' : ''}
                onClick={() => setZoom(desktop.view.setZoom(key))}>{label}</button>
            ))}
          </div>
          <span className="pw-settings-hint">Auto shrinks the app to fit a small screen. Lower = more rows, smaller text.</span>
        </>
      )}
      <span className="pw-section-label">Layout <small>(now {compact ? 'compact' : 'comfortable'})</small></span>
      <div className="ow-tabs" role="radiogroup" aria-label="Layout density">
        {DENSITIES.map(([key, label]) => (
          <button key={key} type="button" role="radio" aria-checked={density === key} className={density === key ? 'active' : ''}
            onClick={() => { setDensity(key); saveDensity(key); }}>{label}</button>
        ))}
      </div>
      <span className="pw-settings-hint">Compact: shorter headers, toolbars and rows. Auto turns it on for short screens.</span>
    </div>
  );
}
