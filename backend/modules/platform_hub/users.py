"""Platform-wide user management: create a store user once on the platform HO
and push it to the HO that owns the user's tenant (own HO in-process, a peer
over /api/platform-users). Users live on their tenant's HO, never copied."""
from __future__ import annotations

from fastapi import HTTPException

from modules.platform_hub import repository, service


def _node_for_tenant(tenant_id: str) -> dict:
    tid = str(tenant_id or "").strip().lower()
    link = repository.get_link(tid)
    if link:
        node = repository.get_node(link["ho_id"])
    else:  # a tenant this HO holds itself and has not linked elsewhere
        node = repository.self_node()
        if node and tid not in {t["tenant_id"] for t in service._local_tenants()}:
            node = None
    if not node or not node.get("is_active", True):
        raise HTTPException(status_code=404, detail="That tenant is not linked to an active HO")
    return node


def _local(op: str, *args):
    from modules.platform_users import service as us
    try:
        return getattr(us, op)(*args)
    except us.UserError as ex:
        raise HTTPException(status_code=422, detail=str(ex))


def _peer(node: dict, method: str, path: str, **kw):
    try:
        code, body = service.peer_call(node, method, path, **kw)
    except Exception as ex:
        raise HTTPException(status_code=502, detail=f"HO '{node['label']}' unreachable: {str(ex)[:200]}")
    if code == 404 and isinstance(body, dict) and body.get("detail") == "Not Found":
        raise HTTPException(
            status_code=501, detail=f"HO '{node['label']}' has no user-management API yet - update its HO build")
    if code >= 400:
        detail = body.get("detail") if isinstance(body, dict) else body
        raise HTTPException(status_code=422 if code == 422 else 502, detail=f"{node['label']}: {detail}")
    return body


def list_all() -> dict:
    nodes = [n for n in repository.list_nodes() if n["is_active"]]
    links = repository.list_links()
    linked_ids = {l["tenant_id"] for l in links}
    users, errors = [], []
    for node in nodes:
        tenants = [l for l in links if l["ho_id"] == node["ho_id"] and l["is_active"]]
        if node["is_self"]:
            tenants += [t for t in service._local_tenants() if t["is_active"] and t["tenant_id"] not in linked_ids]
        if not tenants:
            continue
        ids = [t["tenant_id"] for t in tenants]
        by_id = {t["tenant_id"]: t for t in tenants}
        try:
            if node["is_self"]:
                rows = _local("list_users", ids)
            else:
                rows = (_peer(node, "GET", "/api/platform-users/users",
                              params={"tenant_ids": ",".join(ids)}) or {}).get("users", [])
        except HTTPException as ex:
            errors.append({"ho_id": node["ho_id"], "ho": node["label"], "error": str(ex.detail)[:300]})
            continue
        for u in rows:
            t = by_id.get(u.get("tenant_id") or "")
            if not t:
                continue
            users.append({**u, "ho_id": node["ho_id"], "ho_label": node["label"],
                          "tenant_code": t.get("tenant_code"), "tenant_name": t.get("tenant_name")})
    users.sort(key=lambda u: (str(u["tenant_code"]), u["username"].lower()))
    return {"users": users, "errors": errors}


def roles_for(tenant_id: str) -> dict:
    node = _node_for_tenant(tenant_id)
    if node["is_self"]:
        return {"roles": _local("list_roles")}
    return _peer(node, "GET", "/api/platform-users/roles")


def upsert(body: dict) -> dict:
    node = _node_for_tenant(body.get("tenant_id"))
    if node["is_self"]:
        return _local("upsert_user", body)
    return _peer(node, "POST", "/api/platform-users/users", json=body)


def set_password(tenant_id: str, user_id: str, password: str | None, force_change: bool) -> dict:
    node = _node_for_tenant(tenant_id)
    if node["is_self"]:
        return _local("set_password", user_id, password, force_change)
    return _peer(node, "POST", f"/api/platform-users/users/{user_id}/password",
                 json={"password": password, "force_password_change": force_change})


def set_active(tenant_id: str, user_id: str, is_active: bool) -> dict:
    node = _node_for_tenant(tenant_id)
    if node["is_self"]:
        return _local("set_active", user_id, is_active)
    return _peer(node, "PATCH", f"/api/platform-users/users/{user_id}/status", json={"is_active": is_active})
