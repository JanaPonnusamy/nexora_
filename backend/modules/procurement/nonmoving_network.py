"""Deep non-moving check across the whole tenant for one product, for the
Procurement review (owner request 2026-11-29).

When a PM reviews a product, every OTHER active store of the tenant that holds
the same product (Common Product Mapping) is checked:

* class by days since the last valid sale -- the Non-Moving Stock Analysis
  bands (30/60/90/180/365): Active, Slow, Very slow, Non-moving risk,
  Non-moving, Dead; no sale at all = Never sold (or New when received in the
  last 90 days -- never treated as dead stock);
* OVERSTOCK: still selling, but holding more than 90 days of its own sales;
* batches: cost / MRP value, expired qty, qty expiring within 90 days, the
  nearest good expiry;
* free qty = stock - expired - that store's own need (its 90-day average x
  the cover days, default 18) - qty already promised by open transfer requests.

Stores that can give (free > 0 and Non-moving risk or worse, Never sold, or
Overstock) come first. Read-only; the transfer itself is made by
legacy_order.store_transfer, which re-checks the free qty through here.
"""
from __future__ import annotations

import logging
import math
from datetime import date, datetime, timedelta

from config.database import get_connection
from modules.procurement import intelligence_repository as intel_repo
from modules.procurement import suggestion_repository as repo
from modules.procurement._dbutil import rows_to_dicts as _rows_to_dicts, stringify as _stringify

logger = logging.getLogger("procurement.nonmoving_network")

WINDOW_DAYS = 90
NEAR_EXPIRY_DAYS = 90
OVERSTOCK_DAYS = 90
NEW_DAYS = 90
BANDS = ((30, "ACTIVE"), (60, "SLOW"), (90, "VERY_SLOW"), (180, "NM_RISK"), (365, "NON_MOVING"))
CLASS_LABEL = {
    "ACTIVE": "Active",
    "SLOW": "Slow moving",
    "VERY_SLOW": "Very slow",
    "NM_RISK": "Non-moving risk",
    "NON_MOVING": "Non-moving",
    "DEAD": "Dead stock",
    "NO_SALES": "Never sold",
    "NEW": "New - no sale yet",
    "OVERSTOCK": "Overstock",
}
GIVING = {"NM_RISK", "NON_MOVING", "DEAD", "NO_SALES", "OVERSTOCK"}
# Lower = shown first among the stores that can give.
CLASS_ORDER = {"DEAD": 0, "NON_MOVING": 1, "NO_SALES": 2, "NM_RISK": 3, "OVERSTOCK": 4,
               "VERY_SLOW": 5, "SLOW": 6, "NEW": 7, "ACTIVE": 8}


def _num(v):
    try:
        return float(v) if v is not None and v != "" else 0.0
    except (TypeError, ValueError):
        return 0.0


def _date(v):
    if not v:
        return None
    if isinstance(v, datetime):
        return v.date()
    if isinstance(v, date):
        return v
    try:
        return datetime.fromisoformat(str(v)[:19]).date()
    except ValueError:
        return None


def classify(stock, sold, days_since_sale, days_since_purchase):
    """Class of one store's holding (see module docstring)."""
    if days_since_sale is None:
        if days_since_purchase is not None and days_since_purchase <= NEW_DAYS:
            return "NEW"
        return "NO_SALES"
    klass = "DEAD"
    for limit, name in BANDS:
        if days_since_sale <= limit:
            klass = name
            break
    if klass in ("ACTIVE", "SLOW", "VERY_SLOW") and sold > 0:
        held_days = stock / (sold / WINDOW_DAYS)
        if held_days > OVERSTOCK_DAYS:
            return "OVERSTOCK"
    return klass


def free_units(stock, expired, sold, cover_days, reserved):
    need = math.ceil(sold / WINDOW_DAYS * cover_days) if sold > 0 else 0
    return need, max(0.0, stock - expired - need - reserved)


