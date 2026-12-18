// Platform users -- create a store user once here and it is pushed to the HO that
// owns the tenant (users stay on that HO, so sign-in and devices are unchanged).
// Super admin only. Backend: modules/platform_hub/users.py -> modules/platform_users.
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import {
  platformDirectory, listPlatformUsers, platformUserRoles, savePlatformUser, setPlatformUserPassword, setPlatformUserActive,
} from '../../services/platformUsersService.js';
import './platformHub.css';
import './platformUsers.css';

const EMPTY = { username: '', first_name: '', last_name: '', tenant_id: '', password: '', is_active: true, assignments: [] };

function SecretBox({ title, secret, onClose }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try { await navigator.clipboard.writeText(secret.password); setCopied(true); } catch { /* clipboard blocked */ }
  };
  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label={title}>
      <div className="phub-dialog">
        <h3>{title}</h3>
        <div>User <b>{secret.username}</b></div>
        <div className="pusr-secret">{secret.password}</div>
        <div className="status-line">Shown once — it is not stored anywhere readable. Give it to the user now.</div>
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={copy}>{copied ? 'Copied' : 'Copy'}</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={onClose}>Done</button>
        </div>
      </div>
    </div>
  );
}

function UserDialog({ initial, tenants, stores, onClose, onSaved }) {
  const editing = Boolean(initial?.user_id);
  const [form, setForm] = useState(() => (editing ? {
    ...initial,
    assignments: (initial.assignments || []).filter((a) => a.is_active).map((a) => ({ store_id: a.store_id, role_name: a.role_name })),
    password: '',
  } : { ...EMPTY, tenant_id: tenants[0]?.tenant_id || '' }));
  const [roles, setRoles] = useState([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));
  const tenantStores = useMemo(() => stores.filter((s) => s.tenant_id === form.tenant_id && s.is_active), [stores, form.tenant_id]);

  useEffect(() => {
    if (!form.tenant_id) return;
    platformUserRoles(form.tenant_id).then((r) => setRoles((r.roles || []).map((x) => x.role_name))).catch(() => setRoles([]));
  }, [form.tenant_id]);

  const has = (storeId, role) => form.assignments.some((a) => a.store_id === storeId && a.role_name === role);
  const toggle = (storeId, role) => setForm((f) => ({
    ...f,
    assignments: has(storeId, role)
      ? f.assignments.filter((a) => !(a.store_id === storeId && a.role_name === role))
      : [...f.assignments, { store_id: storeId, role_name: role }],
  }));
  // One role chosen for every ticked store is the common case; keep it simple.
  const [bulkRole, setBulkRole] = useState('');
  const bulkApply = (storeId) => {
    if (!bulkRole) return;
    toggle(storeId, bulkRole);
  };

  const save = async () => {
    setBusy(true); setError('');
    try {
      const res = await savePlatformUser({
        user_id: editing ? initial.user_id : null,
        username: form.username.trim(), first_name: form.first_name, last_name: form.last_name,
        tenant_id: form.tenant_id, is_active: form.is_active,
        password: editing ? null : (form.password || null), force_password_change: true,
        assignments: form.assignments,
      });
      onSaved(res);
    } catch (err) {
      setError(err.message || 'Could not save the user');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label={editing ? 'Edit user' : 'Add user'}>
      <div className="phub-dialog pusr-dialog">
        <h3>{editing ? `Edit ${initial.username}` : 'Add user'}</h3>
        <label>Tenant
          <select value={form.tenant_id} onChange={(e) => setForm((f) => ({ ...f, tenant_id: e.target.value, assignments: [] }))} disabled={editing}>
            {tenants.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name} — {t.ho_label}</option>)}
          </select>
        </label>
        <label>Username<input value={form.username} onChange={set('username')} placeholder="nmcpm" /></label>
        <div className="pusr-row">
          <label>First name<input value={form.first_name} onChange={set('first_name')} /></label>
          <label>Last name<input value={form.last_name} onChange={set('last_name')} /></label>
        </div>
        {!editing && <label>Password (leave blank to generate one)<input type="text" value={form.password} onChange={set('password')} autoComplete="off" /></label>}
        <label className="phub-check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm((f) => ({ ...f, is_active: e.target.checked }))} /> Active</label>
        <div className="pusr-assign">
          <div className="pusr-assign-head">
            <b>Stores and roles</b>
            <select value={bulkRole} onChange={(e) => setBulkRole(e.target.value)} aria-label="Role to give">
              <option value="">Pick a role, then tick stores…</option>
              {roles.map((r) => <option key={r} value={r}>{r}</option>)}
            </select>
          </div>
          {tenantStores.map((s) => (
            <div key={s.store_id} className="pusr-store">
              <label className="phub-check">
                <input type="checkbox" checked={bulkRole ? has(s.store_id, bulkRole) : false} disabled={!bulkRole}
                  onChange={() => bulkApply(s.store_id)} />
                <b>{s.store_code}</b> {s.store_name}
              </label>
              <span className="pusr-chips">
                {form.assignments.filter((a) => a.store_id === s.store_id).map((a) => (
                  <button key={a.role_name} type="button" className="phub-tag" title="Remove" onClick={() => toggle(s.store_id, a.role_name)}>{a.role_name} ✕</button>
                ))}
              </span>
            </div>
          ))}
          {!tenantStores.length && <div className="status-line">No active stores read for this tenant (its HO may be unreachable).</div>}
        </div>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={save}
            disabled={busy || !form.username.trim() || !form.tenant_id}>{busy ? 'Saving…' : 'Save and push'}</button>
        </div>
      </div>
    </div>
  );
}

