"""Customer Enquiry <-> the store's current order (OrderManagement).

Owner 2026-12-19: an enquiry line can be ordered straight from the enquiry;
it goes into the store's current order (Remarks 'Customer Enquiry') and is
followed until the product is received:

  * already ordered (supplier assigned on the current order) -> the user
    confirms and the enquiry is linked to that order (PLACED);
  * open on the current order -> the enquiry's packs are added to that line;
  * not on the current order -> a new line (WantedType 'Customer Enquiry');
  * a line not ordered by the time the next order is generated is carried
    into the new order (added to the regenerated line, or inserted), again
    and again until a GRN of the product arrives;
  * a line the purchase manager set to 0 on the order is REJECTED and stops
    being carried (the store may order it again).

Enquiry data lives in NEXORA_PLATFORM; OrderManagement in the tenant's legacy
order database (OrderNMC / OrderSMS / ...), reached through
modules.legacy_order.database with the tenant set. All OrderManagement writes
take the same per-store app lock as Order Process.

Packs: OrderQty is in sale packs; the enquiry is in loose units, so
packs = ceil(loose / SaleUnit) (1 pack minimum).
"""
from __future__ import annotations

import contextlib
import datetime
import logging
import math
import os
import threading
import time

from config.database import get_connection

logger = logging.getLogger(__name__)

REMARK = "Customer Enquiry"
WANTED = "Customer Enquiry"

# item.order_state values
QUEUED = "QUEUED"      # on the store's current order, not ordered from a supplier yet
PLACED = "PLACED"      # a supplier is assigned / the order went out
REJECTED = "REJECTED"  # the PM set it to 0 on the order; not carried any more
NO_CODE = "NO_CODE"    # not in this store's product list -> cannot be ordered
DONE = "DONE"          # received

ITEM_COLUMNS = """
IF COL_LENGTH('dbo.customer_enquiry', 'customer_id') IS NULL
    ALTER TABLE dbo.customer_enquiry ADD customer_id UNIQUEIDENTIFIER NULL, pos_customer_code VARCHAR(30) NULL;
IF COL_LENGTH('dbo.customer_enquiry_item', 'order_state') IS NULL
    ALTER TABLE dbo.customer_enquiry_item ADD
        order_state VARCHAR(10) NULL,
        order_store VARCHAR(50) NULL,
        order_packs FLOAT NULL,
        order_id BIGINT NULL,
        order_requested_at DATETIME2(0) NULL,
        order_requested_by NVARCHAR(128) NULL,
        order_placed_at DATETIME2(0) NULL,
        order_note NVARCHAR(300) NULL,
        carry_count INT NOT NULL CONSTRAINT DF_customer_enquiry_item_carry DEFAULT 0,
        received_source VARCHAR(10) NULL,
        grn_no VARCHAR(30) NULL,
        sold_at DATETIME2(0) NULL,
        sale_bill VARCHAR(40) NULL,
        sale_qty FLOAT NULL;
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_customer_enquiry_item_order')
    CREATE INDEX IX_customer_enquiry_item_order ON dbo.customer_enquiry_item (order_store, order_state);
"""