def batch_facts(tenant_id, pairs):
    """Per (store_id, product_code): batch value and expiry picture."""
    if not pairs:
        return {}
    today = date.today()
    near = today + timedelta(days=NEAR_EXPIRY_DAYS)
    values = ", ".join(["(?, ?)"] * len(pairs))
    params = [x for pair in pairs for x in (pair[0], str(pair[1]))]
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""
            WITH pairs(store_id, code) AS (
                SELECT CAST(v.store_id AS UNIQUEIDENTIFIER), TRY_CAST(v.code AS INT)
                FROM (VALUES {values}) v(store_id, code)
            )
            SELECT CAST(b.store_id AS VARCHAR(36))     AS store_id,
                   CAST(b.ProductCode AS VARCHAR(100)) AS product_code,
                   SUM(CASE WHEN b.Stock > 0 THEN COALESCE(b.GrsStkValueatCost,
                        b.Stock * COALESCE(NULLIF(b.ItemCost, 0), b.PurchasePrice) / NULLIF(b.SaleUnit, 0), 0)
                       ELSE 0 END)                                                     AS cost_value,
                   SUM(CASE WHEN b.Stock > 0 THEN ISNULL(b.Stock * b.MRP / NULLIF(b.SaleUnit, 0), 0)
                       ELSE 0 END)                                                     AS mrp_value,
                   SUM(CASE WHEN b.Stock > 0 AND b.ExpiryDate < ? THEN b.Stock ELSE 0 END) AS expired_qty,
                   SUM(CASE WHEN b.Stock > 0 AND b.ExpiryDate >= ? AND b.ExpiryDate < ?
                            THEN b.Stock ELSE 0 END)                                  AS near_expiry_qty,
                   MIN(CASE WHEN b.Stock > 0 AND b.ExpiryDate >= ? THEN b.ExpiryDate END) AS earliest_expiry,
                   SUM(CASE WHEN b.Stock > 0 THEN 1 ELSE 0 END)                       AS batch_count,
                   MAX(b.SaleUnit)                                                     AS sale_unit
            FROM pairs
            INNER JOIN sync.Batches b
                ON b.tenant_id = ? AND b.store_id = pairs.store_id AND b.ProductCode = pairs.code
            GROUP BY b.store_id, b.ProductCode
            """,
            (*params, today, today, near, today, tenant_id),
        )
        rows = [_stringify(r) for r in _rows_to_dicts(cur)]
    finally:
        conn.close()
    return {(str(r["store_id"]).upper(), str(r["product_code"])): r for r in rows}


def _reserved_out(pairs):
    """Units already promised by OPEN transfer requests, per (store_id, code)."""
    try:
        from modules.legacy_order import store_transfer
        return store_transfer.reserved_units(pairs)
    except Exception:  # noqa: BLE001 - the panel still shows without it
        logger.exception("open transfer lookup failed")
        return {}


def _holding_rows(facts, batches, reserved, meta, cover_days, guard_days=None):
    """One row per store holding the product (stock > 0). guard_days: the
    sister-stock control also counts a holding with no sale for more than this
    many days (Very slow, 61-90) as one that can give."""
    today = date.today()
    rows = []
    for f in facts:
        stock = _num(f.get("stock"))
        if stock <= 0:
            continue
        sid = str(f["store_id"]).upper()
        code = str(f["product_code"])
        s = meta.get(sid, {})
        b = batches.get((sid, code), {})
        sold = max(0.0, _num(f.get("window_sales_qty")))
        last_sale = _date(f.get("last_sale_date"))
        last_purchase = _date(f.get("last_purchase_date"))
        days_sale = (today - last_sale).days if last_sale else None
        days_purchase = (today - last_purchase).days if last_purchase else None
        klass = classify(stock, sold, days_sale, days_purchase)
        expired = _num(b.get("expired_qty"))
        held = reserved.get((sid, code), 0.0)
        need, free = free_units(stock, expired, sold, cover_days, held)
        can_give = free > 0 and (klass in GIVING or (
            guard_days is not None and days_sale is not None and days_sale > guard_days and klass != "NEW"))
        rows.append({
            "store_id": f["store_id"],
            "store_code": s.get("store_code"),
            "store_name": s.get("store_name"),
            "product_code": code,
            "product_name": f.get("product_name"),
            "stock": stock,
            "window_sales_qty": sold,
            "avg_daily": round(sold / WINDOW_DAYS, 3),
            "held_days": round(stock / (sold / WINDOW_DAYS)) if sold > 0 else None,
            "last_sale_date": f.get("last_sale_date"),
            "days_since_sale": days_sale,
            "last_purchase_date": f.get("last_purchase_date"),
            "class": klass,
            "class_label": CLASS_LABEL[klass],
            "own_need": need,
            "reserved": held,
            "expired_qty": expired,
            "near_expiry_qty": _num(b.get("near_expiry_qty")),
            "earliest_expiry": b.get("earliest_expiry"),
            "cost_value": round(_num(b.get("cost_value")), 2),
            "mrp_value": round(_num(b.get("mrp_value")), 2),
            "sale_unit": _num(b.get("sale_unit")) or None,
            "free_qty": free,
            "can_give": can_give,
        })
    return rows


def product_network(tenant_id, store_id, product_code, cover_days=18, guard_days=None):
    """Every other store's holding of this product, deepest non-moving first."""
    cover_days = max(1, min(int(cover_days or 18), 120))
    stores = [s for s in intel_repo.list_active_stores(tenant_id)
              if str(s["store_id"]).upper() != str(store_id).upper()]
    out = {"product_code": str(product_code), "cover_days": cover_days, "stores": [],
           "total_free": 0.0, "giving_stores": 0}
    if not stores:
        return out
    mapped = intel_repo.resolve_mapped_stores(tenant_id, store_id, product_code, [s["store_id"] for s in stores])
    if not mapped:
        return out
    meta = {str(s["store_id"]).upper(): s for s in stores}
    pairs = [(sid, m["product_code"]) for sid, m in mapped.items()]
    facts = repo.store_product_facts(tenant_id, pairs, WINDOW_DAYS)
    try:
        batches = batch_facts(tenant_id, pairs)
    except Exception:  # noqa: BLE001
        logger.exception("batch facts failed (tenant=%s product=%s)", tenant_id, product_code)
        batches = {}
    reserved = _reserved_out(pairs)
    rows = _holding_rows(facts, batches, reserved, meta, cover_days, guard_days)
    rows.sort(key=lambda r: (not r["can_give"], CLASS_ORDER.get(r["class"], 9), -r["free_qty"], -r["stock"]))
    out["stores"] = rows
    out["total_free"] = sum(r["free_qty"] for r in rows if r["can_give"])
    out["giving_stores"] = sum(1 for r in rows if r["can_give"])
    return out


