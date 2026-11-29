// Tenants section of the Platform page (super admin): which HO serves each
// tenant, and that tenant's own database settings. MediQ routes a tenant's
// screens to its HO from these links; the DB settings feed the platform HO's
// direct-DB features (e.g. the Supplier Rate Engine).
// The DB password is write-only: the API reports only whether one is stored.
// Backend: modules/platform_hub/router.py (/api/platform-hub/tenants*).
import React, { useMemo, useState } from 'react';
import {
  saveTenantLink, deleteTenantLink, importTenants, testTenantDb, hoRemoteTenants,
  createTenantOnHo, getTenantOnHo, updateTenantOnHo,
} from '../../services/platformHubService.js';

const DB_FIELDS = ['db_server', 'db_database', 'db_auth_mode', 'db_username', 'legacy_db_name'];
const TITLES = { create: 'New tenant', register: 'Register tenant', edit: 'Edit tenant' };

function TestResult({ result }) {
  if (!result) return null;
  if (result.ok) {
    return (
      <div className="phub-ok">
        Connected to {result.server_name || 'server'} / {result.database} ({result.ms} ms, SQL {result.version})
      </div>
    );
  }
  return <div className="rta-warn">Could not connect: {result.detail || 'unknown error'}</div>;
}

// mode: 'create'   -- a brand-new tenant: created on its HO, then linked;
//       'register' -- a tenant this HO's own DB already holds: linked only;
//       'edit'     -- an existing link (optionally also renames it on its HO).
function TenantDialog({ initial, nodes, onClose, onSaved }) {
  const mode = initial.mode || 'edit';
  const [form, setForm] = useState({
    tenant_code: initial.tenant_code || '',
    tenant_abbreviation: initial.tenant_abbreviation || '',
    tenant_name: initial.tenant_name || '',
    ho_id: initial.ho_id || nodes.find((n) => n.is_self)?.ho_id || nodes[0]?.ho_id || '',
    db_server: initial.db_server || '',
    db_database: initial.db_database || '',
    db_auth_mode: initial.db_auth_mode || 'SQL',
    db_username: initial.db_username || '',
    legacy_db_name: initial.legacy_db_name || '',
    is_active: initial.is_active !== false,
    notes: initial.notes || '',
  });
  const [password, setPassword] = useState('');
  const [clearPassword, setClearPassword] = useState(false);
  const [busy, setBusy] = useState(false);
  const [testing, setTesting] = useState(false);
  const [test, setTest] = useState(null);
  const [error, setError] = useState('');
  const [syncHo, setSyncHo] = useState(true);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const windowsAuth = form.db_auth_mode === 'WINDOWS';

  // null = keep the stored password, '' = clear it, text = replace it.
  const passwordValue = () => {
    if (clearPassword) return '';
    return password ? password : null;
  };

  const runTest = async () => {
    setTesting(true); setTest(null);
    try {
      setTest(await testTenantDb({
        tenant_id: initial.has_password && !password ? initial.tenant_id : null,
        db_server: form.db_server, db_database: form.db_database, db_auth_mode: form.db_auth_mode,
        db_username: form.db_username || null, db_password: password || null,
      }));
    } catch (err) {
      setTest({ ok: false, detail: err.message || 'Test failed' });
    } finally {
      setTesting(false);
    }
  };

  const save = async () => {
    setBusy(true); setError('');
    try {
      const { tenant_abbreviation: abbreviation, ...linkFields } = form;
      const body = { ...linkFields, db_password: passwordValue() };
      DB_FIELDS.concat(['notes']).forEach((k) => { if (body[k] === '') body[k] = null; });
      body.db_auth_mode = form.db_auth_mode || 'SQL';
      let tenantId = initial.tenant_id;
      if (mode === 'create') {
        // dbo.tenants on the serving HO is the tenant's real home; the platform
        // link uses the id that HO assigns.
        const created = await createTenantOnHo(form.ho_id, {
          tenant_code: form.tenant_code.trim(),
          tenant_abbreviation: (abbreviation || form.tenant_code).trim(),
          tenant_name: form.tenant_name.trim(),
          db_name: form.db_database.trim() || 'NEXORA_PLATFORM',
          legacy_db_name: form.legacy_db_name.trim() || null,
        });
        tenantId = created.tenant_id;
      } else if (mode === 'edit' && syncHo) {
        const changed = form.tenant_name !== initial.tenant_name || form.tenant_code !== initial.tenant_code
          || (form.legacy_db_name || '') !== (initial.legacy_db_name || '');
        if (changed && form.ho_id === initial.ho_id) {
          const current = await getTenantOnHo(form.ho_id, tenantId);
          await updateTenantOnHo(form.ho_id, tenantId, {
            tenant_code: form.tenant_code.trim(),
            tenant_abbreviation: current.tenant_abbreviation || form.tenant_code.trim(),
            tenant_name: form.tenant_name.trim(),
            db_name: current.db_name || form.db_database || 'NEXORA_PLATFORM',
            legacy_db_name: form.legacy_db_name.trim() || null,
          });
        }
      }
      onSaved(await saveTenantLink(tenantId, body));
    } catch (err) {
      setError(err.message || 'Could not save the tenant');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label={TITLES[mode]}>
      <div className="phub-dialog phub-dialog--wide">
        <h3>{mode === 'edit' ? `Edit ${initial.tenant_name || 'tenant'}` : TITLES[mode]}</h3>
        {mode === 'create' && <div className="status-line">The tenant is created on the HO you pick, then registered here.</div>}
        <div className="phub-form-grid">
          <label>Tenant name<input value={form.tenant_name} onChange={set('tenant_name')} /></label>
          <label>Tenant code<input value={form.tenant_code} onChange={set('tenant_code')} placeholder="NATHAN" /></label>
          {mode === 'create' && <label>Abbreviation<input value={form.tenant_abbreviation} onChange={set('tenant_abbreviation')} placeholder="NMC" /></label>}
          <label className={mode === 'create' ? '' : 'phub-span2'}>Served by HO
            <select value={form.ho_id} onChange={set('ho_id')}>
              {nodes.map((n) => <option key={n.ho_id} value={n.ho_id}>{n.label}{n.is_self ? ' (platform HO)' : ''}{n.is_active ? '' : ' (inactive)'}</option>)}
            </select>
          </label>
        </div>
        <div className="phub-section-label">Tenant database</div>
        <div className="phub-form-grid">
          <label>SQL Server<input value={form.db_server} onChange={set('db_server')} placeholder="192.168.10.73 or HOST\SQLEXPRESS" /></label>
          <label>Database<input value={form.db_database} onChange={set('db_database')} placeholder="NEXORA_PLATFORM" /></label>
          <label>Authentication
            <select value={form.db_auth_mode} onChange={set('db_auth_mode')}>
              <option value="SQL">SQL login</option>
              <option value="WINDOWS">Windows (service account)</option>
            </select>
          </label>
          <label>Login<input value={form.db_username} onChange={set('db_username')} disabled={windowsAuth} placeholder="sa" /></label>
          <label>Password
            <input type="password" value={password} autoComplete="new-password" disabled={windowsAuth || clearPassword}
              onChange={(e) => setPassword(e.target.value)}
              placeholder={initial.has_password ? 'Stored (leave blank to keep)' : 'Not set'} />
          </label>
          <label>Legacy order DB<input value={form.legacy_db_name} onChange={set('legacy_db_name')} placeholder="OrderNMC / OrderSMS" /></label>
          {initial.has_password && (
            <label className="phub-check phub-span2">
              <input type="checkbox" checked={clearPassword} onChange={(e) => setClearPassword(e.target.checked)} /> Remove the stored password
            </label>
          )}
        </div>
        <div className="phub-test-row">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={runTest}
            disabled={testing || !form.db_server.trim() || !form.db_database.trim()}>{testing ? 'Testing…' : 'Test connection'}</button>
          <TestResult result={test} />
        </div>
        <label>Notes<input value={form.notes} onChange={set('notes')} /></label>
        {mode === 'edit' && (
          <label className="phub-check">
            <input type="checkbox" checked={syncHo} onChange={(e) => setSyncHo(e.target.checked)} />
            Also update the name, code and legacy DB on {nodes.find((n) => n.ho_id === initial.ho_id)?.label || 'its HO'}
          </label>
        )}
        <label className="phub-check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm((f) => ({ ...f, is_active: e.target.checked }))} /> Active (shown in the tenant switcher)</label>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={save}
            disabled={busy || !form.tenant_name.trim() || !form.tenant_code.trim() || !form.ho_id}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      </div>
    </div>
  );
}

function ImportDialog({ nodes, onClose, onDone }) {
  const remotes = nodes.filter((n) => n.is_active);
  const [hoId, setHoId] = useState(remotes.find((n) => !n.is_self)?.ho_id || remotes[0]?.ho_id || '');
  const [rows, setRows] = useState(null);
  const [picked, setPicked] = useState(new Set());
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const read = async () => {
    setBusy(true); setError(''); setRows(null); setPicked(new Set());
    try {
      const data = await hoRemoteTenants(hoId);
      setRows(data.tenants || []);
      setPicked(new Set((data.tenants || []).filter((t) => !t.linked_ho_id && t.is_active !== false).map((t) => t.tenant_id)));
    } catch (err) {
      setError(err.message || 'Could not read tenants from that HO');
    } finally {
      setBusy(false);
    }
  };

  const toggle = (id) => setPicked((prev) => {
    const next = new Set(prev);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });

  const run = async () => {
    setBusy(true); setError('');
    try {
      await importTenants(hoId, [...picked]);
      onDone();
    } catch (err) {
      setError(err.message || 'Import failed');
      setBusy(false);
    }
  };

  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label="Import tenants from an HO">
      <div className="phub-dialog phub-dialog--wide">
        <h3>Import tenants from an HO</h3>
        <div className="phub-test-row">
          <select value={hoId} onChange={(e) => { setHoId(e.target.value); setRows(null); }}>
            {remotes.map((n) => <option key={n.ho_id} value={n.ho_id}>{n.label}{n.is_self ? ' (platform HO)' : ''}</option>)}
          </select>
          <button type="button" className="ntm-button ntm-button--secondary" onClick={read} disabled={busy || !hoId}>{busy && !rows ? 'Reading…' : 'Read tenants'}</button>
        </div>
        {rows && (
          <div className="trp-tablewrap phub-import-list">
            <table className="trp-table">
              <thead><tr><th className="trp-center" aria-label="Pick" /><th className="trp-left">Tenant</th><th className="trp-left">Code</th><th className="trp-left">Database</th><th className="trp-left">Currently</th></tr></thead>
              <tbody>
                {rows.map((t) => (
                  <tr key={t.tenant_id}>
                    <td className="trp-center"><input type="checkbox" checked={picked.has(t.tenant_id)} onChange={() => toggle(t.tenant_id)} aria-label={`Import ${t.tenant_name}`} /></td>
                    <td className="trp-left">{t.tenant_name}{t.is_active === false ? <span className="rta-warn"> (inactive there)</span> : null}</td>
                    <td className="trp-left">{t.tenant_code}</td>
                    <td className="trp-left">{t.db_name || '—'}{t.legacy_db_name ? ` · ${t.legacy_db_name}` : ''}</td>
                    <td className="trp-left">{t.linked_ho_label ? `Linked to ${t.linked_ho_label}` : 'Not registered'}</td>
                  </tr>
                ))}
                {!rows.length && <tr><td colSpan={5} className="ow-empty">That HO has no tenants.</td></tr>}
              </tbody>
            </table>
          </div>
        )}
        <div className="status-line">Importing links the tenant to this HO. A tenant already linked elsewhere moves to this HO. DB login and password are kept; add them afterwards with Edit.</div>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={run} disabled={busy || !picked.size}>
            {busy && rows ? 'Importing…' : `Import ${picked.size || ''} tenant(s)`}
          </button>
        </div>
      </div>
    </div>
  );
}

