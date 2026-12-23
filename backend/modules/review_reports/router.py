"""Review reports API (MediQ "Review Reports" page). Super admin only.

GET  /api/review-reports/status?tenant_id=                        available here?, default parameters, recent runs
POST /api/review-reports/runs                                     {tenant_id, date, month, month_a, month_b} -> run (one at a time on the HO)
GET  /api/review-reports/runs/{run_id}?tenant_id=                 one run (status, step, files)
GET  /api/review-reports/runs/{run_id}/file?tenant_id=&name=      one file of a finished run
GET  /api/review-reports/runs/{run_id}/zip?tenant_id=             every file of a finished run in one zip
"""
from __future__ import annotations

import mimetypes
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel

from dependencies.store_scope import assert_tenant_access, require_super_admin
from modules.review_reports import service

router = APIRouter(prefix="/api/review-reports", tags=["Review Reports"])


class RunRequest(BaseModel):
    tenant_id: str
    date: Optional[str] = None          # YYYY-MM-DD review date, default today
    month: Optional[str] = None         # YYYY-MM salesman / supplier / RG month, default the last full month
    month_a: Optional[str] = None       # YYYY-MM Monthly Sales Analysis compare base, default 2025-04
    month_b: Optional[str] = None       # YYYY-MM compare month, default `month`


def _who(user):
    return user.get("username") or user.get("sub") or "user"


def _tenant(user, tenant_id):
    assert_tenant_access(user, tenant_id)
    return tenant_id


@router.get("/status")
def get_status(tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    return service.status(_tenant(user, tenant_id))


@router.post("/runs")
def create_run(body: RunRequest, user: dict = Depends(require_super_admin)):
    try:
        run, created = service.start(_tenant(user, body.tenant_id), _who(user), body.date, body.month, body.month_a, body.month_b)
    except ValueError as ex:
        raise HTTPException(status_code=400, detail=str(ex))
    return {"created": created, "run": run}


@router.get("/runs/{run_id}")
def get_run(run_id: str, tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    run = service.get_run(_tenant(user, tenant_id), run_id)
    if not run:
        raise HTTPException(status_code=404, detail="Run not found")
    return run


@router.get("/runs/{run_id}/file")
def get_file(run_id: str, tenant_id: str = Query(...), name: str = Query(...), user: dict = Depends(require_super_admin)):
    path = service.file_path(_tenant(user, tenant_id), run_id, name)
    if not path:
        raise HTTPException(status_code=404, detail="File not available")
    return FileResponse(path, media_type=mimetypes.guess_type(path.name)[0] or "application/octet-stream", filename=path.name)


@router.get("/runs/{run_id}/zip")
def get_zip(run_id: str, tenant_id: str = Query(...), user: dict = Depends(require_super_admin)):
    path = service.zip_path(_tenant(user, tenant_id), run_id)
    if not path:
        raise HTTPException(status_code=404, detail="Run not finished")
    return FileResponse(path, media_type="application/zip", filename=path.name)
