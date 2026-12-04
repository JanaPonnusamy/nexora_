"""End-of-day order summary image (owner request 2026-11-27): after 8 PM each
PM's app sends ONE image to the store's group from the PM's OWN WhatsApp
(Stock Client wa:setUser -- live only in their signed-in session):

    orders today, suppliers the order was placed with, lines skipped (set to
    0), lines assigned / still open, Pharma / Non-Pharma split, last bill,
    last GRN, and the busiest suppliers.

The PM's product type (Pharma / Non-Pharma, user_prefs) scopes the counts, so
two PMs of one store each send their own summary. HO only builds the image and
keeps the day log (dbo.DailySummaryLog) so a store/type/day is sent once;
the targets come from the store's DAILY_SUMMARY message setting (falling back
to ORDER_GENERATED's group).
"""
from __future__ import annotations

import datetime
import io
import logging

from modules.legacy_order import database, order_notice

logger = logging.getLogger(__name__)

SEND_AFTER = datetime.time(20, 0)
_SCHEMA_SQL = """
IF OBJECT_ID('dbo.DailySummaryLog', 'U') IS NULL
    CREATE TABLE dbo.DailySummaryLog (
        StoreName NVARCHAR(50) NOT NULL,
        RunDate DATE NOT NULL,
        ProductType VARCHAR(12) NOT NULL,
        SentBy NVARCHAR(100) NULL,
        SentAt DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        CONSTRAINT PK_DailySummaryLog PRIMARY KEY (StoreName, RunDate, ProductType)
    );
"""


def _type_key(product_type):
    t = str(product_type or "all").strip().lower().replace("_", " ")
    return {"pharma": "Pharma", "non pharma": "Non Pharma", "nonpharma": "Non Pharma"}.get(t, "All")


def _type_sql(key):
    if key == "Pharma":
        return " AND ProductTypeName = 'Pharma'"
    if key == "Non Pharma":
        return " AND ProductTypeName <> 'Pharma'"
    return ""


def collect(store_name, product_type="all", day=None):
    day = day or datetime.date.today()
    key = _type_key(product_type)
    midnight = datetime.datetime.combine(day, datetime.time())
    prefix = f"{day:%Y%m%d}"
    ts = _type_sql(key)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        union = ("(SELECT OrderId, Status, OrSupplierCode, OrSupplier, ProductTypeName, OrderQty, SkippedAt, Qtycheck FROM OrderManagement WHERE StoreName = ? "
                 "UNION ALL SELECT OrderId, Status, OrSupplierCode, OrSupplier, ProductTypeName, OrderQty, SkippedAt, Qtycheck FROM OrderManagementBackup WHERE StoreName = ?) o")
        # Lines of today's order(s) only (OrderId = generation time yyyyMMddHHmmss).
        base = f"{union} WHERE CAST(OrderId AS VARCHAR(20)) LIKE ? + '%'{ts}"
        args = (store_name, store_name, prefix)
        r = cur.execute(
            "SELECT COUNT(DISTINCT OrderId), COUNT(*), "
            "SUM(CASE WHEN ProductTypeName = 'Pharma' THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN ProductTypeName <> 'Pharma' THEN 1 ELSE 0 END), "
            "COUNT(DISTINCT CASE WHEN Status = 1 THEN OrSupplierCode END), "
            "SUM(CASE WHEN Status = 1 THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN SkippedAt IS NOT NULL THEN 1 ELSE 0 END), "
            "SUM(CASE WHEN Status = 0 AND SkippedAt IS NULL THEN 1 ELSE 0 END) "
            f"FROM {base}", *args).fetchone()
        top = cur.execute(
            f"SELECT TOP 5 OrSupplier, COUNT(*) FROM {base} AND Status = 1 AND OrSupplier IS NOT NULL "
            "GROUP BY OrSupplier ORDER BY COUNT(*) DESC", *args).fetchall()
        bill = cur.execute(
            "SELECT TOP 1 BNumber, COALESCE(Billtime, BillDate) FROM SaleInformation WHERE StoreName = ? ORDER BY BillDate DESC, Billtime DESC",
            store_name).fetchone()
        bills_today = cur.execute("SELECT COUNT(*) FROM SaleInformation WHERE StoreName = ? AND BillDate >= ?", store_name, midnight).fetchone()[0]
        grn = cur.execute(
            "SELECT TOP 1 Grnnumber, grndate FROM PurchaseTrans WHERE StoreName = ? AND InvoiceSeries = 'IV' ORDER BY grndate DESC, ID DESC",
            store_name).fetchone()
    n = [int(v or 0) for v in r]
    try:
        from modules.legacy_order import supplier_whatsapp

        org = supplier_whatsapp.organization_name(store_name)
        full = supplier_whatsapp.store_full_name(store_name)
    except Exception:
        org = None
        full = None
    return {
        "store_name": store_name, "organization": org, "store_full_name": full or None, "day": day, "product_type": key,
        "orders": n[0], "lines": n[1], "pharma": n[2], "non_pharma": n[3],
        "suppliers": n[4], "assigned": n[5], "skipped": n[6], "open": n[7],
        "top_suppliers": [(str(s or "").strip()[:28], int(c)) for s, c in top],
        "bills_today": int(bills_today or 0),
        "last_bill": str(bill[0]).strip() if bill else None, "last_bill_at": bill[1] if bill else None,
        "last_grn": str(grn[0]).strip() if grn and grn[0] is not None else None, "last_grn_at": grn[1] if grn else None,
    }


