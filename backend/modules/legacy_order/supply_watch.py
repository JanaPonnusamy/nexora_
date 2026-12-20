"""Not-supplied item watch list (owner 2026-12-20).

"Some products are not supplied: keep a list, check it every day against the
supplier web portals, and once stock arrives tell the PM; the PM takes care of
it and removes it from the list. Same for all stores."

* A store's open order line at 0 stock that was SENT to a supplier at least
  WATCH_AFTER_DAYS days ago (OrderManagement / OrderManagementBackup Status 1)
  with no purchase (PurchaseTrans IV) since joins the list automatically, once
  a day after the morning order (ADD_AT). The PM can also add a product by hand.
* Each check looks the watched products up in the store's dbo.SupplierStock
  (filled by the nightly portal harvest, the Stock Client harvest and the
  mail/Excel imports) -- rows read in the last FRESH_DAYS days with stock > 0:
    found      the row's StoreProductCode, a SupplierProductMatch pair, the same
               normalized name, or a fuzzy name match scoring AUTO_SCORE+;
    possible   a fuzzy match between SUGGEST_SCORE and AUTO_SCORE -- shown to
               the PM to confirm (the confirm writes SupplierProductMatch, so it
               is "found" from then on, and Live Stock sees it too).
  An item found at any supplier becomes AVAILABLE.
* Once a day (ALERT_AT, before the morning order) the store's new AVAILABLE items go out as one WhatsApp
  text to the store's SUPPLY_WATCH targets (Order Automation), or else to its
  ORDER_GENERATED group, through the morning-alert outbox (the super admin's
  Stock Client sends it). MediQ shows the list and pops up for the PM.
* The PM closes an item: ordered, not needed, discontinued, other; or keeps
  watching (the suppliers shown are then ignored until another one has it).
  A purchase (GRN) of the product, or store stock above 0, closes it by itself.

Everything lives in the tenant's own order database (dbo.SupplyWatchItem,
dbo.SupplyWatchState); nothing crosses tenants.
"""
from __future__ import annotations

import collections
import datetime
import json
import logging
import os
import re
import threading
import time

from modules.legacy_order import database

logger = logging.getLogger(__name__)

WATCH_AFTER_DAYS = int(os.getenv("SUPPLY_WATCH_AFTER_DAYS", "2"))
LOOKBACK_DAYS = 30
FRESH_DAYS = int(os.getenv("SUPPLY_WATCH_FRESH_DAYS", "3"))
AUTO_SCORE = 85.0
SUGGEST_SCORE = 60.0
LINK_MIN_SIMILARITY = 60
ALERT_AT = os.getenv("SUPPLY_WATCH_ALERT_AT", "07:30")      # before the morning order
ADD_AT = os.getenv("SUPPLY_WATCH_ADD_AT", "10:30")          # after it: the day's order is on file
CHECK_MINUTES = int(os.getenv("SUPPLY_WATCH_CHECK_MINUTES", "20"))
RECHECK_HOURS = 6
ENABLED = os.getenv("SUPPLY_WATCH_ENABLED", "1") != "0"
MESSAGE_TYPE = "SUPPLY_WATCH"
ACTOR = "supply-watch"

