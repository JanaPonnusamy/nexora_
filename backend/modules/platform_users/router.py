"""User management on THIS HO for the platform HO (federated super admin) or a
local super admin. See service.py."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from dependencies.store_scope import require_super_admin
from modules.platform_users import service

router = APIRouter(prefix="/api/platform-users", tags=["Platform Users"])


class Assignment(BaseModel):
    store_id: str
    role_name: str


class UserBody(BaseModel):
    user_id: str | None = None
    username: str = Field(min_length=3, max_length=50)
    first_name: str = ""
    last_name: str = ""
    tenant_id: str
    is_active: bool = True
    password: str | None = None
    force_password_change: bool = True
    assignments: list[Assignment] = []


class PasswordBody(BaseModel):
    password: str | None = None
    force_password_change: bool = True


class StatusBody(BaseModel):
    is_active: bool


def _run(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except service.UserError as ex:
        raise HTTPException(status_code=422, detail=str(ex))


@router.get("/roles")
def roles(_: dict = Depends(require_super_admin)):
    return {"roles": service.list_roles()}


@router.get("/users")
def users(tenant_ids: str | None = None, _: dict = Depends(require_super_admin)):
    ids = [t.strip() for t in (tenant_ids or "").split(",") if t.strip()]
    return {"users": service.list_users(ids or None)}


@router.post("/users")
def upsert(body: UserBody, _: dict = Depends(require_super_admin)):
    return _run(service.upsert_user, body.model_dump())


@router.post("/users/{user_id}/password")
def password(user_id: str, body: PasswordBody, _: dict = Depends(require_super_admin)):
    return _run(service.set_password, user_id, body.password, body.force_password_change)


@router.patch("/users/{user_id}/status")
def status(user_id: str, body: StatusBody, _: dict = Depends(require_super_admin)):
    return _run(service.set_active, user_id, body.is_active)
