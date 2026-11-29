import threading
import time
from datetime import date as _date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from dependencies.auth import get_current_user
from dependencies.store_scope import assert_tenant_access
from modules.procurement.reports.excel_exporter import ExcelExporter
from modules.procurement.reports.report_service import ReportService

router = APIRouter(prefix="/reports", tags=["Procurement Reports"])

report_service = ReportService()

# Short read-through cache for the two Dashboard reports (month KPIs ~10 s and
# daily summary ~25 s cold). Several users opening the dashboard within a few
# minutes then share ONE query instead of each re-running it; a per-key lock
# makes concurrent first requests wait for that one run. Per process, in
# memory; the data only changes when stores sync, so minutes-old is fine.
_DASH_TTL_SECONDS = 5 * 60
_DAILY_TTL_SECONDS = 10 * 60
_CACHE_MAX_KEYS = 200
_cache: dict = {}
_cache_locks: dict = {}
_cache_guard = threading.Lock()


def _cached(key, ttl, compute):
    hit = _cache.get(key)
    if hit and time.time() - hit[0] < ttl:
        return hit[1]
    with _cache_guard:
        lock = _cache_locks.setdefault(key, threading.Lock())
    with lock:
        hit = _cache.get(key)
        if hit and time.time() - hit[0] < ttl:
            return hit[1]
        value = compute()
        _cache[key] = (time.time(), value)
        if len(_cache) > _CACHE_MAX_KEYS:
            oldest = sorted(_cache.items(), key=lambda kv: kv[1][0])[: len(_cache) - _CACHE_MAX_KEYS]
            for k, _ in oldest:
                _cache.pop(k, None)
        return value


@router.get("/health")
def health():
    return {"status": "ok", "timestamp": datetime.now().isoformat()}