WATCHING, AVAILABLE, CLOSED = "WATCHING", "AVAILABLE", "CLOSED"
CLOSE_REASONS = {
    "ORDERED": "Ordered from a supplier that has it",
    "NOT_NEEDED": "Not needed now",
    "DISCONTINUED": "Discontinued / not made any more",
    "OTHER": "Other",
    "RECEIVED": "Received (purchase entered)",
    "IN_STOCK": "Back in stock at the store",
}
PM_REASONS = ("ORDERED", "NOT_NEEDED", "DISCONTINUED", "OTHER")

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.SupplyWatchItem', 'U') IS NULL
    CREATE TABLE dbo.SupplyWatchItem (
        Id INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        StoreName NVARCHAR(50) NOT NULL,
        ProductCode BIGINT NOT NULL,
        ProductName NVARCHAR(200) NULL,
        Source VARCHAR(10) NOT NULL,
        SupplierCode NVARCHAR(100) NULL,
        SupplierName NVARCHAR(200) NULL,
        OrderId BIGINT NULL,
        OrderedAt DATETIME2(0) NULL,
        Note NVARCHAR(300) NULL,
        Status VARCHAR(10) NOT NULL DEFAULT 'WATCHING',
        AddedAt DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        AddedBy NVARCHAR(128) NULL,
        CheckedAt DATETIME2(0) NULL,
        AvailableSince DATETIME2(0) NULL,
        FoundJson NVARCHAR(MAX) NULL,
        PossibleJson NVARCHAR(MAX) NULL,
        SeenKeys NVARCHAR(1000) NULL,
        NotifiedAt DATETIME2(0) NULL,
        ClosedAt DATETIME2(0) NULL,
        ClosedBy NVARCHAR(128) NULL,
        CloseReason VARCHAR(20) NULL,
        CloseNote NVARCHAR(300) NULL
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_SupplyWatchItem_Open'
               AND object_id = OBJECT_ID('dbo.SupplyWatchItem'))
    CREATE UNIQUE INDEX UX_SupplyWatchItem_Open ON dbo.SupplyWatchItem (StoreName, ProductCode)
        WHERE Status <> 'CLOSED';
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_SupplyWatchItem_Store'
               AND object_id = OBJECT_ID('dbo.SupplyWatchItem'))
    CREATE INDEX IX_SupplyWatchItem_Store ON dbo.SupplyWatchItem (StoreName, Status, ClosedAt);
IF OBJECT_ID('dbo.SupplyWatchState', 'U') IS NULL
    CREATE TABLE dbo.SupplyWatchState (
        StoreName NVARCHAR(50) NOT NULL PRIMARY KEY,
        LastAutoAdd DATE NULL,
        LastAlert DATE NULL,
        StockSig NVARCHAR(100) NULL,
        LastCheck DATETIME2(0) NULL
    );
