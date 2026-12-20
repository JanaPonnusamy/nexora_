"""Sister-store stock control (owner 2026-12-20).

Store PMs kept ordering from suppliers products that another store of the
tenant holds unsold, and that stock then expired (Nathan, 90 days to 17-12:
1,264 items bought while a sister store held Rs500+ of it with no sale for
60+ days; about Rs9.7 lakh of those buys could have come from the sister).

Owner decision: block + transfer.

* After an order is generated, every open line another RETAIL store can cover
  (no sale for more than GUARD_DAYS, or never sold; spare stock worth at least
  MIN_VALUE after its own need) becomes a store-transfer request
  (store_transfer.create_transfer): the order line keeps only the remainder.
* Assigning a line to a supplier while such stock exists is refused unless the
  PM gives a reason; the reason is kept in dbo.SisterStockOverride for the
  super admin report.

The warehouse store neither gets checked nor gives: its stock is the normal
supply of the stores. Overstock that still sells is not counted either -- the
control is about stock that is not moving.
"""
from __future__ import annotations

import logging
import math
import os
import threading
import time

from modules.legacy_order import database, service, store_transfer

logger = logging.getLogger(__name__)

GUARD_DAYS = int(os.getenv("SISTER_STOCK_GUARD_DAYS", "60"))
MIN_VALUE = float(os.getenv("SISTER_STOCK_MIN_VALUE", "200"))
COVER_DAYS = 18
ACTOR = "sister-stock-control"
ENABLED = os.getenv("SISTER_STOCK_CONTROL", "1") != "0"

REASONS = {
    "CUSTOMER_WAITING": "Customer waiting - cannot wait for the transfer",
    "SHORT_EXPIRY": "Sister store stock is short expiry",
    "DAMAGED": "Sister store stock damaged / not found",
    "SISTER_REFUSED": "Sister store will not send",
    "SCHEME": "Supplier scheme / rate much better",
    "OTHER": "Other",
}

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.SisterStockOverride', 'U') IS NULL
    CREATE TABLE dbo.SisterStockOverride (
        OverrideId INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        TenantId NVARCHAR(64) NULL,
        StoreName NVARCHAR(100) NOT NULL,
        OrderId BIGINT NULL,
        ProductCode INT NOT NULL,
        ProductName NVARCHAR(300) NULL,
        SupplierCode NVARCHAR(100) NULL,
        SupplierName NVARCHAR(200) NULL,
        OrderPacks FLOAT NULL,
        SaleUnit FLOAT NULL,
        ReasonCode VARCHAR(24) NOT NULL,
        ReasonNote NVARCHAR(300) NULL,
        SisterStores NVARCHAR(400) NULL,
        SisterUnits FLOAT NULL,
        SisterValue FLOAT NULL,
        CreatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        CreatedBy NVARCHAR(128) NULL
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_SisterStockOverride_Store'
               AND object_id = OBJECT_ID('dbo.SisterStockOverride'))
    CREATE INDEX IX_SisterStockOverride_Store ON dbo.SisterStockOverride (StoreName, CreatedAt);
IF OBJECT_ID('dbo.SisterStockRun', 'U') IS NULL
    CREATE TABLE dbo.SisterStockRun (
        RunId INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        StoreName NVARCHAR(100) NOT NULL,
        OrderId BIGINT NULL,
        Status VARCHAR(10) NOT NULL,
        Lines INT NULL,
        Transfers INT NULL,
        Packs INT NULL,
        StartedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        FinishedAt DATETIME2(0) NULL,
        StartedBy NVARCHAR(128) NULL,
        Error NVARCHAR(400) NULL
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_SisterStockRun_Store'
               AND object_id = OBJECT_ID('dbo.SisterStockRun'))
    CREATE INDEX IX_SisterStockRun_Store ON dbo.SisterStockRun (StoreName, OrderId);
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


def free_value(row):
    """Cost value of the spare units of one holding."""
    stock = float(row.get("stock") or 0)
    return float(row.get("free_qty") or 0) * (float(row.get("cost_value") or 0) / stock if stock > 0 else 0.0)


