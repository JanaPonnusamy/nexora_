"""Legacy Order console API.

A web trigger for the two buttons of the old VB.NET OrderManagement app: Sync
and Order Process. Everything here reads and writes the OLD OrderNMC database
and the branch DBs it points at -- NOT NEXORA_PLATFORM's sync.* tables. This
is a platform-ops console (DB recovery, sync jobs) with no per-tenant model
of its own, so it's gated to super admin / platform users only rather than
tenant-scoped like the rest of the API.
"""
import logging
import os
import re
import socket
import threading
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, UploadFile, File
from fastapi.encoders import jsonable_encoder

from modules.procurement import abnormal_sales_service
from modules.procurement.pm_schemas import DontConsiderUpdate

from config.database import get_connection
from dependencies.auth import get_current_user
from dependencies.store_scope import has_unrestricted_scope, require_super_admin
from modules.legacy_order import auto_order_entry, database, evening_order, morning_order, saturday_order, order_export, order_reason, repository, rulebook_order, service, sister_stock_guard, supplier_match_review, supplier_export_settings, supplier_order_mail, supplier_portal, supplier_stock_harvest, supplier_whatsapp, sync_engine
from modules.legacy_order.schemas import CompareModeRequest, PmOrderRequest, AssignSupplierRequest, AutoAssignRequest, CompareTodayRequest, EveningScheduleRequest, OrderDefaultsRequest, OrderEngineRequest, OrderModeRequest, ComparePreviousOrderRequest, CompareSupplierRequest, EmergencyRepairRequest, ExportOrderRequest, ExportPendingOrderRequest, JobStarted, OrderProcessRequest, RestoreBackupOrderRequest, SkipProductRequest, SupplierPortalRequest, SupplierWhatsAppNumberRequest, SupplierHarvestRequest, SupplierMatchConfirmRequest, SupplierWhatsAppContactRequest, SupplierWhatsAppSentRequest, StockUpdateRequest, StockUpdateAllRequest, StockUpdateAllStarted, SupplierCodeRequest, SupplierExportSettingRequest, SyncRequest, UpdateOrderQtyRequest, UpdateQtyCheckRequest, UpdateRemarksRequest, WorkflowActionRequest, OrderAutomationRequest, MessageSettingRequest, AddPendingOrderItemRequest, AddPendingOrderItemsRequest, ClearPendingOrderItemsRequest, CompleteGapReviewRequest, MorningScheduleRequest, SaturdayScheduleRequest, SisterStockSettingsRequest


def _header_value(value) -> str:
    # h11 rejects a header value with leading/trailing whitespace and Starlette
    # can only encode latin-1. OrderNMC supplier names carry trailing padding
    # ('PURANI HOSPITAL SUPPLIES LTD  (CBM) '), and a rejected header aborts the
    # response after the 200 is logged -- the client sees a dropped connection
    # ("Unable to reach the server") instead of the file.
    text = " ".join(str(value or "").split())
    return text.encode("latin-1", "replace").decode("latin-1")


def require_admin(current_user: dict = Depends(get_current_user)) -> dict:
    if not has_unrestricted_scope(current_user):
        raise HTTPException(status_code=403, detail="Legacy Order console is restricted to platform admins.")
    return current_user


# Read-only, store-scoped order-VIEW paths a non-admin store user may GET. These
# are the "order details" views the remote-store (NMV) purchase manager needs to
# see their own order after it is processed in HO's OrderNMC. Everything else
# (DB recovery, sync/order-process/stock-update triggers, supplier assignment,
# export, workflow finalize/reopen, qty edits) stays admin-only: those are POSTs
# (blocked below for non-admins) and additionally carry their own Depends(
# require_admin), so this relaxation can never expose a mutating path.
_VIEWER_READ_PATHS = (
    re.compile(r"^/api/legacy-order/orders/[^/]+(/.*)?$"),
    re.compile(r"^/api/legacy-order/qty-check/[^/]+(/.*)?$"),
    re.compile(r"^/api/legacy-order/pending-order/[^/]+$"),
    re.compile(r"^/api/legacy-order/suppliers/[^/]+$"),
    re.compile(r"^/api/legacy-order/previous-orders/[^/]+(/.*)?$"),
    re.compile(r"^/api/legacy-order/order-cache/[^/]+/view$"),
)

# /stores has no {store_name} path param to check ownership against -- both the
# web and Electron Order Workspace call it unconditionally to populate the
# store picker before a store_name is even known. Let a non-admin store user
# through here too; list_stores() itself filters the response down to just
# their own store (see there), so this can't leak other stores' existence.
_NO_PARAM_READ_PATHS = (
    re.compile(r"^/api/legacy-order/stores$"),
    re.compile(r"^/api/legacy-order/supply-watch/alerts$"),   # filtered to the caller's stores
)


# Interactive order mutations a non-admin STORE user may perform on THEIR OWN
# store -- the remote-store purchase manager working their own order from
# outside the LAN via the Order Management desktop client. Each carries a
# {store_name} path param that _user_owns_store checks, so a store user can
# only ever touch their own store(s). Everything NOT in this set (or in
# _PM_WRITE_PATHS below) stays admin-only: sync, order-process, stock-update,
# DB recovery/repair. The previous-order compares (POST /compare-previous-
# order[/supplier]) have their own body-aware gate (see
# require_admin_or_store_pm_body) instead of appearing here, since their
# store_name is in the body, not the path -- this module-level dependency
# can't check ownership against a path param that doesn't exist.
_STORE_WRITE_PATHS = (
    re.compile(r"^/api/legacy-order/orders/[^/]+/\d+$"),         # PATCH OrderQty
    re.compile(r"^/api/legacy-order/orders/[^/]+/\d+/remarks$"), # PATCH Remarks
    re.compile(r"^/api/legacy-order/orders/[^/]+/\d+/assign$"),  # POST assign/unassign
    re.compile(r"^/api/legacy-order/orders/[^/]+/export$"),      # POST export
    re.compile(r"^/api/legacy-order/orders/[^/]+/export-pending$"),  # POST pending export (read-only)
    re.compile(r"^/api/legacy-order/orders/[^/]+/unavailable/remove$"),  # POST stock-out bulk remove
    re.compile(r"^/api/legacy-order/orders/[^/]+/auto-assign$"),  # POST bulk assign (best margin)
    re.compile(r"^/api/legacy-order/orders/[^/]+/whatsapp/(contacts|sent)$"),  # POST supplier WhatsApp contacts / sent log
    re.compile(r"^/api/legacy-order/qty-check/[^/]+/\d+$"),      # PATCH qty-check review
    re.compile(r"^/api/legacy-order/qty-check/[^/]+/sales/dont-consider$"),  # PATCH abnormal-sale review
    re.compile(r"^/api/legacy-order/qty-check/[^/]+/\d+/skip$"),  # POST skip (Procurement Esc)
)

# Order workflow finalize/reopen: purchase-manager logins only (not every store
# user), on a store they are assigned to -- owner ruling 2026-10-26 "enable
# procurement for PM users". Handlers use require_admin_or_store_pm.
_PM_WRITE_PATHS = (
    re.compile(r"^/api/legacy-order/orders/[^/]+/workflow/(finalize|reopen)$"),
    re.compile(r"^/api/legacy-order/orders/[^/]+/order-entry$"),  # PM: last bill + GRN -> Order Process
    re.compile(r"^/api/legacy-order/orders/[^/]+/suppliers/[^/]+/portal$"),  # a supplier's web-order portal (URL + login)
    re.compile(r"^/api/legacy-order/orders/[^/]+/suppliers/[^/]+/harvest$"),  # harvest supplier stock -> SupplierStock
    re.compile(r"^/api/legacy-order/orders/[^/]+/suppliers/[^/]+/match-review/confirm$"),  # map supplier product
    # Pending Supply Review (owner ruling 2026-11-27: full access for PMs):
    # mark pending (one / bulk), clear, and the "Review done" sign-off that
    # unlocks Purchase Entry Complete.
    re.compile(r"^/api/legacy-order/orders/[^/]+/gap-review/pending(/bulk|/clear)?$"),
    re.compile(r"^/api/legacy-order/orders/[^/]+/gap-review/complete$"),
    re.compile(r"^/api/legacy-order/orders/[^/]+/daily-summary/sent$"),  # PM app: day summary sent from the PM's WhatsApp
    re.compile(r"^/api/legacy-order/orders/[^/]+/order-notice/\d+/(claim|result)$"),  # PM app sends the order image HO could not
    # Not-supplied watch list (supply_watch.py): add, check now, close, keep watching, confirm a portal match.
    re.compile(r"^/api/legacy-order/orders/[^/]+/supply-watch(/check|/\d+/(close|keep|match))?$"),
)
# DELETE paths a PM may call on their own store (remove one pending item).
_PM_DELETE_PATHS = (
    re.compile(r"^/api/legacy-order/orders/[^/]+/gap-review/pending/\d+$"),
)


def _is_purchase_manager(user: dict) -> bool:
    return any("purchase" in str(r or "").lower() for r in (user.get("role_names") or []))


def _user_store_codes(user: dict) -> set:
    """Every store the user is assigned to (dbo.user_store_roles), not just the
    JWT's primary-role store -- a PM bound to several stores (e.g. NMCPM, NMHO)
    must reach each of them. Cached on the user dict for the request."""
    cached = user.get("_legacy_store_codes")
    if cached is not None:
        return cached
    codes = {str(user.get("store_code") or "").strip().upper()} - {""}
    try:
        conn = get_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                "SELECT DISTINCT s.store_code FROM dbo.user_store_roles usr "
                "JOIN dbo.stores s ON s.store_id = usr.store_id "
                "WHERE usr.user_id = TRY_CAST(? AS uniqueidentifier) AND usr.is_active = 1",
                (str(user.get("sub") or ""),),
            )
            codes |= {str(row[0] or "").strip().upper() for row in cur.fetchall()} - {""}
        finally:
            conn.close()
    except Exception:
        pass  # fall back to the primary store only
    user["_legacy_store_codes"] = codes
    return codes


def _user_owns_store(user: dict, store_name: str) -> bool:
    """A non-admin store user is locked to the stores they are assigned to.
    store_name here is the OrderNMC StoreName, which equals the platform
    store_code (globally unique)."""
    return str(store_name or "").strip().upper() in _user_store_codes(user)


def require_order_console_access(request: Request, current_user: dict = Depends(get_current_user)) -> dict:
    """Platform admins get the whole console. A non-admin user assigned to a
    store may ALSO work that one store's order from outside the LAN: GET its
    read-only order views, and perform the interactive order actions on it
    (edit OrderQty / qty-check review, assign/unassign a supplier, export).
    Both the read and the write sets are store-owned paths, so the user can
    never reach another store or any admin-only trigger (sync/order-process/
    stock-update/DB recovery/finalize)."""
    if has_unrestricted_scope(current_user):
        return current_user
    path = request.url.path
    if request.method == "GET" and any(p.match(path) for p in _NO_PARAM_READ_PATHS):
        return current_user
    store_name = request.path_params.get("store_name")
    if store_name and _user_owns_store(current_user, store_name):
        if request.method == "GET" and any(p.match(path) for p in _VIEWER_READ_PATHS):
            return current_user
        if request.method in ("PATCH", "POST") and any(p.match(path) for p in _STORE_WRITE_PATHS):
            return current_user
        if request.method == "POST" and _is_purchase_manager(current_user) and any(p.match(path) for p in _PM_WRITE_PATHS):
            return current_user
        if request.method == "DELETE" and _is_purchase_manager(current_user) and any(p.match(path) for p in _PM_DELETE_PATHS):
            return current_user
    raise HTTPException(status_code=403, detail="Legacy Order console is restricted to platform admins.")


def require_admin_or_store_pm(store_name: str, current_user: dict = Depends(get_current_user)) -> dict:
    """Platform admin, or a purchase-manager login assigned to this store."""
    if has_unrestricted_scope(current_user):
        return current_user
    if _is_purchase_manager(current_user) and _user_owns_store(current_user, store_name):
        return current_user
    raise HTTPException(status_code=403, detail="Legacy Order console is restricted to platform admins.")