"""

_schema_done: set = set()
_schema_lock = threading.Lock()
_check_lock = threading.Lock()


def ensure_schema():
    db = database.active_database_name().upper()
    if db in _schema_done:
        return
    with _schema_lock:
        if db in _schema_done:
            return
        with database.get_central_connection() as conn:
            conn.cursor().execute(_SCHEMA_SQL)
            conn.commit()
        _schema_done.add(db)


def _store(store_name):
    store = str(store_name or "").strip()
    if not store or len(store) > 50:
        raise ValueError("Pick a store first.")
    return store


def _iso(v):
    return v.isoformat() if v else None


def _loads(v):
    try:
        return json.loads(v) if v else []
    except ValueError:
        return []


# ---- matching (pure) -------------------------------------------------------------

def stock_index(rows):
    """Index the store's in-stock supplier rows once per check.
    rows: dicts {supplier_code, supplier_product_code, name, stock, mrp, rate, as_of, store_product_code}."""
    from modules.product_mapping.normalization import normalize_product_name as norm

    idx = {"by_code": collections.defaultdict(list), "by_pair": {}, "by_name": collections.defaultdict(list),
           "by_prefix": collections.defaultdict(list), "rows": {}}
    for r in rows:
        key = f"{r['supplier_code']}|{r['supplier_product_code'] or r['name']}"
        if key in idx["rows"]:
            continue
        idx["rows"][key] = r
        if r.get("store_product_code"):
            idx["by_code"][str(r["store_product_code"]).strip()].append(key)
        if r.get("supplier_product_code"):
            idx["by_pair"][(r["supplier_code"], str(r["supplier_product_code"]).strip())] = key
        n = norm(r["name"] or "")
        if n:
            idx["by_name"][n].append(key)
            idx["by_prefix"][n[:4]].append({"product_code": key, "product_name": r["name"], "mrp": r.get("mrp")})
    return idx


def match_item(item, idx, pairs=()):
    """(found, possible) supplier rows for one watched product.
    item: {product_code, product_name, mrp}; pairs: [(supplier_code, supplier_product_code)]
    from SupplierProductMatch for this product."""
    from rapidfuzz import fuzz

    from modules.product_mapping import matcher
    from modules.product_mapping.normalization import normalize_product_name as norm

    n = norm(item.get("product_name") or "")

    def plausible(key):
        # A code link is only as good as the codes: portal ids that are not the
        # supplier's bill codes (srisaradha.in) map to unrelated products.
        other = norm(idx["rows"][key]["name"] or "")
        return bool(n and other) and fuzz.partial_ratio(n, other) >= LINK_MIN_SIMILARITY

    found = {}
    for key in idx["by_code"].get(str(item["product_code"]), []):
        if plausible(key):
            found.setdefault(key, "linked")
    for sup, spc in pairs:
        key = idx["by_pair"].get((sup, str(spc).strip()))
        if key and plausible(key):
            found.setdefault(key, "mapped")
    for key in idx["by_name"].get(n, []) if n else []:
        found.setdefault(key, "same name")
    possible = []
    if n:
        for c in matcher.find_candidates(item["product_name"], idx["by_prefix"].get(n[:4], []), limit=6):
            key, score = c["target_product_code"], float(c.get("total_score") or 0)
            if key in found:
                continue
            if score >= AUTO_SCORE:
                found[key] = "close name"
            elif score >= SUGGEST_SCORE and len(possible) < 3:
                possible.append((key, score))

    def out(key, how, score=None):
        r = idx["rows"][key]
        return {"key": key, "supplier_code": r["supplier_code"], "supplier_product_code": r["supplier_product_code"],
                "name": r["name"], "stock": r["stock"], "mrp": r.get("mrp"), "rate": r.get("rate"),
                "as_of": r.get("as_of"), "how": how, **({"score": round(score)} if score is not None else {})}

    found_rows = sorted((out(k, h) for k, h in found.items()), key=lambda x: -(x["stock"] or 0))
    return found_rows, [out(k, "possible", s) for k, s in possible]


def new_keys(found, seen_keys):
    seen = set(filter(None, (seen_keys or "").split(",")))
    return [f for f in found if f["key"] not in seen]


# ---- database reads -----------------------------------------------------------------

def _supplier_names(cur, store):
    names = {}
    for code, unified, name in cur.execute(
            "SELECT RTRIM(suppliercode), RTRIM(UnifiedSupplierCODE), LTRIM(RTRIM(SupplierNAME)) FROM dbo.OrderSuppliers "
            "WHERE storename = ?", store).fetchall():
        for c in (code, unified):
            if c and c not in names and name:
                names[c] = name
    return names


def _stock_rows(cur, store):
    since = datetime.date.today() - datetime.timedelta(days=FRESH_DAYS)
    rows = cur.execute(
        "SELECT RTRIM(suppliercode), RTRIM(supplierproductcode), supplierproductname, stock, mrp, ptr, transactiondate, "
        "StoreProductCode FROM dbo.SupplierStock WHERE storename = ? AND stock > 0 AND transactiondate >= ?",
        store, since).fetchall()
    return [{"supplier_code": r[0], "supplier_product_code": r[1], "name": " ".join(str(r[2] or "").split()),
             "stock": float(r[3] or 0), "mrp": float(r[4]) if r[4] is not None else None,
             "rate": float(r[5]) if r[5] is not None else None, "as_of": _iso(r[6]), "store_product_code": r[7]}
            for r in rows if r[2]]


def _stock_sig(cur, store):
    r = cur.execute("SELECT COUNT(*), MAX(transactiondate) FROM dbo.SupplierStock WHERE storename = ?", store).fetchone()
    return f"{int(r[0] or 0)}|{_iso(r[1]) or ''}"


def _pairs(cur, store, codes):
    out = collections.defaultdict(list)
    codes = [int(c) for c in codes]
    for i in range(0, len(codes), 500):
        part = codes[i:i + 500]
        for sup, spc, pc in cur.execute(
                f"SELECT RTRIM(SupplierCode), RTRIM(SupplierProductCode), CAST(ProductCode AS BIGINT) FROM dbo.SupplierProductMatch "
                f"WHERE StoreName = ? AND ProductCode IN ({', '.join('?' for _ in part)})", store, *part).fetchall():
            out[int(pc)].append((sup, spc))
    return out


def stores():
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute("SELECT RTRIM(StoreName) FROM dbo.Stores WHERE IsActive = 1 ORDER BY StoreName").fetchall()
    return [r[0] for r in rows if r[0]]


# ---- auto add / close -------------------------------------------------------------------

_NOT_SUPPLIED_SQL = """
SELECT CAST(cur.ProductCode AS BIGINT), cur.ProductName, s.OrSupplierCode, s.OrSupplier, s.OrderId, s.WantedDate
FROM dbo.OrderManagement cur
CROSS APPLY (SELECT TOP 1 x.OrSupplierCode, x.OrSupplier, x.OrderId, x.WantedDate FROM (
        SELECT StoreName, ProductCode, OrSupplierCode, OrSupplier, OrderId, WantedDate, OrQty, Status FROM dbo.OrderManagementBackup
        UNION ALL
        SELECT StoreName, ProductCode, OrSupplierCode, OrSupplier, OrderId, WantedDate, OrQty, Status FROM dbo.OrderManagement) x
    WHERE x.StoreName = cur.StoreName AND x.ProductCode = cur.ProductCode AND x.Status = '1' AND x.OrQty > 0
      AND x.WantedDate >= DATEADD(day, ?, CAST(GETDATE() AS date))
      AND CAST(x.WantedDate AS date) <= DATEADD(day, ?, CAST(GETDATE() AS date))
      AND NOT EXISTS (SELECT 1 FROM dbo.PurchaseTrans pt WHERE pt.StoreName = x.StoreName AND pt.ProductCode = x.ProductCode
                      AND pt.InvoiceSeries = 'IV' AND pt.grndate >= CAST(x.WantedDate AS date))
    ORDER BY x.WantedDate) s