def gives(row, sale_unit=1.0):
    """A holding the control acts on: not moving, a whole pack spare, worth it."""
    if not row.get("can_give") or row.get("class") in ("OVERSTOCK", "NEW"):
        return False
    return float(row.get("free_qty") or 0) >= max(float(sale_unit or 1), 1.0) and free_value(row) >= MIN_VALUE


def _ids(store_name, tenant_id=None):
    """(tenant_id, store_id, warehouse store ids) of a legacy store name."""
    from config.database import get_connection
    tenant_id = tenant_id or database.active_tenant()
    conn = get_connection()
    try:
        cur = conn.cursor()
        sql = ("SELECT TOP 1 CAST(tenant_id AS VARCHAR(36)), CAST(store_id AS VARCHAR(36)) FROM dbo.stores "
               "WHERE store_code = ? AND is_active = 1")
        args = [store_name]
        if tenant_id:
            sql += " AND tenant_id = TRY_CAST(? AS uniqueidentifier)"
            args.append(tenant_id)
        row = cur.execute(sql, *args).fetchone()
        if not row:
            return None, None, []
        wh = [r[0] for r in cur.execute(
            "SELECT CAST(store_id AS VARCHAR(36)), store_code FROM dbo.stores WHERE tenant_id = ?", row[0],
        ).fetchall() if service.is_warehouse_store(r[1])]
        return row[0], row[1], wh
    finally:
        conn.close()


def _givers(tenant_id, store_id, wh, codes, sale_units):
    from modules.procurement import nonmoving_network
    net = nonmoving_network.network_bulk(tenant_id, store_id, codes, COVER_DAYS, GUARD_DAYS, wh)
    out = {}
    for code, rows in net.items():
        keep = [r for r in rows if gives(r, sale_units.get(str(code), 1.0))]
        if keep:
            out[str(code)] = keep
    return out


def _warehouse_supplier(store_name, supplier_code):
    from modules.legacy_order import repository
    try:
        ho = ((repository.get_store(store_name) or {}).get("ho_code") or "").strip()
    except Exception:  # noqa: BLE001
        ho = ""
    return bool(ho) and str(supplier_code or "").strip().upper() == ho.upper()


# ---- on / off (dbo.LegacyOrderSetting of each order database) ---------------
# Owner 2026-12-20: both parts start OFF and are switched on from Sister Stock
# Control. auto_transfer = the pass that moves open lines to store transfers
# (after an order run, when Procurement opens an order, customer enquiry
# orders); block_assign = a supplier assign is refused (or needs a reason)
# while a sister store holds the product unsold.
SETTING_KEYS = {"auto_transfer": "sister_auto_transfer", "block_assign": "sister_block_assign"}
_SETTINGS_TTL = 30
_settings_cache = {}


def get_settings():
    key = database.active_tenant() or ""
    hit = _settings_cache.get(key)
    if hit and hit[0] > time.monotonic():
        return dict(hit[1])
    from modules.legacy_order import order_notice

    out = {name: False for name in SETTING_KEYS}
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(order_notice._SETTINGS_SQL)
        conn.commit()
        rows = cur.execute(
            f"SELECT SettingKey, SettingValue FROM dbo.LegacyOrderSetting WHERE SettingKey IN ({','.join('?' for _ in SETTING_KEYS)})",
            *SETTING_KEYS.values(),
        ).fetchall()
    by_key = {k: v for k, v in rows}
    for name, setting_key in SETTING_KEYS.items():
        out[name] = str(by_key.get(setting_key) or "0").strip() == "1"
    _settings_cache[key] = (time.monotonic() + _SETTINGS_TTL, out)
    return dict(out)


