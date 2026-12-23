"""Portal carts + automatic order submit (owner 2026-12-23).

"In Procurement Qty Check add an option to check in the web portal; if the PM
needs to place the order, do it live; at 10 products submit the order by
itself" -- then: "10 or 10+ is a custom number: a supplier-wise setting for
auto submit, and a cutoff time: before the cutoff place the order with
whatever is already in the cart". After an order goes through, its lines are
assigned to that supplier in our order (owner's choice).

  * The PM adds a product from the Check in portal dialog (portal_live_check
    gives the portal row) -> dbo.PortalOrderLine, Status CART, one cart per
    store + portal (the order goes in with that store's own portal login).
  * Submit (portal_orderers.place_order) when, for a portal whose supplier has
    AutoSubmit on: the cart reaches SubmitAtLines (default 10), or the clock is
    within PORTAL_ORDER_CUTOFF_LEAD minutes (default 15) before its CutoffTime
    and the cart is not empty. The PM can also press Submit now.
  * Sent lines -> Status SENT, and each is assigned in OrderManagement to its
    supplier with the qty sent (status 0 lines only; an already assigned line
    is left as it is and noted). dbo.PortalOrderSubmit logs every attempt.

SAFETY: the portal is really contacted only when PORTAL_ORDER_SUBMIT=1 on this
HO. Until then a submit is a DRY RUN: it signs in, prepares the order and logs
it, nothing is sent, and the lines stay in the cart. (The portal order steps
were built from the portals' pages and were never run -- owner: "build now,
test later with real data".) The minute check runs when PORTAL_ORDER_ENABLED=1.
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import threading
import time

from modules.legacy_order import (database, morning_order, portal_orderers, portal_stock_engine as engine, repository,
                                  supplier_portal)

logger = logging.getLogger(__name__)

DEFAULT_LINES = 10
_locks = {}
_locks_guard = threading.Lock()
_started = False
_start_lock = threading.Lock()

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.PortalOrderSetting', 'U') IS NULL
    CREATE TABLE dbo.PortalOrderSetting (
        SupplierCode NVARCHAR(50) NOT NULL PRIMARY KEY,
        AutoSubmit BIT NOT NULL DEFAULT 0,
        SubmitAtLines INT NOT NULL DEFAULT 10,
        CutoffTime VARCHAR(5) NULL,             -- HH:MM, NULL = no cutoff
        UpdatedBy NVARCHAR(100) NULL,
        UpdatedAt DATETIME2(0) NULL
    );
IF OBJECT_ID('dbo.PortalOrderSubmit', 'U') IS NULL
    CREATE TABLE dbo.PortalOrderSubmit (
        Id INT IDENTITY(1,1) PRIMARY KEY,
        StoreName NVARCHAR(50) NOT NULL,
        PortalHost NVARCHAR(200) NOT NULL,
        SupplierCode NVARCHAR(50) NULL,
        Reason VARCHAR(16) NOT NULL,            -- THRESHOLD / CUTOFF / MANUAL
        Lines INT NOT NULL,
        StartedAt DATETIME2(0) NOT NULL,
        FinishedAt DATETIME2(0) NULL,
        Status VARCHAR(12) NOT NULL,            -- RUNNING / SENT / DRYRUN / FAILED
        OrderNo NVARCHAR(50) NULL,
        Message NVARCHAR(1000) NULL,
        Steps NVARCHAR(MAX) NULL,
        RunBy NVARCHAR(100) NULL
    );
IF OBJECT_ID('dbo.PortalOrderLine', 'U') IS NULL
    CREATE TABLE dbo.PortalOrderLine (
        Id INT IDENTITY(1,1) PRIMARY KEY,
        StoreName NVARCHAR(50) NOT NULL,
        PortalHost NVARCHAR(200) NOT NULL,
        PortalSupplierCode NVARCHAR(50) NOT NULL,   -- the portal's own supplier (settings, login)
        SupplierCode NVARCHAR(50) NOT NULL,         -- the firm the line is assigned to (Barathi on Saradha's site)
        SupplierName NVARCHAR(200) NULL,
        ProductCode BIGINT NOT NULL,
        ProductName NVARCHAR(200) NULL,
        PortalCode NVARCHAR(100) NULL,
        PortalName NVARCHAR(200) NOT NULL,
        PortalRaw NVARCHAR(300) NULL,
        Packing NVARCHAR(50) NULL,
        Qty INT NOT NULL,
        Rate DECIMAL(12, 2) NULL,
        Mrp DECIMAL(12, 2) NULL,
        PortalStock FLOAT NULL,
        Extra NVARCHAR(MAX) NULL,
        Status VARCHAR(12) NOT NULL,                -- CART / SENT / REMOVED
        AddedBy NVARCHAR(100) NULL,
        AddedAt DATETIME2(0) NOT NULL,
        SubmitId INT NULL,
        SentAt DATETIME2(0) NULL,
        Message NVARCHAR(500) NULL
    );
"""


