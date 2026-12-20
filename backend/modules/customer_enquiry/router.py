"""Customer Enquiry -- a store takes a customer's request for products the
store does not have (loose qty each), checks where it can come from, and
WhatsApps the customer once it is received.

Data lives in NEXORA_PLATFORM (dbo.customer_enquiry / customer_enquiry_item).
Rules (owner 2026-11-27):
  * cross-store stock is checked INSIDE the tenant only, never across tenants;
  * any user may raise an enquiry, including a product that is not in the
    product list (is_new_product);
  * only a purchase manager (or admin) assigns a supplier to a line;
  * the same day, in ANY store of the tenant, a matching customer name /
    mobile / product raises a duplicate warning the user must confirm;
  * the customer's open enquiries / orders at the tenant's OTHER stores (same
    mobile, last 30 days) raise the same warning (owner 2026-12-20: cross-check
    whether the customer already gave the order at another store); the new
    enquiry form lists them as soon as the mobile is typed (/other-stores);
  * admins see the entire report.
"""
from __future__ import annotations

import logging
import re
import threading

from fastapi import APIRouter, Depends, HTTPException

from config.database import get_connection
from dependencies.auth import get_current_user
from dependencies.store_scope import assert_tenant_access, has_unrestricted_scope, is_super_admin

from . import customers, order_link

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/api/customer-enquiry", tags=["Customer Enquiry"])

ITEM_STATUSES = ("PENDING", "AVAILABLE", "QUEUED", "ORDERED", "RECEIVED", "CANCELLED")
ENQUIRY_STATUSES = ("OPEN", "RECEIVED", "NOTIFIED", "CLOSED", "CANCELLED")

_SCHEMA = """
IF OBJECT_ID('dbo.customer_enquiry', 'U') IS NULL
    CREATE TABLE dbo.customer_enquiry (
        enquiry_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
        enquiry_no INT IDENTITY(1001, 1) NOT NULL,
        tenant_id UNIQUEIDENTIFIER NOT NULL,
        store_id UNIQUEIDENTIFIER NULL,
        store_name NVARCHAR(200) NULL,
        customer_name NVARCHAR(200) NOT NULL,
        mobile VARCHAR(20) NOT NULL,
        advance_amount DECIMAL(12, 2) NOT NULL DEFAULT 0,
        advance_note NVARCHAR(200) NULL,
        status VARCHAR(12) NOT NULL DEFAULT 'OPEN',
        notes NVARCHAR(500) NULL,
        created_by NVARCHAR(128) NULL,
        created_at DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        notified_at DATETIME2(0) NULL,
        notify_result NVARCHAR(300) NULL
    );
IF OBJECT_ID('dbo.customer_enquiry_item', 'U') IS NULL
    CREATE TABLE dbo.customer_enquiry_item (
        item_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
        enquiry_id UNIQUEIDENTIFIER NOT NULL,
        product_code VARCHAR(50) NULL,
        product_name NVARCHAR(300) NOT NULL,
        is_new_product BIT NOT NULL DEFAULT 0,
        loose_qty DECIMAL(12, 2) NOT NULL DEFAULT 0,
        status VARCHAR(12) NOT NULL DEFAULT 'PENDING',
        supplier_code VARCHAR(50) NULL,
        supplier_name NVARCHAR(200) NULL,
        assign_note NVARCHAR(300) NULL,
        assigned_by NVARCHAR(128) NULL,
        assigned_at DATETIME2(0) NULL,
        received_at DATETIME2(0) NULL
    );
IF OBJECT_ID('dbo.customer_enquiry_message', 'U') IS NULL
    CREATE TABLE dbo.customer_enquiry_message (
        msg_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
        tenant_id UNIQUEIDENTIFIER NOT NULL,
        enquiry_id UNIQUEIDENTIFIER NULL,
        mobile VARCHAR(20) NOT NULL,
        kind VARCHAR(12) NOT NULL DEFAULT 'RECEIVED',
        body NVARCHAR(2000) NOT NULL,
        status VARCHAR(10) NOT NULL,
        detail NVARCHAR(300) NULL,
        sent_by NVARCHAR(128) NULL,
        sent_at DATETIME2(0) NOT NULL DEFAULT SYSDATETIME()
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_customer_enquiry_message_mobile')
    CREATE INDEX IX_customer_enquiry_message_mobile ON dbo.customer_enquiry_message (tenant_id, mobile, sent_at);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_customer_enquiry_tenant_date')
    CREATE INDEX IX_customer_enquiry_tenant_date ON dbo.customer_enquiry (tenant_id, created_at);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_customer_enquiry_item_enquiry')
    CREATE INDEX IX_customer_enquiry_item_enquiry ON dbo.customer_enquiry_item (enquiry_id);
"""
_schema_ready = False
_schema_lock = threading.Lock()


def _db():
    global _schema_ready
    conn = get_connection()
    if not _schema_ready:
        with _schema_lock:
            if not _schema_ready:
                cur = conn.cursor()
                cur.execute(_SCHEMA)
                customers.ensure_schema(cur)
                cur.execute(order_link.ITEM_COLUMNS)
                conn.commit()
                customers.ensure_customer_sync(conn)
                _schema_ready = True
    return conn