def render(info):
    from PIL import Image, ImageDraw

    W, PAD = order_notice.W, order_notice.PAD
    f_title, f_sub = order_notice._font(34, True), order_notice._font(18)
    f_big, f_label = order_notice._font(44, True), order_notice._font(16)
    f_sec, f_row, f_row_b, f_foot = (order_notice._font(17, True), order_notice._font(18),
                                      order_notice._font(18, True), order_notice._font(14))
    rows = [("Last bill", info["last_bill"] or "—", order_notice._fmt_at(info["last_bill_at"])),
            ("Last GRN", info["last_grn"] or "—", order_notice._fmt_at(info["last_grn_at"])),
            ("Bills today", str(info["bills_today"]), None)]
    tops = info["top_suppliers"]
    head_h, tile_h, row_h = 132, 150, 46
    height = (head_h + PAD + tile_h + 18 + tile_h + 24 + (34 + row_h * len(tops) + 20 if tops else 0)
              + 34 + row_h * len(rows) + 20 + 54)
    img = Image.new("RGB", (W, height), "white")
    d = ImageDraw.Draw(img)
    d.rectangle((0, 0, W, head_h), fill=order_notice.BRAND)
    # Headline = the STORE's own name ("Nathan Medicals C"), not the tenant name.
    title = info.get("store_full_name") or info["store_name"]
    d.text((PAD, 24), title[:48], font=f_title, fill="white")
    scope = "" if info["product_type"] == "All" else f"   ·   {info['product_type']}"
    d.text((PAD, 80), f"Day summary   ·   {info['day']:%d %b %Y}{scope}", font=f_sub, fill=(220, 245, 242))

    def tile(x0, y0, x1, y1, value, label, color, accent=None):
        d.rounded_rectangle((x0, y0, x1, y1), radius=14, fill=order_notice.CARD, outline=order_notice.RULE)
        if accent:
            d.rounded_rectangle((x0, y0, x0 + 8, y1), radius=4, fill=accent)
        d.text((x0 + 24, y0 + 22), str(value), font=f_big, fill=color)
        d.text((x0 + 24, y1 - 38), label, font=f_label, fill=order_notice.MUTED)

    gap = 18
    tw = (W - PAD * 2 - gap * 2) // 3
    ink, pharma, nonp, alert = order_notice.INK, order_notice.PHARMA, order_notice.NONPHARMA, order_notice.ALERT
    y = head_h + PAD
    tile(PAD, y, PAD + tw, y + tile_h, info["orders"], "Orders today", ink)
    tile(PAD + tw + gap, y, PAD + 2 * tw + gap, y + tile_h, info["suppliers"], "Suppliers ordered", ink)
    tile(PAD + 2 * (tw + gap), y, W - PAD, y + tile_h, info["lines"], "Products", ink)
    y += tile_h + gap
    tile(PAD, y, PAD + tw, y + tile_h, info["assigned"], "Assigned to suppliers", pharma, pharma)
    tile(PAD + tw + gap, y, PAD + 2 * tw + gap, y + tile_h, info["skipped"], "Skipped (set to 0)", alert, alert)
    tile(PAD + 2 * (tw + gap), y, W - PAD, y + tile_h, info["open"], "Still open", nonp, nonp)
    y += tile_h + 24
    if tops:
        d.text((PAD, y), "TOP SUPPLIERS · PRODUCTS ORDERED", font=f_sec, fill=order_notice.MUTED)
        y += 34
        for name, count in tops:
            d.line((PAD, y, W - PAD, y), fill=order_notice.RULE, width=1)
            d.text((PAD, y + 12), name, font=f_row, fill=ink)
            d.text((W - PAD - d.textlength(str(count), font=f_row_b), y + 12), str(count), font=f_row_b, fill=ink)
            y += row_h
        d.line((PAD, y, W - PAD, y), fill=order_notice.RULE, width=1)
        y += 20
    d.text((PAD, y), "DETAILS", font=f_sec, fill=order_notice.MUTED)
    y += 34
    for label, value, note in rows:
        d.line((PAD, y, W - PAD, y), fill=order_notice.RULE, width=1)
        d.text((PAD, y + 12), label, font=f_row, fill=ink)
        vx = W - PAD - d.textlength(value, font=f_row_b)
        if note:
            d.text((vx - 18 - d.textlength(note, font=f_foot), y + 15), note, font=f_foot, fill=order_notice.MUTED)
        d.text((vx, y + 12), value, font=f_row_b, fill=ink)
        y += row_h
    d.line((PAD, y, W - PAD, y), fill=order_notice.RULE, width=1)
    d.text((PAD, height - 40), f"Pharma {info['pharma']}  ·  Non-Pharma {info['non_pharma']}", font=f_foot, fill=order_notice.MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def _ensure(cur):
    cur.execute(_SCHEMA_SQL)


def status(store_name, product_type="all", day=None):
    """{sent, sent_by, sent_at, targets, due}: what the PM's app needs to know
    before sending. due = today, after SEND_AFTER."""
    from modules.legacy_order import auto_order_entry

    day = day or datetime.date.today()
    key = _type_key(product_type)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        row = cur.execute("SELECT SentBy, SentAt FROM dbo.DailySummaryLog WHERE StoreName = ? AND RunDate = ? AND ProductType = ?",
                          store_name, day, key).fetchone()
        conn.commit()
    setting = auto_order_entry.get_message_setting(store_name, "DAILY_SUMMARY")
    targets = setting["targets"] if setting["enabled"] and setting["targets"] else []
    if not targets:
        fallback = auto_order_entry.get_message_setting(store_name, order_notice.MESSAGE_TYPE)
        targets = fallback["targets"] if fallback["enabled"] else []
    return {"sent": bool(row), "sent_by": row[0] if row else None, "sent_at": row[1] if row else None,
            "targets": targets, "product_type": key,
            "due": day == datetime.date.today() and datetime.datetime.now().time() >= SEND_AFTER}


def mark_sent(store_name, product_type, sent_by, day=None):
    day = day or datetime.date.today()
    key = _type_key(product_type)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        _ensure(cur)
        if not cur.execute("SELECT 1 FROM dbo.DailySummaryLog WHERE StoreName = ? AND RunDate = ? AND ProductType = ?", store_name, day, key).fetchone():
            cur.execute("INSERT INTO dbo.DailySummaryLog (StoreName, RunDate, ProductType, SentBy) VALUES (?, ?, ?, ?)", store_name, day, key, sent_by)
        conn.commit()
    return status(store_name, key, day)
