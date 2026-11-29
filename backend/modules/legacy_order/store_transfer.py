"""Store-to-store transfer requests from the Procurement review (owner request
2026-11-29).

When another store of the tenant holds the product as non-moving / overstock
(procurement.nonmoving_network), the PM can assign the order line there
instead of to a supplier:

* the transfer takes what that store can spare, in whole packs of this order
  line's SaleUnit, never more than the line's open order qty;
* the order line keeps only the remainder for suppliers (OrderQty is reduced;
  a line fully covered drops to 0, which every supplier screen, count and
  export already leaves out);
* the request is kept in dbo.StoreTransferRequest (central OrderNMC) as OPEN
  until the giving store sends it (DONE) or someone cancels it -- cancelling
  while the line is still open on the same order gives the packs back to it.

Open requests are subtracted from the giving store's free qty, so the same
stock can't be promised twice. Supplier mail / WhatsApp / exports never see
transfers: they only read supplier-assigned lines.
"""
from __future__ import annotations

import logging
import math
import threading

from modules.legacy_order import database

logger = logging.getLogger(__name__)

STATUS_OPEN = "OPEN"
STATUS_DONE = "DONE"
STATUS_CANCELLED = "CANCELLED"

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.StoreTransferRequest', 'U') IS NULL
    CREATE TABLE dbo.StoreTransferRequest (
        TransferId INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        TenantId NVARCHAR(64) NULL,
        ToStoreName NVARCHAR(100) NOT NULL,
        ToStoreId NVARCHAR(64) NULL,
        ToProductCode INT NOT NULL,
        ProductName NVARCHAR(300) NULL,
        OrderId BIGINT NULL,
        FromStoreId NVARCHAR(64) NOT NULL,
        FromStoreCode NVARCHAR(32) NULL,
        FromStoreName NVARCHAR(200) NULL,
        FromProductCode NVARCHAR(100) NOT NULL,
        FromClass VARCHAR(16) NULL,
        Packs INT NOT NULL,
        SaleUnit FLOAT NOT NULL,
        Units FLOAT NOT NULL,
        Status VARCHAR(12) NOT NULL DEFAULT 'OPEN',
        Note NVARCHAR(200) NULL,
        CreatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        CreatedBy NVARCHAR(128) NULL,
        ClosedAt DATETIME2(0) NULL,
        ClosedBy NVARCHAR(128) NULL,
        CONSTRAINT CK_StoreTransferRequest_Status CHECK (Status IN ('OPEN', 'DONE', 'CANCELLED'))
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_StoreTransferRequest_To'
               AND object_id = OBJECT_ID('dbo.StoreTransferRequest'))
    CREATE INDEX IX_StoreTransferRequest_To ON dbo.StoreTransferRequest (ToStoreName, Status, ToProductCode);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_StoreTransferRequest_From'
               AND object_id = OBJECT_ID('dbo.StoreTransferRequest'))
    CREATE INDEX IX_StoreTransferRequest_From ON dbo.StoreTransferRequest (FromStoreId, Status, FromProductCode);