def save_settings(values, actor=None):
    from modules.legacy_order import order_notice

    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(order_notice._SETTINGS_SQL)
        for name, setting_key in SETTING_KEYS.items():
            if values.get(name) is None:
                continue
            v = "1" if values[name] else "0"
            if not cur.execute("UPDATE dbo.LegacyOrderSetting SET SettingValue = ?, UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
                               "WHERE SettingKey = ?", v, actor, setting_key).rowcount:
                cur.execute("INSERT INTO dbo.LegacyOrderSetting (SettingKey, SettingValue, UpdatedBy) VALUES (?, ?, ?)",
                            setting_key, v, actor)
        conn.commit()
    _settings_cache.pop(database.active_tenant() or "", None)
    return get_settings()


def _setting_on(name):
    if not ENABLED:
        return False
    try:
        return get_settings()[name]
    except Exception:  # noqa: BLE001 - unreadable settings = off
        logger.exception("[SISTER_STOCK] settings unreadable")
        return False


def auto_transfer_on():
    return _setting_on("auto_transfer")


def block_assign_on():
    return _setting_on("block_assign")


def check_line(store_name, product_code, supplier_code=None, tenant_id=None):
    """The sister stores that can cover this open line, or None. Used before a
    supplier is assigned (and by the Procurement screen to show the mark)."""
    if not ENABLED or service.is_warehouse_store(store_name) or _warehouse_supplier(store_name, supplier_code):
        return None
    with database.get_central_connection() as conn:
        line = conn.cursor().execute(
            "SELECT Status, OrderQty, SaleUnit, ProductName, OrderId FROM OrderManagement "
            "WHERE StoreName = ? AND ProductCode = ?", store_name, int(product_code),
        ).fetchone()
    if not line or int(line[0] or 0) != 0 or float(line[1] or 0) <= 0:
        return None
    tid, sid, wh = _ids(store_name, tenant_id)
    if not sid:
        return None
    sale_unit = float(line[2] or 0) or 1.0
    rows = _givers(tid, sid, wh, [int(product_code)], {str(int(product_code)): sale_unit}).get(str(int(product_code)))
    if not rows:
        return None
    return {
        "product_code": int(product_code), "product_name": line[3], "order_id": int(line[4]) if line[4] else None,
        "order_packs": float(line[1] or 0), "sale_unit": sale_unit, "tenant_id": tid, "store_id": sid,
        "stores": [{
            "store_id": r["store_id"], "store_code": r["store_code"], "store_name": r["store_name"],
            "class": r["class"], "class_label": r["class_label"], "days_since_sale": r["days_since_sale"],
            "free_units": r["free_qty"], "free_packs": int(math.floor(float(r["free_qty"]) / sale_unit)),
            "value": round(free_value(r), 2), "earliest_expiry": r.get("earliest_expiry"),
        } for r in rows],
        "reasons": [{"code": k, "label": v} for k, v in REASONS.items()],
    }


def blocked_message(info):
    stores = ", ".join(f"{s['store_code']} {s['free_packs']} pack{'s' if s['free_packs'] != 1 else ''}"
                       f" ({'never sold' if s['days_since_sale'] is None else str(s['days_since_sale']) + ' days no sale'})"
                       for s in info["stores"])
    return f"{info['product_name']} is lying unsold at {stores}. Transfer it from there, or give a reason to order from the supplier."


def record_override(store_name, info, supplier_code, supplier_name, reason_code, note, actor):
    code = str(reason_code or "").strip().upper()
    if code not in REASONS:
        raise ValueError("Pick a reason to order from the supplier.")
    note = (note or "").strip()
    if code == "OTHER" and len(note) < 4:
        raise ValueError("Write the reason (at least a few words).")
    ensure_schema()
    stores = info["stores"]
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            "INSERT INTO dbo.SisterStockOverride (TenantId, StoreName, OrderId, ProductCode, ProductName, SupplierCode, "
            "SupplierName, OrderPacks, SaleUnit, ReasonCode, ReasonNote, SisterStores, SisterUnits, SisterValue, CreatedBy) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            info["tenant_id"], store_name, info["order_id"], info["product_code"], info["product_name"],
            supplier_code, supplier_name, info["order_packs"], info["sale_unit"], code, note[:300] or None,
            ", ".join(f"{s['store_code']}:{s['free_units']:g}" for s in stores)[:400],
            sum(float(s["free_units"]) for s in stores), sum(float(s["value"]) for s in stores), actor,
        )
        conn.commit()