function PasswordDialog({ user, onClose, onDone }) {
  const [password, setPassword] = useState('');
  const [force, setForce] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const run = async () => {
    setBusy(true); setError('');
    try {
      const res = await setPlatformUserPassword(user.user_id, user.tenant_id, password, force);
      onDone({ username: user.username, password: res.password });
    } catch (err) {
      setError(err.message || 'Could not change the password');
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label="Change password">
      <div className="phub-dialog">
        <h3>Change password — {user.username}</h3>
        <label>New password (leave blank to generate one)<input type="text" value={password} onChange={(e) => setPassword(e.target.value)} autoComplete="off" /></label>
        <label className="phub-check"><input type="checkbox" checked={force} onChange={(e) => setForce(e.target.checked)} /> Ask the user to change it at next sign-in</label>
        <div className="status-line">Min 8 characters with a letter and a number. The user is signed out everywhere.</div>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={run} disabled={busy}>{busy ? 'Changing…' : 'Change password'}</button>
        </div>
      </div>
    </div>
  );
}

export function PlatformUsersPage() {
  const [data, setData] = useState({ users: [], errors: [] });
  const [stores, setStores] = useState([]);
  const [tenants, setTenants] = useState([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [filter, setFilter] = useState('');
  const [tenantFilter, setTenantFilter] = useState('');
  const [dialog, setDialog] = useState(null);
  const [pwUser, setPwUser] = useState(null);
  const [secret, setSecret] = useState(null);

  const load = useCallback(() => {
    setLoading(true); setError('');
    Promise.allSettled([listPlatformUsers(), platformDirectory()]).then(([u, s]) => {
      if (u.status === 'fulfilled') setData(u.value); else setError(u.reason?.message || 'Could not read users');
      if (s.status === 'fulfilled') {
        setStores(s.value.stores || []);
        setTenants(s.value.tenants || []);
      }
    }).finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  // Tenants to pick from: those that have stores read (reachable), else any seen on users.
  const tenantOptions = useMemo(() => {
    const seen = new Map();
    (tenants.length ? tenants : []).forEach((t) => seen.set(t.tenant_id, { tenant_id: t.tenant_id, tenant_name: t.tenant_name, ho_label: t.ho_label || t.ho }));
    data.users.forEach((u) => { if (!seen.has(u.tenant_id)) seen.set(u.tenant_id, { tenant_id: u.tenant_id, tenant_name: u.tenant_name, ho_label: u.ho_label }); });
    return [...seen.values()];
  }, [tenants, data.users]);

  const rows = useMemo(() => {
    const q = filter.trim().toLowerCase();
    return data.users.filter((u) => (!tenantFilter || u.tenant_id === tenantFilter)
      && (!q || `${u.username} ${u.first_name} ${u.last_name}`.toLowerCase().includes(q)));
  }, [data.users, filter, tenantFilter]);

  const toggleActive = async (u) => {
    if (!window.confirm(`${u.is_active ? 'Disable' : 'Enable'} ${u.username}?`)) return;
    try { await setPlatformUserActive(u.user_id, u.tenant_id, !u.is_active); load(); } catch (err) { setError(err.message || 'Could not change the user'); }
  };

  return (
    <PageLayout title="Platform users" description="Create a store user once here; it is pushed to the HO that owns the tenant. Super admin only." dense>
      <div className="phub-bar">
        <input className="pusr-search" placeholder="Search user…" value={filter} onChange={(e) => setFilter(e.target.value)} />
        <select value={tenantFilter} onChange={(e) => setTenantFilter(e.target.value)} aria-label="Tenant">
          <option value="">All tenants</option>
          {tenantOptions.map((t) => <option key={t.tenant_id} value={t.tenant_id}>{t.tenant_name}</option>)}
        </select>
        <span className="status-line">{rows.length} user(s)</span>
        <span className="phub-spacer" />
        <button type="button" className="ntm-button ntm-button--secondary" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
        <button type="button" className="ntm-button ntm-button--primary" onClick={() => setDialog({})} disabled={!tenantOptions.length}>+ Add user</button>
      </div>
      {error && <div className="status-line error">{error}</div>}
      {(data.errors || []).map((e) => <div key={e.ho_id} className="rta-warn">{e.ho}: {e.error}</div>)}
      <div className="trp-tablewrap">
        <table className="trp-table">
          <thead><tr>
            <th className="trp-left">User</th><th className="trp-left">Name</th><th className="trp-left">Tenant</th>
            <th className="trp-left">HO</th><th className="trp-left">Stores / roles</th><th className="trp-center">Active</th><th />
          </tr></thead>
          <tbody>
            {rows.map((u) => (
              <tr key={u.user_id}>
                <td className="trp-left"><b>{u.username}</b></td>
                <td className="trp-left">{`${u.first_name} ${u.last_name}`.trim() || '—'}</td>
                <td className="trp-left">{u.tenant_name}</td>
                <td className="trp-left">{u.ho_label}</td>
                <td className="trp-left">
                  {u.assignments.filter((a) => a.is_active).map((a) => <span key={`${a.store_id}-${a.role_id}`} className="phub-tag">{a.store_code} · {a.role_name}</span>)}
                </td>
                <td className="trp-center">{u.is_active ? '✓' : <span className="rta-warn">no</span>}</td>
                <td className="pusr-actions">
                  <button type="button" className="ntm-button ntm-button--secondary" onClick={() => setDialog(u)}>Edit</button>
                  <button type="button" className="ntm-button ntm-button--secondary" onClick={() => setPwUser(u)}>Password</button>
                  <button type="button" className="ntm-button ntm-button--secondary" onClick={() => toggleActive(u)}>{u.is_active ? 'Disable' : 'Enable'}</button>
                </td>
              </tr>
            ))}
            {!rows.length && <tr><td colSpan={7} className="ow-empty">{loading ? 'Loading…' : 'No users.'}</td></tr>}
          </tbody>
        </table>
      </div>
      {dialog && (
        <UserDialog
          initial={dialog.user_id ? dialog : null}
          tenants={tenantOptions}
          stores={stores}
          onClose={() => setDialog(null)}
          onSaved={(res) => {
            setDialog(null);
            if (res.initial_password) setSecret({ title: 'User created', username: res.user?.username, password: res.initial_password });
            load();
          }}
        />
      )}
      {pwUser && (
        <PasswordDialog
          user={pwUser}
          onClose={() => setPwUser(null)}
          onDone={(s) => { setPwUser(null); setSecret({ title: 'Password changed', ...s }); }}
        />
      )}
      {secret && <SecretBox title={secret.title} secret={secret} onClose={() => setSecret(null)} />}
    </PageLayout>
  );
}