def _rows(cur):
    cols = [c[0] for c in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _role_names(user):
    return [str(r or "").strip().lower() for r in (user.get("role_names") or [])]


def is_admin(user):
    return is_super_admin(user) or has_unrestricted_scope(user) or any("admin" in n for n in _role_names(user))


def is_purchase_manager(user):
    return is_admin(user) or any("purchase" in n for n in _role_names(user))


def _actor(user):
    return str(user.get("username") or user.get("sub") or "")


def clean_mobile(value):
    return customers.clean_mobile(value)


def _num(value, default=0.0):
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _iso(row):
    for key, value in list(row.items()):
        if hasattr(value, "isoformat"):
            row[key] = value.isoformat()
        elif key.endswith("_id") and value is not None:
            row[key] = str(value)
        elif hasattr(value, "as_tuple"):
            row[key] = float(value)
    return row


def _load(cur, enquiry_ids):
    """Headers + items for the given enquiry ids, newest first."""
    if not enquiry_ids:
        return []
    marks = ",".join(["TRY_CAST(? AS uniqueidentifier)"] * len(enquiry_ids))
    heads = _rows(cur.execute(
        f"SELECT * FROM dbo.customer_enquiry WHERE enquiry_id IN ({marks}) ORDER BY created_at DESC",
        *enquiry_ids))
    items = _rows(cur.execute(
        f"SELECT * FROM dbo.customer_enquiry_item WHERE enquiry_id IN ({marks}) ORDER BY product_name",
        *enquiry_ids))
    by = {}
    for it in items:
        by.setdefault(str(it["enquiry_id"]), []).append(_iso(it))
    out = []
    for h in heads:
        _iso(h)
        h["items"] = by.get(h["enquiry_id"], [])
        out.append(h)
    return out


# ---- duplicate detection ------------------------------------------------------

OPEN_STATUSES = ("OPEN", "RECEIVED", "NOTIFIED")


def other_store_enquiries(cur, tenant_id, mobile, store_id=None, days=90, open_only=False):
    """The customer's enquiries (same mobile) at the tenant's other stores in
    the last `days` days, newest first; open_only = not yet closed."""
    mob = clean_mobile(mobile)
    if len(mob) < 10:
        return []
    sql = ("SELECT CAST(enquiry_id AS VARCHAR(36)) FROM dbo.customer_enquiry "
           "WHERE tenant_id = TRY_CAST(? AS uniqueidentifier) AND mobile = ? AND status <> 'CANCELLED' "
           "AND created_at >= DATEADD(day, -?, SYSDATETIME())")
    params = [tenant_id, mob, int(days)]
    if store_id:
        sql += " AND (store_id IS NULL OR store_id <> TRY_CAST(? AS uniqueidentifier))"
        params.append(str(store_id))
    if open_only:
        sql += f" AND status IN ({','.join('?' * len(OPEN_STATUSES))})"
        params += list(OPEN_STATUSES)
    ids = [r[0] for r in cur.execute(sql, *params).fetchall()]
    return _load(cur, ids[:50])


def find_duplicates(cur, tenant_id, customer_name, mobile, items, exclude_id=None, store_id=None):
    """Today's enquiries anywhere in the tenant sharing the customer name, the
    mobile, or any product with this one, plus the customer's open enquiries at
    the other stores (last 30 days). Each hit says what matched."""
    name = (customer_name or "").strip().lower()
    mob = clean_mobile(mobile)
    codes = {str(i.get("product_code")) for i in items if i.get("product_code")}
    names = {str(i.get("product_name") or "").strip().lower() for i in items if i.get("product_name")}
    heads = _rows(cur.execute(
        "SELECT * FROM dbo.customer_enquiry WHERE tenant_id = TRY_CAST(? AS uniqueidentifier) "
        "AND status <> 'CANCELLED' AND CAST(created_at AS DATE) = CAST(SYSDATETIME() AS DATE)",
        tenant_id))
    out = []
    loaded = {e["enquiry_id"]: e for e in _load(cur, [str(h["enquiry_id"]) for h in heads])}
    for e in loaded.values():
        if exclude_id and e["enquiry_id"] == str(exclude_id):
            continue
        matched = []
        if name and e["customer_name"].strip().lower() == name:
            matched.append("name")
        if mob and clean_mobile(e["mobile"]) == mob:
            matched.append("mobile")
        shared = [
            i["product_name"] for i in e["items"]
            if (i.get("product_code") and str(i["product_code"]) in codes)
            or str(i["product_name"]).strip().lower() in names
        ]
        if shared:
            matched.append("product")
        if matched:
            e["matched_on"] = matched
            e["matched_products"] = shared
            out.append(e)
    seen = {e["enquiry_id"] for e in out} | {str(exclude_id or "")}
    for e in other_store_enquiries(cur, tenant_id, mob, store_id, days=30, open_only=True) if store_id else []:
        if e["enquiry_id"] in seen:
            continue
        shared = [i["product_name"] for i in e["items"]
                  if (i.get("product_code") and str(i["product_code"]) in codes) or str(i["product_name"]).strip().lower() in names]
        e["matched_on"] = ["mobile at another store"] + (["product"] if shared else [])
        e["matched_products"] = shared
        out.append(e)
    return out


# ---- create / list ------------------------------------------------------------

@router.post("")
def create_enquiry(body: dict, user: dict = Depends(get_current_user)):
    tenant_id = str(body.get("tenant_id") or "")
    assert_tenant_access(user, tenant_id)
    name = str(body.get("customer_name") or "").strip()
    mobile = clean_mobile(body.get("mobile"))
    if not name:
        raise HTTPException(status_code=400, detail="Customer name is required.")
    if len(mobile) < 10:
        raise HTTPException(status_code=400, detail="Enter a valid mobile / WhatsApp number.")
    items = []
    for raw in body.get("items") or []:
        pname = str(raw.get("product_name") or "").strip()
        qty = _num(raw.get("loose_qty"))
        if not pname:
            continue
        if qty <= 0:
            raise HTTPException(status_code=400, detail=f"Enter the loose qty for {pname}.")
        items.append({
            "product_code": str(raw.get("product_code") or "").strip() or None,
            "product_name": pname,
            "is_new_product": 1 if raw.get("is_new_product") else 0,
            # Save & process: the store has it now -> AVAILABLE, never ordered.
            "in_stock": bool(raw.get("in_stock")),
            "loose_qty": qty,
        })
    if not items:
        raise HTTPException(status_code=400, detail="Add at least one product.")
    advance = max(_num(body.get("advance_amount")), 0.0)
    conn = _db()
    try:
        cur = conn.cursor()
        store_id = str(body.get("store_id") or "") or None
        dups = find_duplicates(cur, tenant_id, name, mobile, items, store_id=store_id)
        if dups and not body.get("confirm_duplicate"):
            return {"status": "duplicate", "matches": dups}
        store_name = str(body.get("store_name") or "")[:200]
        pos_code = str(body.get("pos_customer_code") or "").strip()[:30] or None
        # Every enquiry's customer is kept in our customer list (owner
        # 2026-12-19: not found in the POS master -> saved automatically).
        customer_id = customers.upsert(cur, tenant_id, mobile, name, store_id, store_name, pos_code, _actor(user))
        row = cur.execute(
            "INSERT INTO dbo.customer_enquiry (tenant_id, store_id, store_name, customer_name, mobile, "
            "advance_amount, advance_note, notes, created_by, customer_id, pos_customer_code) "
            "OUTPUT CAST(INSERTED.enquiry_id AS VARCHAR(36)) "
            "VALUES (TRY_CAST(? AS uniqueidentifier), TRY_CAST(? AS uniqueidentifier), ?, ?, ?, ?, ?, ?, ?, "
            "TRY_CAST(? AS uniqueidentifier), ?)",
            tenant_id, store_id, store_name,
            name[:200], mobile, advance, str(body.get("advance_note") or "")[:200],
            str(body.get("notes") or "")[:500], _actor(user), customer_id, pos_code,
        ).fetchone()
        enquiry_id = row[0]
        for it in items:
            cur.execute(
                "INSERT INTO dbo.customer_enquiry_item (enquiry_id, product_code, product_name, is_new_product, loose_qty, status) "
                "VALUES (TRY_CAST(? AS uniqueidentifier), ?, ?, ?, ?, ?)",
                enquiry_id, it["product_code"], it["product_name"][:300], it["is_new_product"], it["loose_qty"],
                "AVAILABLE" if it["in_stock"] else "PENDING")
        conn.commit()
        enquiry = _load(cur, [enquiry_id])[0]
    finally:
        conn.close()
    out = {"status": "created", "enquiry": enquiry, "duplicates": len(dups)}
    if body.get("order_now"):
        # "Save & order": every line straight onto the store's current order.
        # A product already ordered from a supplier is not linked silently --
        # the screen asks, then calls /order again with confirm.
        try:
            out["order_results"] = order_link.order_items(
                [i["item_id"] for i in enquiry["items"] if i.get("status") != "AVAILABLE"], _actor(user))
        except Exception as exc:  # noqa: BLE001 - the enquiry itself is saved
            logger.exception("[CUSTOMER_ENQUIRY] order on save failed for %s", enquiry_id)
            out["order_error"] = str(exc)
        out["enquiry"] = _reload(enquiry_id)
    return out


def _reload(enquiry_id):
    conn = _db()
    try:
        return _load(conn.cursor(), [enquiry_id])[0]
    finally:
        conn.close()


def _filters(tenant_id, store_id, status, date_from, date_to, q):
    where, params = ["e.tenant_id = TRY_CAST(? AS uniqueidentifier)"], [tenant_id]
    if store_id:
        where.append("e.store_id = TRY_CAST(? AS uniqueidentifier)")
        params.append(store_id)
    if status:
        where.append("e.status = ?")
        params.append(status.upper())
    if date_from:
        where.append("CAST(e.created_at AS DATE) >= TRY_CAST(? AS DATE)")
        params.append(date_from)
    if date_to:
        where.append("CAST(e.created_at AS DATE) <= TRY_CAST(? AS DATE)")
        params.append(date_to)
    term = (q or "").strip()
    if term:
        where.append(
            "(e.customer_name LIKE '%' + ? + '%' OR e.mobile LIKE '%' + ? + '%' OR EXISTS ("
            "SELECT 1 FROM dbo.customer_enquiry_item i WHERE i.enquiry_id = e.enquiry_id "
            "AND i.product_name LIKE '%' + ? + '%'))")
        params += [term, term, term]
    return " AND ".join(where), params


@router.get("")
def list_enquiries(tenant_id: str, store_id: str = "", status: str = "", date_from: str = "",
                   date_to: str = "", q: str = "", user: dict = Depends(get_current_user)):
    assert_tenant_access(user, tenant_id)
    if not is_admin(user) and not store_id:
        raise HTTPException(status_code=400, detail="store_id is required.")
    where, params = _filters(tenant_id, store_id, status, date_from, date_to, q)
    conn = _db()
    _follow(tenant_id, store_id)
    try:
        cur = conn.cursor()
        ids = [str(r[0]) for r in cur.execute(
            f"SELECT TOP 500 e.enquiry_id FROM dbo.customer_enquiry e WHERE {where} ORDER BY e.created_at DESC",
            *params).fetchall()]
        return {"items": _load(cur, ids)}
    finally:
        conn.close()


@router.get("/report")
def report(tenant_id: str, store_id: str = "", status: str = "", date_from: str = "", date_to: str = "",
           q: str = "", user: dict = Depends(get_current_user)):
    """Admin report: every enquiry line of the tenant (or all tenants' own
    scope), with per-store / per-status totals."""
    if not is_admin(user):
        raise HTTPException(status_code=403, detail="The enquiry report is for admins.")
    assert_tenant_access(user, tenant_id)
    where, params = _filters(tenant_id, store_id, status, date_from, date_to, q)
    conn = _db()
    try:
        cur = conn.cursor()
        lines = [_iso(r) for r in _rows(cur.execute(
            f"""
            SELECT TOP 5000 e.enquiry_no, CAST(e.enquiry_id AS VARCHAR(36)) AS enquiry_id, e.store_name,
                   e.customer_name, e.mobile, e.advance_amount, e.status AS enquiry_status,
                   e.created_by, e.created_at, e.notified_at,
                   i.product_code, i.product_name, i.is_new_product, i.loose_qty, i.status AS item_status,
                   i.supplier_name, i.assigned_by, i.received_at
            FROM dbo.customer_enquiry e
            JOIN dbo.customer_enquiry_item i ON i.enquiry_id = e.enquiry_id
            WHERE {where}
            ORDER BY e.created_at DESC, e.enquiry_no DESC
            """, *params))]
        heads = _rows(cur.execute(
            f"SELECT e.store_name, e.status, e.advance_amount FROM dbo.customer_enquiry e WHERE {where}", *params))
    finally:
        conn.close()
    by_store, by_status = {}, {}
    for h in heads:
        s = by_store.setdefault(h["store_name"] or "-", {"store": h["store_name"] or "-", "enquiries": 0, "advance": 0.0})
        s["enquiries"] += 1
        s["advance"] += float(h["advance_amount"] or 0)
        by_status[h["status"]] = by_status.get(h["status"], 0) + 1
    return {
        "lines": lines,
        "summary": {
            "enquiries": len(heads),
            "advance_total": sum(float(h["advance_amount"] or 0) for h in heads),
            "by_status": by_status,
            "by_store": sorted(by_store.values(), key=lambda s: -s["enquiries"]),
        },
    }


# ---- updates ------------------------------------------------------------------

def _enquiry_for(cur, enquiry_id, user):
    row = cur.execute(
        "SELECT CAST(tenant_id AS VARCHAR(36)) FROM dbo.customer_enquiry WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier)",
        enquiry_id).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Enquiry not found.")
    assert_tenant_access(user, row[0])
    return row[0]


@router.put("/{enquiry_id}")
def update_enquiry(enquiry_id: str, body: dict, user: dict = Depends(get_current_user)):
    """Advance / notes / close or cancel the whole enquiry."""
    conn = _db()
    try:
        cur = conn.cursor()
        _enquiry_for(cur, enquiry_id, user)
        sets, params = [], []
        if "advance_amount" in body:
            sets.append("advance_amount = ?")
            params.append(max(_num(body.get("advance_amount")), 0.0))
        if "advance_note" in body:
            sets.append("advance_note = ?")
            params.append(str(body.get("advance_note") or "")[:200])
        if "notes" in body:
            sets.append("notes = ?")
            params.append(str(body.get("notes") or "")[:500])
        if body.get("status"):
            status = str(body["status"]).upper()
            if status not in ("CLOSED", "CANCELLED", "OPEN"):
                raise HTTPException(status_code=400, detail="Status can be set to OPEN, CLOSED or CANCELLED.")
            sets.append("status = ?")
            params.append(status)
            if status == "CANCELLED":
                for (queued_id,) in cur.execute(
                        "SELECT CAST(item_id AS VARCHAR(36)) FROM dbo.customer_enquiry_item "
                        "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) AND order_state = 'QUEUED'",
                        enquiry_id).fetchall():
                    order_link.withdraw_item(queued_id)
        if sets:
            cur.execute(f"UPDATE dbo.customer_enquiry SET {', '.join(sets)} WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier)",
                        *params, enquiry_id)
            conn.commit()
        return {"enquiry": _load(cur, [enquiry_id])[0]}
    finally:
        conn.close()


def _item_enquiry(cur, item_id):
    row = cur.execute(
        "SELECT CAST(enquiry_id AS VARCHAR(36)) FROM dbo.customer_enquiry_item WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
        item_id).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Enquiry line not found.")
    return row[0]


@router.post("/items/{item_id}/assign")
def assign_item(item_id: str, body: dict, user: dict = Depends(get_current_user)):
    """Purchase manager: order this line from a supplier."""
    if not is_purchase_manager(user):
        raise HTTPException(status_code=403, detail="Only a purchase manager can assign an order.")
    code = str(body.get("supplier_code") or "").strip()
    name = str(body.get("supplier_name") or "").strip()
    if not (code or name):
        raise HTTPException(status_code=400, detail="Pick a supplier.")
    conn = _db()
    try:
        cur = conn.cursor()
        enquiry_id = _item_enquiry(cur, item_id)
        _enquiry_for(cur, enquiry_id, user)
        if body.get("web_order"):
            # Ordered on the supplier's website (Save & process): its packs
            # come off the store's current order so it is not bought twice.
            order_link.withdraw_item(item_id)
        cur.execute(
            "UPDATE dbo.customer_enquiry_item SET supplier_code = ?, supplier_name = ?, assign_note = ?, "
            "assigned_by = ?, assigned_at = SYSDATETIME(), status = 'ORDERED' WHERE item_id = TRY_CAST(? AS uniqueidentifier)",
            code[:50] or None, name[:200] or None, str(body.get("note") or "")[:300], _actor(user), item_id)
        conn.commit()
        return {"enquiry": _load(cur, [enquiry_id])[0]}
    finally:
        conn.close()


@router.post("/items/{item_id}/status")
def set_item_status(item_id: str, body: dict, user: dict = Depends(get_current_user)):
    status = str(body.get("status") or "").upper()
    if status not in ITEM_STATUSES:
        raise HTTPException(status_code=400, detail="Unknown status.")
    conn = _db()
    try:
        cur = conn.cursor()
        enquiry_id = _item_enquiry(cur, item_id)
        _enquiry_for(cur, enquiry_id, user)
        if status == "CANCELLED":
            # Still waiting on the current order: take its packs off again.
            order_link.withdraw_item(item_id)
        cur.execute(
            "UPDATE dbo.customer_enquiry_item SET status = ?, "
            "received_at = CASE WHEN ? = 'RECEIVED' THEN SYSDATETIME() ELSE NULL END, "
            "received_source = CASE WHEN ? = 'RECEIVED' THEN 'MANUAL' ELSE NULL END, "
            "order_state = CASE WHEN ? = 'RECEIVED' AND order_state IS NOT NULL THEN 'DONE' ELSE order_state END "
            "WHERE item_id = TRY_CAST(? AS uniqueidentifier)", status, status, status, status, item_id)
        live = cur.execute(
            "SELECT COUNT(*), SUM(CASE WHEN status = 'RECEIVED' THEN 1 ELSE 0 END) FROM dbo.customer_enquiry_item "
            "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) AND status <> 'CANCELLED'", enquiry_id).fetchone()
        all_in = bool(live[0]) and live[0] == (live[1] or 0)
        cur.execute(
            "UPDATE dbo.customer_enquiry SET status = CASE WHEN ? = 1 THEN 'RECEIVED' "
            "WHEN status = 'RECEIVED' THEN 'OPEN' ELSE status END "
            "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) AND status IN ('OPEN', 'RECEIVED')",
            1 if all_in else 0, enquiry_id)
        conn.commit()
        notify = all_in and status == "RECEIVED"
        result = _load(cur, [enquiry_id])[0]
    finally:
        conn.close()
    if notify:
        _notify_async(enquiry_id, _actor(user))
        result["notify_started"] = True
    return {"enquiry": result}


# ---- WhatsApp -----------------------------------------------------------------

def _message(enq):
    got = [i for i in enq["items"] if i["status"] == "RECEIVED"]
    lines = "\n".join(f"• {i['product_name']} – {i['loose_qty']:g} loose" for i in got)
    adv = float(enq.get("advance_amount") or 0)
    text = (f"Hello {enq['customer_name']},\n\nYour requested product(s) have arrived at "
            f"{enq.get('store_name') or 'our store'}:\n{lines}\n")
    if adv > 0:
        text += f"\nAdvance paid: ₹{adv:,.2f}\n"
    return text + "\nPlease visit the store to collect. Thank you."


def _deliver(cur, tenant_id, enquiry_id, mobile, text, kind, actor):
    """Send ``text`` to the customer through the HO WhatsApp profile and keep
    it in the customer's message history. Returns "Sent" or the failure."""
    from modules.legacy_order.order_notice import _ho_profile_id
    from modules.whatsapp import service as wa

    profile = _ho_profile_id()
    if not profile:
        result = "No HO WhatsApp profile linked."
    else:
        try:
            r = wa.send_message(profile, "91" + clean_mobile(mobile), text)
            st = (r or {}).get("status")
            result = "Sent" if st == "sent" else f"Not sent ({st or (r or {}).get('message') or 'unknown'})"
        except Exception as exc:  # noqa: BLE001 - recorded in the history
            logger.exception("[CUSTOMER_ENQUIRY] WhatsApp failed for %s", enquiry_id)
            result = f"Failed: {exc}"
    cur.execute(
        "INSERT INTO dbo.customer_enquiry_message (tenant_id, enquiry_id, mobile, kind, body, status, detail, sent_by) "
        "VALUES (TRY_CAST(? AS uniqueidentifier), TRY_CAST(? AS uniqueidentifier), ?, ?, ?, ?, ?, ?)",
        tenant_id, enquiry_id, clean_mobile(mobile), kind, text[:2000],
        "SENT" if result == "Sent" else "FAILED", None if result == "Sent" else result[:300], actor)
    return result


def send_notice(enquiry_id, actor="system"):
    conn = _db()
    try:
        cur = conn.cursor()
        enq = _load(cur, [enquiry_id])[0]
        if not any(i["status"] == "RECEIVED" for i in enq["items"]):
            return "No received product to tell the customer about."
        result = _deliver(cur, enq["tenant_id"], enquiry_id, enq["mobile"], _message(enq), "RECEIVED", actor)
        sent = result == "Sent"
        cur.execute(
            "UPDATE dbo.customer_enquiry SET notify_result = ?, "
            "notified_at = CASE WHEN ? = 1 THEN SYSDATETIME() ELSE notified_at END, "
            "status = CASE WHEN ? = 1 AND status = 'RECEIVED' THEN 'NOTIFIED' ELSE status END "
            "WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier)", result[:300], 1 if sent else 0, 1 if sent else 0, enquiry_id)
        conn.commit()
        return result
    finally:
        conn.close()


def _notify_async(enquiry_id, actor="system"):
    threading.Thread(target=send_notice, args=(enquiry_id, actor), daemon=True, name="enquiry-notify").start()


@router.post("/{enquiry_id}/notify")
def notify_customer(enquiry_id: str, user: dict = Depends(get_current_user)):
    """Send (or resend) the 'product received' WhatsApp now."""
    conn = _db()
    try:
        _enquiry_for(conn.cursor(), enquiry_id, user)
    finally:
        conn.close()
    result = send_notice(enquiry_id, _actor(user))
    conn = _db()
    try:
        return {"result": result, "enquiry": _load(conn.cursor(), [enquiry_id])[0]}
    finally:
        conn.close()


@router.post("/{enquiry_id}/message")
def send_custom_message(enquiry_id: str, body: dict, user: dict = Depends(get_current_user)):
    """Free-text WhatsApp to the enquiry's customer, kept in their history."""
    text = str(body.get("text") or "").strip()
    if not text:
        raise HTTPException(status_code=400, detail="Type a message first.")
    conn = _db()
    try:
        cur = conn.cursor()
        tenant_id = _enquiry_for(cur, enquiry_id, user)
        mobile = cur.execute("SELECT mobile FROM dbo.customer_enquiry WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier)",
                             enquiry_id).fetchone()[0]
        result = _deliver(cur, tenant_id, enquiry_id, mobile, text, "CUSTOM", _actor(user))
        conn.commit()
        return {"result": result}
    finally:
        conn.close()


@router.get("/history")
def message_history(tenant_id: str, mobile: str, user: dict = Depends(get_current_user)):
    """Every WhatsApp message sent to this customer's number (all their
    enquiries, any store of the tenant), newest first."""
    assert_tenant_access(user, tenant_id)
    mob = clean_mobile(mobile)
    if len(mob) < 10:
        return {"items": []}
    conn = _db()
    try:
        cur = conn.cursor()
        rows = _rows(cur.execute(
            "SELECT TOP 200 m.msg_id, m.enquiry_id, e.enquiry_no, e.store_name, m.kind, m.body, m.status, m.detail, m.sent_by, m.sent_at "
            "FROM dbo.customer_enquiry_message m LEFT JOIN dbo.customer_enquiry e ON e.enquiry_id = m.enquiry_id "
            "WHERE m.tenant_id = TRY_CAST(? AS uniqueidentifier) AND m.mobile = ? ORDER BY m.sent_at DESC", tenant_id, mob))
        return {"items": [_iso(r) for r in rows]}
    finally:
        conn.close()


@router.get("/other-stores")
def other_stores(tenant_id: str, mobile: str, store_id: str = "", days: int = 90, user: dict = Depends(get_current_user)):
    """The customer's enquiries / orders at the tenant's other stores (same
    mobile, last `days` days), for the cross-check on the new enquiry form."""
    assert_tenant_access(user, tenant_id)
    conn = _db()
    try:
        return {"items": other_store_enquiries(conn.cursor(), tenant_id, mobile, store_id or None, days=max(1, min(int(days), 365)))}
    finally:
        conn.close()


# ---- pricing defaults ----------------------------------------------------------

@router.post("/pricing")
def product_pricing(body: dict, user: dict = Depends(get_current_user)):
    """Default discount % and MRP from the product master (sync.Products) for
    the lines on a new enquiry, so the screen can show an approximate value.

    Lookup per line: this store's row by ProductCode first; otherwise (a
    product only other stores carry, or a typed-in name) the same ProductName
    in the SAME tenant, preferring this store. New products with no master row
    come back with nulls."""
    tenant_id = str(body.get("tenant_id") or "").strip()
    store_id = str(body.get("store_id") or "").strip() or None
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id is required.")
    assert_tenant_access(user, tenant_id)
    items = body.get("items") or []
    if not isinstance(items, list):
        raise HTTPException(status_code=400, detail="items must be a list.")

    out = []
    conn = get_connection()
    try:
        cur = conn.cursor()
        for item in items[:100]:
            code = str((item or {}).get("product_code") or "").strip()
            name = str((item or {}).get("product_name") or "").strip()
            row, source = None, None
            if code.isdigit() and store_id:
                cur.execute(
                    "SELECT TOP 1 DefaultDiscountPercentage, MRP FROM sync.Products "
                    "WHERE store_id = ? AND ProductCode = ?",
                    store_id, int(code),
                )
                row, source = cur.fetchone(), "store"
            if not row and name:
                cur.execute(
                    "SELECT TOP 1 DefaultDiscountPercentage, MRP FROM sync.Products "
                    "WHERE tenant_id = ? AND ProductName = ? "
                    "ORDER BY CASE WHEN store_id = ? THEN 0 ELSE 1 END, ModifiedDate DESC",
                    tenant_id, name, store_id,
                )
                row, source = cur.fetchone(), "tenant"
            out.append({
                "product_code": code or None,
                "product_name": name,
                "default_discount_pct": _num(row[0], None) if row and row[0] is not None else None,
                "mrp": _num(row[1], None) if row and row[1] is not None else None,
                "source": source if row else None,
            })
    finally:
        conn.close()
    return {"items": out}


# ---- availability check -------------------------------------------------------

def _squash(name):
    """Upper-case, letters/digits only -- 'Dexolac 1 500g Refil' == 'DEXOLAC 1 500G REFIL'."""
    return re.sub(r"[^A-Z0-9]", "", str(name or "").upper())


def _terms(name):
    words = [w for w in re.split(r"[^A-Za-z0-9.]+", str(name or "").upper()) if len(w) >= 2]
    return words[:4]


@router.get("/check")
def check_product(tenant_id: str, product_name: str, store_id: str = "", product_code: str = "",
                  user: dict = Depends(get_current_user)):
    """Where can this product come from? Own tenant only.
      * stores: stock in the tenant's other stores (stock.usp_ProductSearch);
      * suppliers: live SupplierStock rows of every supplier of the tenant,
        each with margin % = (MRP - PTR) / MRP and the last purchase margin
        of the matched product (sync.PurchaseTrans)."""
    assert_tenant_access(user, tenant_id)
    from modules.stock_availability import service as stock
    from modules.supplier_stock_analysis import repository as ss_repo, service as ss

    terms = _terms(product_name)
    want = _squash(product_name)
    stores = []
    if product_name.strip():
        found = {"stores": []}
        for query in (product_name.strip(), " ".join(terms[:2]), terms[0] if terms else ""):
            if not query:
                continue
            found = stock.search_products(user, tenant_id, query, 0)
            # Only cards that carry EXACTLY this product count as a hit.
            if any(_squash(p.get("product_name")) == want for c in found.get("stores", []) for p in (c.get("products") or [])):
                break
        for card in found.get("stores", []):
            own = bool(store_id) and str(card["store_id"]).lower() == str(store_id).lower()
            prods = [p for p in (card.get("products") or []) if _squash(p.get("product_name")) == want]
            if own and product_code:
                prods = [p for p in (card.get("products") or []) if str(p.get("product_code")) == str(product_code)] or prods
            if not prods:
                continue
            stores.append({
                "store_id": card["store_id"], "store_name": card.get("store_name"), "store_code": card.get("store_code"),
                "own": bool(store_id) and str(card["store_id"]).lower() == str(store_id).lower(),
                "stock": sum(float(p.get("stock") or 0) for p in prods),
                "products": prods[:6],
            })
    # Exact product only: rows mapped to this product's code in their store,
    # or with the very same name. One row per supplier product -- the same
    # warehouse import is stored once per store, so those collapse into one
    # row listing the stores (own store's row preferred).
    exact_rows = ss.enquiry_supplier_stock_exact(tenant_id, product_name) if want else []
    own_code = next((s["store_code"] for s in stores if s["own"]), None)
    merged = {}
    for r in exact_rows:
        key = (
            _squash(r.get("supplier_name") or r.get("supplier_code")),
            _squash(r.get("supplier_product_name")),
            _num(r.get("stock")), _num(r.get("ptr")), _num(r.get("mrp")),
        )
        cur = merged.get(key)
        if cur is None:
            merged[key] = dict(r, stores=[r.get("store_code")])
            continue
        if r.get("store_code") not in cur["stores"]:
            cur["stores"].append(r.get("store_code"))
        if own_code and r.get("store_code") == own_code:
            merged[key] = dict(r, stores=cur["stores"])
    supplier_rows = list(merged.values())[:40]

    pairs = {(c["store_id"], p["product_code"]) for c in stores for p in c["products"][:3] if p.get("product_code")}
    pairs |= {(r["store_id"], r["product_code"]) for r in supplier_rows if r.get("product_code")}
    last_buy = {}
    try:
        for p in ss_repo.purchase_history_all_stores(tenant_id, [{"store_id": s, "product_code": c} for s, c in list(pairs)[:40]]):
            key = str(p.get("supplier") or "").strip().upper()
            if key and key not in last_buy:
                last_buy[key] = p
    except Exception:  # noqa: BLE001 - margin history is advisory
        logger.exception("[CUSTOMER_ENQUIRY] purchase history lookup failed")

    def margin(ptr, mrp):
        ptr, mrp = _num(ptr), _num(mrp)
        return round((mrp - ptr) / mrp * 100, 2) if ptr > 0 and mrp > 0 else None

    suppliers = []
    for r in supplier_rows:
        row = _iso(dict(r))
        row["margin_pct"] = margin(r.get("ptr"), r.get("mrp"))
        prev = last_buy.get(str(r.get("supplier_name") or "").strip().upper())
        row["previous_margin_pct"] = margin(prev.get("ptr"), prev.get("mrp")) if prev else None
        row["previous_purchase_date"] = prev["grndate"].isoformat() if prev and hasattr(prev.get("grndate"), "isoformat") else None
        suppliers.append(row)
    best = None
    for s in suppliers:
        if _num(s.get("stock")) > 0 and s["margin_pct"] is not None and (best is None or s["margin_pct"] > best["margin_pct"]):
            best = s
    return {
        "stores": stores,
        "suppliers": suppliers,
        "suggested": {k: best[k] for k in ("supplier_code", "supplier_name", "margin_pct", "store_name")} if best else None,
    }


# ---- customers ------------------------------------------------------------------

@router.get("/customers")
def search_customers(tenant_id: str, q: str, store_id: str = "", user: dict = Depends(get_current_user)):
    """Customer lookup for a new enquiry: mobile (4+ digits) or name, in our
    customer list and the store POS Customers master (Phone / CPPhone /
    WhatsAppNumber), this tenant only."""
    assert_tenant_access(user, tenant_id)
    conn = _db()
    try:
        return {"items": customers.search(conn.cursor(), tenant_id, q, store_id or None)}
    finally:
        conn.close()


# ---- order (store's current order) --------------------------------------------------

def _follow(tenant_id, store_id=""):
    """Bring order / GRN / sale state up to date before a read (at most once a
    minute per store) and send the WhatsApp of enquiries that just came in."""
    try:
        for enquiry_id in order_link.refresh_throttled(tenant_id, store_id or None):
            _notify_async(enquiry_id)
    except Exception:  # noqa: BLE001 - the list must still load
        logger.exception("[CUSTOMER_ENQUIRY] follow-up before read failed")


def _order(item_ids, body, user):
    try:
        results = order_link.order_items(item_ids, _actor(user), confirm_placed=bool(body.get("confirm")))
    except Exception as exc:  # noqa: BLE001
        logger.exception("[CUSTOMER_ENQUIRY] order failed")
        raise HTTPException(status_code=502, detail=f"Could not reach the store's order: {exc}") from exc
    return results


@router.post("/items/{item_id}/order")
def order_item(item_id: str, body: dict | None = None, user: dict = Depends(get_current_user)):
    """Put one enquiry line on the store's current order. confirm=true links
    it to an order already placed with a supplier."""
    conn = _db()
    try:
        cur = conn.cursor()
        enquiry_id = _item_enquiry(cur, item_id)
        _enquiry_for(cur, enquiry_id, user)
    finally:
        conn.close()
    results = _order([item_id], body or {}, user)
    return {"results": results, "enquiry": _reload(enquiry_id)}


@router.post("/{enquiry_id}/order")
def order_enquiry(enquiry_id: str, body: dict | None = None, user: dict = Depends(get_current_user)):
    """Every open line of the enquiry onto the store's current order (or only
    body.item_ids)."""
    conn = _db()
    try:
        cur = conn.cursor()
        _enquiry_for(cur, enquiry_id, user)
        ids = [str(r[0]) for r in cur.execute(
            "SELECT CAST(item_id AS VARCHAR(36)) FROM dbo.customer_enquiry_item WHERE enquiry_id = TRY_CAST(? AS uniqueidentifier) "
            "AND status NOT IN ('RECEIVED', 'CANCELLED') AND ISNULL(order_state, '') NOT IN ('QUEUED', 'PLACED', 'DONE')",
            enquiry_id).fetchall()]
    finally:
        conn.close()
    wanted = {str(i).lower() for i in ((body or {}).get("item_ids") or [])}
    if wanted:
        ids = [i for i in ids if i.lower() in wanted]
    results = _order(ids, body or {}, user) if ids else []
    return {"results": results, "enquiry": _reload(enquiry_id)}


@router.get("/order-lines")
def order_lines(store_code: str, tenant_id: str = "", user: dict = Depends(get_current_user)):
    """Procurement's 'Customer enquiry' filter: the store's enquiry lines that
    are on its current order or ordered and not received yet, by product code."""
    from modules.legacy_order import database as legacy_db
    tenant_id = tenant_id or legacy_db.platform_tenant_id_by_store_name(store_code) or ""
    if not tenant_id:
        return {"items": []}
    assert_tenant_access(user, tenant_id)
    conn = _db()
    try:
        cur = conn.cursor()
        store_id = cur.execute(
            "SELECT TOP 1 CAST(store_id AS VARCHAR(36)) FROM dbo.stores WHERE store_code = ? "
            "AND tenant_id = TRY_CAST(? AS uniqueidentifier)", store_code, tenant_id).fetchone()
    finally:
        conn.close()
    _follow(tenant_id, store_id[0] if store_id else "")
    conn = _db()
    try:
        rows = _rows(conn.cursor().execute(
            "SELECT i.product_code, i.product_name, i.loose_qty, i.order_packs, i.order_state, i.order_id, i.carry_count, "
            "i.supplier_name, i.order_requested_at, e.enquiry_no, e.customer_name, e.mobile, e.created_at "
            "FROM dbo.customer_enquiry_item i JOIN dbo.customer_enquiry e ON e.enquiry_id = i.enquiry_id "
            "WHERE i.order_store = ? AND e.tenant_id = TRY_CAST(? AS uniqueidentifier) "
            "AND i.order_state IN ('QUEUED', 'PLACED') AND i.status NOT IN ('RECEIVED', 'CANCELLED') "
            "AND e.status NOT IN ('CLOSED', 'CANCELLED') ORDER BY e.created_at",
            store_code, tenant_id))
    finally:
        conn.close()
    by_code = {}
    for r in rows:
        _iso(r)
        code = order_link._code_int(r["product_code"])
        if not code:
            continue
        g = by_code.setdefault(code, {"product_code": code, "product_name": r["product_name"], "packs": 0.0,
                                      "loose_qty": 0.0, "customers": [], "state": r["order_state"]})
        g["packs"] += float(r["order_packs"] or 0)
        g["loose_qty"] += float(r["loose_qty"] or 0)
        g["customers"].append({"enquiry_no": r["enquiry_no"], "customer_name": r["customer_name"], "mobile": r["mobile"],
                               "loose_qty": r["loose_qty"], "since": r["created_at"], "carried": r["carry_count"]})
        if r["order_state"] == "QUEUED":
            g["state"] = "QUEUED"
    return {"items": list(by_code.values())}


# ---- tracking report ------------------------------------------------------------------

_STAGE_SQL = """
CASE WHEN i.status = 'CANCELLED' OR e.status = 'CANCELLED' THEN 'CANCELLED'
     WHEN i.sold_at IS NOT NULL THEN 'SOLD'
     WHEN i.status = 'RECEIVED' THEN 'RECEIVED'
     WHEN i.order_state = 'PLACED' OR i.status = 'ORDERED' THEN 'ORDERED'
     WHEN i.order_state = 'QUEUED' THEN 'IN_ORDER'
     WHEN i.order_state = 'REJECTED' THEN 'REJECTED'
     WHEN i.order_state = 'NO_CODE' THEN 'NO_CODE'
     WHEN e.status = 'CLOSED' THEN 'CLOSED'
     ELSE 'NOT_ORDERED' END
"""

STAGES = ("NOT_ORDERED", "IN_ORDER", "ORDERED", "REJECTED", "NO_CODE", "RECEIVED", "SOLD", "CLOSED", "CANCELLED")
WAITING_STAGES = ("NOT_ORDERED", "IN_ORDER", "ORDERED", "REJECTED", "NO_CODE")
_BUCKETS = (("lt1d", "Under 24 h", 0, 24 * 60), ("d1", "1–2 days", 24 * 60, 48 * 60), ("d2", "2–3 days", 48 * 60, 72 * 60),
            ("d3", "3–7 days", 72 * 60, 7 * 24 * 60), ("gt7d", "Over 7 days", 7 * 24 * 60, None))


@router.get("/tracking")
def tracking(tenant_id: str, store_id: str = "", date_from: str = "", date_to: str = "", stage: str = "",
             q: str = "", user: dict = Depends(get_current_user)):
    """Customer order tracking, one row per enquiry line: where it is (not
    ordered / in the order list / ordered / received / bought by the
    customer), how long the customer has waited for stock (minutes, shown as
    days + hours) and how long each step took."""
    assert_tenant_access(user, tenant_id)
    if not is_admin(user) and not store_id:
        raise HTTPException(status_code=400, detail="store_id is required.")
    _follow(tenant_id, store_id)
    where, params = _filters(tenant_id, store_id, "", date_from, date_to, q)
    stage = (stage or "").upper()
    conn = _db()
    try:
        lines = [_iso(r) for r in _rows(conn.cursor().execute(
            f"""
            SELECT TOP 5000 * FROM (
              SELECT e.enquiry_no, CAST(e.enquiry_id AS VARCHAR(36)) AS enquiry_id, CAST(i.item_id AS VARCHAR(36)) AS item_id,
                     e.store_name, e.customer_name, e.mobile, e.advance_amount, e.status AS enquiry_status,
                     e.created_by, e.created_at, e.notified_at, e.pos_customer_code,
                     i.product_code, i.product_name, i.is_new_product, i.loose_qty, i.status AS item_status,
                     i.order_state, i.order_store, i.order_packs, i.order_id, i.carry_count, i.order_note,
                     i.order_requested_at, i.order_requested_by, i.order_placed_at,
                     i.supplier_name, i.assigned_at, i.received_at, i.received_source, i.grn_no,
                     i.sold_at, i.sale_bill, i.sale_qty,
                     {_STAGE_SQL} AS stage,
                     DATEDIFF(minute, e.created_at, COALESCE(i.received_at, SYSDATETIME())) AS wait_minutes,
                     DATEDIFF(minute, e.created_at, i.order_requested_at) AS to_order_minutes,
                     DATEDIFF(minute, i.order_requested_at, i.order_placed_at) AS to_supplier_minutes,
                     DATEDIFF(minute, COALESCE(i.order_placed_at, i.order_requested_at, i.assigned_at), i.received_at) AS supply_minutes,
                     DATEDIFF(minute, i.received_at, i.sold_at) AS to_sale_minutes,
                     DATEDIFF(minute, i.received_at, SYSDATETIME()) AS since_received_minutes
              FROM dbo.customer_enquiry e
              JOIN dbo.customer_enquiry_item i ON i.enquiry_id = e.enquiry_id
              WHERE {where}
            ) t
            WHERE (? = '' OR t.stage = ? OR (? = 'WAITING' AND t.stage IN ({",".join("'" + s + "'" for s in WAITING_STAGES)})))
            ORDER BY t.created_at DESC, t.enquiry_no DESC
            """, *params, stage, stage, stage))]
    finally:
        conn.close()

    by_stage = {s: 0 for s in STAGES}
    buckets = {k: {"key": k, "label": label, "lines": 0} for k, label, _lo, _hi in _BUCKETS}
    waiting = [l for l in lines if l["stage"] in WAITING_STAGES]
    for l in lines:
        by_stage[l["stage"]] = by_stage.get(l["stage"], 0) + 1
    for l in waiting:
        m = l["wait_minutes"] or 0
        for k, _label, lo, hi in _BUCKETS:
            if m >= lo and (hi is None or m < hi):
                buckets[k]["lines"] += 1
                break

    def avg(key, rows):
        vals = [r[key] for r in rows if r.get(key) is not None and r[key] >= 0]
        return round(sum(vals) / len(vals)) if vals else None

    got = [l for l in lines if l["stage"] in ("RECEIVED", "SOLD")]
    sold = [l for l in lines if l["stage"] == "SOLD"]
    return {
        "lines": lines,
        "summary": {
            "lines": len(lines),
            "customers": len({l["mobile"] for l in lines}),
            "by_stage": by_stage,
            "waiting": len(waiting),
            "waiting_buckets": list(buckets.values()),
            "oldest_wait_minutes": max((l["wait_minutes"] or 0 for l in waiting), default=None),
            "avg_wait_minutes_open": avg("wait_minutes", waiting),
            "avg_receive_minutes": avg("wait_minutes", got),
            "avg_supply_minutes": avg("supply_minutes", got),
            "avg_to_sale_minutes": avg("to_sale_minutes", sold),
            "received": len(got),
            "sold": len(sold),
            "received_not_sold": len([l for l in got if l["stage"] == "RECEIVED"]),
            "advance_waiting": sum(float(a or 0) for a in {l["enquiry_id"]: l["advance_amount"] for l in waiting}.values()),
        },
    }