def transfer_line(store_name, product_code, tenant_id=None, actor=None, info=None):
    """Move what the sister stores can spare of one open line to transfer
    requests (largest non-moving holding first). Returns the transfers made."""
    info = info or check_line(store_name, product_code, None, tenant_id)
    if not info:
        return []
    from modules.procurement import nonmoving_network
    made = []
    for s in info["stores"]:
        giver = nonmoving_network.free_for(info["tenant_id"], info["store_id"], product_code, s["store_id"],
                                           COVER_DAYS, GUARD_DAYS)
        if not giver or not gives(giver, info["sale_unit"]):
            continue
        try:
            made.append(store_transfer.create_transfer(
                store_name, product_code, giver, None, info["tenant_id"], info["store_id"],
                f"Sister stock control: no sale {giver.get('days_since_sale') or 'ever'} days at {giver.get('store_code')}",
                actor or ACTOR))
        except ValueError:
            break  # line covered / nothing left
    return made


def blocked_codes(store_name, product_codes, tenant_id=None):
    """The product codes (ints) of open lines a sister store can cover --
    left out of bulk supplier assigns."""
    if not block_assign_on() or not product_codes or service.is_warehouse_store(store_name):
        return set()
    tid, sid, wh = _ids(store_name, tenant_id)
    if not sid:
        return set()
    codes = [int(c) for c in product_codes]
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        sale_units = {}
        for i in range(0, len(codes), 800):
            part = codes[i:i + 800]
            for code, su in cur.execute(
                "SELECT ProductCode, SaleUnit FROM OrderManagement WHERE StoreName = ? AND Status = 0 AND OrderQty > 0 "
                f"AND ProductCode IN ({','.join('?' for _ in part)})", store_name, *part,
            ).fetchall():
                sale_units[str(int(code))] = float(su or 0) or 1.0
    if not sale_units:
        return set()
    return {int(c) for c in _givers(tid, sid, wh, [int(c) for c in sale_units], sale_units)}


def apply_to_order(store_name, tenant_id=None):
    """Turn every open line a sister store can cover into transfer requests."""
    if not ENABLED or service.is_warehouse_store(store_name):
        return {"lines": 0, "transfers": 0, "packs": 0}
    tid, sid, wh = _ids(store_name, tenant_id)
    if not sid:
        return {"lines": 0, "transfers": 0, "packs": 0}
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT ProductCode, SaleUnit FROM OrderManagement WHERE StoreName = ? AND Status = 0 AND OrderQty > 0",
            store_name,
        ).fetchall()
    sale_units = {str(int(r[0])): float(r[1] or 0) or 1.0 for r in rows}
    if not sale_units:
        return {"lines": 0, "transfers": 0, "packs": 0}
    givers = _givers(tid, sid, wh, [int(c) for c in sale_units], sale_units)
    transfers = packs = lines = 0
    for code, stores in givers.items():
        made = []
        for giver in stores:
            try:
                made.append(store_transfer.create_transfer(
                    store_name, int(code), giver, None, tid, sid,
                    f"Sister stock control: no sale {giver.get('days_since_sale') or 'ever'} days at {giver.get('store_code')}",
                    ACTOR))
            except (ValueError, LookupError):
                break
        if made:
            lines += 1
            transfers += len(made)
            packs += sum(m["packs"] for m in made)
    return {"lines": lines, "transfers": transfers, "packs": packs}


# ---- one pass per order (dbo.SisterStockRun) ------------------------------
# The pass runs after an order is generated on an HO with this code, and once
# per order when MediQ opens it (orders made on another HO, or before this
# release). The screen reads the run to show what was moved.

RUN_STALE_MINUTES = 15
_running = set()
_running_lock = threading.Lock()


