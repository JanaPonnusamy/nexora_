// Tenant and store selection. Ids are taken from the login user or from
// GET /api/tenants and GET /api/stores. The renderer never invents an id.
// Saving one here does not authorize it: the API's assert_tenant_access
// still rejects a tenant the caller cannot use.
//
// On the platform HO every tenant row also names the HO that owns it
// (`ho_id`, from GET /api/platform-hub/directory). The workspace keeps that
// as `hoId` so services/hoRouting.js can route requests to it. Plain HO
// directories carry no ho_id, so hoId simply stays ''.

export function hoForTenant(tenants, tenantId, fallback = '') {
  const row = (tenants || []).find((tenant) => String(tenant?.tenant_id) === String(tenantId || ''));
  if (!row) return fallback || '';
  return row.ho_id ? String(row.ho_id) : '';
}

export function workspaceFromLogin(settings, user) {
  const primary = user?.roles?.[0] || {};
  return {
    tenantId: settings?.tenantId || user?.tenant_id || '',
    storeId: settings?.storeId || primary.store_id || '',
    storeName: settings?.storeName || primary.store_name || '',
    hoId: settings?.hoId || '',
    ...(settings?.onSelf ? { onSelf: true } : {}),
  };
}

export function storesForTenant(stores, tenantId) {
  if (!tenantId) return [];
  return (stores || []).filter(
    (store) => store && store.is_active !== false && String(store.tenant_id) === String(tenantId)
  );
}

// onSelf: serve the tenant from the platform HO's own copy (no routing header)
// instead of the HO the directory links it to.
export function selectTenant(current, tenantId, stores, tenants, onSelf = false) {
  const scoped = storesForTenant(stores, tenantId);
  const keep = scoped.find((store) => String(store.store_id) === String(current?.storeId || ''));
  const next = keep || scoped[0] || null;
  return {
    tenantId: tenantId || '',
    storeId: next?.store_id || '',
    storeName: next?.store_name || '',
    hoId: onSelf ? '' : tenants ? hoForTenant(tenants, tenantId) : current?.hoId || '',
    ...(onSelf ? { onSelf: true } : {}),
  };
}

export function selectStore(current, store, tenants) {
  if (!store) {
    return {
      tenantId: current?.tenantId || '',
      storeId: '',
      storeName: '',
      hoId: current?.hoId || '',
      ...(current?.onSelf ? { onSelf: true } : {}),
    };
  }
  const tenantId = store.tenant_id || current?.tenantId || '';
  return {
    tenantId,
    storeId: store.store_id || '',
    storeName: store.store_name || '',
    hoId: current?.onSelf ? '' : store.ho_id ? String(store.ho_id) : tenants ? hoForTenant(tenants, tenantId) : current?.hoId || '',
    ...(current?.onSelf ? { onSelf: true } : {}),
  };
}

// After the directory loads, drop a saved tenant the server did not return
// and fill an empty store from that tenant's own store list.
export function reconcileWorkspace(current, user, tenants, stores) {
  const tenantRows = (tenants || []).filter((tenant) => tenant && tenant.is_active !== false);
  if (!tenantRows.length) return { ...current };
  const allowed = new Set(tenantRows.map((tenant) => String(tenant.tenant_id)));
  let tenantId = current?.tenantId || '';
  if (!allowed.has(String(tenantId))) {
    const own = user?.tenant_id && allowed.has(String(user.tenant_id)) ? user.tenant_id : '';
    tenantId = own || tenantRows[0].tenant_id;
  }
  const row = tenantRows.find((t) => String(t.tenant_id) === String(tenantId));
  const onSelf = Boolean(current?.onSelf && row?.local_copy);
  return selectTenant({ ...current, tenantId }, tenantId, stores, tenantRows, onSelf);
}
