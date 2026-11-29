from __future__ import annotations

"""Tenant scoping for endpoints that used to trust client-supplied
tenant_id / store_id query params with no server-side check at all.

A logged-in user could previously pass any tenant_id/store_id and get that
tenant's data back regardless of their own assignment - the desktop
Supplier Stock client rendered every tenant's stores in one grid for every
role, including purchase manager and salesman logins.

The boundary here is the TENANT, not the individual store: Stock
Availability and Reports are stock-lookup tools where a purchase manager or
salesman is expected to check any store in their own tenant (that's the
point of the multi-store grid) - they must simply never see another
tenant's data. Screens that DO need a stricter per-store lock implement
that themselves: Label Exporter (labels physically go on one store's
shelves - see assert_label_exporter_store_access) locks a purchase manager
to their own store_id even though they're tenant-wide elsewhere, and NMW
Sales Report's dispatch-bill approval queue scopes against
dbo.user_store_roles directly rather than through this module - see
modules/nmw_sales_report/repository.py:user_store_ids.

Only a super admin (or platform user, i.e. no tenant_id at all) crosses
tenants, and only with an explicit tenant picker in the UI. Supplier Stock
Analysis additionally blocks purchase manager/salesman entirely regardless
of tenant - see is_supplier_analysis_blocked.
"""

from fastapi import Depends, HTTPException

from dependencies.auth import get_current_user, has_full_access


def is_super_admin(user: dict) -> bool:
    if has_full_access(user):
        return True
    names = [str(r or "").strip().lower() for r in (user.get("role_names") or [])]
    return any("superadmin" in name or "super admin" in name for name in names)


def require_super_admin(user: dict = Depends(get_current_user)) -> dict:
    """FastAPI dependency: 403 unless the caller is a super admin / platform
    user. Used to lock admin-only endpoints (e.g. WhatsApp profile + QR login
    setup) so store/purchase/salesman logins can't reach them."""
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Super admin access required")
    return user


def has_unrestricted_scope(user: dict | None) -> bool:
    """Super admins and platform users (no tenant-scoped role at all) see
    every tenant. Everyone else - including purchase manager and salesman
    roles - is locked to their own tenant. `user is None` covers the
    store-agent setup-token flow (no JWT/user at all, see
    dependencies.auth.get_current_user_optional), which is already restricted
    to a fixed whitelist of read-only endpoints by app.py's require_auth
    middleware and stays unrestricted within that whitelist."""
    if user is None:
        return True
    return is_super_admin(user) or bool(user.get("is_platform_user"))


def is_supplier_analysis_blocked(user: dict) -> bool:
    """Supplier Stock Analysis is an admin-only tool: a login whose roles are
    ALL purchase-manager and/or salesman (i.e. no admin-tier role at all) must
    not reach it, regardless of tenant/store. Super admin/platform users are
    never blocked (checked separately by the caller)."""
    names = [str(r or "").strip().lower() for r in (user.get("role_names") or [])]
    if not names:
        return False
    store_level = ("purchase", "salesman", "sales man")
    return all(any(token in name for token in store_level) for name in names)


def is_salesman_only(user: dict) -> bool:
    """A login whose roles are ALL salesman (no admin/manager/purchase tier).
    Such logins are barred from the NMW Sales Report (warehouse->store dispatch
    billing) - see modules/nmw_sales_report/service.py. Super admin/platform
    users never match this (their roles aren't salesman) and are unaffected."""
    names = [str(r or "").strip().lower() for r in (user.get("role_names") or [])]
    if not names:
        return False
    return all(("salesman" in name or "sales man" in name) for name in names)


def assert_tenant_access(user: dict, tenant_id) -> None:
    """Raise 403 if a non-broad user asks for a tenant that isn't their own."""
    if has_unrestricted_scope(user):
        return
    # GUIDs: SQL Server hands them out upper-case, the platform directory
    # lower-case -- compare without case.
    if str(user.get("tenant_id") or "").strip().lower() != str(tenant_id or "").strip().lower():
        raise HTTPException(status_code=403, detail="You do not have access to this tenant.")


def assert_store_access(user: dict, tenant_id, store_id=None) -> None:
    """Raise 403 if a non-broad user asks for a store outside their own
    tenant. store_id is accepted for call-site symmetry but not itself
    checked - see module docstring for why store-level access isn't
    restricted within a user's own tenant."""
    assert_tenant_access(user, tenant_id)


def assert_label_exporter_store_access(user: dict, tenant_id, store_id) -> None:
    """Label Exporter is a per-store printing workflow (labels physically go
    on that store's shelves), not a lookup tool - so unlike assert_store_access
    it IS store-level, not just tenant-level. Only NMW (the warehouse, which
    prints for every store) and super admin/platform users may pick a store
    other than their own; everyone else - including purchase managers, who
    are tenant-wide only for NMW Sales Report (see
    modules/nmw_sales_report/repository.py:user_store_ids), not for printing
    labels onto a specific store's shelves - is locked to their own store_id,
    which comes from the JWT's primary-role store_id/store_code (see
    controllers.auth_controller.login)."""
    assert_tenant_access(user, tenant_id)
    if has_unrestricted_scope(user):
        return
    if str(user.get("store_code") or "").strip().upper() == "NMW":
        return
    if str(user.get("store_id") or "") == str(store_id or ""):
        return
    raise HTTPException(status_code=403, detail="You do not have access to this store.")


def assert_label_exporter_export_allowed(user: dict) -> None:
    """Label Exporter's grid review (Y/N + remarks) is open to any
    store-scoped user, but downloading the printable .xlsx is not: a
    purchase-manager/salesman-only login may review, not export. Assignment
    (assignments/commit) is already locked to require_super_admin - this
    covers the other action the owner wants restricted."""
    if is_super_admin(user):
        return
    names = [str(r or "").strip().lower() for r in (user.get("role_names") or [])]
    if not names:
        return
    store_level = ("purchase", "salesman", "sales man")
    if all(any(token in name for token in store_level) for name in names):
        raise HTTPException(status_code=403, detail="Exporting labels is restricted to admin roles.")