WHERE cur.StoreName = ? AND cur.TotalStock <= 0
  AND NOT EXISTS (SELECT 1 FROM dbo.SupplyWatchItem w WHERE w.StoreName = cur.StoreName
                  AND w.ProductCode = CAST(cur.ProductCode AS BIGINT)
                  AND (w.Status <> 'CLOSED' OR w.ClosedAt >= s.WantedDate
                       OR (w.CloseReason IN ('NOT_NEEDED', 'DISCONTINUED') AND w.ClosedAt >= DATEADD(day, -30, GETDATE()))))
"""


def auto_add(store_name):
    """Add the store's not-supplied nil lines. Returns how many were added."""
    store = _store(store_name)
    ensure_schema()
    with database.get_central_connection(timeout=30) as conn:
        cur = conn.cursor()
        rows = cur.execute(_NOT_SUPPLIED_SQL, -LOOKBACK_DAYS, -WATCH_AFTER_DAYS, store).fetchall()
        added = 0
        for pc, name, sup_code, sup_name, order_id, wanted in rows:
            added += cur.execute(
                "INSERT INTO dbo.SupplyWatchItem (StoreName, ProductCode, ProductName, Source, SupplierCode, SupplierName, "
                "OrderId, OrderedAt, AddedBy) SELECT ?, ?, ?, 'AUTO', ?, ?, ?, ?, ? "
                "WHERE NOT EXISTS (SELECT 1 FROM dbo.SupplyWatchItem WHERE StoreName = ? AND ProductCode = ? AND Status <> 'CLOSED')",
                store, int(pc), (name or "").strip()[:200], (sup_code or "").strip()[:100] or None,
                (sup_name or "").strip()[:200] or None, int(order_id) if order_id else None, wanted, ACTOR,
                store, int(pc)).rowcount
        conn.commit()
    if added:
        logger.info("[SUPPLY_WATCH] %s: %d not-supplied items added", store, added)
    return added


def auto_close(cur, store):
    """Close items the store has received (GRN) or holds again."""
    n = cur.execute(
        "UPDATE w SET Status = 'CLOSED', ClosedAt = SYSDATETIME(), ClosedBy = ?, CloseReason = 'RECEIVED' "
        "FROM dbo.SupplyWatchItem w WHERE w.StoreName = ? AND w.Status <> 'CLOSED' AND EXISTS ("
        "  SELECT 1 FROM dbo.PurchaseTrans pt WHERE pt.StoreName = w.StoreName AND pt.ProductCode = w.ProductCode "
        "  AND pt.InvoiceSeries = 'IV' AND pt.grndate >= CAST(COALESCE(w.OrderedAt, w.AddedAt) AS date) "
        "  AND pt.grndate >= CAST(w.AddedAt AS date))", ACTOR, store).rowcount
    n += cur.execute(
        "UPDATE w SET Status = 'CLOSED', ClosedAt = SYSDATETIME(), ClosedBy = ?, CloseReason = 'IN_STOCK' "
        "FROM dbo.SupplyWatchItem w JOIN dbo.Products p ON p.StoreName = w.StoreName AND p.ProductCode = w.ProductCode "
        "WHERE w.StoreName = ? AND w.Status <> 'CLOSED' AND p.TotalStock > 0", ACTOR, store).rowcount
    return n


# ---- the check ----------------------------------------------------------------------------

