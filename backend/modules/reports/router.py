"""Reports API — read-only store reports over the synced `sync.*` data.

Ported from the legacy WinForms Reports module. Every report is scoped by a
single tenant + store and (where applicable) a date range. No writes.
"""

from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from dependencies.auth import get_current_user
from dependencies.store_scope import assert_store_access, assert_tenant_access
from modules.procurement.reports.excel_exporter import ExcelExporter
from modules.reports import rg_sales, service
from modules.reports.schemas import ReportResult

router = APIRouter(prefix="/api/reports", tags=["Reports"])


@router.get("")
def list_reports():
    """Catalog of available reports + which inputs each one needs."""
    return service.catalog()


@router.get("/suppliers")
def report_suppliers(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    q: str = Query("", alias="q"),
    limit: int = Query(30, ge=1, le=100),
    current_user: dict = Depends(get_current_user),
):
    """Supplier lookup for the Non-Moving / Purchased-Not-Sold filters."""
    assert_store_access(current_user, tenant_id, store_id)
    return service.suppliers(tenant_id, store_id, q, limit)


@router.get("/non-moving/highlights", response_model=ReportResult)
def non_moving_highlights(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    dwell_days: int = Query(120),
    min_pur_age: int = Query(10),
    limit: int = Query(50, ge=1, le=200),
    current_user: dict = Depends(get_current_user),
):
    """Lean, TOP-N variant of the Non Moving report for rotating highlight panels."""
    assert_store_access(current_user, tenant_id, store_id)
    return service.non_moving_highlights(tenant_id, store_id, dwell_days, min_pur_age, limit)


@router.get("/non-moving/totals")
def non_moving_totals(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    sales_age: int = Query(90, ge=0),
    grn_age: int = Query(10, ge=0),
    current_user: dict = Depends(get_current_user),
):
    """Store-level non-moving + expiry valuation totals (cost+tax) and their
    share of total in-stock value, for the NM bar's summary readout."""
    assert_store_access(current_user, tenant_id, store_id)
    return service.non_moving_totals(tenant_id, store_id, sales_age, grn_age)


@router.get("/supplier-overview")
def supplier_overview(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None, description="Omit for every store of the tenant"),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    nm_days: int = Query(90, ge=1, le=720),
    expiry_days: int = Query(90, ge=1, le=720),
    current_user: dict = Depends(get_current_user),
):
    """Supplier-wise stock, sales, margin on sale and stock aging (non-moving,
    expiring soon, already expired)."""
    if store_id:
        assert_store_access(current_user, tenant_id, store_id)
    else:
        assert_tenant_access(current_user, tenant_id)
    return service.supplier_overview(tenant_id, store_id, from_date, to_date, nm_days, expiry_days)


@router.get("/supplier-overview/export.xlsx")
def supplier_overview_excel(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    nm_days: int = Query(90, ge=1, le=720),
    expiry_days: int = Query(90, ge=1, le=720),
    current_user: dict = Depends(get_current_user),
):
    if store_id:
        assert_store_access(current_user, tenant_id, store_id)
    else:
        assert_tenant_access(current_user, tenant_id)
    p = service.supplier_overview(tenant_id, store_id, from_date, to_date, nm_days, expiry_days)
    rows = [{
        "Supplier": r["Supplier"], "Items": r["Items"], "Stock Value": r["StockValue"],
        "Sales": r["Sales"], "Margin": r["Margin"], "Margin % on Sale": r["MarginPercent"],
        f"Non-Moving ({nm_days}d)": r["NonMovingValue"], "NM %": r["NonMovingPercent"],
        f"Expiring in {expiry_days}d": r["ExpiringValue"], "Expiring %": r["ExpiringPercent"],
        "Already Expired": r["ExpiredValue"], "Expired %": r["ExpiredPercent"],
        "At-Risk Total": r["AtRiskValue"], "At-Risk %": r["AtRiskPercent"],
        "Stock : Sales (days)": r["StockToSalesDays"],
        "Supplier Outstanding": r["Outstanding"], "Pending Invoices": r["PendingInvoices"],
        "Paid-up Stock": r["PaidUpStock"],
    } for r in p["rows"]]
    t = p["totals"]
    rows.append({"Supplier": "TOTAL", "Items": t["Items"], "Stock Value": t["StockValue"], "Sales": t["Sales"],
                 "Margin": t["Margin"], "Margin % on Sale": t["MarginPercent"],
                 f"Non-Moving ({nm_days}d)": t["NonMovingValue"], "NM %": t["NonMovingPercent"],
                 f"Expiring in {expiry_days}d": t["ExpiringValue"], "Expiring %": t["ExpiringPercent"],
                 "Already Expired": t["ExpiredValue"], "Expired %": t["ExpiredPercent"],
                 "At-Risk Total": t["AtRiskValue"], "At-Risk %": t["AtRiskPercent"],
                 "Supplier Outstanding": t["Outstanding"], "Pending Invoices": t["PendingInvoices"],
                 "Paid-up Stock": t["PaidUpStock"]})
    content = ExcelExporter.build_workbook(rows, "Supplier Overview")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Supplier_Overview_{from_date}_{to_date}.xlsx"'},
    )


def _sss_scope_guard(current_user, tenant_id, store_id, scope):
    if scope not in ("store", "whole", "both"):
        raise HTTPException(status_code=400, detail="scope must be store, whole or both")
    if scope == "store":
        if not store_id:
            raise HTTPException(status_code=400, detail="store_id is required for store scope")
        assert_store_access(current_user, tenant_id, store_id)
    else:
        assert_tenant_access(current_user, tenant_id)


