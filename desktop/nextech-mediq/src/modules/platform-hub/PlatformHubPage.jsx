// Platform -- super-admin view of the platform HO (this app's own HO, .80) and
// every HO linked below it. "Add HO" registers another HO (LAN + public URL);
// each HO card lists the stores and Device Controller PCs read live from it
// through the platform HO. A store can have several devices (Store Agent and
// Stock Client PCs), so devices are listed per store, never collapsed.
// Backend: modules/platform_hub (registry) + modules/ho_federation (fan-out).
import React, { useCallback, useEffect, useMemo, useState } from 'react';
import { PageLayout } from '../../layouts/PageLayout.jsx';
import { federationStores } from '../../services/hoFederationService.js';
import {
  platformStatus, listHoNodes, createHoNode, updateHoNode, deleteHoNode, testHoNode, federationDevices,
  listTenantLinks,
} from '../../services/platformHubService.js';
import { useAuth } from '../../contexts/AuthContext.jsx';
import { TenantRegistry } from './TenantRegistry.jsx';
import './platformHub.css';

const EMPTY = { ho_code: '', label: '', lan_url: '', public_url: '', notes: '', is_active: true, is_self: false };

// Rows from the federation fan-out carry the HO's registry id (ho_id); older
// HO backends only send its name, so fall back to that.
function belongsTo(row, node) {
  if (row?.ho_id) return String(row.ho_id).toLowerCase() === String(node.ho_id).toLowerCase();
  return row?.ho === node.label;
}

function deviceStore(d) {
  const first = (d.stores || [])[0];
  return first?.store_name || first?.store_code || '(unassigned)';
}

function ago(iso) {
  if (!iso) return 'never';
  const mins = Math.round((Date.now() - new Date(iso.endsWith('Z') ? iso : `${iso}Z`).getTime()) / 60000);
  if (!Number.isFinite(mins)) return '—';
  if (mins < 1) return 'just now';
  if (mins < 60) return `${mins} min ago`;
  if (mins < 1440) return `${Math.round(mins / 60)} h ago`;
  return `${Math.round(mins / 1440)} d ago`;
}