def _current_order_id(cur, store_name):
    row = cur.execute("SELECT MAX(OrderId) FROM OrderManagement WHERE StoreName = ?", store_name).fetchone()
    return int(row[0]) if row and row[0] is not None else None


def _run_row(r):
    if not r:
        return None
    return {"run_id": int(r.RunId), "order_id": int(r.OrderId) if r.OrderId is not None else None,
            "status": r.Status, "lines": r.Lines, "transfers": r.Transfers, "packs": r.Packs,
            "started_at": r.StartedAt.isoformat() if r.StartedAt else None,
            "finished_at": r.FinishedAt.isoformat() if r.FinishedAt else None,
            "started_by": r.StartedBy, "error": r.Error, "auto": r.StartedBy == ACTOR}


def get_run(store_name):
    """The latest pass on the store's current order (None = never checked)."""
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        order_id = _current_order_id(cur, store_name)
        r = cur.execute("SELECT TOP 1 * FROM dbo.SisterStockRun WHERE StoreName = ? AND OrderId = ? ORDER BY RunId DESC",
                        store_name, order_id).fetchone() if order_id is not None else None
    out = _run_row(r) or {"status": None, "order_id": order_id}
    out["enabled"] = auto_transfer_on() and not service.is_warehouse_store(store_name)
    out["guard_days"], out["min_value"] = GUARD_DAYS, MIN_VALUE
    return out


def start_run(store_name, actor=None, once=True, tenant_id=None):
    """Start the pass on the current order in the background. once: skip
    when this order was already checked (or is being checked)."""
    if not auto_transfer_on() or service.is_warehouse_store(store_name):
        return get_run(store_name)
    ensure_schema()
    tenant_id = tenant_id or database.active_tenant()
    with _running_lock:
        if store_name in _running:
            return get_run(store_name)
        with database.get_central_connection() as conn:
            cur = conn.cursor()
            order_id = _current_order_id(cur, store_name)
            if order_id is None:
                return get_run(store_name)
            if once and cur.execute(
                "SELECT TOP 1 1 FROM dbo.SisterStockRun WHERE StoreName = ? AND OrderId = ? "
                "AND (Status = 'DONE' OR (Status = 'RUNNING' AND StartedAt > DATEADD(minute, ?, SYSUTCDATETIME())))",
                store_name, order_id, -RUN_STALE_MINUTES,
            ).fetchone():
                return get_run(store_name)
            run_id = int(cur.execute(
                "INSERT INTO dbo.SisterStockRun (StoreName, OrderId, Status, StartedBy) OUTPUT INSERTED.RunId "
                "VALUES (?, ?, 'RUNNING', ?)", store_name, order_id, actor or ACTOR,
            ).fetchone()[0])
            conn.commit()
        _running.add(store_name)

    def run():
        token = database.set_active_tenant(tenant_id)
        try:
            res = apply_to_order(store_name, tenant_id)
            logger.info("[SISTER_STOCK] %s order %s: %s", store_name, order_id, res)
            with database.get_central_connection() as conn:
                conn.cursor().execute(
                    "UPDATE dbo.SisterStockRun SET Status = 'DONE', Lines = ?, Transfers = ?, Packs = ?, "
                    "FinishedAt = SYSUTCDATETIME() WHERE RunId = ?", res["lines"], res["transfers"], res["packs"], run_id)
                conn.commit()
            if res["lines"]:
                try:
                    service._push_to_mirrors(store_name)
                except Exception:  # noqa: BLE001
                    logger.exception("[SISTER_STOCK] mirror push failed for %s", store_name)
        except Exception as exc:  # noqa: BLE001 - must never break the order run
            logger.exception("[SISTER_STOCK] transfer pass failed for %s", store_name)
            try:
                with database.get_central_connection() as conn:
                    conn.cursor().execute(
                        "UPDATE dbo.SisterStockRun SET Status = 'FAILED', Error = ?, FinishedAt = SYSUTCDATETIME() "
                        "WHERE RunId = ?", str(exc)[:400], run_id)
                    conn.commit()
            except Exception:  # noqa: BLE001
                logger.exception("[SISTER_STOCK] could not record the failed run")
        finally:
            with _running_lock:
                _running.discard(store_name)
            database.reset_active_tenant(token)

    threading.Thread(target=run, name=f"sister-stock-{store_name}", daemon=True).start()
    return get_run(store_name)