def check(store_name):
    """Look every open item of the store up in its supplier stock."""
    store = _store(store_name)
    ensure_schema()
    with _check_lock, database.get_central_connection(timeout=30) as conn:
        cur = conn.cursor()
        closed = auto_close(cur, store)
        conn.commit()
        items = cur.execute(
            "SELECT w.Id, w.ProductCode, w.ProductName, w.SeenKeys, w.Status, w.AvailableSince, p.MRP "
            "FROM dbo.SupplyWatchItem w LEFT JOIN dbo.Products p ON p.StoreName = w.StoreName AND p.ProductCode = w.ProductCode "
            "WHERE w.StoreName = ? AND w.Status <> 'CLOSED'", store).fetchall()
        sig = _stock_sig(cur, store)
        found_n = 0
        if items:
            names = _supplier_names(cur, store)
            idx = stock_index(_stock_rows(cur, store))
            pairs = _pairs(cur, store, [r[1] for r in items])
            for wid, pc, pname, seen, status, since, mrp in items:
                found, possible = match_item({"product_code": int(pc), "product_name": pname, "mrp": mrp}, idx, pairs.get(int(pc), ()))
                for f in found + possible:
                    f["supplier_name"] = names.get(f["supplier_code"], f["supplier_code"])
                fresh = new_keys(found, seen)
                new_status = AVAILABLE if fresh else WATCHING
                found_n += bool(fresh)
                cur.execute(
                    "UPDATE dbo.SupplyWatchItem SET Status = ?, CheckedAt = SYSDATETIME(), FoundJson = ?, PossibleJson = ?, "
                    "AvailableSince = CASE WHEN ? = 'AVAILABLE' THEN COALESCE(AvailableSince, SYSDATETIME()) ELSE NULL END, "
                    "NotifiedAt = CASE WHEN ? = 'AVAILABLE' THEN NotifiedAt ELSE NULL END WHERE Id = ?",
                    new_status, json.dumps(found) if found else None, json.dumps(possible) if possible else None,
                    new_status, new_status, wid)
        cur.execute(
            "MERGE dbo.SupplyWatchState AS t USING (SELECT ? AS StoreName) s ON t.StoreName = s.StoreName "
            "WHEN MATCHED THEN UPDATE SET StockSig = ?, LastCheck = SYSDATETIME() "
            "WHEN NOT MATCHED THEN INSERT (StoreName, StockSig, LastCheck) VALUES (?, ?, SYSDATETIME());",
            store, sig, store, sig)
        conn.commit()
    return {"store_name": store, "open": len(items), "available": found_n, "closed": closed}


# ---- PM actions --------------------------------------------------------------------------

_COLS = ("Id, StoreName, ProductCode, ProductName, Source, SupplierCode, SupplierName, OrderId, OrderedAt, Note, Status, "
         "AddedAt, AddedBy, CheckedAt, AvailableSince, FoundJson, PossibleJson, NotifiedAt, ClosedAt, ClosedBy, CloseReason, CloseNote")


def _row(r):
    found, possible = _loads(r[15]), _loads(r[16])
    return {
        "id": int(r[0]), "store_name": r[1], "product_code": int(r[2]), "product_name": r[3], "source": r[4],
        "supplier_code": r[5], "supplier_name": r[6], "order_id": str(r[7]) if r[7] else None, "ordered_at": _iso(r[8]),
        "note": r[9], "status": r[10], "added_at": _iso(r[11]), "added_by": r[12], "checked_at": _iso(r[13]),
        "available_since": _iso(r[14]), "found": found, "possible": possible, "notified_at": _iso(r[17]),
        "closed_at": _iso(r[18]), "closed_by": r[19], "close_reason": r[20],
        "close_reason_label": CLOSE_REASONS.get(r[20] or "", r[20]), "close_note": r[21],
        "days_waiting": (datetime.date.today() - (r[8] or r[11]).date()).days if (r[8] or r[11]) else None,
    }


