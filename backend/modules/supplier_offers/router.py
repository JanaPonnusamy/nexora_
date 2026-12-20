"""Supplier Offer List API (/api/supplier-offers). Reads: anyone with access to the tenant. Rebuild, file import
and settings: purchase manager or admin."""
from __future__ import annotations

import json
import logging
import re

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel

from dependencies.auth import get_current_user
from dependencies.store_scope import assert_tenant_access, has_unrestricted_scope, is_super_admin
from modules.supplier_offers import file_import, purchase_report, repository, service

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/supplier-offers", tags=["Supplier Offers"])
MAX_FILE = 20 * 1024 * 1024


def _actor(user):
    return str(user.get("username") or user.get("sub") or "")


def _can_write(user):
    names = [str(r or "").lower() for r in (user.get("role_names") or [])]
    return is_super_admin(user) or has_unrestricted_scope(user) or any("admin" in n or "purchase" in n for n in names)


def _writer(user):
    if not _can_write(user):
        raise HTTPException(status_code=403, detail="Only a purchase manager or an admin can change the offer list.")


def _value(v):
    if hasattr(v, "isoformat"):
        return v.isoformat()
    if hasattr(v, "as_tuple"):          # Decimal
        return float(v)
    if hasattr(v, "item") and not isinstance(v, (str, bytes)):   # numpy scalar
        return v.item()
    return v


def _clean(rows):
    return [{k: _value(v) for k, v in r.items()} for r in rows]


def _report_reader(user, tenant_id):
    assert_tenant_access(user, tenant_id)
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="The Offer Purchase Report is for super admins.")


@router.get("/offers")
def offers(tenant_id: str, source: str = "", search: str = "", user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    source = source.upper() if source.upper() in repository.SOURCES else ""
    return {"items": _clean(repository.list_offers(tenant_id, source, search)), "counts": _clean(repository.offer_counts(tenant_id)),
            "settings": repository.settings(tenant_id), "can_edit": _can_write(user)}


@router.get("/suppliers")
def suppliers(tenant_id: str, user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    return {"suppliers": repository.supplier_list(tenant_id)}


@router.post("/refresh")
def refresh(tenant_id: str, user: dict = Depends(get_current_user)):
    """Rebuild the offers seen on our own purchases and on the supplier stock lists."""
    assert_tenant_access(user, tenant_id)
    _writer(user)
    out = service.refresh(tenant_id, _actor(user))
    out["counts"] = _clean(out["counts"])
    return out


@router.get("/central")
def central(tenant_id: str, user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    out = service.central_list(tenant_id)
    out["items"] = _clean(out["items"])
    return out


@router.get("/missed")
def missed(tenant_id: str, user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    out = service.missed(tenant_id)
    out["items"] = _clean(out["items"])
    return out


@router.post("/import/preview")
async def import_preview(tenant_id: str = Form(...), file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    _writer(user)
    raw = await file.read()
    if len(raw) > MAX_FILE:
        raise HTTPException(status_code=413, detail="File is larger than 20 MB.")
    try:
        return file_import.preview(raw, file.filename)
    except Exception as exc:  # noqa: BLE001 - a bad file is the user's to fix
        logger.exception("[SUPPLIER_OFFERS] preview failed")
        raise HTTPException(status_code=400, detail=f"Could not read the file: {exc}")


@router.post("/import")
async def import_file(tenant_id: str = Form(...), supplier_code: str = Form(...), supplier_name: str = Form(""),
                      mapping_json: str = Form(...), file: UploadFile = File(...), user: dict = Depends(get_current_user)):
    """Replace this supplier's FILE offers with the offers in the file."""
    assert_tenant_access(user, tenant_id)
    _writer(user)
    supplier_code = re.sub(r"\s+", " ", supplier_code or "").strip()
    if not supplier_code:
        raise HTTPException(status_code=422, detail="Pick the supplier the offer list belongs to.")
    try:
        mapping = {k: int(v) for k, v in json.loads(mapping_json or "{}").items() if v not in (None, "")}
    except (ValueError, TypeError):
        raise HTTPException(status_code=422, detail="Bad column mapping.")
    if "product_name" not in mapping or not ({"scheme"} <= set(mapping) or {"base_qty", "free_qty"} <= set(mapping) or {"free_qty", "scheme"} <= set(mapping)):
        raise HTTPException(status_code=422, detail="Map the product name and the offer (one 'Offer' column like 10+1, or buy qty + free qty).")
    raw = await file.read()
    if len(raw) > MAX_FILE:
        raise HTTPException(status_code=413, detail="File is larger than 20 MB.")
    rows, skipped = file_import.parse_offers(raw, file.filename, mapping, supplier_code, supplier_name.strip() or supplier_code)
    if not rows:
        raise HTTPException(status_code=422, detail="No offer rows found with this mapping (nothing was changed).")
    n = repository.replace_offers(tenant_id, "FILE", rows, _actor(user), supplier_code=supplier_code)
    return {"imported": n, "skipped": skipped}


class Settings(BaseModel):
    lot_days: int = 45
    exclude_days: int = 90
    purchase_days: int = 90
    own_supplier_pattern: str = ""


@router.put("/settings")
def put_settings(tenant_id: str, body: Settings, user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can change the offer rules.")
    values = body.dict()
    for k, lo, hi in (("lot_days", 7, 180), ("exclude_days", 0, 365), ("purchase_days", 14, 365)):
        if not lo <= values[k] <= hi:
            raise HTTPException(status_code=422, detail=f"{k} must be between {lo} and {hi}.")
    try:
        re.compile(values["own_supplier_pattern"] or "")
    except re.error:
        raise HTTPException(status_code=422, detail="Own-group supplier pattern is not a valid pattern.")
    repository.save_settings(tenant_id, values, _actor(user))
    return repository.settings(tenant_id)


# ------------------------------------------------------------------ Admin Reports: Offer Purchase Report
_REPORT_LISTS = ("lines", "store_vs_store", "central", "by_store", "by_supplier", "by_month", "by_source")


@router.get("/purchase-report")
def offer_purchase_report(tenant_id: str, days: int = Query(90, ge=7, le=365), user: dict = Depends(get_current_user)):
    """Every purchase line of the period: bought with the known offer, with a smaller one, without it, or via central supply."""
    _report_reader(user, tenant_id)
    rep = purchase_report.build(tenant_id, days)
    for k in _REPORT_LISTS:
        rep[k] = _clean(rep[k])
    rep["summary"] = _clean([rep["summary"]])[0] if rep["summary"] else {}
    return rep


@router.get("/purchase-report/export.xlsx")
def offer_purchase_report_excel(tenant_id: str, days: int = Query(90, ge=7, le=365), user: dict = Depends(get_current_user)):
    _report_reader(user, tenant_id)
    rep = purchase_report.build(tenant_id, days)
    code = repository.tenant_code(tenant_id) or "tenant"
    content = purchase_report.to_excel(rep, code)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="Offer_Purchase_Report_{code}_{rep["since"]}_{days}d.xlsx"'})
