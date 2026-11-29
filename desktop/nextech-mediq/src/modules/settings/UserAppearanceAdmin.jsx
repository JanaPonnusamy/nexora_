import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { useTheme } from '../../themes/ThemeContext.jsx';
import { BACKDROPS, FONT_OPTIONS, WATERMARKS, normalizeSnapshot, themeForSnapshot } from '../../themes/themeLogic.js';
import { copyUserAppearance, listUserAppearances } from '../../services/appearanceService.js';

const labelOf = (list, id) => (list.find((x) => x.id === id) || {}).label || '—';

function displayName(row) {
  const full = String(row.full_name || '').trim();
  return full && full !== row.username ? `${full} (${row.username})` : row.username;
}

function savedWhen(row) {
  if (!row.updated_at) return '';
  const d = new Date(`${row.updated_at}Z`);
  return Number.isNaN(d.getTime()) ? row.updated_at : d.toLocaleString();
}

/**
 * Settings > User appearance (super admin): every user's saved look, view one
 * on your own screen, take it for yourself, or copy it onto other users.
 */
export function UserAppearanceAdmin() {
  const { user } = useAuth();
  const { viewing, viewSnapshot, applySnapshot } = useTheme();
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');
  const [search, setSearch] = useState('');
  const [sourceId, setSourceId] = useState('');
  const [targets, setTargets] = useState(() => new Set());
  const [confirmCopy, setConfirmCopy] = useState(false);
  const [busy, setBusy] = useState(false);
  const myId = String(user?.user_id || '').toLowerCase();

  const load = useCallback(() => {
    setLoading(true);
    setError('');
    listUserAppearances()
      .then((list) => setRows(Array.isArray(list) ? list : []))
      .catch((err) => setError(err?.message || 'Could not load users.'))
      .finally(() => setLoading(false));
  }, []);

  useEffect(() => { load(); }, [load]);
  // Leaving Settings while viewing someone's look goes back to your own.
  useEffect(() => () => viewSnapshot(null), [viewSnapshot]);

  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return rows.filter((r) => !q || `${r.username} ${r.full_name || ''}`.toLowerCase().includes(q));
  }, [rows, search]);

  const source = rows.find((r) => r.user_id === sourceId) || null;
  const sourceName = source ? displayName(source) : '';
  const targetIds = [...targets].filter((id) => id !== sourceId);

  const pickSource = (row) => {
    setSourceId(row.user_id);
    setConfirmCopy(false);
    setMessage('');
    if (viewing) viewSnapshot(null);
  };

  const toggleTarget = (id) => {
    setConfirmCopy(false);
    setTargets((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id); else next.add(id);
      return next;
    });
  };

  const viewSource = () => {
    if (!source?.settings) return;
    viewSnapshot(source.settings, sourceName);
    setMessage('');
  };

  const useForMe = () => {
    if (!source?.settings) return;
    applySnapshot(source.settings);
    setMessage(`Your look is now ${sourceName}'s. It is saved to your login.`);
  };

  const copy = () => {
    if (!source?.settings || !targetIds.length) return;
    setBusy(true);
    setError('');
    copyUserAppearance(source.user_id, targetIds)
      .then((res) => {
        if (targetIds.some((id) => id.toLowerCase() === myId)) applySnapshot(source.settings);
        setMessage(`Copied ${sourceName}'s look to ${res?.copied ?? targetIds.length} user(s). They get it at their next sign-in.`);
        setTargets(new Set());
        setConfirmCopy(false);
        load();
      })
      .catch((err) => setError(err?.message || 'Copy failed.'))
      .finally(() => setBusy(false));
  };

  return (
    <section className="ntm-user-looks" aria-labelledby="ntm-user-looks-title">
      <h2 className="ntm-section-title" id="ntm-user-looks-title">User appearance</h2>

      {viewing && (
        <div className="ntm-user-looks__viewing" role="status">
          <span>Showing <b>{viewing}</b>&apos;s look on your screen. Nothing is saved.</span>
          <button type="button" className="ntm-button ntm-button--primary" onClick={() => viewSnapshot(null)}>Back to my look</button>
          <button type="button" className="ntm-button" onClick={useForMe}>Use this look for me</button>
        </div>
      )}

      <div className="ntm-card ntm-user-looks__card">
        <p className="ntm-form__hint">
          Each user&apos;s theme, background, font and watermark are saved to their login and load when they sign in on any PC.
          Click a user to pick their look, then view it, take it for yourself, or tick other users and copy it to them.
        </p>
        <div className="ntm-user-looks__bar">
          <input
            type="search"
            className="ntm-user-looks__search"
            placeholder="Search users"
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            aria-label="Search users"
          />
          <button type="button" className="ntm-button" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
          {targets.size > 0 && (
            <button type="button" className="ntm-button" onClick={() => { setTargets(new Set()); setConfirmCopy(false); }}>
              Clear ticks ({targets.size})
            </button>
          )}
        </div>

        <div className="ntm-user-looks__scroll">
          <table className="ntm-user-looks__table">
            <thead>
              <tr>
                <th className="is-tick" title="Copy to">Copy to</th>
                <th>User</th>
                <th>Theme</th>
                <th>Background</th>
                <th>Font</th>
                <th>Watermark</th>
                <th>Saved</th>
              </tr>
            </thead>
            <tbody>
              {shown.map((row) => {
                const s = row.settings ? normalizeSnapshot(row.settings) : null;
                const t = s ? themeForSnapshot(s) : null;
                const isSource = row.user_id === sourceId;
                return (
                  <tr
                    key={row.user_id}
                    className={`${isSource ? 'is-source' : ''}${row.is_active ? '' : ' is-inactive'}`}
                    onClick={() => pickSource(row)}
                    aria-selected={isSource}
                  >
                    <td className="is-tick" onClick={(e) => e.stopPropagation()}>
                      <input
                        type="checkbox"
                        checked={targets.has(row.user_id)}
                        disabled={isSource}
                        onChange={() => toggleTarget(row.user_id)}
                        aria-label={`Copy to ${row.username}`}
                      />
                    </td>
                    <td>
                      <b>{displayName(row)}</b>
                      {row.user_id.toLowerCase() === myId && <span className="ntm-user-looks__tag">You</span>}
                      {!row.is_active && <span className="ntm-user-looks__tag">Inactive</span>}
                    </td>
                    {s ? (
                      <>
                        <td>
                          <span className="ntm-user-looks__theme">
                            <span className="ntm-theme-swatch__bar" aria-hidden="true">
                              <span style={{ background: t.bg }} />
                              <span style={{ background: t.surface || t.tableBg }} />
                              <span style={{ background: t.accent }} />
                              <span style={{ background: t.cyan }} />
                            </span>
                            {t.label}
                            {s.customThemes.length > 0 && <small> · {s.customThemes.length} own</small>}
                          </span>
                        </td>
                        <td>{labelOf(BACKDROPS, s.appearance.backdrop)}{s.appearance.depth ? ' · 3D' : ''}</td>
                        <td>{labelOf(FONT_OPTIONS, s.appearance.font)}</td>
                        <td>{s.appearance.watermark === 'none' ? 'None' : labelOf(WATERMARKS, s.appearance.watermark)}</td>
                        <td className="ntm-user-looks__when">{savedWhen(row)}</td>
                      </>
                    ) : (
                      <td colSpan={5} className="ntm-user-looks__none">Not saved yet — gets one at their next sign-in</td>
                    )}
                  </tr>
                );
              })}
              {!shown.length && (
                <tr><td colSpan={7} className="ntm-user-looks__none">{loading ? 'Loading…' : 'No users found.'}</td></tr>
              )}
            </tbody>
          </table>
        </div>

        <div className="ntm-user-looks__actions">
          {source ? (
            <>
              <span>Look of <b>{sourceName}</b></span>
              {source.settings ? (
                <>
                  <button type="button" className="ntm-button" onClick={viewSource}>View on my screen</button>
                  <button type="button" className="ntm-button" onClick={useForMe}>Use for me</button>
                  {confirmCopy ? (
                    <>
                      <button type="button" className="ntm-button ntm-button--primary" disabled={busy} onClick={copy}>
                        {busy ? 'Copying…' : `Yes, replace ${targetIds.length} user(s)' look`}
                      </button>
                      <button type="button" className="ntm-button" onClick={() => setConfirmCopy(false)}>Cancel</button>
                    </>
                  ) : (
                    <button
                      type="button"
                      className="ntm-button ntm-button--primary"
                      disabled={!targetIds.length}
                      onClick={() => setConfirmCopy(true)}
                      title={targetIds.length ? '' : 'Tick the users to copy to'}
                    >
                      Copy to {targetIds.length || ''} ticked user{targetIds.length === 1 ? '' : 's'}
                    </button>
                  )}
                </>
              ) : (
                <span className="ntm-form__hint">This user has no saved look to view or copy.</span>
              )}
            </>
          ) : (
            <span className="ntm-form__hint">Click a user to pick their look.</span>
          )}
          {message && <span className="ntm-user-looks__msg">{message}</span>}
          {error && <span className="ntm-user-looks__err">{error}</span>}
        </div>
      </div>
    </section>
  );
}