def submit_enabled():
    return os.getenv("PORTAL_ORDER_SUBMIT", "").strip().lower() in ("1", "true", "yes")


def _loop_enabled():
    return os.getenv("PORTAL_ORDER_ENABLED", "").strip().lower() in ("1", "true", "yes")


def _lead_minutes():
    try:
        return max(1, int(os.getenv("PORTAL_ORDER_CUTOFF_LEAD", "") or 15))
    except ValueError:
        return 15


def ensure_schema():
    with database.get_central_connection() as conn:
        conn.cursor().execute(_SCHEMA_SQL)
        conn.commit()


# ---- settings ------------------------------------------------------------------

def _clean_cutoff(value):
    v = (value or "").strip()
    if not v:
        return None
    try:
        return datetime.datetime.strptime(v, "%H:%M").strftime("%H:%M")
    except ValueError as exc:
        raise ValueError("Cutoff time must be HH:MM, e.g. 11:30.") from exc


def settings():
    """{supplier_code: {auto_submit, submit_at_lines, cutoff_time, updated_by, updated_at}}"""
    ensure_schema()
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT SupplierCode, AutoSubmit, SubmitAtLines, CutoffTime, UpdatedBy, UpdatedAt FROM dbo.PortalOrderSetting").fetchall()
    return {r[0].strip(): {"auto_submit": bool(r[1]), "submit_at_lines": int(r[2] or DEFAULT_LINES), "cutoff_time": r[3],
                           "updated_by": r[4], "updated_at": r[5]} for r in rows}


def _setting(code):
    return settings().get(code) or {"auto_submit": False, "submit_at_lines": DEFAULT_LINES, "cutoff_time": None}


def save_setting(supplier_code, auto_submit, submit_at_lines, cutoff_time, actor=None):
    code = (supplier_code or "").strip()
    if not code:
        raise ValueError("Pick a supplier.")
    lines = int(submit_at_lines or DEFAULT_LINES)
    if not 1 <= lines <= 200:
        raise ValueError("Submit at must be between 1 and 200 products.")
    cutoff = _clean_cutoff(cutoff_time)
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE dbo.PortalOrderSetting SET AutoSubmit = ?, SubmitAtLines = ?, CutoffTime = ?, UpdatedBy = ?, "
                    "UpdatedAt = SYSDATETIME() WHERE SupplierCode = ?", 1 if auto_submit else 0, lines, cutoff, actor, code)
        if cur.rowcount == 0:
            cur.execute("INSERT INTO dbo.PortalOrderSetting (SupplierCode, AutoSubmit, SubmitAtLines, CutoffTime, UpdatedBy, UpdatedAt) "
                        "VALUES (?, ?, ?, ?, ?, SYSDATETIME())", code, 1 if auto_submit else 0, lines, cutoff, actor)
        conn.commit()
    return _setting(code)


# ---- cart ------------------------------------------------------------------------

_LINE_COLS = ("Id, StoreName, PortalHost, PortalSupplierCode, SupplierCode, SupplierName, ProductCode, ProductName, "
              "PortalCode, PortalName, PortalRaw, Packing, Qty, Rate, Mrp, PortalStock, Extra, Status, AddedBy, AddedAt, "
              "SubmitId, SentAt, Message")


def _line(r):
    keys = [k.strip() for k in _LINE_COLS.split(",")]
    d = dict(zip(keys, r))
    out = {
        "id": d["Id"], "store_name": d["StoreName"], "host": d["PortalHost"], "portal_supplier_code": d["PortalSupplierCode"],
        "supplier_code": d["SupplierCode"], "supplier_name": d["SupplierName"], "product_code": int(d["ProductCode"]),
        "product_name": d["ProductName"], "portal_code": d["PortalCode"], "portal_name": d["PortalName"], "raw": d["PortalRaw"],
        "packing": d["Packing"], "qty": int(d["Qty"]), "rate": float(d["Rate"]) if d["Rate"] is not None else None,
        "mrp": float(d["Mrp"]) if d["Mrp"] is not None else None, "portal_stock": d["PortalStock"], "status": d["Status"],
        "added_by": d["AddedBy"], "added_at": d["AddedAt"], "submit_id": d["SubmitId"], "sent_at": d["SentAt"], "message": d["Message"],
    }
    try:
        out["extra"] = json.loads(d["Extra"]) if d["Extra"] else {}
    except ValueError:
        out["extra"] = {}
    return out


