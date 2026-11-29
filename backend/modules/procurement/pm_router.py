from __future__ import annotations

"""HTTP routing for Purchase Manager operations (Sprint 2).

Mounted onto the module's main `router` (/api/procurement). Covers Workspace,
Supplier Queue, Supplier Assignment (single/bulk/change/remove) and Export.
"""

import json
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile

from dependencies.auth import get_current_user_optional, has_full_access
from dependencies.store_scope import assert_tenant_access
from modules.procurement.access import (
    get_current_user,
    require_procurement_admin,
    require_procurement_export,
    require_procurement_grn,
    require_procurement_workspace,
)
from modules.procurement import workspace_service
from modules.procurement import network_movement_service
from modules.procurement import supplier_service
from modules.procurement import supplier_stock_service
from modules.procurement import assignment_service
from modules.procurement import export_service
from modules.procurement import export_document_service
from modules.procurement import shelf_sort_service
from modules.procurement import supplier_reply_service
from modules.procurement import reconciliation_service
from modules.procurement import reconciliation_repository
from modules.procurement import pending_service
from modules.procurement import distribution_service
from modules.procurement import tenant_export_defaults_repository
from modules.procurement.pm_schemas import (
    PriceCheckRequest,
    FinalQtyUpdate, SkipRequest, ReviewedBy,
    AssignRequest, BulkAssignRequest, ChangeSupplierRequest, ExportRequest,
    ExportDocumentRequest, ShelfSortRequest, ShelfClassifyRequest, ShelfCategorySave,
    SupplierReplyImportRequest,
    GrnSubmit, PendingAdjust, ManualAdd, PendingBulk, SupplierSettingsUpdate,
    SupplierExportSettingsUpdate, DontConsiderUpdate,
    TenantExportDefaultsUpdate,
)
from modules.procurement import abnormal_sales_service
from modules.procurement import suggestion_service

router = APIRouter(tags=["Procurement Purchase Manager"])


# --------------------------------------------------------------------------
# Workspace
# --------------------------------------------------------------------------

