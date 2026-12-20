from typing import List, Optional, Union

from pydantic import BaseModel, field_validator


class SyncRequest(BaseModel):
    store_name: str
    tables: Optional[List[str]] = None  # None = the full legacy table plan


class OrderProcessRequest(BaseModel):
    store_name: str
    # Send the summary image to the store's WhatsApp group when the order is
    # done (PM orders: yes). Untick for an HO / warehouse order. Orders with
    # min_days >= the HO threshold never send (order_notice.HO_MIN_DAYS).
    notify_group: bool = True
    # LEGACY (ported VB.NET SQL) or RULEBOOK (Procurement rule book); None =
    # the store's setting (rulebook_order.get_store_engine, default LEGACY).
    engine: Optional[str] = None
    min_days: Optional[int] = None  # Nexora defaults: 13 / 18
    max_days: Optional[int] = None
    # Only products sold in the last N days are ordered; None = the store's
    # default (service.default_recency_days: 15 store / 90 warehouse).
    recency_days: Optional[int] = None
    mode: str = "local"  # 'local' = OrderNMC's synced copy, 'remote' = branch DB,
    # 'nexora' = one-off NEXORA_PLATFORM.sync.* relay before reading (service.
    # start_order_process's mode == "nexora" branch)
    # Pending-supplier-assignment WARNING (see repository.
    # qty_check_confirmation_count / service.QtyCheckConfirmationRequired):
    # when more than one qty_check=1/status=0 product exists on the
    # current-date order, the server rejects (409) unless confirmed is True
    # AND confirmed_order_id/confirmed_count still match the live
    # order_id/count -- a stale dialog (state changed since it opened) must
    # re-fetch the preview and reconfirm, not silently reuse an old count.
    # This is an ordinary warning acknowledgement, not a privileged action --
    # any authenticated caller may confirm it.
    confirmed: bool = False
    confirmed_order_id: Optional[int] = None
    confirmed_count: Optional[int] = None
    # Separate acknowledgement for the stale-current-order warning (see
    # service.StaleCurrentOrder) -- independent of `confirmed` above so
    # confirming one warning never silently waves through the other.
    confirmed_stale_order: bool = False
    # Compare with the store's earlier order from TODAY after generating;
    # None = the store's saved "Compare today's previous order" setting.
    compare_today_previous: Optional[bool] = None
    # PREVIOUS_PENDING / TODAY / NONE / HO for this run; None = the store's
    # saved Compare mode (rulebook_order.COMPARE_MODES). Wins over the flag above.
    compare_mode: Optional[str] = None
    # Fast-mover cover rule (8/10 days for top products) for this run only;
    # None = the store's saved setting (fast_mover.py).
    fast_rule: Optional[bool] = None
    # This run's fast min / max days (the grid's editable 8/10); None = saved.
    fast_min_days: Optional[int] = None
    fast_max_days: Optional[int] = None
    # This run's fast top-N products (the grid's editable 100); None = saved.
    fast_top_n: Optional[int] = None
    # The store's last sale bill (C01042645, or just 42645) and last GRN as
    # read off its POS. After the pre-order sync both must be in OrderNMC or
    # no order is generated; None = no check (service.start_order_process).
    last_bill: Optional[str] = None
    last_grn: Optional[Union[int, str]] = None


class AddPendingOrderItemRequest(BaseModel):
    product_code: int
    product_name: Optional[str] = None
    order_id: Optional[int] = None
    qty: Optional[float] = None
    note: Optional[str] = None


class AddPendingOrderItemsRequest(BaseModel):
    # Order Gap Review "Mark pending": the reviewed not-received lines.
    order_id: Optional[int] = None
    items: List[AddPendingOrderItemRequest]
    note: Optional[str] = None


class ClearPendingOrderItemsRequest(BaseModel):
    ids: List[int]


class MorningScheduleRequest(BaseModel):
    enabled: bool = False
    run_at: str = "07:45"     # first start (store online from here on)
    until: str = "09:00"      # no new start after this
    stores: Optional[List[str]] = None  # None = every active store of the tenant
    retry_minutes: int = 10   # offline / no bill from today yet -> try again
    days: Optional[List[int]] = None  # weekday() numbers; None = Monday-Saturday
    # Past `until`, keep retrying stores without an order until each has one
    # (same day); None = keep the saved value.
    extend: Optional[bool] = None
    # WhatsApp chat (group/contact name) told when a store has no order by
    # `until` or gives up; "" clears it, None = keep the saved value.
    alert_chat: Optional[str] = None