@router.get("/supplier-stock-sales")
def supplier_stock_sales(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    scope: str = Query("whole", description="store | whole | both"),
    mode: str = Query("abstract", description="abstract | details"),
    current_user: dict = Depends(get_current_user),
):
    """Supplier-wise stock value, sales, margin and share of sales. Rows are
    fully ranked; the Others grouping (top 30, <=1% of sales) is applied by the
    caller so the 'show all' toggle needs no re-query."""
    _sss_scope_guard(current_user, tenant_id, store_id, scope)
    return service.supplier_stock_sales(tenant_id, store_id, from_date, to_date, scope, mode)


@router.get("/supplier-stock-sales/export.xlsx")
def supplier_stock_sales_excel(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    scope: str = Query("whole"),
    mode: str = Query("abstract"),
    show_all: bool = Query(False),
    current_user: dict = Depends(get_current_user),
):
    _sss_scope_guard(current_user, tenant_id, store_id, scope)
    p = service.supplier_stock_sales(tenant_id, store_id, from_date, to_date, scope, mode)
    rows = []

    def line(view, r, indent=False):
        out = {"View": view["label"]} if len(p["views"]) > 1 else {}
        out.update({
            "Supplier": ("    " if indent else "") + r["Supplier"], "Stock Value": r["StockValue"],
            "Sales": r["Sales"], "Margin": r["Margin"], "Margin %": r["MarginPercent"],
            "Sales Contribution %": r["SalesShare"],
        })
        rows.append(out)

    for view in p["views"]:
        for r in service.group_others(view["rows"], p["top_n"], show_all):
            line(view, r)
            if mode == "details":
                for s in r.get("stores", []):
                    line(view, s, indent=True)
                for m in r.get("members", []):
                    line(view, m, indent=True)
        line(view, view["totals"])
    content = ExcelExporter.build_workbook(rows, "Supplier Stock & Sales")
    return Response(
        content=content,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="Supplier_Stock_Sales_{from_date}_{to_date}.xlsx"'},
    )


@router.get("/rg-sales", response_model=ReportResult)
def rg_life_sales(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None, description="Omit for every retail store of the tenant"),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    view: str = Query("summary", description="summary | daily | products"),
    measure: str = Query("value", description="Per-store columns: value | qty | margin"),
    current_user: dict = Depends(get_current_user),
):
    """RG LIFESCIENCES sales with margin for a period: store summary, daily or
    product-wise, for all stores (store-wise columns) or one store."""
    if store_id:
        assert_store_access(current_user, tenant_id, store_id)
    else:
        assert_tenant_access(current_user, tenant_id)
    return rg_sales.sales_report(tenant_id, from_date, to_date, view, store_id, measure)


def _rg_sales_result(current_user, tenant_id, store_id, from_date, to_date, view, measure):
    if store_id:
        assert_store_access(current_user, tenant_id, store_id)
    else:
        assert_tenant_access(current_user, tenant_id)
    return rg_sales.sales_report(tenant_id, from_date, to_date, view, store_id, measure)


@router.get("/rg-sales/image.png")
def rg_life_sales_image(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    view: str = Query("summary"),
    measure: str = Query("value"),
    current_user: dict = Depends(get_current_user),
):
    """The RG Life Sales view as a PNG (download / WhatsApp)."""
    result = _rg_sales_result(current_user, tenant_id, store_id, from_date, to_date, view, measure)
    return Response(
        content=rg_sales.sales_render(result),
        media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="{rg_sales.sales_image_name(result)}"'},
    )


@router.get("/rg-sales/settings")
def rg_life_sales_settings(current_user: dict = Depends(get_current_user)):
    """The MD's name + mobile the report is sent to."""
    return rg_sales.sales_settings()


@router.put("/rg-sales/settings")
def save_rg_life_sales_settings(body: dict, current_user: dict = Depends(get_current_user)):
    return rg_sales.save_sales_settings(body.get("md_name"), body.get("md_phone"), current_user.get("username"))


@router.post("/rg-sales/send-md")
def rg_life_sales_send_md(
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    from_date: str = Query(..., alias="from"),
    to_date: str = Query(..., alias="to"),
    view: str = Query("summary"),
    measure: str = Query("value"),
    current_user: dict = Depends(get_current_user),
):
    """Send the view's image to the saved MD mobile from this server's WhatsApp."""
    result = _rg_sales_result(current_user, tenant_id, store_id, from_date, to_date, view, measure)
    return rg_sales.send_to_md(result)


@router.get("/eyrus-7day/stores")
def eyrus_stores(tenant_id: str = Query(...), current_user: dict = Depends(get_current_user)):
    """Retail stores for the RG 7-day sheet, each with its WhatsApp group."""
    assert_tenant_access(current_user, tenant_id)
    return rg_sales.stores(tenant_id)


@router.get("/eyrus-7day/image.png")
def eyrus_image(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
    """One store's RG 7-day sheet as a coloured PNG (download / WhatsApp)."""
    assert_store_access(current_user, tenant_id, store_id)
    result = rg_sales.build(tenant_id, store_id)
    return Response(
        content=rg_sales.render(result),
        media_type="image/png",
        headers={"Content-Disposition": f'attachment; filename="{rg_sales.image_name(result)}"'},
    )


@router.get("/{report_key}", response_model=ReportResult)
def run_report(
    report_key: str,
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    from_date: Optional[str] = Query(None, alias="from"),
    to_date: Optional[str] = Query(None, alias="to"),
    dwell_days: Optional[int] = Query(None),
    supplier_code: Optional[str] = Query(None),
    division_code: Optional[str] = Query(None),
    live: bool = Query(False, description="True = never substitute sample rows"),
    current_user: dict = Depends(get_current_user),
):
    assert_store_access(current_user, tenant_id, store_id)
    return service.run(
        report_key, tenant_id, store_id, from_date, to_date,
        dwell_days, supplier_code, division_code, live_only=live,
    )
