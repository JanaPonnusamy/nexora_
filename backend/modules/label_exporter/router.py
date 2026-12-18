"""Label Exporter API.

Search products for label assignment, inspect box-wise product groupings, and
show batch-wise detail before exporting a printable label sheet from the UI.
Also carries the on-grid review workflow (Y/N include + remarks, open to any
store-scoped user) and the super-admin-only sublocation assignment + product
trend panel.
"""

from fastapi import APIRouter, Depends
from fastapi.responses import Response

from dependencies.auth import get_current_user
from dependencies.store_scope import (
    assert_label_exporter_export_allowed,
    assert_label_exporter_store_access,
    require_super_admin,
)
from modules.label_exporter import pdf_export, service
from modules.label_exporter.schemas import (
    BoxProductResult,
    BoxSearchResult,
    LabelAssignRequest,
    LabelAssignResult,
    LabelBulkPerBoxRequest,
    LabelBulkReviewRequest,
    LabelBulkUnitRequest,
    LabelClearRequest,
    LabelLetterLockStatus,
    LabelLocationCorrectionRequest,
    LabelMarkPrintedRequest,
    LabelPurchaseResult,
    LabelQueueResult,
    LabelReviewUpdateRequest,
    LabelSaleResult,
    LabelSearchResult,
    LabelSublocationAssignRequest,
    LabelTrendResult,
    LabelUnitCorrectionRequest,
    ProductBatchResult,
)

router = APIRouter(prefix="/api/label-exporter", tags=["Label Exporter"])


