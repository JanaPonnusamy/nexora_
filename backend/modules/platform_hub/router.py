"""Platform Hub API (/api/platform-hub).

* POST /login      -- public. MediQ's sign-in on the platform HO; finds the
                      user's own HO and returns that HO's token (pinned).
* GET  /status     -- any signed-in user: is this the platform HO?
* GET  /directory  -- super admin: every tenant + store across every HO.
* /ho-nodes, /tenants -- super admin: the registry (HO links, tenant DB
                      settings), with connection tests and import-from-HO.

Everything except /login and /status is super-admin only: tenant admins and
purchase managers never see other tenants or the platform's settings.
"""
from __future__ import annotations

import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field, field_validator

from dependencies.auth import get_current_user
from dependencies.store_scope import is_super_admin, require_super_admin
from modules.ho_federation import assertion
from modules.platform_hub import repository, service

router = APIRouter(prefix="/api/platform-hub", tags=["Platform Hub"])

_URL_RE = re.compile(r"^https?://[^\s/]+(:\d+)?(/[^\s]*)?$", re.IGNORECASE)
_GUID_RE = re.compile(r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")


def _actor(user: dict) -> str:
    return str(user.get("username") or user.get("sub") or "")


def _audit(request: Request, user: dict, action: str, target_type: str, target_id: str, label: str,
           reason: str, metadata=None):
    try:
        from modules.audit.context import AuditContext
        from modules.audit.writer import record_audit

        record_audit(ctx=AuditContext.from_request(request, user=user), action=action, category="platform",
                     target_type=target_type, target_id=target_id, target_label=label, reason=reason,
                     metadata=metadata)
    except Exception:
        pass


def _node_summary(node: dict | None) -> dict | None:
    if not node:
        return None
    return {"ho_id": node["ho_id"], "ho_code": node["ho_code"], "label": node["label"],
            "is_self": node["is_self"]}


# ---- schemas ----------------------------------------------------------------------

class PlatformLoginRequest(BaseModel):
    username: str
    password: str
    ho_hint: str | None = None


def _clean_url(value: str | None) -> str | None:
    value = str(value or "").strip().rstrip("/")
    if not value:
        return None
    if not _URL_RE.match(value):
        raise ValueError("must be an http(s) URL, e.g. http://192.168.10.73:8000")
    return value


class HoNodeRequest(BaseModel):
    ho_code: str = Field(min_length=1, max_length=40)
    label: str = Field(min_length=1, max_length=120)
    lan_url: str | None = None
    public_url: str | None = None
    is_self: bool = False
    is_active: bool = True
    notes: str | None = Field(default=None, max_length=400)

    @field_validator("ho_code")
    @classmethod
    def _code(cls, v):
        v = v.strip().upper()
        if not re.fullmatch(r"[A-Z0-9_-]+", v):
            raise ValueError("letters, digits, '-' and '_' only")
        return v

    @field_validator("lan_url", "public_url")
    @classmethod
    def _url(cls, v):
        return _clean_url(v)


class TenantLinkRequest(BaseModel):
    tenant_code: str = Field(min_length=1, max_length=50)
    tenant_name: str = Field(min_length=1, max_length=200)
    ho_id: str
    db_server: str | None = Field(default=None, max_length=200)
    db_database: str | None = Field(default=None, max_length=200)
    db_auth_mode: str = "SQL"
    db_username: str | None = Field(default=None, max_length=100)
    # None = keep the stored password, "" = clear it, other = replace.
    db_password: str | None = None
    legacy_db_name: str | None = Field(default=None, max_length=200)
    is_active: bool = True
    notes: str | None = Field(default=None, max_length=400)

    @field_validator("db_auth_mode")
    @classmethod
    def _auth(cls, v):
        v = (v or "SQL").strip().upper()
        if v not in {"SQL", "WINDOWS"}:
            raise ValueError("SQL or WINDOWS")
        return v


class TestDbRequest(BaseModel):
    tenant_id: str | None = None          # use the stored password when db_password is None
    db_server: str
    db_database: str
    db_auth_mode: str = "SQL"
    db_username: str | None = None
    db_password: str | None = None


class ImportTenantsRequest(BaseModel):
    ho_id: str
    tenant_ids: list[str] = Field(min_length=1, max_length=50)


def _guid(value: str, what: str = "id") -> str:
    value = str(value or "").strip().lower()
    if not _GUID_RE.match(value):
        raise HTTPException(status_code=422, detail=f"Invalid {what}")
    return value


# ---- login ---------------------------------------------------------------------------

def _discard_local_session(token: str):
    """Release the session lease a local login just claimed, when that login
    is being replaced by the user's own HO."""
    try:
        from config.security import decode_access_token
        from repositories.user_repository import UserRepository

        claims = decode_access_token(token)
        if claims.get("sid"):
            UserRepository().clear_active_session(claims.get("sub"), claims.get("sid"))
    except Exception:
        pass


def _remote_login(username: str, password: str, nodes: list[dict]) -> dict:
    unreachable = 0
    for node in nodes:
        status, body = service.peer_login(node, username, password)
        if status == 200 and body and body.get("token"):
            return {**body, "ho": _node_summary(node), "pinned": True, "platform": True}
        if status == 0:
            unreachable += 1
            continue
        if status in (403, 409):  # the user exists there but may not sign in now
            raise HTTPException(status_code=status, detail=(body or {}).get("detail") or "Sign-in refused")
    detail = "Invalid Username Or Password"
    if unreachable:
        detail += f" ({unreachable} HO(s) could not be reached -- try again shortly)"
    raise HTTPException(status_code=401, detail=detail)


@router.post("/login")
def platform_login(req: PlatformLoginRequest, request: Request):
    """Sign in through the platform HO.

    1. This HO's own users (super admins live here). A non-super-admin whose
       tenant is registered to ANOTHER HO is not served from here -- this box
       may hold a stale copy of that tenant -- but by their own HO instead.
    2. Otherwise the user's credentials go to each registered HO (hinted
       first); the first HO that accepts them wins, and the session is pinned
       to it: MediQ sends that HO's id on every request and the gateway can
       only forward the token there, where it is valid for that user's own
       tenant only.
    """
    from controllers.auth_controller import login as local_login
    from dtos.login_request import LoginRequest

    if not service.platform_mode():
        result = local_login(LoginRequest(username=req.username, password=req.password), request)
        return {**result, "ho": None, "pinned": False, "platform": False}

    local = None
    try:
        local = local_login(LoginRequest(username=req.username, password=req.password), request)
    except HTTPException as ex:
        if ex.status_code != 401:
            raise
    if local:
        user = local.get("user") or {}
        role_names = [r.get("role_name") for r in user.get("roles") or []]
        claims = {"is_platform_user": user.get("is_platform_user"), "role_names": role_names}
        link = repository.get_link(user.get("tenant_id")) if user.get("tenant_id") else None
        if is_super_admin(claims) or not link or link["ho_is_self"]:
            return {**local, "ho": _node_summary(repository.self_node()), "pinned": False, "platform": True}
        _discard_local_session(local.get("token") or "")
        node = repository.get_node(link["ho_id"])
        return _remote_login(req.username, req.password, [node] if node and node["is_active"] else [])

    return _remote_login(req.username, req.password, service.login_order(req.ho_hint))


@router.get("/status")
def status(user: dict = Depends(get_current_user)):
    return {
        "platform_mode": service.platform_mode(),
        "assertion_enabled": assertion.is_enabled(),
        "self": _node_summary(repository.self_node()) if service.platform_mode() else None,
        "is_super_admin": is_super_admin(user),
    }


# ---- directory -----------------------------------------------------------------------

@router.get("/directory")
def directory(_: dict = Depends(require_super_admin)):
    return service.directory()


# ---- HO nodes ------------------------------------------------------------------------

@router.get("/ho-nodes")
def list_ho_nodes(_: dict = Depends(require_super_admin)):
    return {"nodes": repository.list_nodes(), "assertion_enabled": assertion.is_enabled(),
            "platform_mode": service.platform_mode()}


def _save_node(body: HoNodeRequest, user: dict, ho_id: str | None = None):
    if not body.is_self and not (body.lan_url or body.public_url):
        raise HTTPException(status_code=422, detail="Give at least a LAN or a public URL for a remote HO")
    try:
        return repository.save_node(body.model_dump(), _actor(user), ho_id)
    except KeyError:
        raise HTTPException(status_code=404, detail="HO not found")
    except Exception as ex:
        if "UX_platform_ho_nodes_code" in str(ex):
            raise HTTPException(status_code=409, detail=f"HO code '{body.ho_code}' is already used")
        raise


@router.post("/ho-nodes", status_code=201)
def create_ho_node(body: HoNodeRequest, request: Request, user: dict = Depends(require_super_admin)):
    node = _save_node(body, user)
    _audit(request, user, "platform.ho.create", "ho", node["ho_id"], node["label"],
           f"Registered HO '{node['label']}' ({node['ho_code']})", body.model_dump())
    return node


@router.put("/ho-nodes/{ho_id}")
def update_ho_node(ho_id: str, body: HoNodeRequest, request: Request, user: dict = Depends(require_super_admin)):
    node = _save_node(body, user, _guid(ho_id, "HO id"))
    service.forget_url(node["ho_id"])
    _audit(request, user, "platform.ho.update", "ho", node["ho_id"], node["label"],
           f"Updated HO '{node['label']}'", body.model_dump())
    return node


@router.delete("/ho-nodes/{ho_id}")
def delete_ho_node(ho_id: str, request: Request, user: dict = Depends(require_super_admin)):
    ho_id = _guid(ho_id, "HO id")
    node = repository.get_node(ho_id)
    try:
        deleted = repository.delete_node(ho_id)
    except ValueError as ex:
        raise HTTPException(status_code=409, detail=str(ex))
    if deleted and node:
        _audit(request, user, "platform.ho.delete", "ho", ho_id, node["label"], f"Removed HO '{node['label']}'")
    return {"deleted": deleted}


def _node_or_404(ho_id: str) -> dict:
    node = repository.get_node(_guid(ho_id, "HO id"))
    if not node:
        raise HTTPException(status_code=404, detail="HO not found")
    return node


@router.post("/ho-nodes/{ho_id}/test")
def test_ho_node(ho_id: str, _: dict = Depends(require_super_admin)):
    return service.test_node(_node_or_404(ho_id))


@router.get("/ho-nodes/{ho_id}/remote-tenants")
def ho_remote_tenants(ho_id: str, _: dict = Depends(require_super_admin)):
    node = _node_or_404(ho_id)
    try:
        tenants = service.remote_tenants(node)
    except Exception as ex:
        raise HTTPException(status_code=502, detail=f"Could not read tenants from '{node['label']}': {ex}")
    linked = {l["tenant_id"]: l for l in repository.list_links()}
    for t in tenants:
        link = linked.get(t["tenant_id"])
        t["linked_ho_id"] = link["ho_id"] if link else None
        t["linked_ho_label"] = link["ho_label"] if link else None
    return {"ho": _node_summary(node), "tenants": tenants}


# ---- tenant links -----------------------------------------------------------------------

@router.get("/tenants")
def list_tenant_links(_: dict = Depends(require_super_admin)):
    links = repository.list_links()
    linked = {l["tenant_id"] for l in links}
    # This HO's own tenants that aren't registered yet, so they can be linked.
    unlinked_local = [t for t in service._local_tenants() if t["tenant_id"] not in linked]
    return {"tenants": links, "unlinked_local": unlinked_local}


@router.put("/tenants/{tenant_id}")
def save_tenant_link(tenant_id: str, body: TenantLinkRequest, request: Request,
                     user: dict = Depends(require_super_admin)):
    tenant_id = _guid(tenant_id, "tenant id")
    body.ho_id = _guid(body.ho_id, "HO id")
    if not repository.get_node(body.ho_id):
        raise HTTPException(status_code=422, detail="Unknown HO")
    existed = repository.get_link(tenant_id) is not None
    link = repository.save_link(tenant_id, body.model_dump(), _actor(user))
    meta = body.model_dump(exclude={"db_password"})
    meta["db_password_changed"] = body.db_password is not None
    _audit(request, user, "platform.tenant.update" if existed else "platform.tenant.create", "tenant",
           tenant_id, link["tenant_name"],
           f"{'Updated' if existed else 'Registered'} tenant '{link['tenant_name']}' on HO '{link['ho_label']}'", meta)
    return link


@router.delete("/tenants/{tenant_id}")
def delete_tenant_link(tenant_id: str, request: Request, user: dict = Depends(require_super_admin)):
    tenant_id = _guid(tenant_id, "tenant id")
    link = repository.get_link(tenant_id)
    deleted = repository.delete_link(tenant_id)
    if deleted and link:
        _audit(request, user, "platform.tenant.delete", "tenant", tenant_id, link["tenant_name"],
               f"Removed tenant link '{link['tenant_name']}'")
    return {"deleted": deleted}


@router.post("/tenants/import")
def import_tenants(body: ImportTenantsRequest, request: Request, user: dict = Depends(require_super_admin)):
    """Link tenants that an HO already holds, taking code/name/DB names from it."""
    node = _node_or_404(body.ho_id)
    try:
        remote = {t["tenant_id"]: t for t in service.remote_tenants(node)}
    except Exception as ex:
        raise HTTPException(status_code=502, detail=f"Could not read tenants from '{node['label']}': {ex}")
    imported = []
    for raw_id in body.tenant_ids:
        tid = _guid(raw_id, "tenant id")
        t = remote.get(tid)
        if not t:
            continue
        existing = repository.get_link(tid) or {}
        data = {
            "tenant_code": t.get("tenant_code") or existing.get("tenant_code") or tid[:8],
            "tenant_name": (t.get("tenant_name") or "").strip() or t.get("tenant_code") or tid[:8],
            "ho_id": node["ho_id"],
            "db_server": existing.get("db_server"),
            "db_database": existing.get("db_database") or t.get("db_name"),
            "db_auth_mode": existing.get("db_auth_mode") or "SQL",
            "db_username": existing.get("db_username"),
            "db_password": None,
            "legacy_db_name": t.get("legacy_db_name") or existing.get("legacy_db_name"),
            "is_active": t.get("is_active", True) is not False,
            "notes": existing.get("notes"),
        }
        imported.append(repository.save_link(tid, data, _actor(user)))
    _audit(request, user, "platform.tenant.import", "ho", node["ho_id"], node["label"],
           f"Linked {len(imported)} tenant(s) from HO '{node['label']}'",
           {"tenant_ids": [l["tenant_id"] for l in imported]})
    return {"imported": imported}


@router.post("/tenants/test-db")
def test_tenant_db(body: TestDbRequest, _: dict = Depends(require_super_admin)):
    password = body.db_password
    if password is None and body.tenant_id:
        password = repository.link_db_password(_guid(body.tenant_id, "tenant id"))
    return service.test_db(body.model_dump(), password)


# ---- users (created here, pushed to the HO that owns the tenant) -------------------------

from modules.platform_hub import users as platform_users  # noqa: E402


class PlatformUserRequest(BaseModel):
    user_id: str | None = None
    username: str = Field(min_length=3, max_length=50)
    first_name: str = ""
    last_name: str = ""
    tenant_id: str
    is_active: bool = True
    password: str | None = None
    force_password_change: bool = True
    assignments: list[dict] = []


class PlatformUserPasswordRequest(BaseModel):
    tenant_id: str
    password: str | None = None
    force_password_change: bool = True


class PlatformUserStatusRequest(BaseModel):
    tenant_id: str
    is_active: bool


@router.get("/users")
def list_platform_users(_: dict = Depends(require_super_admin)):
    return platform_users.list_all()


@router.get("/user-roles")
def platform_user_roles(tenant_id: str, _: dict = Depends(require_super_admin)):
    return platform_users.roles_for(tenant_id)


@router.post("/users")
def save_platform_user(body: PlatformUserRequest, request: Request, user: dict = Depends(require_super_admin)):
    result = platform_users.upsert(body.model_dump())
    _audit(request, user, "platform.user.save", "user", str((result.get("user") or {}).get("user_id") or ""),
           body.username,
           f"{'Created' if result.get('created') else 'Updated'} user '{body.username}' on tenant {body.tenant_id}",
           body.model_dump(exclude={"password"}))
    return result


@router.post("/users/{user_id}/password")
def set_platform_user_password(user_id: str, body: PlatformUserPasswordRequest, request: Request,
                               user: dict = Depends(require_super_admin)):
    result = platform_users.set_password(body.tenant_id, _guid(user_id, "user id"), body.password,
                                         body.force_password_change)
    _audit(request, user, "platform.user.password", "user", user_id, user_id, "Password changed by platform admin")
    return result


@router.patch("/users/{user_id}/status")
def set_platform_user_status(user_id: str, body: PlatformUserStatusRequest, request: Request,
                             user: dict = Depends(require_super_admin)):
    result = platform_users.set_active(body.tenant_id, _guid(user_id, "user id"), body.is_active)
    _audit(request, user, "platform.user.status", "user", user_id, user_id,
           f"User {'enabled' if body.is_active else 'disabled'} by platform admin")
    return result