def require_admin_or_store_pm_body(
    payload: ComparePreviousOrderRequest, current_user: dict = Depends(get_current_user),
) -> dict:
    """Same as require_admin_or_store_pm, for the previous-order compare
    endpoints -- their store_name lives in the POST body, not the path, so
    _user_owns_store must be checked against payload.store_name instead of
    a path param. CompareSupplierRequest also satisfies this (it extends
    ComparePreviousOrderRequest), so one dependency covers both routes."""
    if has_unrestricted_scope(current_user):
        return current_user
    if _is_purchase_manager(current_user) and _user_owns_store(current_user, payload.store_name):
        return current_user
    raise HTTPException(status_code=403, detail="Legacy Order console is restricted to platform admins.")


async def _scope_tenant(request: Request, current_user: dict = Depends(get_current_user)):
    """Multi-tenant HOs (.32: Success + SMS) keep OrderNMC/OrderSMS/OrderSuccess
    as SEPARATE databases now; every request must pick the right one before any
    repository call connects. A store-scoped path resolves the store's own
    tenant from the platform DB (works for any caller, admin or not, and is
    authoritative even for an admin managing a store outside their own tenant).
    A store-agnostic path (GET /stores, DB health...) falls back to the
    caller's own tenant_id -- None for a platform admin, which keeps today's
    single-default-database behaviour on HOs that have no tenant split.

    MUST be async: a sync generator dependency gets its "enter" half (before
    yield) and "exit" half (after yield) each dispatched independently to
    FastAPI's dependency threadpool (anyio.to_thread.run_sync via
    contextmanager_in_threadpool), which can land them in two DIFFERENT
    contextvars Contexts. reset_active_tenant's Token was then "created in a
    different Context" -- a ValueError raised from the finally block, which
    masks whatever the route handler actually raised (e.g. a clean,
    handled NoExportableRows comes back as an opaque 500 instead of its
    intended 400) and, with log_config=None on the HO exe host, left zero
    trace anywhere. An async generator runs straight on the event loop in one
    Task/Context, so set/reset always pair correctly."""
    store_name = request.path_params.get("store_name")
    tenant_id = database.platform_tenant_id_by_store_name(store_name) if store_name else None
    if not tenant_id:
        tenant_id = current_user.get("tenant_id")
    token = database.set_active_tenant(tenant_id)
    try:
        yield
    finally:
        database.reset_active_tenant(token)


router = APIRouter(
    prefix="/api/legacy-order", tags=["Legacy Order"],
    dependencies=[Depends(require_order_console_access), Depends(_scope_tenant)],
)


def _tag_origin(job_id, request: Request | None, current_user: dict | None):
    """Record who started a job and from which client (X-Nexora-Client:
    'mediq' from the desktop app, 'web' from the web console), so any other
    client watching /jobs can show where a running Order Process came from."""
    if not job_id:
        return job_id
    header = request.headers.get("x-nexora-client") if request is not None else None
    source = (header or "").strip().lower()[:20] or None
    user = current_user or {}
    # The PC: MediQ names itself (X-Nexora-Host); a browser does not, so its
    # IP is looked up. A call forwarded by another HO carries the PC's IP first
    # in X-Forwarded-For.
    ip = host = None
    if request is not None:
        forwarded = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
        ip = forwarded or (request.client.host if request.client else None)
        host = (request.headers.get("x-nexora-host") or "").strip()[:64] or None
    service.tag_job(job_id, started_by=user.get("username") or user.get("sub"), source=source,
                    client_ip=ip, client_host=host)
    if ip and not host:
        threading.Thread(target=_tag_client_host, args=(job_id, ip), daemon=True).start()
    return job_id


def _tag_client_host(job_id, ip):
    """PC name for an IP: a Device Controller PC reporting that IP, else DNS."""
    host = None
    try:
        from modules.device_controller import repository as dc
        host = next((d.get("hostname") or d.get("machine_name") for d in dc.list_devices()
                     if ip in (d.get("local_ip"), d.get("observed_ip"))), None)
    except Exception:
        logging.getLogger(__name__).debug("device lookup for %s failed", ip, exc_info=True)
    if not host and ip not in ("127.0.0.1", "::1"):
        try:
            host = socket.gethostbyaddr(ip)[0]
        except OSError:
            pass
    service.tag_job(job_id, client_host=host)


# ---- Legacy DB health & recovery (RECOVERY_PENDING / single-user / repair) ----

@router.get("/db/health")
def db_health():
    """State of the OrderNMC database (ONLINE / RECOVERY_PENDING / single-user...).
    Read-only -- powers the console's DB status card and Recheck button."""
    return database.database_health()


@router.post("/db/recover")
def db_recover():
    """Non-destructive auto-recovery: flip single-user back to MULTI_USER, or
    restart crash recovery for a RECOVERY_PENDING/SUSPECT database. Never loses
    data. This is the 'Auto Recover' button."""
    return database.recover_database(allow_data_loss=False)


@router.post("/db/emergency-repair")
def db_emergency_repair(payload: EmergencyRepairRequest):
    """Last resort: EMERGENCY + DBCC CHECKDB(REPAIR_ALLOW_DATA_LOSS). CAN LOSE
    DATA, so it only runs when the caller explicitly confirms."""
    if not payload.confirm:
        raise HTTPException(
            status_code=400,
            detail="Emergency repair must be confirmed; it can permanently lose data.",
        )
    return database.recover_database(allow_data_loss=True)


# ---- 180-day retention / DB trim (OrderNMC/OrderSMS/OrderSuccess) ----
# Design doc: docs/order-sync-redesign/Order_Sync_Redesign_Plan.md section 3.2.
# Admin-only (falls through to require_order_console_access's default deny,
# same as db/recover and db/emergency-repair above -- not listed in any of
# the viewer/store-write path sets).

@router.get("/db/retention-preview")
def db_retention_preview(retention_days: int = 180):
    """Report-only: counts rows older than the cutoff per trans table.
    Deletes nothing. Always run this before /db/retention-purge."""
    from . import retention
    return retention.count_purgeable_rows(retention_days=retention_days)


@router.post("/db/retention-purge")
def db_retention_purge(retention_days: int = 180, confirm: bool = False):
    """Deletes rows older than the cutoff from the append-only trans tables
    (SaleInformation, PurchaseTrans, ProductSaleInformation). Full history
    stays in NEXORA_PLATFORM.sync.* untouched -- this only trims the
    operational OrderNMC/OrderSMS/OrderSuccess copy. Requires confirm=true,
    same pattern as emergency-repair, since this permanently deletes rows
    from the central DB (recoverable from NEXORA_PLATFORM only)."""
    if not confirm:
        raise HTTPException(
            status_code=400,
            detail="Retention purge must be confirmed; it permanently deletes rows from the central DB.",
        )
    from . import retention
    return retention.purge_old_rows(retention_days=retention_days)


# ---- Local SQLite order cache (opt-in, LEGACY_ORDER_CACHE_ENABLED=1) ----
# Design doc: docs/order-sync-redesign/Order_Sync_Redesign_Plan.md section
# 3.3. order_process.run_order_process already builds this automatically
# after a successful order run when the flag is set; these two endpoints
# are for manual verification/ops use (admin-only, same default-deny as
# retention above) -- not required for the normal flow.

@router.post("/order-cache/{store_name}/rebuild")
def order_cache_rebuild(store_name: str):
    """Manually (re)builds the store's local order cache file from whatever
    is currently in central OrderNMC/OrderSMS/OrderSuccess. Drains any
    pending write-back on the existing file first; refuses to replace it
    if that drain fails (see order_cache.builder.build_cache_for_store)."""
    from .order_cache import builder
    try:
        path = builder.build_cache_for_store(store_name)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"store_name": store_name, "cache_path": path}


@router.post("/order-cache/{store_name}/drain-writeback")
def order_cache_drain_writeback(store_name: str):
    """Manually drains the store's pending local edits to central without
    rebuilding the cache file. Mirrors what build normally does automatically
    before a replace."""
    from .order_cache import builder, writeback
    path = builder.cache_path(store_name)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No order cache file for '{store_name}'.")
    return writeback.drain(path)


_cache_build_lock = threading.Lock()


@router.get("/order-cache/{store_name}/view")
def order_cache_view(store_name: str, have: Optional[str] = None):
    """Read-only: the store's local order cache content if one exists yet
    (None/empty when LEGACY_ORDER_CACHE_ENABLED hasn't built one for this
    store, or the feature isn't enabled at all) -- the client falls back to
    the existing live qty-check/orders endpoints in that case. Open to a
    normal store user on their own store (see _VIEWER_READ_PATHS), same
    access level as the live reads it's meant to speed up."""
    from .order_cache import builder, reader
    # Supplier stock imported after the order was built: refresh just that
    # table first so the PC's copy carries it (cheap no-op when unchanged).
    try:
        builder.refresh_supplier_stock(store_name)
    except Exception:
        logging.getLogger(__name__).exception("order cache supplier-stock refresh failed for %s", store_name)
    # The order may be made by another HO node on the same database, so the
    # file is checked against HO's current order, not only rebuilt by this
    # node's Order Process. A stale copy is never served: the PC would find
    # the new lines missing and fall back to live SQL on every load.
    try:
        if builder.rebuilding(store_name) or builder.order_outdated(store_name):
            builder.rebuild_in_background(store_name)
            return {"available": False, "rebuilding": True}
    except Exception:
        logging.getLogger(__name__).exception("order cache order check failed for %s", store_name)
    if have:
        # have = the stamp the PC already holds: answer with meta only when
        # nothing changed, so the 2-minute poll doesn't re-send megabytes.
        meta = reader.read_meta(store_name, builder.cache_path)
        if meta is not None and reader.stamp_of(meta) == have:
            return {"available": True, "unchanged": True, "stamp": have, "meta": meta}
    data = reader.read_cache(store_name, builder.cache_path)
    if data is None and os.environ.get("LEGACY_ORDER_CACHE_ENABLED") == "1":
        # No file yet (cache switched on after the last order, or a store whose
        # order never ran here): build it once on first open instead of making
        # every viewer -- superadmin included -- wait for the next Order Process.
        with _cache_build_lock:
            data = reader.read_cache(store_name, builder.cache_path)
            if data is None:
                try:
                    builder.build_cache_for_store(store_name)
                    data = reader.read_cache(store_name, builder.cache_path)
                except Exception:
                    logging.getLogger(__name__).exception("order cache on-demand build failed for %s", store_name)
    if data is None:
        return {"available": False}
    return {"available": True, **data}


# ---- Order cache monitor (Sync > Order Cache Monitor) ----
# Design doc: Order_Sync_Redesign_Plan.md section 3.3, extended this turn:
# per-store file age / last write-back time+status / unsynced row count /
# connection status, plus admin-only force actions. Same default-deny as the
# rest of this block (platform admin only).

@router.get("/order-cache/monitor")
def order_cache_monitor_status(current_user: dict = Depends(require_admin)):
    """One row per active store: whether a cache file exists, its age, last
    write-back outcome, how many order_lines rows have a local edit newer
    than their last sync (synced_at < updated_at), and connection_status."""
    from .order_cache import monitor as order_cache_monitor
    stores = repository.list_stores(active_only=True)
    names = [s["store_name"] for s in stores]
    return {"stores": order_cache_monitor.status_all(names)}


@router.get("/order-cache/{store_name}/monitor")
def order_cache_monitor_one(store_name: str, current_user: dict = Depends(require_admin)):
    from .order_cache import monitor as order_cache_monitor
    return order_cache_monitor.status_for_store(store_name)


@router.post("/order-cache/{store_name}/force-pull")
def order_cache_force_pull(store_name: str, current_user: dict = Depends(require_admin)):
    """Admin action: rebuild the store's cache file straight from whatever
    is in central right now, same as order_cache_rebuild above -- kept as a
    separate 'force-pull' name/route under the monitor so the frontend's
    monitor screen reads as one coherent admin tool, not two unrelated
    endpoints for the same action."""
    from .order_cache import builder
    try:
        path = builder.build_cache_for_store(store_name)
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    return {"store_name": store_name, "cache_path": path}


@router.post("/order-cache/{store_name}/force-push")
def order_cache_force_push(store_name: str, current_user: dict = Depends(require_admin)):
    """Admin action: drains pending write-back to central without waiting
    for the next Order Process run -- 'push the store's edits up to HO now'.
    Mirrors order_cache_drain_writeback above; exposed again under the
    monitor route set for the same reason as force-pull."""
    from .order_cache import builder, writeback, monitor as order_cache_monitor
    path = builder.cache_path(store_name)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No order cache file for '{store_name}'.")
    result = writeback.drain(path)
    if result["ok"]:
        order_cache_monitor.mark_connection_ok(path)
    return result