def list_items(store_name, include_closed_days=0):
    store = _store(store_name)
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        rows = cur.execute(
            f"SELECT {_COLS} FROM dbo.SupplyWatchItem WHERE StoreName = ? AND (Status <> 'CLOSED' OR ClosedAt >= DATEADD(day, ?, SYSDATETIME())) "
            "ORDER BY CASE Status WHEN 'AVAILABLE' THEN 0 WHEN 'WATCHING' THEN 1 ELSE 2 END, AvailableSince DESC, AddedAt",
            store, -max(0, int(include_closed_days))).fetchall()
        state = cur.execute("SELECT LastCheck, LastAlert FROM dbo.SupplyWatchState WHERE StoreName = ?", store).fetchone()
        fresh = cur.execute(
            "SELECT RTRIM(suppliercode), MAX(transactiondate), COUNT(*) FROM dbo.SupplierStock WHERE storename = ? GROUP BY suppliercode",
            store).fetchall()
        names = _supplier_names(cur, store)
    return {
        "store_name": store, "items": [_row(r) for r in rows],
        "last_check": _iso(state[0]) if state else None, "last_alert": _iso(state[1]) if state else None,
        "supplier_lists": sorted(({"supplier_code": c, "supplier_name": names.get(c, c), "as_of": _iso(d), "rows": int(n)}
                                  for c, d, n in fresh), key=lambda x: x["as_of"] or "", reverse=True),
        "fresh_days": FRESH_DAYS, "watch_after_days": WATCH_AFTER_DAYS, "reasons": {k: CLOSE_REASONS[k] for k in PM_REASONS},
    }


def get_item(item_id):
    with database.get_central_connection() as conn:
        r = conn.cursor().execute(f"SELECT {_COLS} FROM dbo.SupplyWatchItem WHERE Id = ?", int(item_id)).fetchone()
    if not r:
        raise LookupError("Item not found.")
    return _row(r)


def add_item(store_name, product_code, note=None, actor=None):
    store = _store(store_name)
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        p = cur.execute("SELECT TOP 1 ProductName FROM dbo.Products WHERE StoreName = ? AND ProductCode = ?",
                        store, int(product_code)).fetchone()
        if not p:
            raise LookupError("Product not found in this store.")
        if cur.execute("SELECT 1 FROM dbo.SupplyWatchItem WHERE StoreName = ? AND ProductCode = ? AND Status <> 'CLOSED'",
                       store, int(product_code)).fetchone():
            raise ValueError("This product is already on the watch list.")
        last = cur.execute(
            "SELECT TOP 1 OrSupplierCode, OrSupplier, OrderId, WantedDate FROM dbo.OrderManagementBackup "
            "WHERE StoreName = ? AND ProductCode = ? AND Status = '1' AND OrQty > 0 AND WantedDate >= DATEADD(day, ?, GETDATE()) "
            "ORDER BY WantedDate DESC", store, int(product_code), -LOOKBACK_DAYS).fetchone()
        cur.execute(
            "INSERT INTO dbo.SupplyWatchItem (StoreName, ProductCode, ProductName, Source, SupplierCode, SupplierName, OrderId, "
            "OrderedAt, Note, AddedBy) VALUES (?, ?, ?, 'MANUAL', ?, ?, ?, ?, ?, ?)",
            store, int(product_code), (p[0] or "").strip()[:200],
            (last[0] or "").strip()[:100] or None if last else None, (last[1] or "").strip()[:200] or None if last else None,
            int(last[2]) if last and last[2] else None, last[3] if last else None,
            (note or "").strip()[:300] or None, (actor or "")[:128] or None)
        conn.commit()
    check(store)
    return list_items(store)


def close_item(store_name, item_id, reason, note=None, actor=None):
    store = _store(store_name)
    reason = str(reason or "").strip().upper()
    if reason not in PM_REASONS:
        raise ValueError(f"Reason must be one of {', '.join(PM_REASONS)}.")
    if reason == "OTHER" and not (note or "").strip():
        raise ValueError("Write a short note for 'Other'.")
    with database.get_central_connection() as conn:
        n = conn.cursor().execute(
            "UPDATE dbo.SupplyWatchItem SET Status = 'CLOSED', ClosedAt = SYSDATETIME(), ClosedBy = ?, CloseReason = ?, "
            "CloseNote = ? WHERE Id = ? AND StoreName = ? AND Status <> 'CLOSED'",
            (actor or "")[:128] or None, reason, (note or "").strip()[:300] or None, int(item_id), store).rowcount
        conn.commit()
    if not n:
        raise LookupError("Item not found or already closed.")
    return get_item(item_id)