@router.get("/dashboard")
def dashboard(
    tenant_id: str = Query(...),
    from_month: str = Query(...),
    to_month: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    return _cached(
        ("dashboard", str(tenant_id).upper(), from_month, to_month, str(source).upper()),
        _DASH_TTL_SECONDS,
        lambda: report_service.dashboard(tenant_id, from_month, to_month, source),
    )


@router.get("/store-analysis")
def store_analysis(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    from_month: Optional[str] = Query(None),
    to_month: Optional[str] = Query(None),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    if not from_month or not to_month:
        now = datetime.now()
        to_month = f"{now.year}-{str(now.month).zfill(2)}"
        from_month = f"{now.year - 1}-{str(now.month).zfill(2)}"
    return report_service.store_analysis(tenant_id, store_id, from_month, to_month, source)


@router.get("/compare")
def compare(
    tenant_id: str = Query(...),
    month_a: str = Query(...),
    month_b: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    return report_service.compare(tenant_id, month_a, month_b, source)


@router.get("/compare/export.xlsx")
def compare_excel(
    tenant_id: str = Query(...),
    month_a: str = Query(...),
    month_b: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    payload = report_service.compare(tenant_id, month_a, month_b, source)
    rows = list(payload["stores"])
    if payload.get("summary"):
        rows.append({
            "Store": "TOTAL",
            "StoreCode": "",
            "StoreId": "",
            "Status": "",
            **payload["summary"],
        })
    content = ExcelExporter.build_workbook(rows, "Month Compare")
    filename = f"Month_Compare_{month_a}_vs_{month_b}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/dashboard/export.xlsx")
def dashboard_excel(
    tenant_id: str = Query(...),
    from_month: str = Query(...),
    to_month: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    payload = report_service.dashboard(tenant_id, from_month, to_month, source)
    content = ExcelExporter.build_workbook(payload["stores"], "Store Summary")
    filename = f"All_Store_Summary_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/store-analysis/export.xlsx")
def store_analysis_excel(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    from_month: str = Query(...),
    to_month: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    payload = report_service.store_analysis(tenant_id, store_id, from_month, to_month, source)
    content = ExcelExporter.build_workbook(payload["rows"], "Monthly Analysis")
    filename = (
        f"{payload['store_code']}_Monthly_Analysis_"
        f"{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    )
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


METRICS = ("Sales", "Purchase", "GP", "GPPercent", "ClosingStock", "PendingAmount", "AvgDailySales")


@router.get("/matrix")
def matrix(
    tenant_id: str = Query(...),
    from_month: str = Query(...),
    to_month: str = Query(...),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    return report_service.matrix(tenant_id, from_month, to_month, source)


@router.get("/matrix/export.xlsx")
def matrix_excel(
    tenant_id: str = Query(...),
    from_month: str = Query(...),
    to_month: str = Query(...),
    metric: str = Query("Sales"),
    source: str = Query("NEXORA"),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    if metric not in METRICS:
        metric = "Sales"
    payload = report_service.matrix(tenant_id, from_month, to_month, source)
    rows = []
    for s in payload["stores"]:
        if s.get("Status") != "Success":
            continue
        row = {"Store": s["Store"], "Code": s["StoreCode"]}
        for c in s["Months"]:
            row[c["Month"]] = c[metric]
        row.update({"Total Sales": s["TotalSales"], "Avg Monthly Sales": s["AvgMonthlySales"],
                    "Trend %": s["TrendPercent"], "Share %": s.get("SharePercent", 0)})
        rows.append(row)
    total = {"Store": "TOTAL", "Code": ""}
    for t in payload["totals"]:
        total[t["Month"]] = t[metric]
    total["Total Sales"] = payload["summary"]["TotalSales"]
    rows.append(total)
    content = ExcelExporter.build_workbook(rows, f"Monthly {metric}")
    filename = f"Monthly_{metric}_Matrix_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/daily-summary")
def daily_summary(
    tenant_id: str = Query(...),
    date: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
):
    """Previous-day (default) sales per store, split by bill series, plus the
    stock-correction (series SA) value. Final after 09:30."""
    assert_tenant_access(current_user, tenant_id)
    # No date = "the previous day", which moves at midnight: key on today too.
    return _cached(
        ("daily", str(tenant_id).upper(), date or f"default:{_date.today().isoformat()}"),
        _DAILY_TTL_SECONDS,
        lambda: report_service.daily_summary(tenant_id, date),
    )


@router.get("/daily-summary/export.xlsx")
def daily_summary_excel(
    tenant_id: str = Query(...),
    date: Optional[str] = Query(None),
    current_user: dict = Depends(get_current_user),
):
    assert_tenant_access(current_user, tenant_id)
    p = report_service.daily_summary(tenant_id, date)
    rows = []
    for s in p["stores"]:
        row = {"Store": s["Store"], "Code": s["StoreCode"]}
        for k in p["series"]:
            row[f"Series {k}"] = s["Series"].get(k, {}).get("Amount", 0)
        row.update({
            "Total Sales": s["Sales"], "Bills": s["Bills"], "GP": s["GP"], "GP %": s["GPPercent"],
            "vs Prev Day %": s["VsPrevPercent"], "vs Same Day Last Week %": s["VsWeekPercent"],
            "Stock Correction Value": s["Correction"]["Value"],
            "Stock Correction Cost": s["Correction"]["Cost"],
            "Stock Correction Qty": s["Correction"]["Qty"],
        })
        rows.append(row)
    total = {"Store": "TOTAL", "Code": ""}
    for k in p["series"]:
        total[f"Series {k}"] = p["series_totals"][k]["Amount"]
    total.update({"Total Sales": p["summary"]["Sales"], "Bills": p["summary"]["Bills"],
                  "GP": p["summary"]["GP"], "GP %": p["summary"]["GPPercent"],
                  "Stock Correction Value": p["summary"]["CorrectionValue"]})
    rows.append(total)
    content = ExcelExporter.build_workbook(rows, "Daily Summary")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Daily_Summary_{p["date"]}.xlsx"'},
    )