@router.get("/order-cache/{store_name}/export")
def order_cache_export_file(store_name: str, current_user: dict = Depends(require_admin)):
    """Downloads the store's raw .sqlite cache file -- the 'push to store
    client' / offline-fallback path: HO hands this file to the admin, who
    gets it to the store PC however the network allows (USB, mail, WhatsApp)
    and imports it there, or (reverse direction) the admin downloads it here
    to inspect/back it up before a force action."""
    from .order_cache import builder
    path = builder.cache_path(store_name)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No order cache file for '{store_name}'.")
    with open(path, "rb") as fh:
        content = fh.read()
    return Response(
        content=content,
        media_type="application/x-sqlite3",
        headers={"Content-Disposition": f'attachment; filename="order_cache_{store_name}.sqlite"'},
    )


@router.post("/order-cache/{store_name}/send")
def order_cache_send_file(
    store_name: str,
    channel: str = Query("whatsapp", pattern="^(whatsapp|email)$"),
    current_user: dict = Depends(require_admin),
):
    """Offline fallback: when the store PC has no direct path to HO, send
    its current cache file as a WhatsApp attachment (or email) to the admin,
    who downloads it on the store PC and imports it with the SAME import
    endpoint below that HO itself uses -- one import code path for both
    directions, per the owner's instruction this turn."""
    from .order_cache import builder, sendfile
    path = builder.cache_path(store_name)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail=f"No order cache file for '{store_name}'.")
    return sendfile.send_cache_file(store_name, path, channel=channel)


@router.post("/order-cache/{store_name}/import")
def order_cache_import_file(
    store_name: str,
    file: UploadFile = File(...),
    current_user: dict = Depends(require_admin),
):
    """Imports an uploaded .sqlite cache file (received by mail/WhatsApp when
    the store PC had no direct HO connection) and drains it through the
    SAME writeback.drain() logic a live local drain would use -- the file is
    staged at the store's normal cache path first, so there is exactly one
    drain code path regardless of how the file got here."""
    from .order_cache import builder, writeback, monitor as order_cache_monitor
    content = file.file.read()
    if not content.startswith(b"SQLite format 3\x00"):
        raise HTTPException(status_code=400, detail="Uploaded file is not a SQLite database.")
    path = builder.cache_path(store_name)
    tmp_path = path + ".import.tmp"
    with open(tmp_path, "wb") as fh:
        fh.write(content)
    try:
        # Any pending write-back already sitting in the file HO currently has
        # must drain first -- importing must never silently discard edits
        # the live file hadn't pushed yet, same rule build_cache_for_store
        # already enforces on a normal rebuild.
        if os.path.exists(path):
            existing_drain = writeback.drain(path)
            if not existing_drain["ok"]:
                raise HTTPException(
                    status_code=409,
                    detail=f"Cannot import over '{store_name}': the current cache file's own "
                    f"pending write-back did not drain ({existing_drain.get('error')}). Resolve that first.",
                )
            os.remove(path)
        os.replace(tmp_path, path)
    finally:
        if os.path.exists(tmp_path):
            os.remove(tmp_path)
    result = writeback.drain(path)
    if result["ok"]:
        order_cache_monitor.mark_connection_ok(path)
    return {"store_name": store_name, "imported": True, "writeback": result}


@router.get("/stores")
def list_stores(active_only: bool = True, current_user: dict = Depends(get_current_user)):
    """Branches from OrderNMC.Stores. Credentials are never returned. A
    non-admin store user gets back only their own store (see
    require_order_console_access), so they can still populate the store
    picker without seeing -- or reaching -- any other branch."""
    try:
        stores = repository.list_stores(active_only)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not has_unrestricted_scope(current_user):
        stores = [s for s in stores if _user_owns_store(current_user, s["store_name"])]
    return [
        {
            "store_code": s["store_code"],
            "store_name": s["store_name"],
            "server_name": s["server_name"],
            "database": s["database"],
            "is_active": s["is_active"],
            "last_sync_time": s["last_sync_time"],
            "last_sync_status": s["last_sync_status"],
            "tenant_id": s.get("tenant_id"),
            "tenant_name": s.get("tenant_name"),
            "display_name": s.get("display_name") or s["store_name"],
        }
        for s in stores
    ]


@router.get("/tables")
def list_tables():
    return [
        {"source": src, "destination": dest} for src, dest in sync_engine.TABLE_PLAN
    ]


@router.get("/defaults")
def defaults():
    # warehouse_source: the ONE warehouse store that actually feeds the
    # tenant currently in scope (e.g. SHP for SMS, NMW for Nathan) -- distinct
    # from warehouse_stores, which is the global set of warehouse names across
    # EVERY tenant on this HO and can't by itself tell the frontend which one
    # applies to the stores it's showing right now.
    try:
        tenant_stores = repository.list_stores(active_only=True)
        warehouse_source = next(
            (s["store_name"] for s in tenant_stores if service.is_warehouse_store(s["store_name"])), None
        )
    except database.LegacyDatabaseUnavailable:
        warehouse_source = None
    return {"min_days": service.DEFAULT_MIN_DAYS, "max_days": service.DEFAULT_MAX_DAYS,
            "recency_days": service.DEFAULT_RECENCY_DAYS,
            "warehouse_recency_days": service.WAREHOUSE_RECENCY_DAYS,
            "warehouse_stores": sorted(service.WAREHOUSE_STORES),
            "warehouse_source": warehouse_source}


@router.post("/sync", response_model=JobStarted)
def start_sync(payload: SyncRequest, current_user: dict = Depends(get_current_user), request: Request = None):
    try:
        job_id = service.start_sync(payload.store_name, payload.tables)
        return JobStarted(job_id=_tag_origin(job_id, request, current_user))
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        status = 409 if "already running" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))


@router.post("/order-process", response_model=JobStarted)
def start_order_process(
    payload: OrderProcessRequest, current_user: dict = Depends(get_current_user), request: Request = None,
):
    try:
        job_id = service.start_order_process(
            payload.store_name, payload.min_days, payload.max_days, payload.mode,
            notify_group=payload.notify_group,
            confirmed=payload.confirmed,
            confirmed_order_id=payload.confirmed_order_id,
            confirmed_count=payload.confirmed_count,
            confirmed_stale_order=payload.confirmed_stale_order,
            engine=payload.engine,
            recency_days=payload.recency_days,
            compare_today_previous=payload.compare_today_previous,
            compare_mode=payload.compare_mode,
            last_bill=payload.last_bill,
            last_grn=payload.last_grn,
            fast_rule=payload.fast_rule,
            fast_min_days=payload.fast_min_days,
            fast_max_days=payload.fast_max_days,
            fast_top_n=payload.fast_top_n,
        )
        return JobStarted(job_id=_tag_origin(job_id, request, current_user))
    except service.QtyCheckConfirmationRequired as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except service.StaleCurrentOrder as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        status = 409 if "already running" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))


# ---- Order engine: legacy SQL or Procurement rule book (both kept) ----

@router.get("/engine/{store_name}")
def get_order_engine(store_name: str):
    try:
        return {"store_name": store_name, "engine": rulebook_order.get_store_engine(store_name),
                "engines": list(rulebook_order.ENGINES), "rulebook_params": rulebook_order.rule_params(store_name),
                "compare_today_previous": rulebook_order.get_compare_today(store_name),
                "compare_mode": rulebook_order.get_compare_mode(store_name),
                "compare_modes": list(rulebook_order.COMPARE_MODES),
                "order_defaults": rulebook_order.get_order_defaults(store_name),
                "mode": rulebook_order.get_order_mode(store_name) or "local"}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/mode")