class CompleteGapReviewRequest(BaseModel):
    # The order the screen reviewed (must be the store's current order).
    order_id: Optional[int] = None
    not_received: Optional[int] = None


class RestoreBackupOrderRequest(BaseModel):
    # Always the operator's explicit selection -- never inferred as
    # MAX(OrderId) (see repository.restore_backup_order's docstring and
    # Requirement D: "Never infer the source snapshot from MAX(OrderId)
    # when the user explicitly selected an OrderId").
    order_id: int


class StockUpdateRequest(BaseModel):
    store_name: str
    source_store_name: str = "NMW"


class StockUpdateAllRequest(BaseModel):
    # Optional: when omitted, the server resolves the tenant's own warehouse
    # store (e.g. SHP for SMS, NMW for Nathan) instead of assuming NMW.
    source_store_name: Optional[str] = None


class JobStarted(BaseModel):
    job_id: str


class StockUpdateAllStarted(BaseModel):
    source_store: str
    started: List[dict]
    skipped: List[dict]


class ComparePreviousOrderRequest(BaseModel):
    store_name: str
    order_id: int


class CompareSupplierRequest(ComparePreviousOrderRequest):
    supplier_code: str


class UpdateOrderQtyRequest(BaseModel):
    order_qty: int


class UpdateQtyCheckRequest(BaseModel):
    order_qty: int


class SkipProductRequest(BaseModel):
    # current_refresh | until_next_sales | until_next_demand (platform skipModes)
    mode: str = "current_refresh"


class UpdateRemarksRequest(BaseModel):
    remarks: str = ""


class WorkflowActionRequest(BaseModel):
    note: Optional[str] = None


class AssignSupplierRequest(BaseModel):
    supplier_code: str
    supplier_name: str
    # Sister-stock control: a sister store holds this product unsold -- the
    # supplier order goes through only with a reason (sister_stock_guard.REASONS).
    override_reason: Optional[str] = None
    override_note: Optional[str] = None


class OrderEngineRequest(BaseModel):
    engine: str  # LEGACY or RULEBOOK


class CompareTodayRequest(BaseModel):
    enabled: bool


class OrderModeRequest(BaseModel):
    mode: Optional[str] = None  # 'local' | 'remote' | 'nexora' | None (-> local)


class OrderDefaultsRequest(BaseModel):
    # None clears that field's override, falling back to the global/warehouse default.
    min_days: Optional[int] = None
    max_days: Optional[int] = None
    recency_days: Optional[int] = None


class EveningScheduleRequest(BaseModel):
    enabled: bool
    run_at: str = "18:25"  # HH:MM, HO server local time
    # OrderNMC StoreNames to run; None = every active store.
    stores: Optional[List[str]] = None
    days: Optional[List[int]] = None  # weekday() numbers; None = Monday-Saturday (no Sunday)


class SaturdayScheduleRequest(BaseModel):
    enabled: bool = True
    run_at: str = "15:00"
    until: str = "16:00"
    stores: Optional[List[str]] = None  # run order = list order
    days: Optional[List[int]] = None    # weekday() numbers; None = Saturday


class AutoAssignRequest(BaseModel):
    # None = every proposed line; otherwise only these product codes.
    product_codes: list[int] | None = None


class SupplierCodeRequest(BaseModel):
    supplier_code: str


class ExportColumnSetting(BaseModel):
    key: str
    label: str = ""


class SupplierExportSettingRequest(BaseModel):
    store_name: str = "*"  # '*' = every store
    supplier_code: str
    rows_per_file: int | None = None  # None = not set; 0 = one file
    file_format: str | None = None
    columns: list[ExportColumnSetting] = []