def free_for(tenant_id, to_store_id, product_code, from_store_id, cover_days=18, guard_days=None):
    """The network row of one giving store (None when it does not hold it)."""
    net = product_network(tenant_id, to_store_id, product_code, cover_days, guard_days)
    return next((r for r in net["stores"] if str(r["store_id"]).upper() == str(from_store_id).upper()), None)


def _chunks(items, size):
    for i in range(0, len(items), size):
        yield items[i:i + size]


def mapped_bulk(tenant_id, source_store_id, product_codes, store_ids):
    """resolve_mapped_stores for many products at once:
    {source code: {store_id upper: other store's product code}}."""
    out = {}
    if not product_codes or not store_ids:
        return out
    sids = [str(s) for s in store_ids]
    smarks = ", ".join(["?"] * len(sids))
    conn = get_connection()
    try:
        cur = conn.cursor()
        for part in _chunks([str(c) for c in product_codes], 800):
            marks = ", ".join(["?"] * len(part))
            cur.execute(
                f"""
                SELECT CAST(source_product_code AS VARCHAR(100)), CAST(target_store_id AS VARCHAR(36)),
                       CAST(target_product_code AS VARCHAR(100))
                FROM dbo.product_mapping
                WHERE tenant_id = ? AND is_deleted = 0 AND status IN ('AUTO', 'APPROVED')
                  AND source_store_id = ? AND source_product_code IN ({marks})
                  AND target_product_code IS NOT NULL AND target_store_id IN ({smarks})
                UNION
                SELECT CAST(target_product_code AS VARCHAR(100)), CAST(source_store_id AS VARCHAR(36)),
                       CAST(source_product_code AS VARCHAR(100))
                FROM dbo.product_mapping
                WHERE tenant_id = ? AND is_deleted = 0 AND status IN ('AUTO', 'APPROVED')
                  AND target_store_id = ? AND target_product_code IN ({marks})
                  AND source_product_code IS NOT NULL AND source_store_id IN ({smarks})
                """,
                (tenant_id, source_store_id, *part, *sids, tenant_id, source_store_id, *part, *sids),
            )
            for code, sid, other in cur.fetchall():
                out.setdefault(str(code), {}).setdefault(str(sid).upper(), str(other))
    finally:
        conn.close()
    return out


def network_bulk(tenant_id, store_id, product_codes, cover_days=18, guard_days=None, exclude_store_ids=()):
    """product_network for a whole order: {code: [holding rows, givers first]}.
    Only products some other store holds are returned. exclude_store_ids are
    never listed (the sister-stock control leaves the warehouse out)."""
    cover_days = max(1, min(int(cover_days or 18), 120))
    skip = {str(s).upper() for s in exclude_store_ids} | {str(store_id).upper()}
    stores = [s for s in intel_repo.list_active_stores(tenant_id) if str(s["store_id"]).upper() not in skip]
    if not stores or not product_codes:
        return {}
    meta = {str(s["store_id"]).upper(): s for s in stores}
    mapped = mapped_bulk(tenant_id, store_id, sorted({str(c) for c in product_codes}), list(meta))
    pairs, back = [], {}
    for code, by_store in mapped.items():
        for sid, other in by_store.items():
            pairs.append((sid, other))
            back.setdefault((sid, other), []).append(code)
    if not pairs:
        return {}
    facts, batches = [], {}
    for part in _chunks(pairs, 900):
        facts.extend(f for f in repo.store_product_facts(tenant_id, part, WINDOW_DAYS) if _num(f.get("stock")) > 0)
    held_pairs = [(str(f["store_id"]).upper(), str(f["product_code"])) for f in facts]
    for part in _chunks(held_pairs, 900):
        try:
            batches.update(batch_facts(tenant_id, part))
        except Exception:  # noqa: BLE001 - expired qty then counts as stock
            logger.exception("batch facts failed (tenant=%s)", tenant_id)
    reserved = _reserved_out(held_pairs)
    out = {}
    for row in _holding_rows(facts, batches, reserved, meta, cover_days, guard_days):
        for code in back.get((str(row["store_id"]).upper(), row["product_code"]), []):
            out.setdefault(code, []).append(row)
    for rows in out.values():
        rows.sort(key=lambda r: (not r["can_give"], CLASS_ORDER.get(r["class"], 9), -r["free_qty"], -r["stock"]))
    return out