@router.get("/products/search", response_model=LabelSearchResult)
def search_products(
    tenant_id: str,
    store_id: str,
    q: str = "",
    starts_with: str = "",
    unit_description: str = "",
    unit_description_mode: str = "contains",
    box_number: str = "",
    stock_filter: str = "all",
    only_null_sublocation: int = 0,
    only_sale_unit_gt_one: int = 0,
    sublocation_filter: str = "",
    review_status: str = "",
    unit_source: str = "new",
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.search_products(
        tenant_id,
        store_id,
        q,
        starts_with,
        unit_description,
        unit_description_mode,
        box_number,
        stock_filter,
        only_null_sublocation,
        only_sale_unit_gt_one,
        sublocation_filter,
        review_status,
        unit_source,
    )


@router.get("/boxes/search", response_model=BoxSearchResult)
def search_boxes(tenant_id: str, store_id: str, q: str = "", starts_with: str = "", current_user: dict = Depends(get_current_user)):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.search_boxes(tenant_id, store_id, q, starts_with)


@router.get("/boxes/products", response_model=BoxProductResult)
def get_box_products(tenant_id: str, store_id: str, box_number: str, current_user: dict = Depends(get_current_user)):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_box_products(tenant_id, store_id, box_number)


@router.get("/products/batches", response_model=ProductBatchResult)
def get_product_batches(tenant_id: str, store_id: str, product_code: str, current_user: dict = Depends(get_current_user)):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_product_batches(tenant_id, store_id, product_code)


@router.put("/products/{product_code}/review")
def update_review(
    tenant_id: str,
    store_id: str,
    product_code: str,
    body: LabelReviewUpdateRequest,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    service.update_review(
        tenant_id, store_id, product_code, body.include_label, body.remarks, current_user.get("sub")
    )
    return {"ok": True}


@router.put("/products/bulk-review")
def bulk_set_include_label(
    tenant_id: str,
    store_id: str,
    body: LabelBulkReviewRequest,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    service.bulk_set_include_label(
        tenant_id, store_id, body.product_codes, body.include_label, current_user.get("sub")
    )
    return {"ok": True, "count": len(body.product_codes)}


@router.put("/products/bulk-per-box")
def bulk_set_per_box(
    tenant_id: str,
    store_id: str,
    body: LabelBulkPerBoxRequest,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    service.bulk_set_per_box(tenant_id, store_id, body.product_codes, body.per_box, current_user.get("sub"))
    return {"ok": True, "count": len(body.product_codes)}


@router.put("/products/{product_code}/sublocation")
def assign_sublocation(
    tenant_id: str,
    store_id: str,
    product_code: str,
    body: LabelSublocationAssignRequest,
    current_user: dict = Depends(require_super_admin),
):
    service.assign_sublocation(tenant_id, store_id, product_code, body.sublocation, current_user.get("sub"))
    return {"ok": True}


@router.get("/products/{product_code}/trend", response_model=LabelTrendResult)
def get_product_trend(
    tenant_id: str,
    store_id: str,
    product_code: str,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_product_trend(tenant_id, store_id, product_code)


@router.get("/products/{product_code}/purchases", response_model=LabelPurchaseResult)
def get_product_purchases(
    tenant_id: str,
    store_id: str,
    product_code: str,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_product_purchases(tenant_id, store_id, product_code)


@router.get("/products/{product_code}/sales", response_model=LabelSaleResult)
def get_product_sales(
    tenant_id: str,
    store_id: str,
    product_code: str,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_product_sales(tenant_id, store_id, product_code)


@router.put("/products/{product_code}/unit")
def correct_unit(
    tenant_id: str,
    store_id: str,
    product_code: str,
    body: LabelUnitCorrectionRequest,
    current_user: dict = Depends(get_current_user),
):
    """Reviewer corrects a product's unit (auto-saved). Open to any
    store-scoped user, like the Y/N review - it only writes dbo.label_review,
    never production data."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    service.correct_unit(
        tenant_id, store_id, product_code, body.unit_description, body.current_unit or "", current_user.get("sub")
    )
    return {"ok": True}


@router.put("/products/bulk-unit")
def bulk_correct_unit(
    tenant_id: str,
    store_id: str,
    body: LabelBulkUnitRequest,
    current_user: dict = Depends(get_current_user),
):
    """Find-and-replace a unit across many products at once (e.g. set every
    selected RM product's NEW unit to TAB). Store-scoped, like the single-row
    unit correction — writes only dbo.label_review, never master data."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.bulk_correct_unit(
        tenant_id, store_id, body.product_codes, body.unit_description, current_user.get("sub")
    )


@router.put("/products/{product_code}/location")
def correct_location(
    tenant_id: str,
    store_id: str,
    product_code: str,
    body: LabelLocationCorrectionRequest,
    current_user: dict = Depends(get_current_user),
):
    """Manual single-product box override (auto-saved), same as correct_unit --
    open to any store-scoped user, not just super-admin. Distinct from
    commit_assignment, which bulk-assigns via the standard-box/SYP engine and
    stays super-admin only."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    service.correct_location(
        tenant_id, store_id, product_code, body.location, body.current_location or "", current_user.get("sub")
    )
    return {"ok": True}


@router.post("/assignments/preview", response_model=LabelAssignResult)
def preview_assignment(
    tenant_id: str,
    store_id: str,
    body: LabelAssignRequest,
    current_user: dict = Depends(get_current_user),
):
    """Compute (but do NOT commit) the box plan so the UI can show the
    assignment preview before the operator confirms (spec §U)."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.preview_assignment(
        tenant_id, store_id, body.unit, body.mode, body.assignment_type,
        body.letter, body.product_codes, body.start_number, body.letter_plans,
    )


@router.post("/assignments/commit", response_model=LabelAssignResult)
def commit_assignment(
    tenant_id: str,
    store_id: str,
    body: LabelAssignRequest,
    current_user: dict = Depends(require_super_admin),
):
    """Transactionally assign locations (spec §V). Super-admin only, since it
    writes shelf locations + the audit trail."""
    return service.commit_assignment(
        tenant_id, store_id, body.unit, body.mode, body.assignment_type,
        body.letter, body.product_codes, body.start_number, current_user.get("sub"),
        body.letter_plans,
    )


@router.post("/assignments/clear")
def clear_assignment_state(
    tenant_id: str,
    store_id: str,
    body: LabelClearRequest,
    current_user: dict = Depends(require_super_admin),
):
    """Reset ONLY the Label-Exporter assignment result for the given products
    (spec §10). Confirmed in the UI; super-admin only; never touches
    sync.Products master data."""
    return service.clear_assignment_state(tenant_id, store_id, body.product_codes)


@router.post("/review/clear")
def clear_review_state(
    tenant_id: str,
    store_id: str,
    body: LabelClearRequest,
    current_user: dict = Depends(require_super_admin),
):
    """Reset the Y/N review + assignment/label state for the given products
    (spec §11). Confirmed in the UI; super-admin only; preserves unit
    corrections, old locations and master data."""
    return service.clear_review_state(tenant_id, store_id, body.product_codes)


@router.post("/label-queue/clear-printed")
def clear_printed_state(
    tenant_id: str,
    store_id: str,
    body: LabelMarkPrintedRequest,
    current_user: dict = Depends(require_super_admin),
):
    """Reset ONLY the printed stamp for the given products so they can be
    reprinted, without touching their assigned box/location. Super-admin
    only, mirroring the other explicit reset actions."""
    return service.clear_printed_state(tenant_id, store_id, body.product_codes)


@router.get("/label-queue", response_model=LabelQueueResult)
def get_label_queue(tenant_id: str, store_id: str, current_user: dict = Depends(get_current_user)):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_label_queue(tenant_id, store_id)


@router.get("/label-queue/pdf")
def export_label_queue_pdf(
    tenant_id: str,
    store_id: str,
    letter: str = "",
    box_type: str = "all",
    current_user: dict = Depends(get_current_user),
):
    """Box-wise A3 label sheet. An optional `letter` restricts it to one or
    more shelf letters (e.g. ?letter=C -> only the C###/SYPC### boxes;
    ?letter=A,C -> the A and C boxes); omit it for the whole queue."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    pdf_bytes = service.build_label_queue_pdf(tenant_id, store_id, letter, box_type)
    letters = "".join(pdf_export.parse_letters(letter))
    suffix = {"single": "-single", "box": "-box"}.get((box_type or "").lower(), "")
    filename = f"label-queue-{letters}{suffix}.pdf" if letters else f"label-queue{suffix}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.post("/label-queue/mark-printed")
def mark_labels_printed(
    tenant_id: str,
    store_id: str,
    body: LabelMarkPrintedRequest,
    current_user: dict = Depends(get_current_user),
):
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.mark_labels_printed(tenant_id, store_id, body.product_codes)


# ---------- Per-letter lock ----------


@router.get("/letter-lock", response_model=LabelLetterLockStatus)
def get_letter_lock(
    tenant_id: str,
    store_id: str,
    letter: str,
    current_user: dict = Depends(get_current_user),
):
    """Lock status + unreviewed count + last-edit time for one shelf letter —
    polled by the grid to show the lock badge and gate editing."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_letter_lock_status(tenant_id, store_id, letter)


@router.post("/letter-lock", response_model=LabelLetterLockStatus)
def lock_letter(
    tenant_id: str,
    store_id: str,
    letter: str,
    current_user: dict = Depends(require_super_admin),
):
    """Seal a shelf letter so its review/unit/location controls go read-only.
    Super-admin only; rejected with a count if any product is still
    unreviewed (blank Y/N)."""
    return service.lock_letter(tenant_id, store_id, letter, current_user.get("sub"))


@router.get("/letter-finalise")
def get_letter_finalise_check(
    tenant_id: str,
    store_id: str,
    letter: str,
    current_user: dict = Depends(get_current_user),
):
    """Finalise dialog: unreviewed products that still need a label decision
    (stock > 0, sale unit > 1) + the letter's Y/N/unreviewed counts."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    return service.get_finalise_check(tenant_id, store_id, letter)


@router.post("/letter-finalise")
def finalise_letter(
    tenant_id: str,
    store_id: str,
    letter: str,
    current_user: dict = Depends(require_super_admin),
):
    """Complete a letter: auto-mark N every unreviewed product that does not
    need a label, then lock. Rejected while any must-review product is left.
    Super-admin only (same as lock)."""
    return service.finalise_letter(tenant_id, store_id, letter, current_user.get("sub"))


@router.post("/letter-lock/unlock", response_model=LabelLetterLockStatus)
def unlock_letter(
    tenant_id: str,
    store_id: str,
    letter: str,
    current_user: dict = Depends(require_super_admin),
):
    """Reopen a previously locked shelf letter for editing. Super-admin only."""
    return service.unlock_letter(tenant_id, store_id, letter)


# ---------- Excel export ----------


@router.get("/products/export.xlsx")
def export_products_excel(
    tenant_id: str,
    store_id: str,
    letter: str,
    unit_description: str = "",
    unit_description_mode: str = "contains",
    stock_filter: str = "all",
    current_user: dict = Depends(get_current_user),
):
    """Download the currently loaded letter's grid as a styled .xlsx —
    same filters as the on-screen search, so the file always matches what
    the reviewer sees. Purchase-manager/salesman-only logins may review but
    not export (owner ruling)."""
    assert_label_exporter_store_access(current_user, tenant_id, store_id)
    assert_label_exporter_export_allowed(current_user)
    buf = service.export_letter_excel(
        tenant_id, store_id, letter, unit_description, unit_description_mode, stock_filter
    )
    letter_clean = (letter or "").strip().upper()[:1]
    filename = f"label-exporter-{letter_clean or 'all'}.xlsx"
    return Response(
        content=buf.getvalue(),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