def after_order_generated(store_name):
    """Hook for order_process after a new order is committed: the pass runs
    in the background (about a minute for a 1,300-line order); never raises."""
    try:
        if not auto_transfer_on() or service.is_warehouse_store(store_name):
            return
        start_run(store_name, ACTOR, once=False)
    except Exception:  # noqa: BLE001 - must never break the order run
        logger.exception("[SISTER_STOCK] could not start the pass for %s", store_name)


def list_overrides(store_name=None, days=30, limit=1000):
    ensure_schema()
    where, args = ["CreatedAt >= DATEADD(day, ?, SYSUTCDATETIME())"], [-abs(int(days))]
    if store_name:
        where.append("StoreName = ?")
        args.append(store_name)
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            f"SELECT TOP ({int(limit)}) * FROM dbo.SisterStockOverride WHERE {' AND '.join(where)} ORDER BY CreatedAt DESC",
            *args,
        ).fetchall()
    return [{
        "override_id": r.OverrideId, "store_name": r.StoreName, "order_id": r.OrderId,
        "product_code": r.ProductCode, "product_name": r.ProductName,
        "supplier_code": r.SupplierCode, "supplier_name": r.SupplierName,
        "order_packs": r.OrderPacks, "sale_unit": r.SaleUnit,
        "reason_code": r.ReasonCode, "reason": REASONS.get(r.ReasonCode, r.ReasonCode), "note": r.ReasonNote,
        "sister_stores": r.SisterStores, "sister_units": r.SisterUnits, "sister_value": r.SisterValue,
        "created_at": r.CreatedAt.isoformat() if r.CreatedAt else None, "created_by": r.CreatedBy,
    } for r in rows]


def summary(days=30):
    """Per store: transfers made by the control / by PMs and the overrides."""
    ensure_schema()
    store_transfer.ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        tr = cur.execute(
            "SELECT ToStoreName, Kind, Status, COUNT(*), SUM(Units) FROM ("
            "  SELECT ToStoreName, CASE WHEN CreatedBy = ? THEN 'AUTO' ELSE 'PM' END AS Kind, Status, Units "
            "  FROM dbo.StoreTransferRequest WHERE CreatedAt >= DATEADD(day, ?, SYSUTCDATETIME())) t "
            "GROUP BY ToStoreName, Kind, Status",
            ACTOR, -abs(int(days)),
        ).fetchall()
        ov = cur.execute(
            "SELECT StoreName, ReasonCode, COUNT(*), SUM(SisterValue) FROM dbo.SisterStockOverride "
            "WHERE CreatedAt >= DATEADD(day, ?, SYSUTCDATETIME()) GROUP BY StoreName, ReasonCode",
            -abs(int(days)),
        ).fetchall()
    stores = {}
    for store, kind, status, n, units in tr:
        s = stores.setdefault(store, {"store_name": store, "auto": {}, "pm": {}, "overrides": 0, "override_value": 0.0, "reasons": {}})
        s["auto" if kind == "AUTO" else "pm"][status] = {"count": int(n), "units": float(units or 0)}
    for store, reason, n, value in ov:
        s = stores.setdefault(store, {"store_name": store, "auto": {}, "pm": {}, "overrides": 0, "override_value": 0.0, "reasons": {}})
        s["overrides"] += int(n)
        s["override_value"] += float(value or 0)
        s["reasons"][REASONS.get(reason, reason)] = int(n)
    return {"days": int(days), "guard_days": GUARD_DAYS, "min_value": MIN_VALUE, "stores": sorted(stores.values(), key=lambda s: s["store_name"])}