def _portal(host):
    p = next((p for p in engine.portals() if p["host"] == host), None)
    if not p:
        raise ValueError("That portal is not saved for this store's suppliers.")
    if p["family"] not in portal_orderers.ORDERERS:
        raise ValueError("This portal cannot take orders from the HO - order it in the browser.")
    return p


def add_line(store_name, payload, actor=None):
    """payload: product_code, product_name, host, supplier_code, supplier_name,
    qty, ref {code, name, raw, packing, ptr, mrp, stock, extra}. Returns the
    store's cart for that portal (and starts a submit when it is due)."""
    ensure_schema()
    host = (payload.get("host") or "").strip()
    p = _portal(host)
    ref = payload.get("ref") or {}
    qty = int(payload.get("qty") or 0)
    if qty <= 0:
        raise ValueError("Enter a quantity.")
    if not ref.get("name"):
        raise ValueError("Pick the portal product to order.")
    stock = ref.get("stock")
    if stock is not None and float(stock) <= 0:
        raise ValueError("The portal shows no stock for this product.")
    if supplier_portal.get_login(store_name, p["code"]) is None:
        raise ValueError(f"No portal login is saved for {store_name} at this supplier.")
    code = int(payload["product_code"])
    sup = (payload.get("supplier_code") or p["code"]).strip()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.PortalOrderLine SET Qty = ?, PortalCode = ?, PortalName = ?, PortalRaw = ?, Packing = ?, Rate = ?, Mrp = ?, "
            "PortalStock = ?, Extra = ?, SupplierCode = ?, SupplierName = ?, AddedBy = ?, AddedAt = SYSDATETIME() "
            "WHERE StoreName = ? AND PortalHost = ? AND ProductCode = ? AND Status = 'CART'",
            qty, ref.get("code"), ref["name"][:200], (ref.get("raw") or "")[:300], (ref.get("packing") or "")[:50], ref.get("ptr"),
            ref.get("mrp"), stock, json.dumps(ref.get("extra") or {}), sup, (payload.get("supplier_name") or "")[:200], actor,
            store_name, host, code)
        if cur.rowcount == 0:
            cur.execute(
                "INSERT INTO dbo.PortalOrderLine (StoreName, PortalHost, PortalSupplierCode, SupplierCode, SupplierName, ProductCode, "
                "ProductName, PortalCode, PortalName, PortalRaw, Packing, Qty, Rate, Mrp, PortalStock, Extra, Status, AddedBy, AddedAt) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'CART', ?, SYSDATETIME())",
                store_name, host, p["code"], sup, (payload.get("supplier_name") or "")[:200], code,
                (payload.get("product_name") or "")[:200], ref.get("code"), ref["name"][:200], (ref.get("raw") or "")[:300],
                (ref.get("packing") or "")[:50], qty, ref.get("ptr"), ref.get("mrp"), stock, json.dumps(ref.get("extra") or {}), actor)
        conn.commit()
    _maybe_submit_async(store_name, host, actor)
    return cart(store_name, host)


def remove_line(store_name, line_id, actor=None):
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE dbo.PortalOrderLine SET Status = 'REMOVED', Message = ? WHERE Id = ? AND StoreName = ? AND Status = 'CART'",
                    f"removed by {actor or 'PM'}", line_id, store_name)
        conn.commit()
        if cur.rowcount == 0:
            raise LookupError("That cart line is not open.")


def set_qty(store_name, line_id, qty):
    if int(qty) <= 0:
        raise ValueError("Enter a quantity.")
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute("UPDATE dbo.PortalOrderLine SET Qty = ? WHERE Id = ? AND StoreName = ? AND Status = 'CART'", int(qty), line_id, store_name)
        conn.commit()
        if cur.rowcount == 0:
            raise LookupError("That cart line is not open.")


