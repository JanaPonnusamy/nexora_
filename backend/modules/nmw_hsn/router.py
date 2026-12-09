"""NMW HSN check API (MediQ Tools > NMW HSN Check). Super admin only, NMW only.

GET  /status  - can this HO reach NMW's live DB directly
GET  /report  - bad-HSN sale lines, products with a suggested HSN, pending
                bills whose line HSN differs from the product master
GET  /hsn     - search valid HSN rows to pick a replacement
POST /apply   - user-triggered fix: Products.HSNId and/or
                ProductSaleInformation.SalHSNId only (see repository.py)
"""

from datetime import date, timedelta
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from dependencies.store_scope import require_super_admin
from modules.nmw_hsn import repository as repo

router = APIRouter(prefix="/api/nmw-hsn", tags=["NMW HSN Check"])


def _range(date_from: Optional[date], date_to: Optional[date]):
    today = date.today()
    date_to = date_to or today
    date_from = date_from or (today.replace(day=1) - timedelta(days=1)).replace(day=1)
    if date_from > date_to:
        raise HTTPException(status_code=400, detail="From date is after To date.")
    return date_from, date_to


def _series(series: str):
    return [s.strip().upper() for s in (series or "").split(",") if s.strip()]


def _live(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Could not reach the NMW database: {exc}")


@router.get("/status")
def get_status(_user: dict = Depends(require_super_admin)):
    return _live(repo.status)


@router.get("/report")
def get_report(date_from: Optional[date] = None, date_to: Optional[date] = None, series: str = "",
               _user: dict = Depends(require_super_admin)):
    date_from, date_to = _range(date_from, date_to)
    bad_lines, mismatch, products, hsn, irn = _live(repo.report, date_from, date_to, _series(series))

    def hsn_of(hid):
        h = hsn.get(hid) or {}
        return h.get("hsn")

    fixes = {}
    for r in bad_lines:
        r["has_irn"] = bool(r["has_irn"])
        p = products.get(r["product_code"]) or {}
        key = (r["product_code"], r["line_hsn_id"])
        f = fixes.setdefault(key, {
            "product_code": r["product_code"], "product_name": r["product_name"],
            "tax_code": p.get("tax_code"), "tax_name": p.get("tax_name"),
            "from_hsn_id": r["line_hsn_id"], "from_hsn": r["line_hsn"],
            "product_hsn_id": p.get("hsn_id"), "product_hsn": p.get("hsn"),
            "product_hsn_bad": repo.is_bad_hsn(p.get("hsn")), "bills": set(), "lines": 0, "reason": "bad",
        })
        f["bills"].add(r["bill_number"])
        f["lines"] += r["lines"]
    for r in mismatch:
        p = products.get(r["product_code"]) or {}
        key = (r["product_code"], r["line_hsn_id"])
        f = fixes.setdefault(key, {
            "product_code": r["product_code"], "product_name": r["product_name"],
            "tax_code": p.get("tax_code"), "tax_name": p.get("tax_name"),
            "from_hsn_id": r["line_hsn_id"], "from_hsn": r["line_hsn"],
            "product_hsn_id": p.get("hsn_id"), "product_hsn": p.get("hsn"),
            "product_hsn_bad": repo.is_bad_hsn(p.get("hsn")), "bills": set(), "lines": 0, "reason": "mismatch",
        })
        f["bills"].add(r["bill_number"])
        f["lines"] += r["lines"]

    for f in fixes.values():
        p = products.get(f["product_code"]) or {}
        if not f["product_hsn_bad"] and f["product_hsn_id"] != f["from_hsn_id"]:
            sid, why = f["product_hsn_id"], "product master"
        elif p.get("last_good_hsn_id"):
            sid, why = p["last_good_hsn_id"], "last valid HSN it was billed with"
        else:
            sid, why = None, "no valid HSN in its history - pick one"
        f.update(suggested_hsn_id=sid, suggested_hsn=hsn_of(sid), suggested_from=why,
                 update_product=bool(f["product_hsn_bad"]), bills=sorted(f["bills"]))

    for r in mismatch:
        r["product_hsn"] = hsn_of(r["product_hsn_id"])
    return {
        "date_from": date_from, "date_to": date_to, "series": _series(series),
        "bills_in_range": irn["bills"], "bills_without_irn": irn["no_irn"],
        "fixes": sorted(fixes.values(), key=lambda f: (f["reason"], -f["lines"])),
        "bad_lines": bad_lines, "mismatch_lines": mismatch,
    }


@router.get("/hsn")
def find_hsn(q: str = Query("", max_length=60), _user: dict = Depends(require_super_admin)):
    return _live(repo.search_hsn, q)


class FixItem(BaseModel):
    product_code: int
    from_hsn_id: Optional[int] = None
    to_hsn_id: int
    update_product: bool = False


class ApplyRequest(BaseModel):
    date_from: date
    date_to: date
    series: List[str] = []
    items: List[FixItem]


@router.post("/apply")
def apply(body: ApplyRequest, user: dict = Depends(require_super_admin)):
    if not body.items:
        raise HTTPException(status_code=400, detail="Nothing selected.")
    if any(i.from_hsn_id == i.to_hsn_id for i in body.items):
        raise HTTPException(status_code=400, detail="New HSN is the same as the current one.")
    date_from, date_to = _range(body.date_from, body.date_to)
    actor = user.get("username") or user.get("sub") or "?"
    results, backups = _live(repo.apply_fix, [i.model_dump() if hasattr(i, "model_dump") else i.dict() for i in body.items],
                             date_from, date_to, [s.strip().upper() for s in body.series if s.strip()], actor)
    return {"results": results, "backups": backups}