def keep_watching(store_name, item_id, actor=None):
    """The suppliers shown now are of no use: ignore them until another one has it."""
    store = _store(store_name)
    item = get_item(item_id)
    if item["store_name"].strip().upper() != store.upper() or item["status"] == CLOSED:
        raise LookupError("Item not found or already closed.")
    seen = ",".join(sorted({f["key"] for f in item["found"]}))[:1000]
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            "UPDATE dbo.SupplyWatchItem SET Status = 'WATCHING', SeenKeys = ?, AvailableSince = NULL, NotifiedAt = NULL, "
            "Note = COALESCE(Note, ?) WHERE Id = ?", seen, f"kept watching by {actor}"[:300] if actor else None, int(item_id))
        conn.commit()
    return get_item(item_id)


def confirm_match(store_name, item_id, supplier_code, supplier_product_code, supplier_product_name, actor=None):
    """The PM confirms a possible portal match: it becomes a SupplierProductMatch pair."""
    from modules.legacy_order import supplier_match_review

    store = _store(store_name)
    item = get_item(item_id)
    if item["store_name"].strip().upper() != store.upper():
        raise LookupError("Item not found.")
    supplier_match_review.confirm(store, supplier_code, supplier_product_code, supplier_product_name,
                                  item["product_code"], actor=actor)
    check(store)
    return get_item(item_id)


def search_products(store_name, q, limit=20):
    store = _store(store_name)
    text = " ".join(str(q or "").split())
    if len(text) < 2:
        return []
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        if text.isdigit():
            rows = cur.execute("SELECT TOP 5 CAST(ProductCode AS BIGINT), ProductName, TotalStock, SaleUnit FROM dbo.Products "
                               "WHERE StoreName = ? AND ProductCode = ?", store, int(text)).fetchall()
        else:
            rows = cur.execute(f"SELECT TOP {int(limit)} CAST(ProductCode AS BIGINT), ProductName, TotalStock, SaleUnit FROM dbo.Products "
                               "WHERE StoreName = ? AND ProductName LIKE ? AND (isActive = 1 OR isActive IS NULL) ORDER BY ProductName",
                               store, f"{text}%").fetchall()
    return [{"product_code": int(r[0]), "product_name": (r[1] or "").strip(), "stock": float(r[2] or 0),
             "sale_unit": float(r[3] or 1)} for r in rows]


def alerts_for(stores_):
    """Open AVAILABLE items of these stores (current tenant) for the MediQ pop-up."""
    ensure_schema()
    stores_ = [s for s in (stores_ or []) if s]
    if not stores_:
        return []
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            f"SELECT {_COLS} FROM dbo.SupplyWatchItem WHERE Status = 'AVAILABLE' AND StoreName IN ({', '.join('?' for _ in stores_)}) "
            "ORDER BY StoreName, AvailableSince DESC", *stores_).fetchall()
    return [_row(r) for r in rows]


# ---- WhatsApp alert -----------------------------------------------------------------------

def _short(s, n):
    s = " ".join(str(s or "").split())
    return s if len(s) <= n else s[:n - 1] + "…"


def supplier_short(name):
    """'SHREE AMMAN PHARMA INDIA (P) LTD' -> 'Shree Amman Pharma'."""
    s = re.sub(r"\(P\)|\b(?:PVT|LTD|PRIVATE|LIMITED|INDIA|DISTRIBUTORS?|AGENCIES|AGENCY)\b\.?", " ", str(name or "").upper())
    return _short(" ".join(s.split()).title(), 20)


def alert_text(store_name, items, limit=1000):
    head = f"{store_name} - not-supplied items now in stock at suppliers ({len(items)}):"
    tail = "Open MediQ > Supply Watch: order it, or remove it with a reason."
    lines, used = [], len(head) + len(tail) + 30
    for i, it in enumerate(items, 1):
        sups = ", ".join(f"{supplier_short(f.get('supplier_name') or f['supplier_code'])} {int(f['stock']) if f['stock'] > 1 else 'avl'}"
                         for f in it["found"][:3])
        line = f"{i}. {_short(it['product_name'], 30)} - {sups}"
        if used + len(line) + 1 > limit:
            lines.append(f"+{len(items) - i + 1} more")
            break
        lines.append(line)
        used += len(line) + 1
    return "\n".join([head, *lines, tail])