def cart(store_name, host=None, sent_days=1):
    """The store's portal carts: one entry per portal with its lines, setting,
    today's sent lines and the last submit."""
    ensure_schema()
    args = [store_name, sent_days]
    flt = ""
    if host:
        flt = " AND PortalHost = ?"
        args.append(host)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        rows = cur.execute(
            f"SELECT {_LINE_COLS} FROM dbo.PortalOrderLine WHERE StoreName = ? "
            f"AND (Status = 'CART' OR (Status = 'SENT' AND SentAt >= DATEADD(day, -?, CAST(SYSDATETIME() AS DATE)))){flt} "
            f"ORDER BY AddedAt", *args).fetchall()
        subs = cur.execute(
            "SELECT Id, PortalHost, Reason, Lines, StartedAt, FinishedAt, Status, OrderNo, Message FROM dbo.PortalOrderSubmit "
            "WHERE StoreName = ? AND StartedAt >= DATEADD(day, -7, SYSDATETIME()) ORDER BY Id DESC", store_name).fetchall()
    sets = settings()
    portals = {p["host"]: p for p in engine.portals()}
    out = {}
    for r in rows:
        ln = _line(r)
        c = out.setdefault(ln["host"], {"host": ln["host"], "supplier_code": ln["portal_supplier_code"],
                                        "supplier_name": (portals.get(ln["host"]) or {}).get("name"), "cart": [], "sent": []})
        (c["cart"] if ln["status"] == "CART" else c["sent"]).append(ln)
    for h, c in out.items():
        c["setting"] = sets.get(c["supplier_code"]) or {"auto_submit": False, "submit_at_lines": DEFAULT_LINES, "cutoff_time": None}
        last = next((s for s in subs if s[1] == h), None)
        c["last_submit"] = dict(zip(["id", "host", "reason", "lines", "started_at", "finished_at", "status", "order_no", "message"],
                                    last)) if last else None
    return {"submit_enabled": submit_enabled(), "carts": list(out.values())}


# ---- submit -----------------------------------------------------------------------

def _lock(key):
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


def _assign(store_name, line, actor):
    """Assign the sent line to its supplier in our order (status 0 only)."""
    with database.get_central_connection() as conn:
        row = conn.cursor().execute(
            "SELECT Status FROM dbo.OrderManagement WHERE ProductCode = ? AND StoreName = ?", line["product_code"], store_name).fetchone()
    if not row:
        return "not in today's order"
    if str(row[0]).strip() != "0":
        return "already assigned - left as it is"
    repository.update_order_qty(store_name, line["product_code"], line["qty"], actor)
    repository.assign_supplier(store_name, line["product_code"], line["supplier_code"], line["supplier_name"] or line["supplier_code"], actor)
    return "assigned"


def submit(store_name, host, reason="MANUAL", actor=None):
    """Send the store's cart for this portal now. Returns the submit record."""
    ensure_schema()
    p = _portal(host)
    key = (database.active_database_name(), store_name, host)
    lk = _lock(key)
    if not lk.acquire(blocking=False):
        return {"status": "BUSY", "message": "This cart is being sent already."}
    try:
        lines = cart(store_name, host)["carts"]
        lines = lines[0]["cart"] if lines else []
        if not lines:
            return {"status": "EMPTY", "message": "The cart is empty."}
        login = supplier_portal.get_login(store_name, p["code"])
        if not login or not login.get("password"):
            raise ValueError(f"No portal login with a password is saved for {store_name} at {p['name']}.")
        dry = not submit_enabled()
        with database.get_central_connection() as conn:
            cur = conn.cursor()
            sid = cur.execute(
                "INSERT INTO dbo.PortalOrderSubmit (StoreName, PortalHost, SupplierCode, Reason, Lines, StartedAt, Status, RunBy) "
                "OUTPUT INSERTED.Id VALUES (?, ?, ?, ?, ?, SYSDATETIME(), 'RUNNING', ?)",
                store_name, host, p["code"], reason, len(lines), actor).fetchone()[0]
            conn.commit()
        order_lines = [{"code": ln["portal_code"], "name": ln["portal_name"], "raw": ln["raw"], "packing": ln["packing"],
                        "qty": ln["qty"], "ptr": ln["rate"], "mrp": ln["mrp"], "stock": ln["portal_stock"], "extra": ln["extra"]}
                       for ln in lines]
        status, order_no, message, steps = "FAILED", None, "", []
        try:
            res = portal_orderers.place_order(p["family"], login["url"], login["username"], login["password"], order_lines, dry_run=dry)
            steps = res.get("steps") or []
            order_no = res.get("order_no")
            if dry:
                status, message = "DRYRUN", ("Prepared, NOT sent: ordering on supplier portals is switched off on this HO "
                                             "(PORTAL_ORDER_SUBMIT). The lines stay in the cart.")
            else:
                status, message = "SENT", res.get("message") or "Sent."
        except Exception as exc:   # noqa: BLE001 -- recorded for the PM, lines stay in the cart
            message = str(exc)[:900]
            logger.warning("[PORTAL_ORDER] %s %s submit failed: %s", store_name, host, exc)
        notes = []
        if status == "SENT":
            with database.get_central_connection() as conn:
                cur = conn.cursor()
                for ln in lines:
                    cur.execute("UPDATE dbo.PortalOrderLine SET Status = 'SENT', SubmitId = ?, SentAt = SYSDATETIME() WHERE Id = ?",
                                sid, ln["id"])
                conn.commit()
            for ln in lines:
                try:
                    note = _assign(store_name, ln, actor or "portal-order")
                except Exception as exc:  # noqa: BLE001
                    note = f"assign failed: {exc}"
                notes.append(f"{ln['product_name'] or ln['product_code']}: {note}")
        with database.get_central_connection() as conn:
            conn.cursor().execute(
                "UPDATE dbo.PortalOrderSubmit SET FinishedAt = SYSDATETIME(), Status = ?, OrderNo = ?, Message = ?, Steps = ? WHERE Id = ?",
                status, order_no, message[:1000], json.dumps(steps + notes)[:100000], sid)
            conn.commit()
        logger.info("[PORTAL_ORDER] %s %s %s (%s, %d lines) %s", store_name, host, status, reason, len(lines), message[:120])
        return {"id": sid, "status": status, "order_no": order_no, "message": message, "lines": len(lines), "notes": notes}
    finally:
        lk.release()