def set_order_mode(store_name: str, payload: OrderModeRequest, current_user: dict = Depends(require_admin)):
    """The store's fixed Source for the evening/scheduled run (admin only)."""
    try:
        return rulebook_order.set_order_mode(
            store_name, payload.mode, current_user.get("username") or current_user.get("sub"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/order-defaults")
def set_order_defaults(store_name: str, payload: OrderDefaultsRequest, current_user: dict = Depends(require_admin)):
    """The store's saved Min/Max/Recency override for Order Process (admin
    only); any field left out/None falls back to the global or warehouse
    default again."""
    try:
        return rulebook_order.set_order_defaults(
            store_name, payload.min_days, payload.max_days, payload.recency_days,
            current_user.get("username") or current_user.get("sub"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}")
def set_order_engine(store_name: str, payload: OrderEngineRequest, current_user: dict = Depends(require_admin)):
    """The store's default engine for Order Process (admin only)."""
    try:
        return rulebook_order.set_store_engine(store_name, payload.engine,
                                               current_user.get("username") or current_user.get("sub"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/compare-mode")
def set_compare_mode(store_name: str, payload: CompareModeRequest, current_user: dict = Depends(require_admin)):
    """The store's saved Compare mode for Order Process (admin only)."""
    try:
        return rulebook_order.set_compare_mode(store_name, payload.mode,
                                               current_user.get("username") or current_user.get("sub"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/compare-today")
def set_compare_today(store_name: str, payload: CompareTodayRequest, current_user: dict = Depends(require_admin)):
    """The store's "Compare today's previous order" setting (admin only):
    every Order Process then compares the new order with the store's earlier
    order from today (skipped when there is none)."""
    try:
        return rulebook_order.set_compare_today(store_name, payload.enabled,
                                                current_user.get("username") or current_user.get("sub"))
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Evening (second) order: every chosen store + compare, at a set time ----

@router.get("/schedule/evening")
def get_evening_schedule(current_user: dict = Depends(require_admin)):
    try:
        return evening_order.get_schedule()
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/schedule/evening")
def set_evening_schedule(payload: EveningScheduleRequest, current_user: dict = Depends(require_admin)):
    try:
        return evening_order.set_schedule(payload.enabled, payload.run_at, payload.stores,
                                          current_user.get("username") or current_user.get("sub"), payload.days)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/schedule/saturday")
def get_saturday_schedule(current_user: dict = Depends(require_admin)):
    try:
        return saturday_order.get_schedule()
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/schedule/saturday")
def set_saturday_schedule(payload: SaturdayScheduleRequest, current_user: dict = Depends(require_admin)):
    try:
        return saturday_order.set_schedule(payload.enabled, payload.run_at, payload.until, payload.stores,
                                           payload.days, current_user.get("username") or current_user.get("sub"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/schedule/saturday/run")
def run_saturday_order_now(current_user: dict = Depends(require_admin)):
    """Run the Saturday regular order now (counts as today's run)."""
    try:
        return saturday_order.run_now()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/orders/{store_name}/daily-summary.png")
def daily_summary_image(store_name: str, product_type: str = "all", current_user: dict = Depends(get_current_user)):
    """End-of-day summary image (orders, suppliers, skipped, open ...)."""
    from fastapi.responses import Response
    from modules.legacy_order import daily_summary

    try:
        return Response(daily_summary.render(daily_summary.collect(store_name, product_type)), media_type="image/png")
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/daily-summary/status")
def daily_summary_status(store_name: str, product_type: str = "all", current_user: dict = Depends(get_current_user)):
    from modules.legacy_order import daily_summary

    try:
        return daily_summary.status(store_name, product_type)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/daily-summary/sent")
def daily_summary_sent(store_name: str, payload: dict, current_user: dict = Depends(require_admin_or_store_pm)):
    from modules.legacy_order import daily_summary

    try:
        return daily_summary.mark_sent(store_name, (payload or {}).get("product_type"), current_user.get("username"))
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/order-notice/preview")
def order_notice_preview(store_name: str, current_user: dict = Depends(require_admin)):
    """The ORDER_GENERATED summary image for the store's current order (PNG),
    exactly what the WhatsApp group receives."""
    from fastapi.responses import Response
    from modules.legacy_order import order_notice

    try:
        return Response(order_notice.render(order_notice.collect(store_name)), media_type="image/png")
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/order-notice/pending-any")
def order_notice_pending_any(current_user: dict = Depends(require_admin)):
    """Newest order image of any store still waiting for a WhatsApp. Polled by
    the super admin's Stock Client, the only sender of order images."""
    from modules.legacy_order import order_notice

    try:
        return {"pending": order_notice.pending_any()}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/order-notice/pending")
def order_notice_pending(store_name: str, current_user: dict = Depends(get_current_user)):
    """The store's order image still waiting for a WhatsApp (HO could not send
    it), or {"pending": None}. Polled by the PM's Stock Client."""
    from modules.legacy_order import order_notice

    try:
        return {"pending": order_notice.pending(store_name)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/order-notice/{order_id}/claim")
def order_notice_claim(store_name: str, order_id: int, current_user: dict = Depends(require_admin_or_store_pm)):
    """This PC's WhatsApp takes the image (one PC per image, 5-minute lease)."""
    from modules.legacy_order import order_notice

    try:
        row = order_notice.claim(store_name, order_id, current_user.get("username"))
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=409, detail="Another PC is sending this image, or it was already sent.")
    return row


@router.get("/orders/{store_name}/order-notice/{order_id}/image.png")
def order_notice_image(store_name: str, order_id: int, current_user: dict = Depends(get_current_user)):
    """The queued image, exactly as rendered when the order finished."""
    from fastapi.responses import Response
    from modules.legacy_order import order_notice

    try:
        png = order_notice.image(store_name, order_id)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if not png:
        raise HTTPException(status_code=404, detail="No queued image for this order.")
    return Response(png, media_type="image/png")


@router.post("/orders/{store_name}/order-notice/{order_id}/result")
def order_notice_result(store_name: str, order_id: int, payload: dict, current_user: dict = Depends(require_admin_or_store_pm)):
    """{status: 'sent'|'failed', sent_to?, error?} from the PC that claimed it."""
    from modules.legacy_order import order_notice

    payload = payload or {}
    status = "sent" if payload.get("status") == "sent" else "failed"
    try:
        return order_notice.report(store_name, order_id, status, by=current_user.get("username"),
                                   sent_to=payload.get("sent_to"), error=payload.get("error"))
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/order-notice/outbox")
def order_notice_outbox(days: int = 7, store_name: str | None = None, current_user: dict = Depends(require_admin)):
    """Every order image of the last days: who sent it, from where, or why not."""
    from modules.legacy_order import order_notice

    try:
        return order_notice.outbox(max(1, min(int(days), 60)), store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/order-notice/send")
def order_notice_send(store_name: str, current_user: dict = Depends(require_admin)):
    """Send the current order's summary image to the store's linked group now
    (also when ORDER_GENERATED is switched off -- a test send)."""
    from modules.legacy_order import order_notice

    try:
        return order_notice.send(store_name, None, force=True)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/order-notice/settings")
def order_notice_settings(current_user: dict = Depends(require_admin)):
    """Movement thresholds (bills in 90 days) for the order summary image."""
    from modules.legacy_order import order_notice

    try:
        return order_notice.get_settings()
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/order-notice/settings")
def save_order_notice_settings(payload: dict, current_user: dict = Depends(require_admin)):
    from modules.legacy_order import order_notice

    try:
        return order_notice.save_settings(payload or {}, actor=current_user.get("username"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/schedule/morning")
def get_morning_schedules(current_user: dict = Depends(require_admin)):
    """Morning auto order, one entry per legacy database (tenant) this HO
    serves, with today's per-store progress."""
    try:
        return morning_order.get_schedules()
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/schedule/morning/{tenant_key}")
def set_morning_schedule(tenant_key: str, payload: MorningScheduleRequest,
                         current_user: dict = Depends(require_admin)):
    try:
        return morning_order.set_schedule(tenant_key, payload.enabled, payload.run_at, payload.until,
                                          payload.stores, payload.retry_minutes,
                                          actor=current_user.get("username"), days=payload.days,
                                          extend=payload.extend, alert_chat=payload.alert_chat)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- morning alerts: sent from the super admin's Stock Client WhatsApp --------

@router.get("/schedule/morning/alerts/pending-any")
def morning_alert_pending_any(current_user: dict = Depends(require_admin)):
    """The oldest morning alert of today still waiting for a WhatsApp, from
    any tenant this HO serves (with its tenant_key), or {"pending": None}."""
    from modules.legacy_order import morning_alert

    for t in morning_order.tenants():
        try:
            with morning_order._in_tenant(t["tenant_id"]):
                row = morning_alert.pending()
        except Exception:
            logging.getLogger(__name__).debug("morning alerts unreadable for %s", t["database"], exc_info=True)
            continue
        if row:
            return {"pending": {**row, "tenant_key": morning_order._tenant_key(t["tenant_id"])}}
    return {"pending": None}


@router.get("/schedule/morning/{tenant_key}/alerts")
def morning_alert_list(tenant_key: str, days: int = 7, current_user: dict = Depends(require_admin)):
    from modules.legacy_order import morning_alert

    try:
        t = morning_order._tenant_by_key(tenant_key)
        with morning_order._in_tenant(t["tenant_id"]):
            return morning_alert.recent(max(1, min(int(days), 60)))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schedule/morning/{tenant_key}/alerts/{alert_id}/claim")
def morning_alert_claim(tenant_key: str, alert_id: int, current_user: dict = Depends(require_admin)):
    from modules.legacy_order import morning_alert

    try:
        t = morning_order._tenant_by_key(tenant_key)
        with morning_order._in_tenant(t["tenant_id"]):
            row = morning_alert.claim(alert_id, current_user.get("username"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if not row:
        raise HTTPException(status_code=409, detail="Another PC is sending this alert, or it was already sent.")
    return row


@router.post("/schedule/morning/{tenant_key}/alerts/{alert_id}/result")
def morning_alert_result(tenant_key: str, alert_id: int, payload: dict, current_user: dict = Depends(require_admin)):
    """{status: 'sent'|'failed', error?} from the PC that claimed it."""
    from modules.legacy_order import morning_alert

    payload = payload or {}
    try:
        t = morning_order._tenant_by_key(tenant_key)
        with morning_order._in_tenant(t["tenant_id"]):
            return morning_alert.report(alert_id, "sent" if payload.get("status") == "sent" else "failed",
                                        by=current_user.get("username"), error=payload.get("error"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schedule/morning/{tenant_key}/stores/{store_code}/retry")
def retry_morning_store(tenant_key: str, store_code: str, current_user: dict = Depends(require_admin)):
    """Clear today's morning-order result for one store so it runs again as
    soon as it is online (path param is store_code, not store_name, so the
    tenant comes from tenant_key rather than the store-name lookup)."""
    try:
        return morning_order.reset_store_today(tenant_key, store_code)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.post("/schedule/evening/run")
def run_evening_order_now(current_user: dict = Depends(require_admin)):
    """Run the evening order now (counts as today's run)."""
    try:
        return evening_order.run_now()
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/engine/{store_name}/compare.xlsx")
def compare_order_engines(store_name: str, recency_days: Optional[int] = None,
                          current_user: dict = Depends(require_admin)):
    """Dry run: legacy vs rule-book order for the store from the same central
    data, as an Excel workbook. Writes nothing. recency_days: the store's
    Order-settings value (default service.default_recency_days)."""
    try:
        store = service._resolve_store(store_name)
        warehouse = service.is_warehouse_store(store_name)
        data = rulebook_order.compare_engines(
            store, warehouse,
            service.WAREHOUSE_MIN_DAYS if warehouse else service.DEFAULT_MIN_DAYS,
            service.WAREHOUSE_MAX_DAYS if warehouse else service.DEFAULT_MAX_DAYS,
            recency_days or service.default_recency_days(store_name),
        )
        body = rulebook_order.compare_workbook(data)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    name = f"{store_name}_Legacy_vs_RuleBook_{data['as_of']:%Y%m%d_%H%M}.xlsx"
    return Response(content=body, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})


@router.get("/orders/{store_name}/qty-check-confirmation")
def qty_check_confirmation(store_name: str):
    """Preview for the processing confirmation dialog: how many qtycheck=1/
    status=0 products are pending supplier assignment on the current-date
    order. When count > 1, the client must confirm Order & Process (see
    schemas.OrderProcessRequest.confirmed and service.start_order_process)
    -- this is a warning, not a lock, so there is no token/unlock step here;
    the server simply recomputes the live order_id/count again at
    /order-process time and rejects (409) if either has changed since this
    preview."""
    try:
        order_id, count, sample = repository.qty_check_confirmation_count(store_name)
        return {"order_id": order_id, "count": count, "sample": sample}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/stores/{store_name}/supplier-stock-count")
def supplier_stock_count(store_name: str, supplier_code: str):
    """Raw SupplierStock row count for one store/supplier -- a plain record
    count, independent of any open-order join (unlike
    /orders/{store}/by-supplier/export-count). Used to show before/after
    counts around a Stock Update / Stock Update All run."""
    try:
        return {"store_name": store_name, "supplier_code": supplier_code,
                "count": repository.supplier_stock_count(store_name, supplier_code)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/stock-update", response_model=JobStarted)
def start_stock_update(payload: StockUpdateRequest, current_user: dict = Depends(get_current_user),
                       request: Request = None):
    """Push the source ("HO") store's own branch stock into this store's
    central SupplierStock rows -- the web trigger for the Universal Supplier
    Stock Distribution feature, scoped to one store."""
    try:
        job_id = service.start_stock_update(payload.store_name, payload.source_store_name)
        return JobStarted(job_id=_tag_origin(job_id, request, current_user))
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        status = 409 if "already running" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.post("/stock-update-all", response_model=StockUpdateAllStarted)
def start_stock_update_all(payload: StockUpdateAllRequest, current_user: dict = Depends(get_current_user),
                           request: Request = None):
    """Push the tenant's warehouse stock into EVERY other active store's
    SupplierStock in one click (e.g. SHP -> SMA/SMF/SMG for SMS), instead of
    clicking "Stock update only" once per store. The warehouse/source store is
    resolved per the tenant currently in scope (router._scope_tenant) unless
    the caller passes one explicitly."""
    try:
        result = service.start_stock_update_all(payload.source_store_name)
        for started in result.get("started", []):
            _tag_origin(started.get("job_id"), request, current_user)
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    except Exception as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc


@router.get("/jobs")
def list_jobs(limit: int = 20):
    return service.list_jobs(limit)


@router.get("/jobs/{job_id}")
def get_job(job_id: str):
    job = service.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="Job not found")
    return job


@router.get("/orders/{store_name}")
def order_summary(store_name: str):
    """The current OrderManagement rows for a store -- the VB main grid."""
    try:
        return repository.order_summary(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/workflow")
def order_workflow(store_name: str):
    """Readiness and durable finalization state for the latest generated order."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        return repository.order_workflow_summary(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/header")
def order_header(store_name: str):
    """Order number/date + last GRN number/date for the Order Workspace footer,
    plus the (order_id, updated_at) fingerprint the client uses to detect a
    regenerated order or a line-level change since it last loaded."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        return repository.order_header_summary(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/workflow/audit")
def order_workflow_audit(store_name: str, limit: int = 50):
    try:
        return repository.order_workflow_audit(store_name, limit)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/workflow/finalize")
def finalize_order(
    store_name: str,
    payload: WorkflowActionRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    try:
        return repository.set_order_workflow_finalized(
            store_name, current_user.get("username") or current_user.get("sub"), payload.note
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/workflow/reopen")
def reopen_order(
    store_name: str,
    payload: WorkflowActionRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    try:
        return repository.set_order_workflow_finalized(
            store_name, current_user.get("username") or current_user.get("sub"), payload.note,
            reopen=True,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/orders/{store_name}/{product_code}")
def update_order_qty(
    store_name: str, product_code: int, payload: UpdateOrderQtyRequest,
    current_user: dict = Depends(get_current_user),
):
    """Manual review edit -- the VB grid's editable OrderQty cell. Setting 0
    marks a product 'no need' without requiring a supplier order."""
    try:
        updated = repository.update_order_qty(
            store_name, product_code, payload.order_qty,
            current_user.get("username") or current_user.get("sub"),
        )
        if not updated:
            raise HTTPException(status_code=404, detail="Order row not found")
        return {"store_name": store_name, "product_code": product_code, "order_qty": payload.order_qty}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Supplier-assignment ordering workflow (Purchase-Manager-style grid) ----

@router.get("/suppliers/{store_name}")
def list_suppliers(store_name: str, search: str = ""):
    """Supplier search list for a store (VB dgvSupplierList)."""
    try:
        return repository.list_suppliers(store_name, search)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/by-supplier")
def orders_by_supplier(store_name: str, supplier_code: str, mode: str = "history"):
    """Orderable rows for a supplier -- mode='history' (purchase history) or
    mode='stock' (live SupplierStock match, with stock/rack columns)."""
    try:
        return repository.orders_by_supplier(store_name, supplier_code, mode, last_offer=True)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/all-open")
def all_open_orderables(store_name: str):
    """Every still-open orderable product for the store, independent of any
    supplier match -- the By Supplier grid's "Load all products" toggle. The
    operator assigns/exports these to whichever supplier is picked."""
    try:
        return repository.all_open_orderables(store_name, last_offer=True)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/line-states")
def order_line_states(store_name: str):
    """Live status/qty per order line, overlaid on the store PC's order cache."""
    try:
        return {"rows": repository.order_line_states(store_name)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/supplier-stock-compare")
def supplier_stock_compare(store_name: str):
    """{product_code: [every supplier's live stock/offer/discount line]} for
    the store's open order -- the Procurement row's compare-suppliers card."""
    try:
        return repository.supplier_stock_compare(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/by-supplier/export-count")
def orders_by_supplier_export_count(store_name: str, supplier_code: str):
    """Stock-mode exportable row count for this store/supplier -- exactly the
    eligibility Export always acts on, regardless of which History/Live Stock
    tab the grid is currently showing. Powers the Export button's label/count
    without loading the full stock grid just to count it."""
    try:
        return {"count": repository.orders_by_supplier_export_count(store_name, supplier_code)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/assigned")
def assigned_orders(store_name: str, supplier_code: str):
    """Rows already assigned to a supplier (status=1)."""
    try:
        return repository.assigned_orders(store_name, supplier_code, last_offer=True)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/assigned/all")
def all_assigned_orders(store_name: str):
    """Every assigned row for the store across ALL suppliers at once --
    Supplier Order Details' "All Suppliers" view."""
    try:
        return repository.all_assigned_orders(store_name, last_offer=True)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/unavailable/remove")
def remove_unavailable_from_supplier(
    store_name: str, payload: SupplierCodeRequest,
    current_user: dict = Depends(get_current_user),
):
    """Bulk-drop every currently-Assigned line for this supplier where the
    supplier's own live stock (SupplierStock.Stock) is <= 0 or unmatched --
    back to status=0, qtycheck=1, no supplier -- so another supplier can
    pick them up. See repository.remove_unavailable_from_supplier."""
    try:
        removed = repository.remove_unavailable_from_supplier(
            store_name, payload.supplier_code,
            current_user.get("username") or current_user.get("sub"),
        )
        return {"removed_product_codes": removed, "removed_count": len(removed)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/assigned/unassign-all")
def unassign_all_from_supplier(
    store_name: str, payload: SupplierCodeRequest,
    current_user: dict = Depends(get_current_user),
):
    """Bulk-drop EVERY currently-Assigned line for this supplier back to open
    (status=0, qtycheck=1, no supplier). See
    repository.unassign_all_from_supplier."""
    try:
        removed = repository.unassign_all_from_supplier(
            store_name, payload.supplier_code,
            current_user.get("username") or current_user.get("sub"),
        )
        return {"removed_product_codes": removed, "removed_count": len(removed)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/auto-assign")
def auto_assign_preview(store_name: str):
    """Bulk Assign · Best Margin preview: proposed supplier per Pending Order
    line (see repository.auto_assign_proposals)."""
    try:
        return repository.auto_assign_proposals(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/auto-assign")
def auto_assign_apply(
    store_name: str, payload: AutoAssignRequest,
    current_user: dict = Depends(get_current_user),
):
    """Assign the best-margin proposals (recomputed server-side). Lines a
    sister store can cover from unsold stock are left out (sister-stock control)."""
    try:
        codes = payload.product_codes
        if codes is None:
            codes = [p["product_code"] for p in repository.auto_assign_proposals(store_name)["rows"] if p["supplier_code"]]
        blocked = sister_stock_guard.blocked_codes(store_name, codes)
        result = repository.auto_assign_apply(
            store_name, [c for c in codes if int(c) not in blocked],
            current_user.get("username") or current_user.get("sub"),
        )
        result["sister_stock_blocked"] = sorted(blocked)
        service._push_to_mirrors(store_name)  # supplier assignments changed: remote gets it on its next pull
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/{product_code}/assign")
def assign_supplier(
    store_name: str, product_code: int, payload: AssignSupplierRequest,
    current_user: dict = Depends(get_current_user),
):
    """Assign/unassign a supplier to an order line (VB status 0<->1 toggle).
    Sister-stock control: assigning while another store holds the product
    unsold is refused (409, detail.code SISTER_STOCK) unless a reason is given."""
    try:
        info = sister_stock_guard.check_line(store_name, product_code, payload.supplier_code) \
            if sister_stock_guard.block_assign_on() else None
        if info:
            if not payload.override_reason:
                raise HTTPException(status_code=409, detail=jsonable_encoder({
                    "code": "SISTER_STOCK", "message": sister_stock_guard.blocked_message(info), "info": info}))
            try:
                sister_stock_guard.record_override(
                    store_name, info, payload.supplier_code, payload.supplier_name, payload.override_reason,
                    payload.override_note, current_user.get("username") or current_user.get("sub"))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc)) from exc
        result = repository.assign_supplier(
            store_name, product_code, payload.supplier_code, payload.supplier_name,
            current_user.get("username") or current_user.get("sub"),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Order row not found")
        service._push_to_mirrors(store_name)  # supplier assignment changed: remote gets it on its next pull
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


def _export_decor(store_name, payload):
    """Title / bills-footer options for export_order (None when unused)."""
    if not (payload.image_header or payload.excel_header or payload.bills_days or payload.images):
        return None
    decor = {"excel_title": payload.excel_header}
    # Every image export carries the header: store, supplier, order date + time.
    if payload.image_header or payload.excel_header or payload.images:
        decor["title"] = True
        decor["org_name"] = (payload.org_name or "").strip() or supplier_whatsapp.organization_name(store_name)
    if payload.bills_days and payload.bills_days > 0:
        try:
            decor["footer"] = supplier_whatsapp.recent_bills(store_name, payload.supplier_code, payload.bills_days)
        except Exception:
            decor["footer"] = None  # a footer must never block the order itself
    return decor


@router.get("/orders/{store_name}/whatsapp/contacts")
def supplier_whatsapp_contacts(store_name: str):
    """Every supplier of this store with saved WhatsApp targets."""
    try:
        return {"items": supplier_whatsapp.list_contacts(store_name)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/whatsapp/contacts")
def save_supplier_whatsapp_contact(
    store_name: str, payload: SupplierWhatsAppContactRequest,
    current_user: dict = Depends(get_current_user),
):
    """Upsert one supplier's WhatsApp targets + auto-send rule (ONE group, or
    one or more contacts). An empty target list removes the entry."""
    try:
        item = supplier_whatsapp.save_contact(
            store_name, payload.supplier_code, payload.supplier_name,
            [t.model_dump() for t in payload.targets], payload.auto_send, payload.batch_size,
            payload.send_format, payload.bill_days,
            current_user.get("username") or current_user.get("sub"),
        )
        return {"item": item}
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/whatsapp/status")
def supplier_whatsapp_status(store_name: str, supplier_code: str):
    """Auto-send state for one supplier on the current order: assigned,
    already-sent and the unsent product codes (the next batch)."""
    try:
        return supplier_whatsapp.send_status(store_name, supplier_code)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/whatsapp/sent")
def mark_supplier_whatsapp_sent(
    store_name: str, payload: SupplierWhatsAppSentRequest,
    current_user: dict = Depends(get_current_user),
):
    """Record products the Stock Client just posted to the supplier."""
    try:
        return supplier_whatsapp.mark_sent(
            store_name, payload.supplier_code, payload.product_codes, payload.kind,
            current_user.get("username") or current_user.get("sub"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Supplier web-order portal (per supplier, on the supplier row) ---------
# Each supplier has its OWN ordering site + login (supplier_portal.py). When a
# store order selects a supplier and clicks Website, the client reads the
# supplier's URL/login and signs in. Only /portal/login returns the password.

def _portal_call(fn, *args):
    try:
        return fn(*args)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/supplier-portals")
def list_supplier_portals(store: str = "", current_user: dict = Depends(get_current_user)):
    """All suppliers with a saved web portal (any store), this store's first.
    Lets a screen run a website check without one /portal call per supplier,
    and still find a portal that was only saved under another store."""
    return {"items": _portal_call(supplier_portal.list_portals, store)}


@router.get("/orders/{store_name}/suppliers/{supplier_code}/portal")
def get_supplier_portal(store_name: str, supplier_code: str, current_user: dict = Depends(get_current_user)):
    """The supplier's web-order portal (URL + whether a login is set) -- never
    the password. enabled=True when a URL is configured, which is what turns the
    Website option on for this supplier."""
    admin = has_unrestricted_scope(current_user)
    return {
        "portal": _portal_call(supplier_portal.get_portal, store_name, supplier_code),
        "can_edit": admin or (_is_purchase_manager(current_user) and _user_owns_store(current_user, store_name)),
    }


@router.get("/orders/{store_name}/suppliers/{supplier_code}/portal/login")
def get_supplier_portal_login(
    store_name: str, supplier_code: str, response: Response,
    _user: dict = Depends(require_admin_or_store_pm),
):
    """The supplier's portal login WITH its password -- only for the Stock
    Client's auto sign-in, which keeps it encrypted on the PC. Never logged."""
    response.headers["Cache-Control"] = "no-store"
    return {"login": _portal_call(supplier_portal.get_login, store_name, supplier_code)}


@router.post("/orders/{store_name}/suppliers/{supplier_code}/portal")
def save_supplier_portal(
    store_name: str, supplier_code: str, payload: SupplierPortalRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    """Set or clear the supplier's portal URL + login (password encrypted)."""
    result = {"portal": _portal_call(
        supplier_portal.save_portal, store_name, supplier_code, payload.url, payload.username,
        payload.password, payload.auto_submit, payload.clear,
        current_user.get("username") or current_user.get("sub"))}
    service._push_to_mirrors(store_name)  # OrderSuppliers changed: remote gets it on its next pull
    return result


@router.get("/orders/{store_name}/supplier-whatsapp-numbers")
def supplier_whatsapp_numbers(store_name: str, current_user: dict = Depends(get_current_user)):
    """{supplier code: {supplier_name, whatsapp_number}} of this store's suppliers."""
    return {"items": _portal_call(supplier_portal.whatsapp_numbers, store_name)}


@router.post("/orders/{store_name}/suppliers/{supplier_code}/whatsapp-number")
def save_supplier_whatsapp_number(
    store_name: str, supplier_code: str, payload: SupplierWhatsAppNumberRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    """Set the supplier's dedicated WhatsApp number -- one number per supplier,
    written to the same firm in every store unless all_stores is false."""
    result = _portal_call(supplier_portal.save_whatsapp, store_name, supplier_code, payload.number, payload.all_stores)
    service._push_to_mirrors(store_name)
    return result


# ---- Supplier stock harvest + match (two separate concerns) -----------------
# HARVEST (supplier_stock_harvest.py): the Stock Client reads a supplier's portal
# catalog headlessly and posts it; we only write it to dbo.SupplierStock. The
# existing Live Stock mode then shows it in the grid (joined via
# SupplierProductMatch) with no new compare code.
# MAP REVIEW (supplier_match_review.py): a separate "Map supplier products" panel
# matches the harvested stock to the store's products and writes confirmed maps
# to SupplierProductMatch, so products not mapped yet become visible in Live
# Stock.

@router.post("/orders/{store_name}/suppliers/{supplier_code}/harvest")
def harvest_supplier_stock(
    store_name: str, supplier_code: str, payload: SupplierHarvestRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    """Store the posted catalog in SupplierStock (write-only, all-or-nothing)."""
    return _portal_call(
        supplier_stock_harvest.harvest, store_name, supplier_code,
        [r.model_dump() for r in payload.rows], payload.complete,
        current_user.get("username") or current_user.get("sub"))


@router.get("/orders/{store_name}/suppliers/{supplier_code}/harvest")
def supplier_harvest_status(
    store_name: str, supplier_code: str, _user: dict = Depends(require_admin_or_store_pm),
):
    """When this supplier's SupplierStock was last harvested, and how many rows."""
    return _portal_call(supplier_stock_harvest.last_harvest, store_name, supplier_code)


# NIGHT PORTAL HARVEST (portal_stock_engine.py): the HO itself reads every saved
# supplier portal of the store's tenant, one after another, once a day in the
# night window. Store-scoped paths so _scope_tenant picks the tenant database.

@router.get("/orders/{store_name}/portal-harvest")
def portal_harvest_status(store_name: str, days: int = Query(7, ge=1, le=60),
                          _user: dict = Depends(require_super_admin)):
    """Saved portals of the store's tenant, the night window and recent runs."""
    from modules.legacy_order import portal_stock_engine
    return portal_stock_engine.status(days)


@router.post("/orders/{store_name}/portal-harvest/run")
def portal_harvest_run(store_name: str, portal: Optional[str] = Query(None),
                       current_user: dict = Depends(require_super_admin)):
    """Read the tenant's portals now (all, or one host), outside the window too."""
    from modules.legacy_order import portal_stock_engine
    return portal_stock_engine.run_now(store_name, portal, current_user.get("username") or current_user.get("sub"))


@router.get("/orders/{store_name}/portal-harvest/availability")
def portal_harvest_availability(store_name: str, min_days: int = Query(7, ge=1, le=365),
                                supplier: Optional[str] = Query(None),
                                _user: dict = Depends(require_admin_or_store_pm)):
    """Supplier products out for min_days+ days, and ones back in stock after that long."""
    from modules.legacy_order import portal_stock_engine
    return portal_stock_engine.availability(min_days, supplier)


@router.get("/orders/{store_name}/portal-check")
def portal_live_check(store_name: str, name: Optional[str] = Query(None), code: Optional[str] = Query(None),
                      supplier: Optional[str] = Query(None),
                      _user: dict = Depends(require_admin_or_store_pm)):
    """Check in portal: ask every saved supplier portal of the store's tenant
    (or just `supplier`'s) for one product right now -- stock and availability."""
    from modules.legacy_order import portal_live_check as live
    try:
        return live.check(store_name, name=name, product_code=code, supplier=supplier)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


# PORTAL CARTS (portal_order.py): the PM puts portal products in a per-store
# cart from Qty Check; a supplier's cart is ordered on its portal at its line
# count or before its cutoff (supplier setting), or by "Submit now". Sending is
# a dry run until PORTAL_ORDER_SUBMIT=1 on the HO.

def _cart_call(fn, *args):
    try:
        return fn(*args)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


def _actor(user):
    return user.get("username") or user.get("sub")


@router.get("/orders/{store_name}/portal-cart")
def portal_cart_get(store_name: str, _user: dict = Depends(require_admin_or_store_pm)):
    from modules.legacy_order import portal_order
    return _cart_call(portal_order.cart, store_name)


@router.post("/orders/{store_name}/portal-cart")
def portal_cart_add(store_name: str, payload: dict, current_user: dict = Depends(require_admin_or_store_pm)):
    """Add (or change the qty of) one product in the store's cart for a portal;
    the cart is ordered right away when it reaches the supplier's line count."""
    from modules.legacy_order import portal_order
    return _cart_call(portal_order.add_line, store_name, payload, _actor(current_user))


@router.patch("/orders/{store_name}/portal-cart/{line_id}")
def portal_cart_qty(store_name: str, line_id: int, payload: dict, _user: dict = Depends(require_admin_or_store_pm)):
    from modules.legacy_order import portal_order
    _cart_call(portal_order.set_qty, store_name, line_id, payload.get("qty"))
    return {"ok": True}


@router.delete("/orders/{store_name}/portal-cart/{line_id}")
def portal_cart_remove(store_name: str, line_id: int, current_user: dict = Depends(require_admin_or_store_pm)):
    from modules.legacy_order import portal_order
    _cart_call(portal_order.remove_line, store_name, line_id, _actor(current_user))
    return {"ok": True}


@router.post("/orders/{store_name}/portal-cart/submit")
def portal_cart_submit(store_name: str, host: str = Query(...), current_user: dict = Depends(require_admin_or_store_pm)):
    """Order this portal's cart now (whatever the line count)."""
    from modules.legacy_order import portal_order
    return _cart_call(portal_order.submit, store_name, host, "MANUAL", _actor(current_user))


@router.get("/orders/{store_name}/portal-order-settings")
def portal_order_settings_get(store_name: str, _user: dict = Depends(require_admin_or_store_pm)):
    """Supplier-wise auto submit, line count and cutoff time, with the saved portals."""
    from modules.legacy_order import portal_order, portal_stock_engine
    sets = _cart_call(portal_order.settings)
    out = []
    for p in portal_stock_engine.portals():
        s = sets.get(p["code"]) or {"auto_submit": False, "submit_at_lines": portal_order.DEFAULT_LINES, "cutoff_time": None}
        out.append({"supplier_code": p["code"], "supplier_name": p["name"], "host": p["host"], "family": p["family"],
                    "can_order": p["family"] in ("pms", "saradha", "easysol", "varthagam", "shalimar"), **s})
    return {"submit_enabled": portal_order.submit_enabled(), "suppliers": out}


@router.put("/orders/{store_name}/portal-order-settings")
def portal_order_settings_save(store_name: str, payload: dict, current_user: dict = Depends(require_admin_or_store_pm)):
    from modules.legacy_order import portal_order
    return _cart_call(portal_order.save_setting, payload.get("supplier_code"), bool(payload.get("auto_submit")),
                      payload.get("submit_at_lines"), payload.get("cutoff_time"), _actor(current_user))


@router.get("/orders/{store_name}/suppliers/{supplier_code}/match-review")
def supplier_match_review_get(
    store_name: str, supplier_code: str, _user: dict = Depends(require_admin_or_store_pm),
):
    """Match the harvested stock to the store's products, by tier."""
    return _portal_call(supplier_match_review.review, store_name, supplier_code)


@router.get("/orders/{store_name}/suppliers/{supplier_code}/match-codes")
def supplier_match_codes(
    store_name: str, supplier_code: str, _user: dict = Depends(require_admin_or_store_pm),
):
    """ProductCode -> this supplier's own product code, for every already-confirmed
    match -- lets the Website/Auto-Assign flow search the supplier's site by code
    instead of typing the product name."""
    return _portal_call(supplier_match_review.known_codes, store_name, supplier_code)


@router.post("/orders/{store_name}/suppliers/{supplier_code}/match-review/confirm")
def supplier_match_confirm(
    store_name: str, supplier_code: str, payload: SupplierMatchConfirmRequest,
    current_user: dict = Depends(require_admin_or_store_pm),
):
    """Save the chosen mapping to SupplierProductMatch (blank unmaps)."""
    return _portal_call(
        supplier_match_review.confirm, store_name, supplier_code,
        payload.supplier_product_code, payload.supplier_product_name, payload.product_code,
        current_user.get("username") or current_user.get("sub"))


@router.post("/orders/{store_name}/export")
def export_order(
    store_name: str, payload: ExportOrderRequest,
    current_user: dict = Depends(get_current_user),
):
    """Build and return the Order Workspace Excel export (or a .zip of parts
    when split_size splits the file).

    From the By Supplier grid the request carries product_codes -- the exact
    rows left in the grid after the operator's deletions. Export assigns only
    those to the supplier (status=1) and includes only those, so a deleted row
    is neither assigned nor exported. From the Assigned view product_codes is
    omitted and export simply reflects whatever is already assigned. See
    order_export.export_order."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        result = order_export.export_order(
            store_name, payload.supplier_code, payload.supplier_name,
            payload.mode,
            # Mailed orders go 20 products per file unless the operator chose a size.
            (payload.split_size if payload.split_size > 0 else order_export.MAIL_SPLIT_SIZE) if payload.email_supplier else payload.split_size,
            current_user.get("username") or current_user.get("sub"),
            columns=order_export.MAIL_EXPORT_COLUMNS if payload.email_supplier else payload.columns,
            file_format=payload.file_format, order_no=payload.order_no,
            product_codes=payload.product_codes, all_products=payload.all_products,
            images=payload.images, only_codes=payload.only_codes, name_suffix=payload.name_suffix,
            decor=_export_decor(store_name, payload), remarks=payload.remarks,
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except order_export.NoExportableRows as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except order_export.ExportGenerationFailed as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    headers = {
        "Content-Disposition": _header_value(f'attachment; filename="{result.filename}"'),
        "X-Exported-Count": str(result.count),
        "X-Supplier-Name": _header_value(result.supplier_name),
        "X-Bill-Value": str(result.bill_value or 0),
    }
    if payload.email_supplier:
        mail = supplier_order_mail.send_order_mail(
            store_name, payload.supplier_code, result.supplier_name, result.content, result.filename,
            result.count, result.bill_value, payload.order_no,
            current_user.get("username") or current_user.get("sub"),
        )
        headers.update({
            "X-Mail-Status": mail["status"],
            "X-Mail-To": _header_value(", ".join(mail["to"])),
            "X-Mail-Files": str(mail["files"]),
            "X-Mail-Message": _header_value(mail["message"]),
        })
    headers["Access-Control-Expose-Headers"] = ", ".join(h for h in headers if h != "Content-Disposition") + ", Content-Disposition"
    return Response(content=result.content, media_type=result.media_type, headers=headers)


# ---- Supplier export settings (per store + supplier) ----

@router.get("/export-settings")
def export_settings_list(current_user: dict = Depends(require_super_admin)):
    return {"settings": supplier_export_settings.list_all(), "columns": supplier_export_settings.column_catalog()}


@router.get("/export-settings/effective")
def export_settings_effective(store_name: str, supplier_code: str):
    """The saved setting an export for this store + supplier will use (null =
    none: the export goes out with the operator's own choices)."""
    return {"setting": supplier_export_settings.get_effective(store_name, supplier_code)}


@router.put("/export-settings")
def export_settings_save(payload: SupplierExportSettingRequest, current_user: dict = Depends(require_super_admin)):
    try:
        return supplier_export_settings.save(
            payload.store_name, payload.supplier_code, payload.rows_per_file, payload.file_format,
            [c.model_dump() for c in payload.columns], current_user.get("username") or current_user.get("sub"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@router.delete("/export-settings")
def export_settings_delete(store_name: str, supplier_code: str, current_user: dict = Depends(require_super_admin)):
    supplier_export_settings.delete(store_name, supplier_code)
    return {"deleted": True}


@router.get("/orders/{store_name}/supplier-mail/status")
def supplier_mail_status(store_name: str, supplier_code: str):
    """Can this supplier's order be mailed (tenant mailbox set up + the
    supplier has a mail id)? {ready, to, reason}."""
    return supplier_order_mail.mail_status(store_name, supplier_code)


@router.post("/orders/{store_name}/supplier-mail/test")
def supplier_mail_test(store_name: str, current_user: dict = Depends(require_super_admin)):
    """Super admin: SMTP self-test to the tenant's OWN mailbox (never a supplier)."""
    return supplier_order_mail.send_test(store_name, current_user.get("username") or current_user.get("sub"))


@router.post("/orders/{store_name}/export-pending")
def export_pending_order(
    store_name: str, payload: ExportPendingOrderRequest,
    current_user: dict = Depends(get_current_user),
):
    """Export the Pending grid (qtycheck=1, status=0 -- reviewed, no supplier
    yet) to Excel/CSV. Read-only: unlike export_order, nothing is assigned
    here -- Pending rows stay status=0. See order_export.export_pending_order."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        result = order_export.export_pending_order(
            store_name, payload.split_size,
            columns=payload.columns, file_format=payload.file_format, order_no=payload.order_no,
            images=payload.images, remarks=payload.remarks,
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except order_export.NoExportableRows as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except order_export.ExportGenerationFailed as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc

    return Response(
        content=result.content,
        media_type=result.media_type,
        headers={
            "Content-Disposition": _header_value(f'attachment; filename="{result.filename}"'),
            "X-Exported-Count": str(result.count),
            "Access-Control-Expose-Headers": "Content-Disposition, X-Exported-Count",
        },
    )


@router.get("/previous-orders/{store_name}")
def previous_orders(store_name: str):
    try:
        return repository.previous_orders(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/compare-previous-order")
def compare_previous_order(
    payload: ComparePreviousOrderRequest,
    current_user: dict = Depends(require_admin_or_store_pm_body),
):
    try:
        if not repository.get_store(payload.store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        result = repository.compare_previous_order(payload.store_name, payload.order_id)
        service._push_to_mirrors(payload.store_name)  # remote OrderNMC gets it now
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/previous-orders/{store_name}/{order_id}/suppliers")
def previous_order_suppliers(store_name: str, order_id: int):
    try:
        return repository.previous_order_suppliers(store_name, order_id)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/previous-orders/{store_name}/{order_id}/suppliers/{supplier_code}/products")
def previous_order_supplier_products(
    store_name: str, order_id: int, supplier_code: str
):
    try:
        return repository.previous_order_supplier_products(
            store_name, order_id, supplier_code
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/compare-previous-order/supplier")
def compare_previous_order_supplier(
    payload: CompareSupplierRequest,
    current_user: dict = Depends(require_admin_or_store_pm_body),
):
    try:
        result = repository.compare_previous_order_supplier(
            payload.store_name, payload.order_id, payload.supplier_code
        )
        service._push_to_mirrors(payload.store_name)
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Restore by OrderId -- admin-only recovery workflow (see repository.
# restore_backup_order for the full safety contract: same store-applock as
# the processing lock, all-or-nothing, per-row audit trail). ----

@router.get("/orders/{store_name}/restorable/{order_id}")
def restorable_order_preview(
    store_name: str, order_id: int, current_user: dict = Depends(require_admin),
):
    """Preview for the restore confirmation screen: backup timestamp,
    product count, suppliers represented. 404 if that (store, order_id)
    combination has no backup at all."""
    try:
        preview = repository.restorable_order_preview(store_name, order_id)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if preview is None:
        raise HTTPException(
            status_code=404,
            detail=f"No backup exists for '{store_name}' order #{order_id}.",
        )
    return preview


@router.post("/orders/{store_name}/restore")
def restore_backup_order(
    store_name: str, payload: RestoreBackupOrderRequest,
    current_user: dict = Depends(require_admin),
):
    """Restore a specific, explicitly-selected backup order's rows back onto
    the current order -- admin-only, all-or-nothing (see repository.
    restore_backup_order). 409 on any validation failure (missing backup,
    products with no matching live row) -- nothing is partially restored."""
    try:
        return repository.restore_backup_order(
            store_name, payload.order_id,
            current_user.get("username") or current_user.get("sub"),
        )
    except repository.PendingExportBlocked as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except repository.RestoreValidationError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Qty Check screen (port of Form1's "Qty Check" process) ----

@router.get("/qty-check/{store_name}")
def qty_check_rows(store_name: str, current_user: dict = Depends(get_current_user)):
    """Every PM sees every product (owner ruling 2026-11-27); the app presets
    its Pharma / Non-Pharma filter from the user's default (user_prefs)."""
    try:
        return repository.qty_check_rows(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/qty-check/{store_name}/reset-pending")
def reset_pending_qty_check(store_name: str, current_user: dict = Depends(require_admin)):
    try:
        return repository.reset_pending_qty_check(
            store_name, current_user.get("username") or current_user.get("sub"),
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Abnormal bill sales (rulebook PRR-SALE-ABNORMAL / PRR-SALE-WARNING):
# the open order's products with bulk bills, for PM review, and the
# "do not consider in order" mark (written to OrderNMC and the platform). ----

@router.get("/qty-check/{store_name}/abnormal-sales")
def abnormal_sales(store_name: str):
    try:
        return abnormal_sales_service.legacy_abnormal_sales(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/qty-check/{store_name}/sales/dont-consider")
def set_sale_dont_consider(store_name: str, payload: DontConsiderUpdate):
    return abnormal_sales_service.set_dont_consider(
        store_code=store_name, product_code=payload.product_code,
        bill_no=payload.bill_no, bill_date=payload.bill_date, dont_consider=payload.dont_consider,
    )


# ---- Pending Order screen (port of Form1's "Pending Order" process:
# reviewed lines, qtycheck = 1, not yet assigned to a supplier, status = 0) ----

@router.get("/pending-order/{store_name}")
def pending_order_rows(store_name: str):
    try:
        return repository.pending_order_rows(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/qty-check/{store_name}/{product_code}")
def update_qty_check(
    store_name: str, product_code: int, payload: UpdateQtyCheckRequest,
    current_user: dict = Depends(get_current_user),
):
    try:
        result = repository.update_qty_check(
            store_name, product_code, payload.order_qty,
            current_user.get("username") or current_user.get("sub"),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Order row not found")
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/qty-check/{store_name}/{product_code}/skip")
def skip_product(
    store_name: str, product_code: int, payload: SkipProductRequest,
    current_user: dict = Depends(get_current_user),
):
    """Skip a line with one of the platform's skip modes (see
    repository.skip_product): it goes to Rejected with Or Qty 0, and the two
    persistent modes carry into future orders until the product sells."""
    try:
        result = repository.skip_product(
            store_name, product_code, payload.mode,
            current_user.get("username") or current_user.get("sub"),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Open order row not found")
        return result
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.patch("/orders/{store_name}/{product_code}/remarks")
def update_remarks(
    store_name: str, product_code: int, payload: UpdateRemarksRequest,
    current_user: dict = Depends(get_current_user),
):
    try:
        result = repository.update_remarks(
            store_name, product_code, payload.remarks,
            current_user.get("username") or current_user.get("sub"),
        )
        if result is None:
            raise HTTPException(status_code=404, detail="Order row not found")
        return result
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/purchase-invoice")
def purchase_invoice_lines(store_name: str, grn_no: int, series: str = "", grn_date: str = "", supplier_code: str | None = None):
    """All lines of one purchase invoice / GRN (see repository.purchase_invoice_lines)."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        if not grn_date:
            raise HTTPException(status_code=400, detail="grn_date is required (GRN numbers repeat across years).")
        return repository.purchase_invoice_lines(store_name, grn_no, series, grn_date[:10], supplier_code)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/sale-bill")
def sale_bill_lines(store_name: str, bnumber: str, bill_date: str = ""):
    """All lines + header of one sales bill (see repository.sale_bill_lines)."""
    try:
        if not repository.get_store(store_name):
            raise HTTPException(status_code=404, detail="Store not found")
        if not bill_date:
            raise HTTPException(status_code=400, detail="bill_date is required (bill numbers repeat across years).")
        return repository.sale_bill_lines(store_name, bnumber, bill_date[:10])
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/details-bundle")
def qty_check_details_bundle(
    store_name: str,
    codes: str = Query(..., description="Comma-separated product codes (max 20)"),
    tenant_id: Optional[str] = Query(None),
    store_id: Optional[str] = Query(None),
    months: Optional[int] = Query(None, ge=1, le=24),
    parts: Optional[str] = Query(None, description="Comma-separated subset of the parts; default all"),
    current_user: dict = Depends(get_current_user),
):
    """Purchase / Sales / Trend / Why + Supplier Recommendation / other stores /
    All Stores trend for several products at once (detail_bundle.py) -- the
    Procurement workspace preloads the rows ahead of the cursor with it."""
    from dependencies.store_scope import assert_tenant_access
    from modules.legacy_order import detail_bundle
    if tenant_id:
        assert_tenant_access(current_user, tenant_id)
    wanted = [p.strip() for p in parts.split(",")] if parts else detail_bundle.PARTS
    try:
        result = detail_bundle.bundle(store_name, codes.split(","), tenant_id, store_id, months, wanted)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="Store not found")
    return result


@router.get("/qty-check/{store_name}/details-changes")
def qty_check_details_changes(store_name: str, since: Optional[int] = Query(None, ge=0)):
    """Products whose row details moved since the client's last version (or a
    reset for a new order) -- MediQ keeps the details cached for the whole
    order and drops only these (detail_bundle.changes)."""
    from modules.legacy_order import detail_bundle
    try:
        return detail_bundle.changes(store_name, since)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/{product_code}/purchase-details")
def qty_check_purchase_details(store_name: str, product_code: int, mode: str = "local"):
    try:
        store = repository.get_store(store_name)
        if not store:
            raise HTTPException(status_code=404, detail="Store not found")
        return repository.qty_check_purchase_details(store, product_code, mode)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/{product_code}/sales-details")
def qty_check_sales_details(store_name: str, product_code: int, mode: str = "local"):
    try:
        store = repository.get_store(store_name)
        if not store:
            raise HTTPException(status_code=404, detail="Store not found")
        return repository.qty_check_sales_details(store, product_code, mode)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/{product_code}/monthly-stats")
def qty_check_monthly_stats(store_name: str, product_code: int, mode: str = "local",
                            months: Optional[int] = Query(None, ge=1, le=24)):
    try:
        store = repository.get_store(store_name)
        if not store:
            raise HTTPException(status_code=404, detail="Store not found")
        return repository.qty_check_monthly_stats(store, product_code, mode, months)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/qty-check/{store_name}/{product_code}/why")
def qty_check_why(store_name: str, product_code: int):
    """Why this product is in the order: the engine's calculation steps with
    the stored quantities, plus its 90-day sales day by day."""
    try:
        result = order_reason.product_reason(store_name, product_code)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=404, detail="This product is not in the current order.")
    return result


@router.get("/qty-check/{store_name}/{product_code}/order-history")
def qty_check_order_history(store_name: str, product_code: int):
    try:
        return repository.qty_check_order_history(store_name, product_code)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- PM order entry + received-not-ordered report (owner rulings 2026-11-05) ----

@router.get("/orders/{store_name}/order-entry")
def pm_order_entry(store_name: str):
    """What the PM Order Entry screen needs: the latest order's workflow state,
    whether an earlier day's open order blocks a new one, and the store's
    latest Order Process job."""
    try:
        summary = repository.order_workflow_summary(store_name)
        block = repository.previous_day_order_block(store_name)
        return {"store_name": store_name, "latest_order": summary,
                "blocked": bool(block), "header": repository.order_header_summary(store_name),
                "gap_review": repository.gap_review_status(store_name),
                "job": service.latest_job(store_name)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/order-entry/recent")
def pm_order_entry_recent(store_name: str, limit: int = 50):
    """Plain "most recent N" GRN + sale-bill grids for the PM's own visual
    verification against physical paperwork -- replaces the old "received,
    not ordered" exclusionary report on this screen (see
    repository.recent_grns/recent_sale_bills for why these numbers always
    agree with update_order_header_details's LastGRN/LastSaleBillNo, unlike
    that retired report, which deliberately excludes rows). The PM's Last
    bill / Last GRN fields are auto-filled from row 0 of each, read-only."""
    try:
        return {
            "store_name": store_name,
            "grns": repository.recent_grns(store_name, limit),
            "bills": repository.recent_sale_bills(store_name, limit),
        }
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/order-entry")
def pm_start_order(store_name: str, payload: PmOrderRequest,
                   current_user: dict = Depends(require_admin_or_store_pm), request: Request = None):
    try:
        # Owner ruling 2026-12-04: no Pending Supply Review gate; the PM submits the last GRN only.
        automation = auto_order_entry.get_automation(store_name)
        if automation["automated_order_enabled"]:
            queued = auto_order_entry.queue_auto_order(
                store_name, payload.last_bill, payload.last_grn, payload.order_type, payload.confirmed,
                actor=current_user.get("username"),
            )
            return {"queued": True, **queued}
        # Owner ruling 2026-11-27: only the super admin starts an order directly; a PM's
        # submit exists only to feed the silent automated order.
        if not has_unrestricted_scope(current_user):
            raise HTTPException(status_code=403, detail="Order start is not enabled for this store.")
        job_id = service.start_pm_order(
            store_name, payload.last_bill, payload.last_grn, payload.order_type, payload.confirmed)
        return {"queued": False, "job_id": _tag_origin(job_id, request, current_user)}
    except (service.PreviousOrderNotFinalized, service.QtyCheckConfirmationRequired,
            service.StaleCurrentOrder, service.GapReviewRequired) as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ConnectionError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    except ValueError as exc:
        status = 409 if "already running" in str(exc) else 400
        raise HTTPException(status_code=status, detail=str(exc))


@router.get("/orders/{store_name}/order-entry/queue")
def pm_order_entry_queue_status(store_name: str):
    """Poll target for a queued (automated) submit -- returns the latest queue
    row for this store, or None if nothing has ever been queued."""
    return auto_order_entry.latest_queue_row(store_name) or {"status": None}


@router.get("/orders/{store_name}/automation")
def get_order_automation(store_name: str):
    return auto_order_entry.get_automation(store_name)


# ---- Order Gap Review (PM: reconciliation since the store's last placed
# order, which may span multiple days) ----

@router.get("/orders/{store_name}/gap-review")
def gap_review(store_name: str, order_id: int | None = None,
               current_user: dict = Depends(require_admin_or_store_pm)):
    try:
        return repository.order_gap_review(store_name, order_id, product_type="all")
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/gap-review/pending")
def add_gap_review_pending_item(store_name: str, payload: AddPendingOrderItemRequest,
                                 current_user: dict = Depends(require_admin_or_store_pm)):
    try:
        return repository.add_pending_order_item(
            store_name, payload.product_code, payload.product_name, payload.order_id,
            payload.qty, current_user.get("username"), payload.note,
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/gap-review/pending/bulk")
def add_gap_review_pending_items(store_name: str, payload: AddPendingOrderItemsRequest,
                                  current_user: dict = Depends(require_admin_or_store_pm)):
    if not payload.items:
        raise HTTPException(status_code=400, detail="Select at least one product.")
    try:
        return repository.add_pending_order_items(
            store_name, payload.order_id, [i.model_dump() for i in payload.items],
            current_user.get("username"), payload.note,
        )
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/gap-review/complete")
def complete_gap_review(store_name: str, payload: CompleteGapReviewRequest,
                        current_user: dict = Depends(require_admin_or_store_pm)):
    """Order Entry step 1 sign-off: the PM has reviewed the current order's
    gap (and marked what is still expected as pending)."""
    try:
        return repository.complete_gap_review(store_name, payload.order_id,
                                              current_user.get("username"), payload.not_received)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/gap-review/pending/clear")
def clear_gap_review_pending_items(store_name: str, payload: ClearPendingOrderItemsRequest,
                                    current_user: dict = Depends(require_admin_or_store_pm)):
    try:
        return {"cleared": repository.clear_pending_order_items(store_name, payload.ids)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.delete("/orders/{store_name}/gap-review/pending/{item_id}")
def clear_gap_review_pending_item(store_name: str, item_id: int,
                                   current_user: dict = Depends(require_admin_or_store_pm)):
    try:
        cleared = repository.clear_pending_order_item(item_id, store_name)
        if not cleared:
            raise HTTPException(status_code=404, detail="Pending item not found.")
        return {"cleared": True, "id": item_id}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/orders/{store_name}/automation")
def set_order_automation(store_name: str, payload: OrderAutomationRequest,
                         current_user: dict = Depends(require_admin)):
    return auto_order_entry.set_automation(
        store_name, payload.automated_order_enabled, payload.production_mode,
        payload.min_delay_seconds, payload.max_delay_seconds, actor=current_user.get("username"),
    )


@router.get("/orders/{store_name}/message-settings")
def list_message_settings(store_name: str):
    return auto_order_entry.list_message_settings(store_name)


@router.put("/orders/{store_name}/message-settings/{message_type}")
def save_message_setting(store_name: str, message_type: str, payload: MessageSettingRequest,
                         current_user: dict = Depends(require_admin)):
    try:
        return auto_order_entry.save_message_setting(
            store_name, message_type, payload.enabled, payload.targets, actor=current_user.get("username"),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


@router.get("/orders/{store_name}/received-not-ordered")
def received_not_ordered(store_name: str, product_type: str = "pharma"):
    try:
        return repository.received_not_ordered(store_name, product_type)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Fast-mover cover rule (fast_mover.py) and store transfers (2026-11-29) ----

from modules.legacy_order import fast_mover, store_transfer  # noqa: E402
from modules.legacy_order.schemas import (  # noqa: E402
    CoverRuleRequest, FastPinRequest, FastRuleSettingsRequest, StoreTransferRequestBody, TransferStatusRequest,
)


def _actor(current_user):
    return current_user.get("username") or current_user.get("sub")


@router.get("/engine/{store_name}/fast-rule")
def get_fast_rule(store_name: str, current_user: dict = Depends(get_current_user)):
    try:
        return fast_mover.get_settings(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/fast-rule")
def set_fast_rule(store_name: str, payload: FastRuleSettingsRequest, current_user: dict = Depends(require_admin)):
    """The store's Fast-mover defaults: on for manual runs, on for automatic
    runs, fast min/max days and how many top products (admin only)."""
    try:
        return fast_mover.save_settings(
            store_name, payload.enabled, payload.auto_enabled, payload.min_days, payload.max_days,
            payload.top_n, _actor(current_user),
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/engine/{store_name}/fast-pins")
def get_fast_pins(store_name: str, current_user: dict = Depends(get_current_user)):
    try:
        return fast_mover.list_pins(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/engine/{store_name}/fast-pins/{product_code}")
def set_fast_pin(store_name: str, product_code: int, payload: FastPinRequest,
                 current_user: dict = Depends(get_current_user)):
    """Always fast (FAST), never fast (NEVER) or back to automatic (None)."""
    try:
        return fast_mover.set_pin(store_name, product_code, payload.pin, payload.product_name, _actor(current_user))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/cover")
def get_order_cover(store_name: str, current_user: dict = Depends(get_current_user)):
    """The current order's fast-mover lines (both quantities, the rule in use,
    open transfers) plus the store's settings."""
    try:
        return {"settings": fast_mover.get_settings(store_name), "lines": fast_mover.cover_lines(store_name)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/orders/{store_name}/{product_code}/cover")
def set_order_cover(store_name: str, product_code: int, payload: CoverRuleRequest,
                    current_user: dict = Depends(get_current_user)):
    """Switch one open line between 13/18 (NORMAL) and 8/10 (FAST)."""
    try:
        result = fast_mover.set_line_rule(store_name, product_code, payload.rule, _actor(current_user))
        service._push_to_mirrors(store_name)
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/{product_code}/transfer")
def create_store_transfer(store_name: str, product_code: int, payload: StoreTransferRequestBody,
                          current_user: dict = Depends(get_current_user)):
    """Cover the line from another store's non-moving / surplus stock: the
    giving store's free qty is re-checked here, never taken from the client."""
    from dependencies.store_scope import assert_tenant_access
    from modules.procurement import nonmoving_network
    assert_tenant_access(current_user, payload.tenant_id)
    try:
        giver = nonmoving_network.free_for(
            payload.tenant_id, payload.store_id, product_code, payload.from_store_id, payload.cover_days,
        )
        result = store_transfer.create_transfer(
            store_name, product_code, giver, payload.packs, payload.tenant_id, payload.store_id,
            payload.note, _actor(current_user),
        )
        service._push_to_mirrors(store_name)
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/{product_code}/sister-stock")
def sister_stock_check(store_name: str, product_code: int, current_user: dict = Depends(get_current_user)):
    """Sister stores holding this open line unsold (sister-stock control), or null."""
    try:
        return {"info": sister_stock_guard.check_line(store_name, product_code)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/{product_code}/sister-transfer")
def sister_stock_transfer(store_name: str, product_code: int, current_user: dict = Depends(get_current_user)):
    """Move what the sister stores can spare of this line to transfer requests."""
    try:
        made = sister_stock_guard.transfer_line(store_name, product_code, actor=_actor(current_user))
        if made:
            service._push_to_mirrors(store_name)
        return {"transfers": made}
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/orders/{store_name}/sister-stock/apply")
def sister_stock_apply(store_name: str, once: bool = Query(True),
                       current_user: dict = Depends(require_admin_or_store_pm)):
    """Start the sister-stock pass on the store's current order (background).
    once=true (the screen opening an order): skip an order already checked."""
    try:
        return sister_stock_guard.start_run(store_name, _actor(current_user), once)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/orders/{store_name}/sister-stock/run")
def sister_stock_run(store_name: str, current_user: dict = Depends(get_current_user)):
    """The last sister-stock pass on the store's current order."""
    try:
        return sister_stock_guard.get_run(store_name)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/sister-stock/settings")
def sister_stock_settings(current_user: dict = Depends(require_super_admin)):
    """Sister-stock control switches of this order database (both off by default)."""
    try:
        return sister_stock_guard.get_settings()
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.put("/sister-stock/settings")
def save_sister_stock_settings(payload: SisterStockSettingsRequest, current_user: dict = Depends(require_super_admin)):
    try:
        return sister_stock_guard.save_settings(payload.model_dump(), _actor(current_user))
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/sister-stock/summary")
def sister_stock_summary(days: int = Query(30, ge=1, le=365), current_user: dict = Depends(require_super_admin)):
    try:
        return sister_stock_guard.summary(days)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/sister-stock/overrides")
def sister_stock_overrides(store_name: Optional[str] = None, days: int = Query(30, ge=1, le=365),
                           current_user: dict = Depends(require_super_admin)):
    try:
        return {"items": sister_stock_guard.list_overrides(store_name, days)}
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/transfers")
def list_store_transfers(
    store_name: Optional[str] = None, from_store_code: Optional[str] = None,
    status: Optional[str] = None, product_code: Optional[int] = None,
    current_user: dict = Depends(get_current_user),
):
    try:
        return store_transfer.list_transfers(store_name, from_store_code, status, product_code)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/transfers/{transfer_id}/status")
def close_store_transfer(transfer_id: int, payload: TransferStatusRequest,
                         current_user: dict = Depends(get_current_user)):
    """DONE (the giving store sent it) or CANCELLED (packs go back to the line)."""
    try:
        result = store_transfer.close_transfer(transfer_id, payload.status, _actor(current_user))
        return result
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

@router.get("/ai-qty/{store_name}")
def ai_order_qty(store_name: str, request: Request, order_id: Optional[int] = Query(None),
                 current_user: dict = Depends(require_super_admin)):
    """AI suggested qty (packs) per product of the store's current order (or
    ``order_id``): forecast sales over the order's MaxDays minus stock and
    pending (last assigned order not yet received). Super admin only, and
    only for the client apps in AI_ORDER_QTY_CLIENTS (owner: MediQ on .80);
    empty items otherwise or when no AI model is active. See modules/ai_order_qty."""
    from modules.ai_order_qty import service as ai_order_qty_service
    if not ai_order_qty_service.client_enabled(request.headers.get("x-nexora-client")):
        return {"order_id": None, "model_version": None, "items": {}}
    try:
        return ai_order_qty_service.suggestions(store_name, order_id)
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


# ---- Not-supplied watch list (owner 2026-12-20; legacy_order/supply_watch.py) ----

from modules.legacy_order import supply_watch  # noqa: E402
from modules.legacy_order.schemas import SupplyWatchAddRequest, SupplyWatchCloseRequest, SupplyWatchMatchRequest  # noqa: E402


def _watch_call(fn, *args, **kwargs):
    try:
        return fn(*args, **kwargs)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except database.LegacyDatabaseUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/supply-watch/alerts")
def supply_watch_alerts(current_user: dict = Depends(get_current_user)):
    """AVAILABLE watch items of the caller's stores (all stores for an admin) -- the MediQ pop-up."""
    if has_unrestricted_scope(current_user):
        stores = _watch_call(supply_watch.stores)
    elif _is_purchase_manager(current_user):
        stores = sorted(_user_store_codes(current_user))
    else:
        stores = []
    return {"items": _watch_call(supply_watch.alerts_for, stores)}


@router.get("/orders/{store_name}/supply-watch")
def supply_watch_list(store_name: str, closed_days: int = Query(7, ge=0, le=90),
                      current_user: dict = Depends(get_current_user)):
    return _watch_call(supply_watch.list_items, store_name, closed_days)


@router.get("/orders/{store_name}/supply-watch/products")
def supply_watch_products(store_name: str, q: str = Query("", max_length=80), current_user: dict = Depends(get_current_user)):
    return {"items": _watch_call(supply_watch.search_products, store_name, q)}


@router.post("/orders/{store_name}/supply-watch")
def supply_watch_add(store_name: str, payload: SupplyWatchAddRequest,
                     current_user: dict = Depends(require_admin_or_store_pm)):
    return _watch_call(supply_watch.add_item, store_name, payload.product_code, payload.note, _actor(current_user))


@router.post("/orders/{store_name}/supply-watch/check")
def supply_watch_check(store_name: str, current_user: dict = Depends(require_admin_or_store_pm)):
    """Check the store's list against its supplier stock now."""
    _watch_call(supply_watch.check, store_name)
    return _watch_call(supply_watch.list_items, store_name)


@router.post("/orders/{store_name}/supply-watch/{item_id}/close")
def supply_watch_close(store_name: str, item_id: int, payload: SupplyWatchCloseRequest,
                       current_user: dict = Depends(require_admin_or_store_pm)):
    return _watch_call(supply_watch.close_item, store_name, item_id, payload.reason, payload.note, _actor(current_user))


@router.post("/orders/{store_name}/supply-watch/{item_id}/keep")
def supply_watch_keep(store_name: str, item_id: int, current_user: dict = Depends(require_admin_or_store_pm)):
    return _watch_call(supply_watch.keep_watching, store_name, item_id, _actor(current_user))


@router.post("/orders/{store_name}/supply-watch/{item_id}/match")
def supply_watch_match(store_name: str, item_id: int, payload: SupplyWatchMatchRequest,
                       current_user: dict = Depends(require_admin_or_store_pm)):
    return _watch_call(supply_watch.confirm_match, store_name, item_id, payload.supplier_code,
                       payload.supplier_product_code, payload.supplier_product_name, _actor(current_user))