function HoDialog({ initial, onClose, onSaved }) {
  const [form, setForm] = useState(initial || EMPTY);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const editing = Boolean(initial?.ho_id);
  const set = (key) => (e) => setForm((f) => ({ ...f, [key]: e.target.value }));

  const save = async () => {
    setBusy(true); setError('');
    const body = {
      ho_code: form.ho_code, label: form.label, notes: form.notes || null, is_active: form.is_active,
      is_self: Boolean(form.is_self), lan_url: form.lan_url || null, public_url: form.public_url || null,
    };
    try {
      const saved = editing ? await updateHoNode(initial.ho_id, body) : await createHoNode(body);
      onSaved(saved);
    } catch (err) {
      setError(err.message || 'Could not save the HO');
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="phub-overlay" role="dialog" aria-modal="true" aria-label={editing ? 'Edit HO' : 'Add HO'}>
      <div className="phub-dialog">
        <h3>{editing ? 'Edit HO' : 'Add HO'}</h3>
        <label>HO code<input value={form.ho_code} onChange={set('ho_code')} placeholder="HO73" /></label>
        <label>Name<input value={form.label} onChange={set('label')} placeholder="HO .73 (live)" /></label>
        <label>LAN URL<input value={form.lan_url || ''} onChange={set('lan_url')} placeholder="http://192.168.10.73:8000" /></label>
        <label>Public URL<input value={form.public_url || ''} onChange={set('public_url')} placeholder="https://ho.qvault.in" /></label>
        <label>Notes<input value={form.notes || ''} onChange={set('notes')} /></label>
        <label className="phub-check"><input type="checkbox" checked={form.is_active} onChange={(e) => setForm((f) => ({ ...f, is_active: e.target.checked }))} /> Active</label>
        <label className="phub-check"><input type="checkbox" checked={Boolean(form.is_self)} onChange={(e) => setForm((f) => ({ ...f, is_self: e.target.checked }))} /> This is the platform HO (the one MediQ connects to)</label>
        {error && <div className="status-line error">{error}</div>}
        <div className="phub-actions">
          <button type="button" className="ntm-button ntm-button--secondary" onClick={onClose} disabled={busy}>Cancel</button>
          <button type="button" className="ntm-button ntm-button--primary" onClick={save}
            disabled={busy || !form.ho_code.trim() || !form.label.trim()}>{busy ? 'Saving…' : 'Save'}</button>
        </div>
      </div>
    </div>
  );
}

function HoCard({ node, stores, devices, reachable, error, tenantNames, onEdit, onDelete }) {
  const [open, setOpen] = useState(false);
  const [test, setTest] = useState(null);
  const [testing, setTesting] = useState(false);

  const runTest = async () => {
    setTesting(true);
    try { setTest(await testHoNode(node.ho_id)); } catch (err) { setTest({ detail: err.message || 'Test failed', urls: [] }); } finally { setTesting(false); }
  };

  const devicesByStore = useMemo(() => {
    const byStore = new Map();
    devices.forEach((d) => {
      const key = deviceStore(d);
      if (!byStore.has(key)) byStore.set(key, []);
      byStore.get(key).push(d);
    });
    return [...byStore.entries()].sort((a, b) => a[0].localeCompare(b[0]));
  }, [devices]);

  return (
    <div className={`phub-card${reachable === false ? ' phub-card--down' : ''}`}>
      <div className="phub-card-head">
        <span className={`phub-dot${reachable === false ? ' phub-dot--down' : reachable ? ' phub-dot--ok' : ''}`} />
        <b>{node.label}</b>
        <span className="phub-tag">{node.ho_code}</span>
        {node.is_self && <span className="phub-tag phub-tag--self">Platform HO</span>}
        {!node.is_active && <span className="phub-tag">inactive</span>}
        <span className="phub-spacer" />
        {!node.is_self && <button type="button" className="ntm-button ntm-button--secondary" onClick={runTest} disabled={testing}>{testing ? 'Testing…' : 'Test link'}</button>}
        <button type="button" className="ntm-button ntm-button--secondary" onClick={() => onEdit(node)}>Edit</button>
        {!node.is_self && <button type="button" className="ntm-button ntm-button--secondary" onClick={() => onDelete(node)}>Remove</button>}
      </div>
      <div className="phub-urls">
        <span>LAN: {node.lan_url || '—'}</span>
        <span>Public: {node.public_url || '—'}</span>
      </div>
      {reachable === false && <div className="rta-warn">Unreachable — {error || 'no response'}</div>}
      {test && (
        <div className="phub-test">
          {(test.urls || []).map((u) => <span key={u.url} className={u.ok ? 'phub-ok' : 'rta-warn'}>{u.url} {u.ok ? `✓ ${u.ms ?? ''}${u.ms != null ? ' ms' : ''}` : '✗'}</span>)}
          {test.assertion_ok === false && <span className="rta-warn">{test.detail || 'Peer rejected the platform token'}</span>}
          {test.assertion_ok && <span className="phub-ok">Linked{test.tenant_count != null ? ` · ${test.tenant_count} tenant(s)` : ''}</span>}
        </div>
      )}
      <button type="button" className="phub-toggle" onClick={() => setOpen((o) => !o)}>
        {open ? '▾' : '▸'} {stores.length} store(s) · {devices.length} device(s)
      </button>
      {open && (
        <div className="phub-detail">
          <div className="trp-tablewrap">
            <table className="trp-table">
              <thead><tr><th className="trp-left">Tenant</th><th className="trp-left">Store</th><th className="trp-left">Code</th><th className="trp-center">Active</th></tr></thead>
              <tbody>
                {stores.map((s, i) => (
                  <tr key={`${s.store_id}-${i}`}>
                    <td className="trp-left">{s.tenant_name || tenantNames.get(String(s.tenant_id).toLowerCase()) || s.tenant_id}</td>
                    <td className="trp-left">{s.store_name}</td>
                    <td className="trp-left">{s.store_code}</td>
                    <td className="trp-center">{s.is_active ? '✓' : <span className="rta-warn">no</span>}</td>
                  </tr>
                ))}
                {!stores.length && <tr><td colSpan={4} className="ow-empty">No stores read from this HO.</td></tr>}
              </tbody>
            </table>
          </div>
          <div className="trp-tablewrap">
            <table className="trp-table">
              <thead><tr><th className="trp-left">Store</th><th className="trp-left">PC</th><th className="trp-left">IP</th><th className="trp-left">Controller</th><th className="trp-left">Last seen</th></tr></thead>
              <tbody>
                {devicesByStore.flatMap(([store, list]) => list.map((d, i) => (
                  <tr key={d.device_id}>
                    <td className="trp-left">{i === 0 ? store : ''}</td>
                    <td className="trp-left">{d.hostname}</td>
                    <td className="trp-left">{d.local_ip || '—'}</td>
                    <td className="trp-left">{d.controller_version || '—'}</td>
                    <td className="trp-left">{ago(d.last_heartbeat_at)}</td>
                  </tr>
                )))}
                {!devices.length && <tr><td colSpan={5} className="ow-empty">No devices enrolled with this HO.</td></tr>}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
}

export function PlatformHubPage() {
  const [status, setStatus] = useState(null);
  const [nodes, setNodes] = useState([]);
  const [stores, setStores] = useState({ stores: [], errors: [] });
  const [devices, setDevices] = useState({ devices: [], errors: [] });
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [dialog, setDialog] = useState(null);
  const [tenantLinks, setTenantLinks] = useState({ tenants: [], unlinked_local: [] });
  const { refreshDirectory } = useAuth();

  const load = useCallback(() => {
    setLoading(true); setError('');
    Promise.allSettled([platformStatus(), listHoNodes(), federationStores(), federationDevices(), listTenantLinks()])
      .then(([st, ho, sto, dev, links]) => {
        if (st.status === 'fulfilled') setStatus(st.value);
        if (ho.status === 'fulfilled') setNodes(ho.value.nodes || []);
        else setError(ho.reason?.message || 'Could not read the HO registry');
        if (sto.status === 'fulfilled') setStores(sto.value);
        if (dev.status === 'fulfilled') setDevices(dev.value);
        if (links.status === 'fulfilled') setTenantLinks(links.value);
      })
      .finally(() => setLoading(false));
  }, []);
  useEffect(load, [load]);

  // A registry change alters which tenants the top-bar switcher offers and
  // which HO serves them, so reload that too.
  const changed = useCallback(() => { load(); refreshDirectory?.(); }, [load, refreshDirectory]);

  const tenantNames = useMemo(() => {
    const names = new Map();
    [...(tenantLinks.unlinked_local || []), ...(tenantLinks.tenants || [])].forEach((t) => {
      names.set(String(t.tenant_id).toLowerCase(), t.tenant_name || t.tenant_code);
    });
    return names;
  }, [tenantLinks]);

  const remove = async (node) => {
    if (!window.confirm(`Remove HO "${node.label}" from the platform? Its stores and devices stay on that HO.`)) return;
    try { await deleteHoNode(node.ho_id); changed(); } catch (err) { setError(err.message || 'Could not remove the HO'); }
  };

  const errorFor = (node) => [...(stores.errors || []), ...(devices.errors || [])].find((e) => belongsTo(e, node))?.error;
  const rows = nodes;

  return (
    <PageLayout title="Platform HOs & Tenants" description="The platform HO, every HO linked below it, and which HO serves each tenant (with that tenant's database). Stores and devices are read live from each HO through the platform HO." dense>
      <div className="phub-bar">
        <span className="status-line">
          {status?.platform_mode ? 'This HO is the platform HO' : 'This HO is not in platform mode — only its own registry is shown'}
          {' · '}{nodes.length} HO(s) registered
        </span>
        <span className="phub-spacer" />
        <button type="button" className="ntm-button ntm-button--secondary" onClick={load} disabled={loading}>{loading ? 'Loading…' : 'Refresh'}</button>
        <button type="button" className="ntm-button ntm-button--primary" onClick={() => setDialog({})}>+ Add HO</button>
      </div>
      {error && <div className="status-line error">{error}</div>}
      <div className="phub-grid">
        {rows.map((node) => {
          const err = errorFor(node);
          const nodeStores = (stores.stores || []).filter((s) => belongsTo(s, node));
          const nodeDevices = (devices.devices || []).filter((d) => belongsTo(d, node));
          return (
            <HoCard
              key={node.ho_id}
              node={node}
              stores={nodeStores}
              devices={nodeDevices}
              reachable={err ? false : nodeStores.length || nodeDevices.length ? true : undefined}
              error={err}
              tenantNames={tenantNames}
              onEdit={(n) => setDialog(n)}
              onDelete={remove}
            />
          );
        })}
        {!rows.length && !loading && <div className="empty-state">No HOs registered yet. Use “Add HO” to link one.</div>}
      </div>
      <TenantRegistry nodes={nodes} links={tenantLinks.tenants || []} unlinkedLocal={tenantLinks.unlinked_local || []} onChanged={changed} />
      {dialog && <HoDialog initial={dialog.ho_id ? dialog : null} onClose={() => setDialog(null)} onSaved={() => { setDialog(null); changed(); }} />}
    </PageLayout>
  );
}