def _f(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _status(value):
    """OrderManagement.Status is nvarchar ('0'/'1'/'2')."""
    try:
        return int(float(value))
    except (TypeError, ValueError):
        return 0


def packs_for(loose, sale_unit):
    loose, su = _f(loose), _f(sale_unit)
    if su > 0:
        return max(1, math.ceil(loose / su - 1e-9))
    return max(1, math.ceil(loose - 1e-9))


def _code_int(value):
    try:
        f = float(str(value).strip())
    except (TypeError, ValueError):
        return None
    return int(f) if f > 0 and f == int(f) else None


@contextlib.contextmanager
def _tenant(tenant_id):
    from modules.legacy_order import database as legacy_db
    token = legacy_db.set_active_tenant(tenant_id)
    try:
        yield legacy_db
    finally:
        legacy_db.reset_active_tenant(token)


def _central(legacy_db, timeout=15):
    return legacy_db.get_central_connection(timeout=timeout)


def _store(pcur, store_id):
    row = pcur.execute(
        "SELECT store_code, CAST(tenant_id AS VARCHAR(36)) FROM dbo.stores WHERE store_id = TRY_CAST(? AS uniqueidentifier)",
        store_id).fetchone()
    return (str(row[0]).strip(), row[1]) if row and row[0] else (None, None)


def _placed(row):
    """An OrderManagement row whose product is already ordered: assigned to a
    supplier (Status 1), or closed by Compare with the supplier carried."""
    st = _status(row.Status)
    return st == 1 or (bool(row.OrSupplier) and row.OrQty is not None and st in (0, 2))


def _rejected(row):
    """The PM reviewed the line and set it to 0 (not skipped by a rule)."""
    return _status(row.Status) == 0 and int(row.Qtycheck or 0) == 1 and _f(row.OrderQty) <= 0 and not row.SkipReason


_OM_SELECT = (
    "SELECT TOP 1 ProductCode, ProductName, Status, OrderQty, OrQty, OrSupplier, OrSupplierCode, OrderId, "
    "Remarks, Qtycheck, WantedType, SkipReason, SaleUnit FROM {table} WHERE StoreName = ? AND ProductCode = ?"
)


def _om_row(ccur, store, code, order_id=None, backup=False):
    if backup:
        return ccur.execute(_OM_SELECT.format(table="OrderManagementBackup") + " AND OrderId = ?",
                            store, code, order_id).fetchone()
    return ccur.execute(_OM_SELECT.format(table="OrderManagement"), store, code).fetchone()


def _remark(old):
    old = str(old or "").strip()
    if not old or old.startswith(REMARK):
        return REMARK
    return f"{REMARK} - {old}"[:100]


def _current_order_id(ccur, store):
    row = ccur.execute("SELECT MAX(OrderId) FROM OrderManagement WHERE StoreName = ?", store).fetchone()
    if row and row[0] is not None:
        return int(row[0])
    return int(datetime.datetime.now().strftime("%Y%m%d%H%M%S"))


def _insert_line(ccur, store, code, packs, fallback):
    """New current-order line for a product the order does not have."""
    order_id = _current_order_id(ccur, store)
    p = ccur.execute(
        "SELECT TOP 1 ProductName, TotalStock, SaleUnit, PurchasePrice, MRP, UnitDescription, SubLocation, ProductType "
        "FROM Products WHERE StoreName = ? AND ProductCode = ?", store, code).fetchone()
    if p:
        name, stock, su, pp, mrp, unit, subloc, ptype = p
    else:
        name, stock, su, pp, mrp, unit, subloc, ptype = (
            fallback.get("product_name"), fallback.get("stock"), fallback.get("sale_unit"), None,
            fallback.get("mrp"), None, None, fallback.get("product_type"))
    sc = ccur.execute("SELECT TOP 1 StoreCode FROM Stores WHERE StoreName = ?", store).fetchone()
    pharma = 0 if _f(ptype) == 0 else 1
    ccur.execute(
        "INSERT INTO OrderManagement (ProductCode, ProductName, TotalStock, SaleUnit, PurchasePrice, MRP, "
        "UnitDescription, SubLocation, ProductType, ProductTypeName, StoreName, StoreCode, OrderId, WantedType, "
        "WantedDate, OrderQty, OrgOrderQty, Status, Qtycheck, Remarks, MinQty, MaxQty, SLSQty, Frequence) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, GETDATE(), ?, ?, '0', 0, ?, 0, 0, 0, 0)",
        code, str(name or "")[:100], stock, su, pp, mrp, unit, subloc, pharma,
        "Pharma" if pharma else "Non Pharma", store, sc[0] if sc else None, order_id, WANTED,
        packs, packs, REMARK)
    return order_id


def _add_to_line(ccur, store, row, packs):
    """Add the enquiry's packs to an open (or closed-by-compare, unassigned)
    line, reopening it; a skip on the line gives way to the customer."""
    ccur.execute(
        "UPDATE OrderManagement SET OrderQty = CASE WHEN Status = '2' THEN 0 ELSE ISNULL(OrderQty, 0) END + ?, "
        "Status = '0', Remarks = ?, SkipReason = NULL, SkippedAt = NULL, SkippedBy = NULL "
        "WHERE StoreName = ? AND ProductCode = ?",
        packs, _remark(row.Remarks), store, row.ProductCode)
    return int(row.OrderId) if row.OrderId is not None else _current_order_id(ccur, store)


def _place_on_order(ccur, store, code, packs, fallback):
    """('placed', row) | ('added', order_id) | ('inserted', order_id)."""
    row = _om_row(ccur, store, code)
    if row is not None and _placed(row):
        return "placed", row
    if row is not None:
        return "added", _add_to_line(ccur, store, row, packs)
    return "inserted", _insert_line(ccur, store, code, packs, fallback)


def _lock(ccur, store):
    from modules.legacy_order import repository as legacy_repo
    legacy_repo._with_store_applock(ccur, store)


def _rebuild_cache(store):
    """The workspace's per-store file cache keys on line count + OrderId; a
    qty added to an existing line would not show until the next order."""
    try:
        from modules.legacy_order.order_cache import builder
        if os.path.exists(builder.cache_path(store)):
            builder.rebuild_in_background(store)
    except Exception:  # noqa: BLE001 - the live grid reads still show it
        logger.exception("[CUSTOMER_ENQUIRY] order cache rebuild failed for %s", store)


# ---- product resolution -------------------------------------------------------

def _product_for(pcur, store_id, item):
    """(product_code, info) of the item in THIS store's product list. A line
    picked from another store (or typed) is matched by exact name."""
    code = _code_int(item.get("product_code"))
    if code:
        row = pcur.execute(
            "SELECT TOP 1 ProductCode, ProductName, SaleUnit, MRP, TotalStock, ProductType FROM sync.Products "
            "WHERE store_id = TRY_CAST(? AS uniqueidentifier) AND ProductCode = ?", store_id, code).fetchone()
    else:
        row = pcur.execute(
            "SELECT TOP 1 ProductCode, ProductName, SaleUnit, MRP, TotalStock, ProductType FROM sync.Products "
            "WHERE store_id = TRY_CAST(? AS uniqueidentifier) AND ProductName = ? "
            "ORDER BY ISNULL(isActive, 1) DESC, ProductCode DESC", store_id, str(item.get("product_name") or "").strip()
        ).fetchone()
    if not row:
        return code, {"product_name": item.get("product_name"), "sale_unit": None}
    return int(row[0]), {"product_name": row[1], "sale_unit": row[2], "mrp": row[3], "stock": row[4], "product_type": row[5]}


def _central_product(ccur, store, code, name):
    """(ProductCode, SaleUnit) from the order database's Products for this
    store: by code, else by exact name. (None, None) when it has neither."""
    row = None
    if code:
        row = ccur.execute("SELECT TOP 1 ProductCode, SaleUnit FROM Products WHERE StoreName = ? AND ProductCode = ?",
                           store, code).fetchone()
        if not row:
            return code, None
    elif name:
        row = ccur.execute("SELECT TOP 1 ProductCode, SaleUnit FROM Products WHERE StoreName = ? AND ProductName = ? "
                           "ORDER BY ISNULL(isActive, 1) DESC, ProductCode DESC", store, str(name).strip()).fetchone()
    return (int(row[0]), row[1]) if row else (None, None)


# ---- order from the enquiry ---------------------------------------------------

def _load_items(pcur, where, *params):
    cols = ("item_id", "enquiry_id", "product_code", "product_name", "loose_qty", "status", "order_state",
            "order_id", "order_packs", "store_id", "tenant_id", "enquiry_status")
    rows = pcur.execute(
        "SELECT CAST(i.item_id AS VARCHAR(36)), CAST(i.enquiry_id AS VARCHAR(36)), i.product_code, i.product_name, "
        "i.loose_qty, i.status, i.order_state, i.order_id, i.order_packs, CAST(e.store_id AS VARCHAR(36)), "
        "CAST(e.tenant_id AS VARCHAR(36)), e.status "
        "FROM dbo.customer_enquiry_item i JOIN dbo.customer_enquiry e ON e.enquiry_id = i.enquiry_id "
        f"WHERE {where}", *params).fetchall()
    return [dict(zip(cols, r)) for r in rows]


def order_items(item_ids, actor, confirm_placed=False):
    """Put enquiry lines on their store's current order. Returns one result
    per line: {item_id, product_name, result, ...}; result is one of
    added | inserted | linked | needs_confirm | already | no_code | closed."""
    if not item_ids:
        return []
    marks = ",".join(["TRY_CAST(? AS uniqueidentifier)"] * len(item_ids))
    pconn = get_connection()
    try:
        pcur = pconn.cursor()
        items = _load_items(pcur, f"i.item_id IN ({marks})", *item_ids)
        results = []
        by_store = {}
        for it in items:
            if it["status"] in ("RECEIVED", "CANCELLED") or it["enquiry_status"] in ("CLOSED", "CANCELLED"):
                results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": "closed"})
                continue
            if it["order_state"] in (QUEUED, PLACED):
                results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": "already",
                                "order_state": it["order_state"]})
                continue
            by_store.setdefault(it["store_id"], []).append(it)

        for store_id, group in by_store.items():
            store, tenant_id = _store(pcur, store_id)
            if not store:
                for it in group:
                    results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": "no_store"})
                continue
            plan = [(it, *_product_for(pcur, store_id, it)) for it in group]
            done, no_code = [], []
            with _tenant(tenant_id) as legacy_db:
                cconn = _central(legacy_db)
                try:
                    ccur = cconn.cursor()
                    _lock(ccur, store)
                    for it, code, info in plan:
                        # The order database's own product list is the final
                        # word (the platform copy may lag or not carry the store).
                        code, su = _central_product(ccur, store, code, it["product_name"])
                        if not code:
                            no_code.append(it)
                            continue
                        packs = packs_for(it["loose_qty"], info.get("sale_unit") or su)
                        row = _om_row(ccur, store, code)
                        if row is not None and _placed(row):
                            if not confirm_placed:
                                results.append({
                                    "item_id": it["item_id"], "product_name": it["product_name"], "result": "needs_confirm",
                                    "supplier": row.OrSupplier, "or_qty": _f(row.OrQty, None), "order_id": row.OrderId,
                                    "packs": packs,
                                })
                                continue
                            done.append((it, code, packs, "linked", row))
                            continue
                        kind, order_id = _place_on_order(ccur, store, code, packs, info)
                        done.append((it, code, packs, kind, order_id))
                    cconn.commit()
                except Exception:
                    cconn.rollback()
                    raise
                finally:
                    cconn.close()
            for it in no_code:
                pcur.execute(
                    "UPDATE dbo.customer_enquiry_item SET order_state = ?, order_store = ?, "
                    "order_note = 'Not in this store''s product list' WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                    NO_CODE, store, it["item_id"])
                results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": "no_code"})
            for it, code, packs, kind, ref in done:
                if kind == "linked":
                    pcur.execute(
                        "UPDATE dbo.customer_enquiry_item SET status = 'ORDERED', order_state = ?, order_store = ?, "
                        "product_code = ?, order_packs = ?, order_id = ?, supplier_name = COALESCE(?, supplier_name), "
                        "supplier_code = COALESCE(?, supplier_code), order_placed_at = SYSDATETIME(), "
                        "order_requested_at = COALESCE(order_requested_at, SYSDATETIME()), order_requested_by = ?, "
                        "order_note = 'Linked to the order already placed' WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                        PLACED, store, str(code), packs, ref.OrderId, ref.OrSupplier, ref.OrSupplierCode, actor, it["item_id"])
                    results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": "linked",
                                    "supplier": ref.OrSupplier})
                else:
                    pcur.execute(
                        "UPDATE dbo.customer_enquiry_item SET status = 'QUEUED', order_state = ?, order_store = ?, "
                        "product_code = ?, order_packs = ?, order_id = ?, "
                        "order_requested_at = COALESCE(order_requested_at, SYSDATETIME()), order_requested_by = ?, "
                        "order_note = ? WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                        QUEUED, store, str(code), packs, ref, actor,
                        "Added to the current order line" if kind == "added" else "New line on the current order",
                        it["item_id"])
                    results.append({"item_id": it["item_id"], "product_name": it["product_name"], "result": kind,
                                    "packs": packs, "order_id": ref})
            pconn.commit()
            # Sister-stock control: what another store holds unsold comes from
            # there (transfer request) instead of a supplier -- faster for the
            # customer too. Never fails the order.
            for it, code, packs, kind, ref in done:
                if kind == "linked":
                    continue
                try:
                    from modules.legacy_order import sister_stock_guard
                    with _tenant(tenant_id):
                        made = sister_stock_guard.transfer_line(store, int(code), tenant_id, actor) \
                            if sister_stock_guard.auto_transfer_on() else []
                except Exception:  # noqa: BLE001
                    logger.exception("[CUSTOMER_ENQUIRY] sister transfer for %s %s failed", store, code)
                    made = []
                if made:
                    note = "Transfer from " + ", ".join(f"{m['from_store_code']} {m['packs']} pack(s) #{m['transfer_id']}" for m in made)
                    pcur.execute("UPDATE dbo.customer_enquiry_item SET order_note = ? WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                                 note[:300], it["item_id"])
                    for r in results:
                        if r["item_id"] == it["item_id"]:
                            r["transfer"] = made
            pconn.commit()
            if done:
                _rebuild_cache(store)
        return results
    finally:
        pconn.close()


def withdraw_item(item_id):
    """A cancelled enquiry line still on the current order (not ordered from
    a supplier yet): take its packs off again; a line that existed only for
    the enquiry is removed. Best effort."""
    pconn = get_connection()
    try:
        pcur = pconn.cursor()
        items = _load_items(pcur, "i.item_id = TRY_CAST(? AS uniqueidentifier)", item_id)
        if not items or items[0]["order_state"] != QUEUED:
            return
        it = items[0]
        store, tenant_id = _store(pcur, it["store_id"])
        code = _code_int(it["product_code"])
        if not store or not code:
            return
        with _tenant(tenant_id) as legacy_db:
            cconn = _central(legacy_db)
            try:
                ccur = cconn.cursor()
                _lock(ccur, store)
                row = _om_row(ccur, store, code)
                if row is not None and not _placed(row) and it["order_id"] is not None and int(row.OrderId) == int(it["order_id"]):
                    left = _f(row.OrderQty) - _f(it["order_packs"])
                    if row.WantedType == WANTED and left <= 0:
                        ccur.execute("DELETE FROM OrderManagement WHERE StoreName = ? AND ProductCode = ? AND Status = '0'", store, code)
                    else:
                        ccur.execute("UPDATE OrderManagement SET OrderQty = ? WHERE StoreName = ? AND ProductCode = ?",
                                     max(left, 0), store, code)
                cconn.commit()
            finally:
                cconn.close()
        pcur.execute("UPDATE dbo.customer_enquiry_item SET order_state = NULL, order_note = 'Withdrawn from the order' "
                     "WHERE item_id = TRY_CAST(? AS uniqueidentifier)", item_id)
        pconn.commit()
        _rebuild_cache(store)
    except Exception:  # noqa: BLE001
        logger.exception("[CUSTOMER_ENQUIRY] withdraw from order failed for %s", item_id)
    finally:
        pconn.close()


# ---- follow the order: placed / carried / rejected ----------------------------

_OPEN_WHERE = (
    "i.order_state = 'QUEUED' AND i.status NOT IN ('RECEIVED', 'CANCELLED') "
    "AND e.status NOT IN ('CLOSED', 'CANCELLED')"
)


def follow_store(store, tenant_id=None):
    """Bring every QUEUED enquiry line of the store up to date with its
    current order: placed -> PLACED; still on the same order -> nothing;
    a new order was generated (or the line disappeared) -> look at how the
    previous order ended (backup) and either mark it PLACED / REJECTED or
    carry the packs into the current order. Returns counts."""
    counts = {"placed": 0, "carried": 0, "rejected": 0}
    pconn = get_connection()
    try:
        pcur = pconn.cursor()
        where = _OPEN_WHERE + " AND i.order_store = ?"
        params = [store]
        if tenant_id:
            where += " AND e.tenant_id = TRY_CAST(? AS uniqueidentifier)"
            params.append(tenant_id)
        items = _load_items(pcur, where, *params)
        if not items:
            return counts
        tenant_id = tenant_id or items[0]["tenant_id"]
        updates = []
        with _tenant(tenant_id) as legacy_db:
            cconn = _central(legacy_db)
            try:
                ccur = cconn.cursor()
                _lock(ccur, store)
                for it in items:
                    code = _code_int(it["product_code"])
                    if not code:
                        continue
                    row = _om_row(ccur, store, code)
                    if row is not None and _placed(row):
                        updates.append(("placed", it, row))
                        continue
                    if row is not None and it["order_id"] is not None and int(row.OrderId) == int(it["order_id"]):
                        continue
                    prev = _om_row(ccur, store, code, it["order_id"], backup=True) if it["order_id"] is not None else None
                    if prev is not None and _placed(prev):
                        updates.append(("placed", it, prev))
                    elif prev is not None and _rejected(prev):
                        updates.append(("rejected", it, prev))
                    else:
                        packs = _f(it["order_packs"]) or packs_for(it["loose_qty"], row.SaleUnit if row is not None else None)
                        kind, order_id = _place_on_order(ccur, store, code, packs, {"product_name": it["product_name"]})
                        if kind == "placed":
                            updates.append(("placed", it, order_id))
                        else:
                            updates.append(("carried", it, order_id))
                cconn.commit()
            except Exception:
                cconn.rollback()
                raise
            finally:
                cconn.close()
        for kind, it, ref in updates:
            if kind == "placed":
                pcur.execute(
                    "UPDATE dbo.customer_enquiry_item SET status = 'ORDERED', order_state = ?, order_id = ?, "
                    "supplier_name = COALESCE(?, supplier_name), supplier_code = COALESCE(?, supplier_code), "
                    "order_placed_at = COALESCE(order_placed_at, SYSDATETIME()), "
                    "order_note = 'Ordered from the supplier on the order' WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                    PLACED, ref.OrderId, ref.OrSupplier, ref.OrSupplierCode, it["item_id"])
            elif kind == "rejected":
                pcur.execute(
                    "UPDATE dbo.customer_enquiry_item SET status = 'PENDING', order_state = ?, "
                    "order_note = ? WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                    REJECTED, f"Set to 0 on order {ref.OrderId} - order again if still needed", it["item_id"])
            else:
                pcur.execute(
                    "UPDATE dbo.customer_enquiry_item SET order_id = ?, carry_count = carry_count + 1, "
                    "order_note = ? WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
                    ref, f"Carried into order {ref}", it["item_id"])
            counts[kind] += 1
        pconn.commit()
        if counts["carried"]:
            _rebuild_cache(store)
        return counts
    finally:
        pconn.close()


def after_order_generated(store_name):
    """Hook for legacy_order.order_process right after a new order is
    written: carry the store's open enquiry lines into it. Never raises."""
    try:
        from modules.legacy_order import database as legacy_db
        counts = follow_store(store_name, legacy_db.active_tenant())
        if any(counts.values()):
            logger.info("[CUSTOMER_ENQUIRY] %s after order: %s", store_name, counts)
    except Exception:  # noqa: BLE001 - must never fail the order run
        logger.exception("[CUSTOMER_ENQUIRY] carry into the new order failed for %s", store_name)


# ---- received (GRN) and customer sale -----------------------------------------

def track_received_and_sold(tenant_id=None, store_id=None):
    """GRN after the enquiry -> the line is RECEIVED (enquiry RECEIVED when
    every line is in, which sends the WhatsApp); a retail bill of that
    product to the same customer after it arrived -> sold. Reads the synced
    sync.PurchaseTrans / sync.ProductSaleInformation / sync.SaleInformation.
    Returns the enquiry ids whose every line is now received."""
    pconn = get_connection()
    finished = set()
    try:
        pcur = pconn.cursor()
        # Enquiries of the last 60 days only: an old forgotten enquiry must not
        # WhatsApp a customer about a GRN months later.
        where, params = ["i.status NOT IN ('RECEIVED', 'CANCELLED')", "e.status NOT IN ('CLOSED', 'CANCELLED')",
                         "TRY_CAST(i.product_code AS INT) IS NOT NULL",
                         "e.created_at >= DATEADD(day, -60, SYSDATETIME())"], []
        if tenant_id:
            where.append("e.tenant_id = TRY_CAST(? AS uniqueidentifier)")
            params.append(tenant_id)
        if store_id:
            where.append("e.store_id = TRY_CAST(? AS uniqueidentifier)")
            params.append(store_id)
        waiting = pcur.execute(
            "SELECT CAST(i.item_id AS VARCHAR(36)), CAST(e.enquiry_id AS VARCHAR(36)), CAST(e.store_id AS VARCHAR(36)), "
            "TRY_CAST(i.product_code AS INT), e.created_at "
            "FROM dbo.customer_enquiry_item i JOIN dbo.customer_enquiry e ON e.enquiry_id = i.enquiry_id "
            f"WHERE {' AND '.join(where)}", *params).fetchall()
        for item_id, enquiry_id, sid, code, since in waiting:
            grn = pcur.execute(
                "SELECT TOP 1 COALESCE(pt.TransactionTime, pt.grndate), CAST(pt.Grnnumber AS VARCHAR(30)) "
                "FROM sync.PurchaseTrans pt WHERE pt.store_id = TRY_CAST(? AS uniqueidentifier) AND pt.ProductCode = ? "
                "AND pt.stockreceived > 0 AND COALESCE(pt.TransactionTime, pt.grndate) >= ? "
                "ORDER BY COALESCE(pt.TransactionTime, pt.grndate)", sid, code, since).fetchone()
            if not grn:
                continue
            pcur.execute(
                "UPDATE dbo.customer_enquiry_item SET status = 'RECEIVED', received_at = ?, received_source = 'GRN', "
                "grn_no = ?, order_state = CASE WHEN order_state IS NULL THEN NULL ELSE 'DONE' END "
                "WHERE item_id = TRY_CAST(? AS uniqueidentifier) AND status NOT IN ('RECEIVED', 'CANCELLED')",
                grn[0], grn[1], item_id)
            live = pcur.execute(
                "SELECT COUNT(*), SUM(CASE WHEN status = 'RECEIVED' THEN 1 ELSE 0 END) FROM dbo.customer_enquiry_item "
                "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) AND status <> 'CANCELLED'", enquiry_id).fetchone()
            if live[0] and live[0] == (live[1] or 0):
                pcur.execute(
                    "UPDATE dbo.customer_enquiry SET status = 'RECEIVED' WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) "
                    "AND status = 'OPEN'", enquiry_id)
                if pcur.rowcount:
                    finished.add(enquiry_id)
            pconn.commit()

        # Customer sale: a bill for this customer with the product, after it came in.
        where = ["i.status = 'RECEIVED'", "i.sold_at IS NULL", "i.received_at IS NOT NULL",
                 "TRY_CAST(i.product_code AS INT) IS NOT NULL", "i.received_at >= DATEADD(day, -60, SYSDATETIME())"]
        params = []
        if tenant_id:
            where.append("e.tenant_id = TRY_CAST(? AS uniqueidentifier)")
            params.append(tenant_id)
        if store_id:
            where.append("e.store_id = TRY_CAST(? AS uniqueidentifier)")
            params.append(store_id)
        received = pcur.execute(
            "SELECT CAST(i.item_id AS VARCHAR(36)), CAST(e.store_id AS VARCHAR(36)), CAST(e.tenant_id AS VARCHAR(36)), "
            "TRY_CAST(i.product_code AS INT), i.received_at, e.customer_name, e.mobile, e.pos_customer_code, "
            "CAST(e.enquiry_id AS VARCHAR(36)) "
            "FROM dbo.customer_enquiry_item i JOIN dbo.customer_enquiry e ON e.enquiry_id = i.enquiry_id "
            f"WHERE {' AND '.join(where)}", *params).fetchall()
        if received:
            from . import customers
            for item_id, sid, tid, code, since, name, mobile, pos_code, enquiry_id in received:
                if not pos_code:
                    pos_code = customers.pos_code_for(pcur, tid, sid, mobile)
                    if pos_code:
                        pcur.execute("UPDATE dbo.customer_enquiry SET pos_customer_code = ? "
                                     "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier)", pos_code, enquiry_id)
                sale = pcur.execute(
                    "SELECT TOP 1 COALESCE(p.Transactiontime, p.TransactionDate), p.Bnumber, p.Quantity "
                    "FROM sync.ProductSaleInformation p JOIN sync.SaleInformation s "
                    "  ON s.store_id = p.store_id AND s.BNumber = p.Bnumber "
                    "WHERE p.store_id = TRY_CAST(? AS uniqueidentifier) AND p.ProductCode = ? AND p.Quantity > 0 "
                    "AND p.TransactionValidity = 0 AND p.TransactionDate >= CAST(? AS DATE) "
                    "AND COALESCE(p.Transactiontime, p.TransactionDate) >= ? "
                    "AND ((? IS NOT NULL AND LTRIM(RTRIM(s.CustomerCode)) = ?) "
                    "     OR UPPER(LTRIM(RTRIM(s.CustomerName))) = UPPER(LTRIM(RTRIM(?)))) "
                    "ORDER BY COALESCE(p.Transactiontime, p.TransactionDate)",
                    sid, code, since, since, pos_code, str(pos_code or ""), name).fetchone()
                if sale:
                    pcur.execute(
                        "UPDATE dbo.customer_enquiry_item SET sold_at = ?, sale_bill = ?, sale_qty = ? "
                        "WHERE item_id = TRY_CAST(? AS uniqueidentifier)", sale[0], str(sale[1] or "")[:40], sale[2], item_id)
            pconn.commit()
    finally:
        pconn.close()
    return finished


def refresh(tenant_id, store_id=None):
    """Everything a screen needs current before it reads enquiries: follow
    each store's order, then GRN / sale tracking. Returns enquiry ids that
    just became fully received (caller sends their WhatsApp)."""
    pconn = get_connection()
    try:
        pcur = pconn.cursor()
        where, params = [_OPEN_WHERE, "e.tenant_id = TRY_CAST(? AS uniqueidentifier)", "i.order_store IS NOT NULL"], [tenant_id]
        if store_id:
            where.append("e.store_id = TRY_CAST(? AS uniqueidentifier)")
            params.append(store_id)
        stores = [r[0] for r in pcur.execute(
            "SELECT DISTINCT i.order_store FROM dbo.customer_enquiry_item i "
            f"JOIN dbo.customer_enquiry e ON e.enquiry_id = i.enquiry_id WHERE {' AND '.join(where)}", *params).fetchall()]
    finally:
        pconn.close()
    for store in stores:
        try:
            follow_store(store, tenant_id)
        except Exception:  # noqa: BLE001 - one store's order DB must not block the screen
            logger.exception("[CUSTOMER_ENQUIRY] follow order failed for %s", store)
    try:
        return track_received_and_sold(tenant_id, store_id)
    except Exception:  # noqa: BLE001
        logger.exception("[CUSTOMER_ENQUIRY] GRN / sale tracking failed")
        return set()


# Screens call refresh() on every list load; don't hammer the order DB.
_last_refresh = {}
_refresh_lock = threading.Lock()


def refresh_throttled(tenant_id, store_id=None, min_seconds=60):
    key = (str(tenant_id).upper(), str(store_id or "").upper())
    now = time.monotonic()
    with _refresh_lock:
        if now - _last_refresh.get(key, -1e9) < min_seconds:
            return set()
        _last_refresh[key] = now
    return refresh(tenant_id, store_id)


# ---- background loop ----------------------------------------------------------

_loop_started = False


def start_background_loop(interval_seconds=600):
    """Every 10 minutes: follow orders, detect GRNs (and send the 'received'
    WhatsApp), detect customer sales -- for every tenant with open lines."""
    global _loop_started
    if _loop_started:
        return
    _loop_started = True

    def run():
        from .router import _notify_async
        time.sleep(90)
        while True:
            try:
                conn = get_connection()
                try:
                    tenants = [r[0] for r in conn.cursor().execute(
                        "IF OBJECT_ID('dbo.customer_enquiry', 'U') IS NOT NULL "
                        "SELECT DISTINCT CAST(tenant_id AS VARCHAR(36)) FROM dbo.customer_enquiry "
                        "WHERE status IN ('OPEN', 'RECEIVED') AND created_at >= DATEADD(day, -90, SYSDATETIME())").fetchall()]
                finally:
                    conn.close()
                for tid in tenants:
                    for enquiry_id in refresh(tid):
                        _notify_async(enquiry_id)
            except Exception:  # noqa: BLE001
                logger.exception("[CUSTOMER_ENQUIRY] background follow-up failed")
            time.sleep(interval_seconds)

    threading.Thread(target=run, daemon=True, name="customer-enquiry-follow").start()