class ExportOrderRequest(BaseModel):
    supplier_code: str
    supplier_name: str
    mode: str = "history"  # matches the By-Supplier view's History/Live Stock toggle
    split_size: int = 0  # 0 = single file; >0 splits into "Part N of M" chunks (zipped)
    # Optional column selection — omit (None) to keep the legacy fixed
    # layout exactly as before. When provided, must include at least
    # product_code/product_name/order_qty (enforced client-side; the
    # server just drops any column key it doesn't recognize).
    columns: list[str] | None = None

    @field_validator("columns", mode="before")
    @classmethod
    def _drop_null_columns(cls, value):
        # An older client sends null for a column it has no key for (e.g.
        # Supplier Code/Name in Stock Client 0.1.79); drop it, don't 422.
        return [c for c in value if c] if isinstance(value, list) else value
    file_format: str = "xls"  # 'xlsx' | 'xls' | 'csv' -- owner default (2026-10-22): 'xls'
    order_no: str | None = None  # current order header's order_id, for the standard filename
    # Explicit set of product codes the operator curated in the By Supplier
    # grid (after any row deletions). When provided, export assigns exactly
    # these to the supplier and exports only them -- so a deleted row is
    # neither assigned nor exported. Omit (None) from the Assigned view, where
    # export just reflects what's already assigned.
    product_codes: list[str] | None = None
    # "Load all products" mode: the grid loaded every open orderable product
    # (not just this supplier's history/stock match), so the server re-resolves
    # the curated codes against the all-open set instead of the supplier match
    # -- otherwise a deliberately-added, unmatched product would be dropped.
    all_products: bool = False
    # Also render the sheet as PNGs, 20 products per image ("<name> Part n.png");
    # the response becomes a .zip the desktop client unpacks.
    images: bool = False
    # Supplier WhatsApp auto-send: export ONLY these already-assigned codes
    # (read-only, no assignment step) -- the next unsent batch.
    only_codes: list[str] | None = None
    # Organisation + supplier title on every image (and on the sheet when
    # excel_header); bills_days > 0 appends the supplier's bills / returns
    # (CN) of the last N days at the end (last image, end of the sheet).
    image_header: bool = False
    excel_header: bool = False
    org_name: str | None = None
    bills_days: int = 0
    name_suffix: str | None = None  # e.g. "Batch 2" / "Complete"
    # Export-only remark per product, {product_code: text} -- the Procurement
    # grid's "Exp. Remark" (the offer the final qty matches, "9+1", or a short
    # note like "12%"). Never stored in OrderNMC; it only adds a Remarks column
    # after OrderQty when at least one exported row has one.
    remarks: dict[str, str] | None = None
    # Also mail the exported file(s) to the supplier from the tenant mailbox
    # (see supplier_order_mail); the result comes back in X-Mail-* headers.
    email_supplier: bool = False


class SupplierWhatsAppTarget(BaseModel):
    name: str
    kind: str = "contact"  # 'group' | 'contact'


class SupplierWhatsAppContactRequest(BaseModel):
    supplier_code: str
    supplier_name: str | None = None
    # ONE group, or one or more contacts. Empty = remove the supplier's entry.
    targets: list[SupplierWhatsAppTarget] = []
    auto_send: bool = False
    batch_size: int = 20
    send_format: str = "image"  # 'image' | 'excel' | 'both'
    bill_days: int = 2  # 0 = no bills/CN footer


class SupplierWhatsAppSentRequest(BaseModel):
    supplier_code: str
    product_codes: list[str] = []
    kind: str = "batch"  # 'batch' | 'final'


class SupplierPortalRequest(BaseModel):
    """A supplier's own web-order portal (its URL + login), saved on the
    supplier row. Blank url clears the portal; blank password keeps the saved
    one; clear wipes the whole portal."""
    url: str | None = None
    username: str | None = None
    password: str | None = None  # blank keeps the saved one; never echoed back
    auto_submit: bool = True
    clear: bool = False


class SupplierWhatsAppNumberRequest(BaseModel):
    """The supplier's own order WhatsApp number; blank clears it."""
    number: str | None = None
    all_stores: bool = True


class SupplierStockRow(BaseModel):
    """One product read off a supplier's portal catalog."""
    name: str
    code: str | None = None
    stock: Union[int, float, str, None] = None
    mrp: Union[float, str, None] = None
    ptr: Union[float, str, None] = None
    discount: Union[float, str, None] = None
    packing: str | None = None
    scheme: str | None = None
    free: Union[int, str, None] = None


