import React from 'react';
import { Icon } from '../ui/icons.jsx';
import { GlassDropdown } from '../ui/glass.jsx';
import { useAuth } from '../contexts/AuthContext.jsx';
import { storesForTenant } from '../services/workspaceSelection.js';

const ALL_TENANTS = '__all__';
const SELF_SUFFIX = '@self';

export function TenantContext() {
  const {
    tenantId,
    storeId,
    tenants,
    stores,
    directoryError,
    directoryLoading,
    directoryWarnings,
    changeTenant,
    onSelf,
    changeStore,
    refreshDirectory,
    allTenants,
    selectAllTenants,
  } = useAuth();
  // Platform HO directory rows name their HO; group the tenant list by it so
  // a super admin sees which HO serves each tenant.
  const currentTenant = tenants.find((tenant) => String(tenant.tenant_id) === String(tenantId));
  const hoLabel = (onSelf && currentTenant?.self_ho_label) || currentTenant?.ho_label || '';
  const byHo = tenants.some((tenant) => tenant.ho_label) ? groupByHo(tenants) : null;
  const unreachable = (directoryWarnings || []).length > 0;
  const tenantStores = storesForTenant(stores, tenantId);
  const tenantName = tenants.find((tenant) => String(tenant.tenant_id) === String(tenantId))?.tenant_name;
  const storeName = tenantStores.find((store) => String(store.store_id) === String(storeId))?.store_name;
  const canSwitchTenant = !directoryLoading && tenants.length > 1;
  const canSwitchStore = !directoryLoading && tenantStores.length > 1;
  const switchable = canSwitchTenant || canSwitchStore;

  const label = (
    <span className="ntm-tenant-trigger">
      <Icon name="store" size={15} />
      <span className="ntm-tenant-trigger__name">{allTenants ? 'All tenants' : (storeName || (storeId ? 'Saved store' : 'No store'))}</span>
      {hoLabel && !allTenants ? <span className="ntm-tenant-trigger__ho" title="HO serving this tenant">{hoLabel}</span> : null}
      {unreachable ? <span className="ntm-tenant-trigger__warn" title={warningText(directoryWarnings)}>!</span> : null}
      {switchable ? <Icon name="chevron" size={13} /> : null}
    </span>
  );

  if (!switchable) {
    return (
      <div className="ntm-tenant-trigger ntm-tenant-trigger--static" title={directoryError ? 'Tenant list unavailable' : tenantName || ''}>
        <Icon name="store" size={15} />
        <span className="ntm-tenant-trigger__name">{storeName || (storeId ? 'Saved store' : 'No store')}</span>
      </div>
    );
  }

  return (
    <GlassDropdown label={label}>
      <div className="ntm-tenant-menu" role="group" aria-label="Tenant and store">
        {canSwitchTenant ? (
          <label className="ntm-tenant-menu__field">
            <span>Tenant</span>
            <select aria-label="Tenant" value={allTenants ? ALL_TENANTS : (onSelf ? `${tenantId}${SELF_SUFFIX}` : tenantId)}
              onChange={(event) => {
                const v = event.target.value;
                if (v === ALL_TENANTS) selectAllTenants(true);
                else if (v.endsWith(SELF_SUFFIX)) changeTenant(v.slice(0, -SELF_SUFFIX.length), true);
                else changeTenant(v);
              }}>
              <option value={ALL_TENANTS}>All tenants</option>
              {byHo
                ? byHo.map(([label, rows]) => (
                  <optgroup key={label} label={label}>
                    {rows.map((tenant) => (
                      <option key={tenant.tenant_id} value={tenant.tenant_id}>
                        {tenantOptionLabel(tenant)}
                      </option>
                    ))}
                  </optgroup>
                ))
                : tenants.map((tenant) => (
                  <option key={tenant.tenant_id} value={tenant.tenant_id}>
                    {tenant.tenant_name || tenant.tenant_code || 'Tenant'}
                  </option>
                ))}
              {tenants.some((t) => t.local_copy) ? (
                <optgroup label={`${tenants.find((t) => t.local_copy)?.self_ho_label || 'This HO'} — local copy`}>
                  {tenants.filter((t) => t.local_copy).map((tenant) => (
                    <option key={`${tenant.tenant_id}${SELF_SUFFIX}`} value={`${tenant.tenant_id}${SELF_SUFFIX}`}>
                      {tenant.tenant_name || tenant.tenant_code || 'Tenant'}
                    </option>
                  ))}
                </optgroup>
              ) : null}
            </select>
          </label>
        ) : (
          <div className="ntm-tenant-menu__static">{tenantName || 'Tenant'}</div>
        )}
        {canSwitchStore ? (
          <label className="ntm-tenant-menu__field">
            <span>Store</span>
            <select aria-label="Store" value={storeId} onChange={(event) => changeStore(event.target.value)}>
              {tenantStores.map((store) => (
                <option key={store.store_id} value={store.store_id}>
                  {store.store_name || store.store_code || 'Store'}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        {unreachable ? (
          <div className="ntm-tenant-menu__warn">
            {warningText(directoryWarnings)}
            {/* The directory loads once per sign-in; let a recovered HO come back without signing out. */}
            <button type="button" className="ntm-tenant-menu__retry" onClick={refreshDirectory}>Retry</button>
          </div>
        ) : null}
      </div>
    </GlassDropdown>
  );
}

function groupByHo(tenants) {
  const groups = new Map();
  tenants.forEach((tenant) => {
    const label = tenant.ho_label || 'HO';
    if (!groups.has(label)) groups.set(label, []);
    groups.get(label).push(tenant);
  });
  return [...groups.entries()];
}

function tenantOptionLabel(tenant) {
  const name = tenant.tenant_name || tenant.tenant_code || 'Tenant';
  return tenant.ho_reachable === false ? `${name} (HO unreachable)` : name;
}

function warningText(warnings) {
  return (warnings || []).map((w) => `${w.ho || 'HO'} unreachable`).join(' | ');
}