@router.get("/refreshes/{refresh_id}/workspace")
def workspace(
    refresh_id: str,
    tenant_id: str = Query(...),
    search: Optional[str] = Query(None),
    item_status: Optional[str] = Query(None),
    movement_class: Optional[str] = Query(None),
    stock_status: Optional[str] = Query(None),
    # Comma-separated subset of pending|finalized|assigned|skipped — the grid's
    # Planning State checkboxes. Was applied client-side over every already-
    # downloaded row; now a real server filter (see _PLANNING_STATE_CASE).
    planning_state: Optional[str] = Query(None),
    product_type: Optional[str] = Query(None),
    is_manual: Optional[bool] = Query(None),
    sort_by: str = Query("product_code"),
    sort_dir: str = Query("asc"),
    page: int = Query(1, ge=1),
    # A cycle's whole VPL is loaded at once (700–2000+ rows) — the grid scrolls
    # internally. Raised from 500 so the workspace never truncates; true row
    # virtualization is the follow-up for very large cycles.
    page_size: int = Query(50, ge=1, le=5000),
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    assert_tenant_access(current_user, tenant_id)
    filters = {
        "search": search, "item_status": item_status,
        "movement_class": movement_class, "stock_status": stock_status,
        "planning_state": [s for s in planning_state.split(",") if s] if planning_state else None,
        "product_type": product_type,
        "is_manual": is_manual,
    }
    return workspace_service.list_workspace(
        tenant_id, refresh_id, filters, sort_by, sort_dir, page, page_size
    )


@router.get("/refreshes/{refresh_id}/workspace/summary")
def workspace_summary(
    refresh_id: str,
    tenant_id: str = Query(...),
    search: Optional[str] = Query(None),
    movement_class: Optional[str] = Query(None),
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    """Footer counts (Total Products / Pending Review / Assigned / Finalized /
    Skipped) for the whole refresh, computed in SQL. Scope matches the grid's
    base load (search + movement_class only) — Planning State / Product Type /
    Manual are display filters and never narrowed these totals. Purchase Value
    is not included — see workspace_repository.get_summary's docstring."""
    assert_tenant_access(current_user, tenant_id)
    filters = {"search": search, "movement_class": movement_class}
    return workspace_service.get_summary(tenant_id, refresh_id, filters)


@router.get("/refreshes/{refresh_id}/network-opportunities")
def network_opportunities(
    refresh_id: str,
    tenant_id: str = Query(...),
    page: int = Query(1, ge=1),
    page_size: int = Query(50, ge=1, le=200),
    current_user: Optional[dict] = Depends(get_current_user_optional),
):
    """Products locally NONMOVING but genuinely moving elsewhere in the
    network and not already on this store's VPL — see network_movement_
    service.list_network_opportunities. Reads the persisted network movement
    cache only; never recomputes, never touches procurement eligibility."""
    from fastapi import HTTPException
    assert_tenant_access(current_user, tenant_id)
    refresh = reconciliation_repository.get_refresh(tenant_id, refresh_id)
    if not refresh:
        raise HTTPException(status_code=404, detail="Refresh not found")
    return network_movement_service.list_network_opportunities(
        tenant_id, refresh.get("store_id"), refresh_id, page, page_size,
    )


@router.get("/refreshes/{refresh_id}/last-activity")
def last_activity(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Last sale date and last GRN date per product in the refresh — the
    desktop Procurement Workspace's LSD / LPD days columns. Loaded separately
    from the grid because it reads sync.ProductSaleInformation."""
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.get_last_activity_dates(tenant_id, refresh_id)


@router.get("/refreshes/{refresh_id}/abnormal-sales")
def abnormal_sales(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Products of the refresh with abnormal / high bill sales (rulebook
    PRR-SALE-ABNORMAL / PRR-SALE-WARNING) and the flagged bills."""
    assert_tenant_access(current_user, tenant_id)
    return abnormal_sales_service.platform_abnormal_sales(tenant_id, refresh_id)


@router.put("/stores/{store_id}/sales/dont-consider")
def set_sale_dont_consider(
    store_id: str,
    payload: DontConsiderUpdate,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Mark / unmark one product's lines on one bill "do not consider in
    order" -- written to the platform and the legacy order database."""
    assert_tenant_access(current_user, tenant_id)
    return abnormal_sales_service.set_dont_consider(
        store_id=store_id, tenant_id=tenant_id, product_code=payload.product_code,
        bill_no=payload.bill_no, bill_date=payload.bill_date, dont_consider=payload.dont_consider,
    )


@router.post("/stores/{store_id}/price-check")
def supplier_price_check(
    store_id: str,
    body: PriceCheckRequest,
    current_user: dict = Depends(require_procurement_workspace),
):
    """Purchase Manager By Supplier: for every listed product, the picked
    supplier's last purchase cost vs the cheapest other supplier's -- 'loss'
    (another supplier was cheaper), 'best', 'only' or 'none'. Read-only; same
    source as the Supplier Recommendation panel."""
    assert_tenant_access(current_user, body.tenant_id)
    return suggestion_service.price_check(body.tenant_id, store_id, body.supplier_codes, body.product_codes)


@router.get("/stores/{store_id}/products/{product_code}/suggestions")
def product_suggestions(
    store_id: str,
    product_code: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Suggestion panel for any store product: ranked suppliers (best /
    frequent / latest / live stock) and other stores' stock of the same
    product, non-moving first. Read-only; not tied to a refresh."""
    assert_tenant_access(current_user, tenant_id)
    return suggestion_service.product_suggestions(tenant_id, store_id, product_code)


@router.get("/stores/{store_id}/products/{product_code}/network-stock")
def product_network_stock(
    store_id: str,
    product_code: str,
    tenant_id: str = Query(...),
    cover_days: int = Query(18, ge=1, le=120),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Deep non-moving check of this product at every other store of the
    tenant: class, batches / expiry, value and the qty each store can spare
    (nonmoving_network.py). Read-only."""
    assert_tenant_access(current_user, tenant_id)
    from modules.procurement import nonmoving_network
    return nonmoving_network.product_network(tenant_id, store_id, product_code, cover_days)


@router.get("/stores/{store_id}/products/{product_code}/store-trends")
def product_store_trends(
    store_id: str,
    product_code: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Last 3 months' in / out / stock of this product at every store (this
    store plus each mapped store) -- the Procurement "All stores" mini charts."""
    assert_tenant_access(current_user, tenant_id)
    return suggestion_service.store_trends(tenant_id, store_id, product_code)


@router.get("/order-items/{order_item_id}")
def get_order_item(
    order_item_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.get_item(tenant_id, order_item_id)


@router.put("/order-items/{order_item_id}/final-qty")
def set_final_qty(
    order_item_id: str,
    payload: FinalQtyUpdate,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.set_final_qty(
        tenant_id, order_item_id, payload.final_qty,
        payload.override_reason, payload.reviewed_by,
    )


@router.post("/order-items/{order_item_id}/restore-suggested")
def restore_suggested(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.restore_suggested(
        tenant_id, order_item_id, payload.reviewed_by
    )


@router.post("/order-items/{order_item_id}/skip")
def skip(
    order_item_id: str,
    payload: SkipRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.skip_item(
        tenant_id, order_item_id, payload.skip_reason, payload.reviewed_by
    )


@router.post("/order-items/{order_item_id}/restore")
def restore(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.restore_item(
        tenant_id, order_item_id, payload.reviewed_by
    )


@router.post("/order-items/{order_item_id}/defer")
def defer(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Assignment Deferred (Space Bar) — excludes the row from Auto/Bulk
    Assignment while keeping its Final Qty. Un-defer reuses POST .../restore."""
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.defer_item(
        tenant_id, order_item_id, payload.reviewed_by
    )


@router.post("/order-items/{order_item_id}/confirm-rare-mover")
def confirm_rare_mover(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """D3c — explicit PM confirmation of a rare-mover line, required before
    assignment/export once PROCUREMENT_RARE_MOVER_ENFORCEMENT=1 (0028 must be
    applied first; see rare_mover_guard.py)."""
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.confirm_rare_mover(
        tenant_id, order_item_id, payload.reviewed_by
    )


# --------------------------------------------------------------------------
# Supplier Queue
# --------------------------------------------------------------------------

@router.get("/order-items/{order_item_id}/supplier-queue")
def supplier_queue(
    order_item_id: str,
    tenant_id: str = Query(...),
    limit: int = Query(3, ge=1, le=50),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.get_queue(tenant_id, order_item_id, limit)


@router.get("/refreshes/{refresh_id}/supplier-recommendations")
def supplier_recommendations(
    refresh_id: str,
    tenant_id: str = Query(...),
    limit: int = Query(5, ge=1, le=10),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Top-N supplier recommendations for every working item in the Refresh
    (batched — one round-trip). Read-only; same ranking as the per-item queue."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.get_queue_bulk(tenant_id, refresh_id, limit)


@router.get("/refreshes/{refresh_id}/supplier-products")
def supplier_products(
    refresh_id: str,
    tenant_id: str = Query(...),
    supplier_code: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Order-item ids the given supplier has purchase history for (Supplier
    Purchasing mode shows exactly these products)."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.products_for_supplier(tenant_id, refresh_id, supplier_code)


@router.get("/suppliers/search")
def supplier_search(
    tenant_id: str = Query(...),
    q: str = Query("", alias="q"),
    store_id: Optional[str] = Query(None),
    limit: int = Query(20, ge=1, le=100),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.search(tenant_id, store_id, q, limit)


@router.get("/suppliers/{supplier_code}/stats")
def supplier_stats(
    supplier_code: str,
    tenant_id: str = Query(...),
    store_id: Optional[str] = Query(None),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.stats(tenant_id, supplier_code, store_id)


@router.get("/suppliers/settings")
def supplier_settings(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Every store supplier's Auto Assign settings (auto_assign, min_products,
    export_rank) — the Supplier Rank & Settings panel narrows this to
    suppliers relevant to the open refresh client-side."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.list_settings(tenant_id, store_id)


@router.put("/suppliers/{supplier_code}/settings")
def update_supplier_settings(
    supplier_code: str,
    body: SupplierSettingsUpdate,
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.update_settings(
        tenant_id, store_id, supplier_code,
        auto_assign=body.auto_assign, min_products=body.min_products, export_rank=body.export_rank,
    )


@router.get("/suppliers/{supplier_code}/export-settings")
def supplier_export_settings(
    supplier_code: str,
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """This supplier's remembered Export Document choices (format, columns,
    Order Qty header, sort, desktop export folder) — defaults when they've
    never exported for this supplier before."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.get_export_settings(tenant_id, store_id, supplier_code)


@router.put("/suppliers/{supplier_code}/export-settings")
def update_supplier_export_settings(
    supplier_code: str,
    body: SupplierExportSettingsUpdate,
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_service.save_export_settings(
        tenant_id, store_id, supplier_code,
        body.format, body.columns, body.order_qty_header, body.sort_by, body.export_folder_path,
    )


# --------------------------------------------------------------------------
# Tenant Export Defaults (desktop Procurement export card — superadmin locks
# file format + columns for every other role; rows-per-file stays free)
# --------------------------------------------------------------------------

@router.get("/export-defaults")
def tenant_export_defaults(
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    row = tenant_export_defaults_repository.get(tenant_id)
    if not row:
        return {"file_format": None, "columns": None, "locked": False}
    return {
        "file_format": row.get("file_format") or "xls",
        "columns": [c for c in (row.get("columns") or "").split(",") if c],
        "locked": True,
    }


@router.put("/export-defaults")
def update_tenant_export_defaults(
    body: TenantExportDefaultsUpdate,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    if not has_full_access(current_user):
        raise HTTPException(status_code=403, detail="Only a super admin can set export defaults.")
    tenant_export_defaults_repository.upsert(
        tenant_id, body.file_format, ",".join(body.columns or []),
        current_user.get("username"),
    )
    return {"ok": True}


# --------------------------------------------------------------------------
# Supplier Live Stock (read-only: supplier_stock ∩ SupplierProductMatch ∩ VPL)
# --------------------------------------------------------------------------

@router.get("/refreshes/{refresh_id}/supplier-stock")
def supplier_stock(
    refresh_id: str,
    tenant_id: str = Query(...),
    supplier_code: str = Query(...),
    search: Optional[str] = Query(None),
    only_available: bool = Query(True),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return supplier_stock_service.list_supplier_stock(
        tenant_id, refresh_id, supplier_code, search, only_available
    )


@router.get("/refreshes/{refresh_id}/products-with-offers")
def products_with_offers(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Product codes in this refresh's VPL bought with free qty at least once
    (sync.PurchaseTrans, FreeQty > 0) — powers the "Has Offer" filter in
    Review All / Supplier Purchasing."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_stock_service.products_with_offers(tenant_id, refresh_id)


@router.get("/supplier-stock/mapping")
def supplier_stock_mapping(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    supplier_code: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Saved Excel header map for a supplier+store + the canonical targets."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_stock_service.get_mapping(tenant_id, store_id, supplier_code)


@router.post("/supplier-stock/preview")
async def supplier_stock_preview(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    supplier_code: str = Query(...),
    file: UploadFile = File(...),
):
    """Parse an uploaded stock file: detected headers, sample rows, suggested map."""
    data = await file.read()
    return supplier_stock_service.preview_import(
        tenant_id, store_id, supplier_code, data, file.filename
    )


@router.post("/supplier-stock/import")
async def supplier_stock_import(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    supplier_code: str = Query(...),
    created_by: Optional[str] = Query(None),
    file: UploadFile = File(...),
    mapping: str = Form(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Normalize + REPLACE the supplier's live stock for the store from the upload.
    ``mapping`` is a JSON object {excel_header: canonical_column}."""
    assert_tenant_access(current_user, tenant_id)
    data = await file.read()
    return supplier_stock_service.run_import(
        tenant_id, store_id, supplier_code, data, file.filename,
        json.loads(mapping), created_by,
    )


# --------------------------------------------------------------------------
# Internal Supplier Stock Distribution (HO store's own stock -> every other
# store, as a supplier feed; see distribution_service.py)
# --------------------------------------------------------------------------

@router.get("/distribution/config")
def distribution_config(
    tenant_id: str = Query(...),
    source_store_code: str = Query("NMW"),
    current_user: dict = Depends(require_procurement_admin),
):
    assert_tenant_access(current_user, tenant_id)
    return distribution_service.list_config(tenant_id, source_store_code)


@router.put("/distribution/config/{store_id}")
def distribution_config_save(
    store_id: str,
    tenant_id: str = Query(...),
    whatsapp_group: Optional[str] = Query(None),
    phone_number: Optional[str] = Query(None),
    enabled: bool = Query(True),
    whatsapp_sender: Optional[str] = Query(None, description="HO | STORE; omit to keep"),
    current_user: dict = Depends(require_procurement_admin),
):
    from fastapi import HTTPException
    assert_tenant_access(current_user, tenant_id)
    try:
        return distribution_service.save_config(
            tenant_id, store_id, whatsapp_group, phone_number, enabled, whatsapp_sender,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


# --- Store outbox: stock files a store sends from its OWN WhatsApp (linked in
# the Electron Stock Client) when its distribution whatsapp_sender = STORE.
# Any signed-in user of the store may use these; a store-bound login is
# locked to its own store.

def _assert_own_store(current_user: dict, tenant_id: str, store_id: str) -> None:
    from fastapi import HTTPException
    from dependencies.store_scope import has_unrestricted_scope
    assert_tenant_access(current_user, tenant_id)
    own = str(current_user.get("store_id") or "")
    if own and not has_unrestricted_scope(current_user) and own.lower() != str(store_id).lower():
        raise HTTPException(status_code=403, detail="You do not have access to this store.")


def _assert_own_item(current_user: dict, run_item_id: str) -> None:
    from fastapi import HTTPException
    try:
        tenant_id, store_id = distribution_service.store_item_owner(run_item_id)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    _assert_own_store(current_user, tenant_id, store_id)


@router.get("/distribution/store-outbox")
def distribution_store_outbox(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    current_user: dict = Depends(get_current_user),
):
    _assert_own_store(current_user, tenant_id, store_id)
    return distribution_service.store_outbox(tenant_id, store_id)


@router.post("/distribution/store-outbox/{run_item_id}/claim")
def distribution_store_outbox_claim(run_item_id: str, current_user: dict = Depends(get_current_user)):
    _assert_own_item(current_user, run_item_id)
    return {"run_item_id": run_item_id, "claimed": distribution_service.claim_store_item(run_item_id)}


@router.get("/distribution/store-outbox/{run_item_id}/file")
def distribution_store_outbox_file(run_item_id: str, current_user: dict = Depends(get_current_user)):
    from fastapi import HTTPException
    from fastapi.responses import FileResponse
    _assert_own_item(current_user, run_item_id)
    try:
        path, filename = distribution_service.store_item_file(run_item_id)
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return FileResponse(path, filename=filename, media_type="application/vnd.ms-excel")


@router.post("/distribution/store-outbox/{run_item_id}/result")
def distribution_store_outbox_result(
    run_item_id: str,
    payload: dict,
    current_user: dict = Depends(get_current_user),
):
    _assert_own_item(current_user, run_item_id)
    return distribution_service.report_store_result(
        run_item_id, bool(payload.get("sent")), payload.get("error"),
    )


@router.put("/distribution/supplier-map/{store_id}")
def distribution_supplier_map_save(
    store_id: str,
    tenant_id: str = Query(...),
    source_store_code: str = Query(...),
    local_supplier_code: str = Query(...),
    current_user: dict = Depends(require_procurement_admin),
):
    """This store's OWN code for the source store as a supplier (mirrors
    legacy dbo.Stores.Ho_code — NMS/NMA='94', NMC='ST_2', NMG='99')."""
    assert_tenant_access(current_user, tenant_id)
    return distribution_service.save_supplier_map(tenant_id, store_id, source_store_code, local_supplier_code)


@router.post("/distribution/supplier-map/import-legacy")
def distribution_supplier_map_import_legacy(
    tenant_id: str = Query(...),
    source_store_code: str = Query("NMW"),
    current_user: dict = Depends(require_procurement_admin),
):
    """One-shot copy of legacy dbo.Stores.Ho_code into the platform mapping."""
    assert_tenant_access(current_user, tenant_id)
    return distribution_service.import_legacy_supplier_map(tenant_id, source_store_code)


@router.post("/distribution/generate")
def distribution_generate(
    tenant_id: str = Query(...),
    source_store_code: str = Query(...),
    provider: str = Query("legacy"),
    store_ids: Optional[str] = Query(None, description="Comma-separated store_ids; omit for all enabled stores"),
    excel_only: bool = Query(False),
    supplier_update_only: bool = Query(False),
    started_by: Optional[str] = Query(None),
    current_user: dict = Depends(require_procurement_admin),
):
    """'Generate All' / 'Generate Selected' / 'Generate Excel Only' /
    'Update Supplier Stock Only' all route through here."""
    assert_tenant_access(current_user, tenant_id)
    only_ids = [s for s in store_ids.split(",") if s] if store_ids else None
    return distribution_service.generate(
        tenant_id, source_store_code, provider, only_ids,
        started_by, excel_only, supplier_update_only,
    )


@router.get("/distribution/runs")
def distribution_runs(
    tenant_id: str = Query(...),
    limit: int = Query(20),
    current_user: dict = Depends(require_procurement_admin),
):
    assert_tenant_access(current_user, tenant_id)
    return distribution_service.list_runs(tenant_id, limit)


@router.get("/distribution/runs/{run_id}")
def distribution_run_detail(
    run_id: str,
    current_user: dict = Depends(require_procurement_admin),
):
    from fastapi import HTTPException
    owner_tenant_id = distribution_service.run_tenant_id(run_id)
    if owner_tenant_id is None:
        raise HTTPException(status_code=404, detail="Run not found")
    assert_tenant_access(current_user, owner_tenant_id)
    return distribution_service.run_detail(run_id)


@router.post("/distribution/runs/{run_id}/retry")
def distribution_retry(
    run_id: str,
    provider: Optional[str] = Query(None),
    started_by: Optional[str] = Query(None),
    current_user: dict = Depends(require_procurement_admin),
):
    from fastapi import HTTPException
    owner_tenant_id = distribution_service.run_tenant_id(run_id)
    if owner_tenant_id is None:
        raise HTTPException(status_code=404, detail="Run not found")
    assert_tenant_access(current_user, owner_tenant_id)
    return distribution_service.retry_failed(run_id, provider, started_by)


@router.get("/distribution/run-items/{run_item_id}/products")
def distribution_run_item_products(
    run_item_id: str,
    current_user: dict = Depends(require_procurement_admin),
):
    """Product rows from that item's already-generated Excel file, for the
    WhatsApp image preview/send."""
    from fastapi import HTTPException
    owner_tenant_id = distribution_service.run_item_tenant_id(run_item_id)
    if owner_tenant_id is None:
        raise HTTPException(status_code=404, detail="Run item not found")
    assert_tenant_access(current_user, owner_tenant_id)
    return distribution_service.run_item_products(run_item_id)


@router.post("/distribution/run-items/{run_item_id}/send-whatsapp")
def distribution_run_item_send_whatsapp(
    run_item_id: str,
    current_user: dict = Depends(require_procurement_admin),
):
    """(Re)send this item's already-generated Excel file to its store's mapped
    WhatsApp group -- the Excel itself, no image, no caption."""
    from fastapi import HTTPException
    owner_tenant_id = distribution_service.run_item_tenant_id(run_item_id)
    if owner_tenant_id is None:
        raise HTTPException(status_code=404, detail="Run item not found")
    assert_tenant_access(current_user, owner_tenant_id)
    return distribution_service.send_run_item_whatsapp(run_item_id)


# --------------------------------------------------------------------------
# Supplier Assignment
# --------------------------------------------------------------------------

@router.get("/order-items/{order_item_id}/assignments")
def list_assignments(
    order_item_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.list_for_item(tenant_id, order_item_id)


@router.get("/refreshes/{refresh_id}/assignments")
def list_refresh_assignments(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Every live assignment for the whole Refresh in one round-trip — powers
    the Supplier Queue build (was one /assignments request per assigned item)."""
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.list_for_refresh(tenant_id, refresh_id)


@router.post("/order-items/{order_item_id}/assignments")
def assign(
    order_item_id: str,
    payload: AssignRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.assign_single(
        tenant_id, order_item_id, payload.supplier_code,
        payload.qty, payload.remarks, payload.created_by,
    )


@router.post("/assignments/bulk")
def bulk_assign(
    payload: BulkAssignRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.assign_bulk(
        tenant_id, payload.supplier_code,
        [i.dict() for i in payload.items], payload.created_by,
    )


@router.put("/assignments/{assignment_id}/supplier")
def change_supplier(
    assignment_id: str,
    payload: ChangeSupplierRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.change_supplier(
        tenant_id, assignment_id, payload.supplier_code, payload.updated_by
    )


@router.delete("/assignments/{assignment_id}")
def remove_assignment(
    assignment_id: str,
    tenant_id: str = Query(...),
    deleted_by: Optional[str] = Query(None),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return assignment_service.remove_assignment(tenant_id, assignment_id, deleted_by)


# --------------------------------------------------------------------------
# Export
# --------------------------------------------------------------------------

@router.post("/refreshes/{refresh_id}/export")
def export(
    refresh_id: str,
    payload: ExportRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_export),
):
    assert_tenant_access(current_user, tenant_id)
    return export_service.export_refresh(
        tenant_id, refresh_id, payload.exported_by,
        payload.assignment_ids, payload.supplier_code,
    )


@router.post("/refreshes/{refresh_id}/export-document")
def export_document(
    refresh_id: str,
    payload: ExportDocumentRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_export),
):
    """Configurable Export Document — Excel (default, supplier-editable
    Status/Available Qty + hidden assignment_id for round-trip), PDF, or
    Image. refresh_id is accepted for URL/route symmetry with the rest of
    this module but the lines are resolved directly by assignment_id."""
    from fastapi.responses import Response

    assert_tenant_access(current_user, tenant_id)
    content, filename, media_type = export_document_service.build_document(
        tenant_id,
        [i.dict() for i in payload.items],
        payload.format,
        payload.columns,
        payload.order_qty_header,
        payload.sort_by,
        payload.supplier_code,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _shelf_sort_response(files, total, store_name, as_files):
    """Return the split files either as a single download (Response) or, when
    as_files is set, a JSON manifest the desktop app writes into a chosen
    output folder (one file each — supports UNC/network paths)."""
    from fastapi.responses import JSONResponse, Response

    if as_files:
        return JSONResponse(shelf_sort_service.json_payload(files, total))
    content, filename, media_type, total, file_count = shelf_sort_service.bundle_response(
        files, total, store_name,
    )
    return Response(
        content=content,
        media_type=media_type,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "X-Total-Products": str(total),
            "X-File-Count": str(file_count),
            "Access-Control-Expose-Headers": "Content-Disposition, X-Total-Products, X-File-Count",
        },
    )


@router.post("/refreshes/{refresh_id}/shelf-sort")
def shelf_sort(
    refresh_id: str,
    payload: ShelfSortRequest,
    tenant_id: str = Query(...),
    as_files: bool = Query(False),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Shelf Sorting & Excel Split — sort the whole order by shelf category ->
    SubLocation -> ProductName and split it into pick-sized .xlsx files (max 16
    products each). Downloads as one .xlsx / .zip, or (as_files=true) returns a
    JSON manifest for saving each file into an output folder."""
    assert_tenant_access(current_user, tenant_id)
    files, total = shelf_sort_service.collect_from_refresh(
        tenant_id, refresh_id, payload.store_name, payload.columns, payload.order_qty_header,
    )
    return _shelf_sort_response(files, total, payload.store_name, as_files)


@router.post("/shelf-sort/upload")
async def shelf_sort_upload(
    tenant_id: str = Query(...),
    store_id: str = Query(...),
    store_name: str = Query("Store"),
    as_files: bool = Query(False),
    file: UploadFile = File(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Shelf Sorting & Excel Split from a disk file — read the uploaded .xlsx,
    join UnitDescription/SubLocation from the master by Product Code, sort by
    shelf category and split into pick-sized files (max 16 products each),
    preserving the file's own columns and formatting. Downloads as one .xlsx /
    .zip, or (as_files=true) returns a JSON manifest for an output folder."""
    import logging
    from fastapi import HTTPException

    assert_tenant_access(current_user, tenant_id)
    data = await file.read()
    try:
        files, total = shelf_sort_service.collect_from_file(tenant_id, store_id, store_name, data)
    except HTTPException:
        raise
    except Exception as exc:
        import os
        import traceback
        tb = traceback.format_exc()
        logging.getLogger("procurement.shelf_sort").exception(
            "shelf-sort upload failed (file=%s size=%s)", file.filename, len(data or b""))
        # Persist the full traceback + a peek at the uploaded workbook's shape
        # so the exact failure can be inspected without the live console.
        try:
            log_dir = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "logs")
            os.makedirs(log_dir, exist_ok=True)
            peek = shelf_sort_service.debug_peek(data)
            with open(os.path.join(log_dir, "shelf_sort_last_error.log"), "w", encoding="utf-8") as fh:
                fh.write(f"file={file.filename} size={len(data or b'')}\n{peek}\n\n{tb}")
        except Exception:
            pass
        raise HTTPException(status_code=500, detail=f"Could not sort this Excel: {exc}")
    return _shelf_sort_response(files, total, store_name, as_files)


@router.get("/refreshes/{refresh_id}/shelf-sort/review")
def shelf_sort_review(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Products in this order that still resolve to 'Others' — the training
    targets for the category review screen."""
    assert_tenant_access(current_user, tenant_id)
    return {"products": shelf_sort_service.review_uncategorised(tenant_id, refresh_id)}


@router.post("/shelf-sort/classify")
def shelf_sort_classify(
    payload: ShelfClassifyRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Claude LLM auto-suggest categories for the given product names, saving
    them as unconfirmed suggestions. Returns {suggestions, llm_available};
    suggestions is empty (and llm_available false) when no API key is set."""
    assert_tenant_access(current_user, tenant_id)
    return shelf_sort_service.classify_and_store(tenant_id, payload.names, payload.units)


@router.post("/shelf-sort/categories")
def shelf_sort_save_categories(
    payload: ShelfCategorySave,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Save human-confirmed product -> category corrections (trains the agent)."""
    assert_tenant_access(current_user, tenant_id)
    return shelf_sort_service.save_categories(
        tenant_id, [e.dict() for e in payload.entries], payload.saved_by,
    )


@router.get("/shelf-sort/categories")
def shelf_sort_category_vocab():
    """The fixed shelf-category vocabulary + short codes, for the review UI's
    category dropdown."""
    from modules.procurement import export_document_service as _docs
    return {"categories": [{"category": c, "code": _docs.category_code(c)} for c in _docs._SHELF_ORDER]}


@router.post("/refreshes/{refresh_id}/supplier-reply/preview")
async def supplier_reply_preview(
    refresh_id: str,
    tenant_id: str = Query(...),
    file: UploadFile = File(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Parse the supplier's returned Excel: matched rows + warnings, before
    anything is written. refresh_id kept for route symmetry — rows are
    matched directly by the hidden Assignment ID column."""
    assert_tenant_access(current_user, tenant_id)
    data = await file.read()
    return supplier_reply_service.preview_reply_import(tenant_id, data, file.filename)


@router.post("/refreshes/{refresh_id}/supplier-reply/import")
def supplier_reply_import(
    refresh_id: str,
    payload: SupplierReplyImportRequest,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Apply a confirmed Supplier Reply preview: Available/Partial/Not
    Available per line, rolling any shortfall into the existing Pending tab
    and recording it for next-cycle supplier exclusion at cycle close."""
    assert_tenant_access(current_user, tenant_id)
    return supplier_reply_service.apply_reply_import(
        tenant_id, [r.dict() for r in payload.rows], payload.imported_by,
    )


@router.get("/refreshes/{refresh_id}/export-history")
def export_history(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return export_service.history(tenant_id, refresh_id)


@router.get("/exports/{batch_no}")
def export_detail(
    batch_no: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return export_service.batch_detail(tenant_id, batch_no)


# --------------------------------------------------------------------------
# GRN completion + reconciliation (Modules 1-2)
# --------------------------------------------------------------------------

@router.post("/refreshes/{refresh_id}/grn")
def submit_grn(
    refresh_id: str,
    payload: GrnSubmit,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_grn),
):
    assert_tenant_access(current_user, tenant_id)
    return reconciliation_service.submit_grn(
        tenant_id, refresh_id, payload.last_grn_number, payload.submitted_by
    )


# --------------------------------------------------------------------------
# Pending management (Module 3)
# --------------------------------------------------------------------------

@router.get("/refreshes/{refresh_id}/pending")
def list_pending(
    refresh_id: str,
    tenant_id: str = Query(...),
    page: int = Query(1, ge=1),
    page_size: int = Query(100, ge=1, le=500),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return pending_service.list_pending(tenant_id, refresh_id, page, page_size)


@router.put("/order-items/{order_item_id}/pending")
def adjust_pending(
    order_item_id: str,
    payload: PendingAdjust,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return pending_service.adjust(
        tenant_id, order_item_id, payload.remaining_qty, payload.reviewed_by
    )


@router.post("/order-items/{order_item_id}/pending/skip")
def skip_pending(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return pending_service.skip(tenant_id, order_item_id, payload.reviewed_by)


@router.post("/order-items/{order_item_id}/pending/carry-forward")
def carry_forward(
    order_item_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return pending_service.carry_forward(tenant_id, order_item_id, payload.reviewed_by)


@router.post("/refreshes/{refresh_id}/pending/finalize")
def finalize_pending(
    refresh_id: str,
    payload: ReviewedBy,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return pending_service.finalize(tenant_id, refresh_id, payload.reviewed_by)


@router.post("/refreshes/{refresh_id}/pending/bulk")
def bulk_pending(
    refresh_id: str,
    payload: PendingBulk,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Bulk pending action (carry / skip / finalize) over many items — powers
    bulk processing and supplier-wise carry."""
    assert_tenant_access(current_user, tenant_id)
    return pending_service.bulk(
        tenant_id, refresh_id, payload.action,
        payload.order_item_ids, payload.reviewed_by,
    )


@router.get("/refreshes/{refresh_id}/pending/report")
def pending_report(
    refresh_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    """Server-generated pending report (.xlsx download)."""
    from fastapi.responses import Response

    assert_tenant_access(current_user, tenant_id)
    content, filename = pending_service.report_xlsx(tenant_id, refresh_id)
    return Response(
        content=content,
        media_type=(
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
        ),
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/refreshes/{refresh_id}/manual-items")
def add_manual_item(
    refresh_id: str,
    payload: ManualAdd,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    from fastapi import HTTPException
    assert_tenant_access(current_user, tenant_id)
    refresh = reconciliation_repository.get_refresh(tenant_id, refresh_id)
    if not refresh:
        raise HTTPException(status_code=404, detail="Refresh not found")
    return pending_service.add_manual(
        tenant_id, refresh_id, refresh["cycle_id"], refresh.get("store_id"),
        payload.product_code, payload.product_name, payload.qty, payload.created_by,
    )


# --------------------------------------------------------------------------
# Decision Explorer (Module 6)
# --------------------------------------------------------------------------

@router.get("/order-items/{order_item_id}/decision")
def decision(
    order_item_id: str,
    tenant_id: str = Query(...),
    current_user: dict = Depends(require_procurement_workspace),
):
    assert_tenant_access(current_user, tenant_id)
    return workspace_service.get_decision(tenant_id, order_item_id)
