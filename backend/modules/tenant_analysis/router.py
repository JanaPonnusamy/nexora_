"""Tenant Analysis API (MediQ "Tenant Analysis" page). Super admin only.

GET  /api/tenant-analysis/status?tenant_id=     stores' last sync, settings, recent runs
POST /api/tenant-analysis/runs                  {tenant_id, wait_for_sync, sections} -> run (one open run per tenant;
                                                sections = report keys from /status, empty = the tenant's default)
GET  /api/tenant-analysis/runs/{run_id}         one run (status, summary, log)
GET  /api/tenant-analysis/runs/{run_id}/file/{pdf|xlsx}
GET  /api/tenant-analysis/settings?tenant_id=   /  PUT (same body keys as the settings)
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dependencies.store_scope import assert_tenant_access, require_super_admin
from modules.tenant_analysis import service

router = APIRouter(prefix="/api/tenant-analysis", tags=["Tenant Analysis"])

_TYPES = {"pdf": "application/pdf", "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}


class RunRequest(BaseModel):
    tenant_id: str
    wait_for_sync: bool = False
    sections: Optional[list] = None
    options: Optional[dict] = None      # lowmargin_from / lowmargin_to (YYYY-MM-DD), lowmargin_bands, lowmargin_min_sale


class SettingsRequest(BaseModel):
    own_supplier_pattern: Optional[str] = None
    store_names: Optional[dict] = None
    warehouses: Optional[list] = None
    nil_min_bills: Optional[int] = None
    nil_recent_days: Optional[int] = None
    rate_days: Optional[int] = None
    auto_daily_time: Optional[str] = None
    wait_timeout_minutes: Optional[int] = None
    sections: Optional[list] = None
    high_discount_pattern: Optional[str] = None
    sister_supplier_pattern: Optional[str] = None
    excess_keep_days: Optional[int] = None
    month_count: Optional[int] = None
    salesman_min_bills: Optional[int] = None
    supplier_days: Optional[int] = None
    supplier_top: Optional[int] = None


def _who(user):
    return user.get("username") or user.get("sub") or "user"


def _tenant(user, tenant_id):
    assert_tenant_access(user, tenant_id)
    return tenant_id


@router.get("/status")
def get_status(tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    try:
        return service.status(_tenant(user, tenant_id))
    except ValueError as ex:
        raise HTTPException(status_code=404, detail=str(ex))


@router.post("/runs")
def create_run(body: RunRequest, user: dict = Depends(require_super_admin)):
    try:
        run, created = service.start(_tenant(user, body.tenant_id), _who(user), body.wait_for_sync, sections=body.sections,
                                     options=body.options)
    except ValueError as ex:
        raise HTTPException(status_code=404, detail=str(ex))
    return {"created": created, "run": run}


@router.get("/runs/{run_id}")
def get_run(run_id: str, user: dict = Depends(require_super_admin)):
    run = service.get_run(run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    _tenant(user, run["tenant_id"])
    return run


@router.get("/runs/{run_id}/file/{kind}")
def get_file(run_id: str, kind: str, user: dict = Depends(require_super_admin)):
    if kind not in _TYPES:
        raise HTTPException(status_code=404, detail="Unknown file type")
    run = service.get_run(run_id, with_paths=True)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    _tenant(user, run["tenant_id"])
    path = run.get(f"{kind}_path")
    if not path or not os.path.isfile(path):
        raise HTTPException(status_code=404, detail="File not available for this run")
    return FileResponse(path, media_type=_TYPES[kind], filename=os.path.basename(path))


class ProfileRequest(BaseModel):
    tenant_id: str
    name: str
    scope: str = "user"                  # "user" = only me, "tenant" = every super admin of the tenant
    is_default: bool = False
    profile_id: Optional[str] = None
    body: dict = {}                      # {"sections": [...], "section_opts": {...}}


@router.get("/profiles")
def get_profiles(tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    return {"profiles": service.profiles(_tenant(user, tenant_id), _who(user))}


@router.post("/profiles")
def post_profile(body: ProfileRequest, user: dict = Depends(require_super_admin)):
    pid = service.save_profile(_tenant(user, body.tenant_id), _who(user), body.name, body.scope, body.body, body.is_default, body.profile_id)
    return {"profile_id": pid}


@router.delete("/profiles/{profile_id}")
def remove_profile(profile_id: str, tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    if not service.delete_profile(_tenant(user, tenant_id), _who(user), profile_id):
        raise HTTPException(status_code=404, detail="Profile not found")
    return {"deleted": profile_id}


@router.get("/settings")
def get_settings(tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    return service.settings_for(_tenant(user, tenant_id))


@router.put("/settings")
def put_settings(body: SettingsRequest, tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    try:
        return service.save_settings(_tenant(user, tenant_id), body.dict(exclude_none=True), _who(user))
    except Exception as ex:
        raise HTTPException(status_code=400, detail=f"Settings not saved: {ex}")