def _due(c, now=None):
    """'THRESHOLD' / 'CUTOFF' when this cart must be sent now, else None."""
    s = c["setting"]
    if not s.get("auto_submit") or not c["cart"]:
        return None
    if len(c["cart"]) >= int(s.get("submit_at_lines") or DEFAULT_LINES):
        return "THRESHOLD"
    if s.get("cutoff_time"):
        now = now or datetime.datetime.now()
        hh, mm = (int(x) for x in s["cutoff_time"].split(":"))
        cut = now.replace(hour=hh, minute=mm, second=0, microsecond=0)
        if cut - datetime.timedelta(minutes=_lead_minutes()) <= now <= cut:
            return "CUTOFF"
    return None


def _maybe_submit_async(store_name, host, actor):
    """Right after a line is added: send in the background when the cart is due."""
    c = cart(store_name, host)["carts"]
    if not c or not _due(c[0]):
        return
    tenant = database.active_tenant()
    reason = _due(c[0])

    def run():
        token = database.set_active_tenant(tenant)
        try:
            submit(store_name, host, reason, actor)
        except Exception:
            logger.exception("[PORTAL_ORDER] submit after add failed")
        finally:
            database.reset_active_tenant(token)

    threading.Thread(target=run, name="portal-order-submit", daemon=True).start()


def tick():
    """Every minute: send every auto-submit cart that reached its line count or
    its cutoff time (all tenants this HO serves)."""
    for t in morning_order.tenants():
        with morning_order._in_tenant(t["tenant_id"]):
            try:
                ensure_schema()
                with database.get_central_connection() as conn:
                    stores = [r[0] for r in conn.cursor().execute(
                        "SELECT DISTINCT StoreName FROM dbo.PortalOrderLine WHERE Status = 'CART'").fetchall()]
                for st in stores:
                    for c in cart(st)["carts"]:
                        reason = _due(c)
                        last = c.get("last_submit") or {}
                        recent = last.get("started_at") and (datetime.datetime.now() - last["started_at"]).total_seconds() < 600
                        if reason and not (recent and last.get("status") in ("DRYRUN", "FAILED", "RUNNING")):
                            submit(st, c["host"], reason, "auto")   # a dry run / failure is retried after 10 min
            except Exception:
                logger.exception("[PORTAL_ORDER] check failed for %s", t.get("database"))


def _loop():
    time.sleep(120)
    while True:
        try:
            tick()
        except Exception:
            logger.exception("[PORTAL_ORDER] loop failed")
        time.sleep(60)


def start_background_loop():
    global _started
    if not _loop_enabled():
        return False
    with _start_lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="portal-order", daemon=True).start()
    print(f"[PORTAL_ORDER] portal cart check started (submit {'ON' if submit_enabled() else 'OFF - dry run'})")
    return True