class SupplierHarvestRequest(BaseModel):
    """The Stock Client posts a supplier's harvested catalog. complete must be
    True -- the client only posts after reading the WHOLE catalog, so a broken
    mid-way read never reaches the server and never wipes the existing stock."""
    rows: list[SupplierStockRow] = []
    complete: bool = True


class SupplierMatchConfirmRequest(BaseModel):
    """Confirm a suggested match or map an unmapped supplier product. Blank
    product_code unmaps it."""
    supplier_product_code: str | None = None
    supplier_product_name: str | None = None
    product_code: str | None = None


class ExportPendingOrderRequest(BaseModel):
    # No supplier_code/supplier_name -- the Pending grid (qtycheck=1,
    # status=0) has no supplier yet by definition; export here is read-only,
    # never an assignment step (see order_export.export_pending_order).
    split_size: int = 0
    columns: list[str] | None = None

    @field_validator("columns", mode="before")
    @classmethod
    def _drop_null_columns(cls, value):
        # An older client sends null for a column it has no key for (e.g.
        # Supplier Code/Name in Stock Client 0.1.79); drop it, don't 422.
        return [c for c in value if c] if isinstance(value, list) else value
    file_format: str = "xls"  # owner default (2026-10-22): 'xls'
    order_no: str | None = None
    images: bool = False  # see ExportOrderRequest.images
    remarks: dict[str, str] | None = None  # see ExportOrderRequest.remarks


class EmergencyRepairRequest(BaseModel):
    # Guard rail: the destructive REPAIR_ALLOW_DATA_LOSS path only runs when the
    # caller explicitly opts in. The UI sends this from a confirmation dialog.
    confirm: bool = False


class PmOrderRequest(BaseModel):
    # The store's last sale bill / last GRN off its POS (both required).
    last_bill: str = ""  # optional since 2026-12-04: the PM submits the last GRN only
    last_grn: Union[int, str]
    order_type: str = "REGULAR"  # REGULAR (compares) or WH (warehouse order, no compare)
    confirmed: bool = False  # acknowledge a same-day pending-assignment warning


class OrderAutomationRequest(BaseModel):
    automated_order_enabled: bool = False
    production_mode: bool = False
    min_delay_seconds: int = 60
    max_delay_seconds: int = 420


class MessageSettingRequest(BaseModel):
    enabled: bool = False
    targets: List[dict] = []  # [{"name": "...", "kind": "group"|"contact"}]


class CompareModeRequest(BaseModel):
    mode: str  # PREVIOUS_PENDING / TODAY / PENDING_LIST / TODAY_PENDING / NONE / HO


# ---- Fast-mover cover rule and store transfers (2026-11-29) -----------------

class FastRuleSettingsRequest(BaseModel):
    enabled: bool = False          # manual Order Process runs
    auto_enabled: bool = False     # morning / evening / Saturday / auto order entry
    min_days: int = 8
    max_days: int = 10
    top_n: int = 100


class FastPinRequest(BaseModel):
    pin: Optional[str] = None      # FAST / NEVER; None removes the pin
    product_name: Optional[str] = None


class CoverRuleRequest(BaseModel):
    rule: str                      # FAST (8/10) or NORMAL (13/18)


class StoreTransferRequestBody(BaseModel):
    tenant_id: str
    store_id: str                  # platform store_id of the ordering store
    from_store_id: str             # platform store_id of the giving store
    packs: Optional[int] = None    # None = as much as it can spare, up to the open qty
    cover_days: int = 18
    note: Optional[str] = None


class TransferStatusRequest(BaseModel):
    status: str                    # DONE or CANCELLED


class SupplyWatchAddRequest(BaseModel):
    product_code: int
    note: Optional[str] = None


class SupplyWatchCloseRequest(BaseModel):
    reason: str                    # ORDERED, NOT_NEEDED, DISCONTINUED, OTHER
    note: Optional[str] = None


class SupplyWatchMatchRequest(BaseModel):
    supplier_code: str
    supplier_product_code: Optional[str] = None
    supplier_product_name: str


class SisterStockSettingsRequest(BaseModel):
    # None = leave as is.
    auto_transfer: Optional[bool] = None
    block_assign: Optional[bool] = None