export function TenantRegistry({ nodes, links, unlinkedLocal, onChanged }) {
  const [dialog, setDialog] = useState(null);
  const [importing, setImporting] = useState(false);
  const [filter, setFilter] = useState('');
  const [hoFilter, setHoFilter] = useState('');
  const [error, setError] = useState('');
  const selfNode = nodes.find((n) => n.is_self);

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return links.filter((l) => (!hoFilter || l.ho_id === hoFilter)
      && (!q || [l.tenant_name, l.tenant_code, l.ho_label, l.db_server, l.db_database].some((v) => String(v || '').toLowerCase().includes(q))));
  }, [links, filter, hoFilter]);

  const remove = async (link) => {
    if (!window.confirm(`Remove "${link.tenant_name}" from the platform? Its data stays on ${link.ho_label}; it just stops appearing in the tenant switcher.`)) return;
    setError('');
    try { await deleteTenantLink(link.tenant_id); onChanged(); } catch (err) { setError(err.message || 'Could not remove the tenant'); }
  };

  return (
    <section className="phub-tenants" aria-label="Tenants">
      <div className="phub-bar">
        <b>Tenants</b>
        <span className="status-line">{links.length} registered</span>
        <input className="hof-filter" placeholder="Filter tenants…" value={filter} onChange={(e) => setFilter(e.target.value)} aria-label="Filter tenants" />
        <select className="hof-filter" value={hoFilter} onChange={(e) => setHoFilter(e.target.value)} aria-label="Filter by HO">
          <option value="">All HOs</option>
          {nodes.map((n) => <option key={n.ho_id} value={n.ho_id}>{n.label}</option>)}
        </select>
        <span className="phub-spacer" />
        <button type="button" className="ntm-button ntm-button--secondary" onClick={() => setImporting(true)} disabled={!nodes.length}>Import from HO</button>
        <button type="button" className="ntm-button ntm-button--primary" disabled={!nodes.length}
          onClick={() => setDialog({ mode: 'create' })}>+ New tenant</button>
      </div>
      {!nodes.length && <div className="status-line">Add the platform HO and the other HOs first, then register their tenants.</div>}
      {error && <div className="status-line error">{error}</div>}
      {unlinkedLocal.length > 0 && selfNode && (
        <div className="phub-hint">
          {unlinkedLocal.length} tenant(s) in this HO's own database are not registered: they are listed under {selfNode.label} automatically.
          Register one to move it to another HO or to store its DB settings:
          {unlinkedLocal.map((t) => (
            <button key={t.tenant_id} type="button" className="phub-linkbtn"
              onClick={() => setDialog({ ...t, ho_id: selfNode.ho_id, db_database: t.db_name, mode: 'register' })}>
              {t.tenant_name || t.tenant_code}{t.is_active ? '' : ' (inactive)'}
            </button>
          ))}
        </div>
      )}
      <div className="trp-tablewrap">
        <table className="trp-table">
          <thead>
            <tr>
              <th className="trp-left">Tenant</th><th className="trp-left">Code</th><th className="trp-left">HO</th>
              <th className="trp-left">Database</th><th className="trp-left">Legacy DB</th><th className="trp-center">Password</th>
              <th className="trp-center">Active</th><th className="trp-left">Updated</th><th className="trp-left" aria-label="Actions" />
            </tr>
          </thead>
          <tbody>
            {rows.map((l) => (
              <tr key={l.tenant_id}>
                <td className="trp-left">{l.tenant_name}</td>
                <td className="trp-left">{l.tenant_code}</td>
                <td className="trp-left"><span className="hof-ho-badge">{l.ho_label}</span></td>
                <td className="trp-left">{l.db_server ? `${l.db_server} / ${l.db_database || '—'}` : <span className="phub-muted">not set</span>}</td>
                <td className="trp-left">{l.legacy_db_name || '—'}</td>
                <td className="trp-center">{l.db_auth_mode === 'WINDOWS' ? 'Windows' : l.has_password ? '✓' : '—'}</td>
                <td className="trp-center">{l.is_active ? '✓' : <span className="rta-warn">no</span>}</td>
                <td className="trp-left">{l.updated_by || '—'}</td>
                <td className="trp-left phub-row-actions">
                  <button type="button" className="ntm-button ntm-button--secondary" onClick={() => setDialog({ ...l, mode: 'edit' })}>Edit</button>
                  <button type="button" className="ntm-button ntm-button--secondary" onClick={() => remove(l)}>Remove</button>
                </td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={9} className="ow-empty">{links.length ? 'No tenants match.' : 'No tenants registered yet. Use “Import from HO”.'}</td></tr>}
          </tbody>
        </table>
      </div>
      {dialog && (
        <TenantDialog initial={dialog} nodes={nodes} onClose={() => setDialog(null)}
          onSaved={() => { setDialog(null); onChanged(); }} />
      )}
      {importing && <ImportDialog nodes={nodes} onClose={() => setImporting(false)} onDone={() => { setImporting(false); onChanged(); }} />}
    </section>
  );
}