"""

_schema_ready = False
_schema_lock = threading.Lock()


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        with database.get_central_connection() as conn:
            conn.cursor().execute(_SCHEMA_SQL)
            conn.commit()
        _schema_ready = True


def open_packs(cur, store_name, product_code, order_id):
    row = cur.execute(
        "SELECT ISNULL(SUM(Packs), 0) FROM dbo.StoreTransferRequest "
        "WHERE ToStoreName = ? AND ToProductCode = ? AND OrderId = ? AND Status = 'OPEN'",
        store_name, int(product_code), int(order_id),
    ).fetchone()
    return int(row[0] or 0)


def reserved_units(pairs):
    """{(STORE_ID upper, product_code): units promised by OPEN requests}."""
    if not pairs:
        return {}
    ensure_schema()
    ids = sorted({str(p[0]).upper() for p in pairs})
    placeholders = ",".join("?" for _ in ids)
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT UPPER(FromStoreId), FromProductCode, SUM(Units) FROM dbo.StoreTransferRequest "
            f"WHERE Status = 'OPEN' AND UPPER(FromStoreId) IN ({placeholders}) "
            "GROUP BY UPPER(FromStoreId), FromProductCode",
            *ids,
        ).fetchall()
    return {(r[0], str(r[1])): float(r[2] or 0) for r in rows}


def _row(r):
    return {
        "transfer_id": int(r.TransferId),
        "tenant_id": r.TenantId,
        "to_store_name": r.ToStoreName,
        "to_product_code": int(r.ToProductCode),
        "product_name": r.ProductName,
        "order_id": int(r.OrderId) if r.OrderId is not None else None,
        "from_store_id": r.FromStoreId,
        "from_store_code": r.FromStoreCode,
        "from_store_name": r.FromStoreName,
        "from_product_code": r.FromProductCode,
        "from_class": r.FromClass,
        "packs": int(r.Packs),
        "sale_unit": float(r.SaleUnit),
        "units": float(r.Units),
        "status": r.Status,
        "note": r.Note,
        "created_at": r.CreatedAt.isoformat() if r.CreatedAt else None,
        "created_by": r.CreatedBy,
        "closed_at": r.ClosedAt.isoformat() if r.ClosedAt else None,
        "closed_by": r.ClosedBy,
    }


def list_transfers(store_name=None, from_store_code=None, status=None, product_code=None, limit=500):
    ensure_schema()
    where, params = [], []
    if store_name:
        where.append("ToStoreName = ?")
        params.append(store_name)
    if from_store_code:
        where.append("FromStoreCode = ?")
        params.append(from_store_code)
    if status:
        where.append("Status = ?")
        params.append(status.upper())
    if product_code is not None:
        where.append("ToProductCode = ?")
        params.append(int(product_code))
    sql = (f"SELECT TOP ({int(limit)}) * FROM dbo.StoreTransferRequest "
           + (f"WHERE {' AND '.join(where)} " if where else "")
           + "ORDER BY CASE Status WHEN 'OPEN' THEN 0 ELSE 1 END, CreatedAt DESC")
    with database.get_central_connection() as conn:
        return [_row(r) for r in conn.cursor().execute(sql, *params).fetchall()]


def create_transfer(store_name, product_code, giver, packs=None, tenant_id=None, to_store_id=None,
                    note=None, actor=None):
    """Reserve `packs` (default: as many as the giver can spare, up to the
    line's open qty) from the giving store. `giver` is that store's row from
    nonmoving_network (already re-checked by the caller)."""
    from modules.legacy_order import repository
    if not giver or not giver.get("can_give"):
        raise ValueError("That store has no free stock of this product to give.")
    code = int(product_code)
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        line = cur.execute(
            "SELECT Status, OrderQty, OrderId, SaleUnit, ProductName FROM OrderManagement WITH (UPDLOCK) "
            "WHERE StoreName = ? AND ProductCode = ?",
            store_name, code,
        ).fetchone()
        if not line:
            raise LookupError("This product is not on the store's current order.")
        if int(line[0] or 0) != 0:
            raise ValueError("The line is already assigned to a supplier -- unassign it first.")
        open_qty = int(float(line[1] or 0))
        if open_qty <= 0:
            raise ValueError("Nothing left to order on this line.")
        sale_unit = float(line[3] or 0) or 1.0
        spare_packs = int(math.floor(float(giver["free_qty"]) / sale_unit))
        if spare_packs < 1:
            raise ValueError(
                f"{giver.get('store_code') or 'That store'} can spare {giver['free_qty']:g} units "
                f"-- less than one pack of {sale_unit:g}."
            )
        want = open_qty if packs is None else int(packs)
        if want < 1:
            raise ValueError("Transfer at least one pack.")
        take = min(want, open_qty, spare_packs)
        order_id = int(line[2])
        cur.execute(
            "UPDATE OrderManagement SET OrderQty = OrderQty - ? WHERE StoreName = ? AND ProductCode = ? AND Status = 0",
            float(take), store_name, code,
        )
        cur.execute(
            "INSERT INTO dbo.StoreTransferRequest (TenantId, ToStoreName, ToStoreId, ToProductCode, ProductName, OrderId, "
            "FromStoreId, FromStoreCode, FromStoreName, FromProductCode, FromClass, Packs, SaleUnit, Units, Note, CreatedBy) "
            "OUTPUT INSERTED.TransferId "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            tenant_id, store_name, to_store_id, code, line[4], order_id,
            str(giver["store_id"]), giver.get("store_code"), giver.get("store_name"), str(giver["product_code"]),
            giver.get("class"), take, sale_unit, take * sale_unit, (note or None) and str(note)[:200], actor,
        )
        transfer_id = int(cur.fetchone()[0])
        repository._record_line_audit(
            cur, store_name, order_id, code, "STORE_TRANSFER", open_qty,
            f"{take} from {giver.get('store_code')} (#{transfer_id})", actor,
        )
        conn.commit()
    return {"transfer_id": transfer_id, "packs": take, "units": take * sale_unit,
            "order_qty_left": open_qty - take, "from_store_code": giver.get("store_code")}


def close_transfer(transfer_id, status, actor=None):
    """OPEN -> DONE (sent) or CANCELLED (packs go back to the line while it is
    still open on the same order)."""
    from modules.legacy_order import repository
    status = (status or "").upper()
    if status not in (STATUS_DONE, STATUS_CANCELLED):
        raise ValueError("Status must be DONE or CANCELLED.")
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        t = cur.execute(
            "SELECT * FROM dbo.StoreTransferRequest WITH (UPDLOCK) WHERE TransferId = ?", int(transfer_id)
        ).fetchone()
        if not t:
            raise LookupError("Transfer request not found.")
        if t.Status != STATUS_OPEN:
            raise ValueError(f"Transfer #{transfer_id} is already {t.Status.lower()}.")
        cur.execute(
            "UPDATE dbo.StoreTransferRequest SET Status = ?, ClosedAt = SYSUTCDATETIME(), ClosedBy = ? "
            "WHERE TransferId = ?",
            status, actor, int(transfer_id),
        )
        restored = 0
        if status == STATUS_CANCELLED and t.OrderId is not None:
            restored = cur.execute(
                "UPDATE OrderManagement SET OrderQty = OrderQty + ? "
                "WHERE StoreName = ? AND ProductCode = ? AND OrderId = ? AND Status = 0",
                float(t.Packs), t.ToStoreName, int(t.ToProductCode), int(t.OrderId),
            ).rowcount
            if restored:
                repository._record_line_audit(
                    cur, t.ToStoreName, int(t.OrderId), int(t.ToProductCode), "STORE_TRANSFER_CANCELLED",
                    f"#{transfer_id}", f"+{t.Packs}", actor,
                )
        conn.commit()
    return {"transfer_id": int(transfer_id), "status": status, "restored_to_order": bool(restored)}