def _targets(store):
    from modules.legacy_order import auto_order_entry

    own = auto_order_entry.get_message_setting(store, MESSAGE_TYPE)
    if own["enabled"] and own["targets"]:
        return own["targets"]
    if own["targets"] and not own["enabled"]:
        return []        # turned off on purpose
    order = auto_order_entry.get_message_setting(store, "ORDER_GENERATED")
    return order["targets"] if order["enabled"] else []


def queue_alert(store_name):
    """Once a day: queue the store's new AVAILABLE items as one WhatsApp text per target."""
    from modules.legacy_order import morning_alert

    store = _store(store_name)
    today = datetime.date.today()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        claimed = cur.execute(
            "MERGE dbo.SupplyWatchState AS t USING (SELECT ? AS StoreName) s ON t.StoreName = s.StoreName "
            "WHEN MATCHED AND (t.LastAlert IS NULL OR t.LastAlert < ?) THEN UPDATE SET LastAlert = ? "
            "WHEN NOT MATCHED THEN INSERT (StoreName, LastAlert) VALUES (?, ?);",
            store, today, today, store, today).rowcount
        conn.commit()
        if not claimed:
            return 0
        rows = cur.execute(f"SELECT {_COLS} FROM dbo.SupplyWatchItem WHERE StoreName = ? AND Status = 'AVAILABLE' "
                           "AND NotifiedAt IS NULL ORDER BY AvailableSince", store).fetchall()
    items = [_row(r) for r in rows]
    if not items:
        return 0
    targets = _targets(store)
    text = alert_text(store, items)
    for i, t in enumerate(targets[:5]):
        morning_alert.queue(store, today, f"WATCH{i}", t["name"], text)
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            f"UPDATE dbo.SupplyWatchItem SET NotifiedAt = SYSDATETIME() WHERE Id IN ({', '.join('?' for _ in items)})",
            *[it["id"] for it in items])
        conn.commit()
    logger.info("[SUPPLY_WATCH] %s: alert for %d items to %d targets", store, len(items), len(targets))
    return len(items)


# ---- background loop ------------------------------------------------------------------------

def _claim_auto_add(store, today):
    with database.get_central_connection() as conn:
        n = conn.cursor().execute(
            "MERGE dbo.SupplyWatchState AS t USING (SELECT ? AS StoreName) s ON t.StoreName = s.StoreName "
            "WHEN MATCHED AND (t.LastAutoAdd IS NULL OR t.LastAutoAdd < ?) THEN UPDATE SET LastAutoAdd = ? "
            "WHEN NOT MATCHED THEN INSERT (StoreName, LastAutoAdd) VALUES (?, ?);",
            store, today, today, store, today).rowcount
        conn.commit()
    return bool(n)


def _needs_check(store):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        st = cur.execute("SELECT StockSig, LastCheck FROM dbo.SupplyWatchState WHERE StoreName = ?", store).fetchone()
        if not st or not st[1] or st[1] < datetime.datetime.now() - datetime.timedelta(hours=RECHECK_HOURS):
            return True
        return st[0] != _stock_sig(cur, store)


def tick(now=None):
    from modules.legacy_order import morning_order

    now = now or datetime.datetime.now()
    alert_at = datetime.datetime.strptime(ALERT_AT, "%H:%M").time()
    add_at = datetime.datetime.strptime(ADD_AT, "%H:%M").time()
    for t in morning_order.tenants():
        with morning_order._in_tenant(t["tenant_id"]):
            try:
                ensure_schema()
                for store in stores():
                    try:
                        added = 0
                        if now.time() >= add_at and _claim_auto_add(store, now.date()):
                            added = auto_add(store)
                        if added or _needs_check(store):
                            check(store)
                        if now.time() >= alert_at:
                            queue_alert(store)
                    except Exception:
                        logger.exception("[SUPPLY_WATCH] %s %s failed", t.get("database"), store)
            except Exception:
                logger.exception("[SUPPLY_WATCH] %s failed", t.get("database"))


def _loop():
    time.sleep(300)
    while True:
        try:
            tick()
        except Exception:
            logger.exception("[SUPPLY_WATCH] tick failed")
        time.sleep(max(5, CHECK_MINUTES) * 60)


_started = False


def start_background_loop():
    global _started
    if not ENABLED or _started:
        return False
    _started = True
    threading.Thread(target=_loop, name="supply-watch", daemon=True).start()
    print(f"[SUPPLY_WATCH] not-supplied watch list started (every {CHECK_MINUTES} min, alert {ALERT_AT})")
    return True
