"""Order-generated notice (owner request 2026-11-27): when an Order Process
finishes, the HO WhatsApp sends ONE clean summary image -- no text message --
to the store's linked group (Order Automation > message type ORDER_GENERATED,
one group or 1+ contacts, see auto_order_entry.save_message_setting).

The image carries: store, order no, date/time, how it was generated, product
count split Pharma / Non-Pharma, nil-stock and fast-moving nil-stock counts
(Pharma / Non-Pharma), rare-moving lines left for review, lines the compare
removed or reduced, open pending-supply items, today's bills, and the last
bill / last GRN in the central DB (what the order was built on).

Movement class = bills in the order's 90-day sales window (OrderManagement.
Frequence): fast / medium / slow thresholds are saved settings (get_settings).
PM orders only: an HO / warehouse order (min days >= HO_MIN_DAYS) or a run with
notify_group off sends nothing. The image never says how the order was made.

Every completed order also asks the store PCs' Device Controller to open the
Stock Client (open_store_clients) so the PMs land on Procurement > Qty Check.

Called from service._push_to_mirrors (every completed order: PM entry, morning
auto, evening, manual) on a background thread; never fails the order job. An
automated-queue order (trigger "auto") is only sent when the store's
Automated Order is in production mode, as before.
"""
from __future__ import annotations

import datetime
import io
import logging
import os
import threading
import time

from modules.legacy_order import database

logger = logging.getLogger(__name__)

MESSAGE_TYPE = "ORDER_GENERATED"
# An order built with min_days >= this is an HO / warehouse order: never
# announced in a store group (owner rule 2026-11-27, every store).
HO_MIN_DAYS = 25
# Pause after asking the store PCs to open the app, before the group image goes.
OPEN_APP_WAIT_SECONDS = 20

# Movement classes by number of bills in the sales window (OrderManagement.
# Frequence = bills in the 90-day window). Saved per tenant (get_settings).
DEFAULT_SETTINGS = {"fast_bills": 30, "medium_bills": 10, "slow_bills": 2, "ho_min_days": HO_MIN_DAYS}
_SETTINGS_SQL = """
IF OBJECT_ID('dbo.LegacyOrderSetting', 'U') IS NULL
    CREATE TABLE dbo.LegacyOrderSetting (
        SettingKey VARCHAR(40) NOT NULL PRIMARY KEY,
        SettingValue NVARCHAR(200) NULL,
        UpdatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        UpdatedBy NVARCHAR(128) NULL
    );
"""


def get_settings():
    out = dict(DEFAULT_SETTINGS)
    try:
        with database.get_central_connection() as conn:
            cur = conn.cursor()
            cur.execute(_SETTINGS_SQL)
            conn.commit()
            for k, v in cur.execute("SELECT SettingKey, SettingValue FROM dbo.LegacyOrderSetting").fetchall():
                if k in out:
                    try:
                        out[k] = int(v)
                    except (TypeError, ValueError):
                        pass
    except Exception:
        logger.debug("[ORDER_NOTICE] settings unreadable, using defaults", exc_info=True)
    return out


def save_settings(values, actor=None):
    clean = {}
    for k in DEFAULT_SETTINGS:
        if k in values and values[k] is not None:
            n = int(values[k])
            if n < 1 or n > 400:
                raise ValueError(f"{k} must be between 1 and 400.")
            clean[k] = n
    merged = {**get_settings(), **clean}
    if not merged["fast_bills"] > merged["medium_bills"] > merged["slow_bills"]:
        raise ValueError("Fast must be above medium, and medium above slow (bills in 90 days).")
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SETTINGS_SQL)
        for k, v in clean.items():
            n = cur.execute("UPDATE dbo.LegacyOrderSetting SET SettingValue = ?, UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? WHERE SettingKey = ?",
                            str(v), actor, k).rowcount
            if not n:
                cur.execute("INSERT INTO dbo.LegacyOrderSetting (SettingKey, SettingValue, UpdatedBy) VALUES (?, ?, ?)", k, str(v), actor)
        conn.commit()
    return get_settings()


def skip_reason(job, store_name=None):
    """Why this order is not announced, or None. A PM order (every manual /
    PM / morning / evening order) is announced; an HO order is not.
    A warehouse store's order is always an HO order, even when its min/max days
    were left blank (the screen then uses the 32/35 warehouse defaults, so
    min_days arrives empty and the days test below would not catch it)."""
    job = job or {}
    if job.get("notify_group") is False:
        return "HO order (group message switched off for this run)"
    if store_name:
        from modules.legacy_order import service
        if service.is_warehouse_store(store_name):
            return f"warehouse order ({store_name})"
    min_days = job.get("min_days")
    if min_days is not None and int(min_days) >= get_settings()["ho_min_days"]:
        return f"HO / warehouse order (min days {min_days})"
    return None


def _fmt_at(value):
    if not value:
        return "—"
    if isinstance(value, str):
        try:
            value = datetime.datetime.fromisoformat(value)
        except ValueError:
            return value
    # A date-only source (GRN date) arrives as midnight; never show a fake 12:00 AM.
    if not isinstance(value, datetime.datetime) or not (value.hour or value.minute or value.second):
        return value.strftime("%d %b %Y")
    return value.strftime("%d %b %Y, %I:%M %p")


def collect(store_name, job=None):
    """Everything the image shows, read from the store's legacy DB."""
    job = job or {}
    result = job.get("result") or {}
    header = result.get("header") or {}
    today = datetime.datetime.combine(datetime.date.today(), datetime.time())
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        st = get_settings()
        live = "ISNULL(Status, 0) <> 2"
        nil = f"{live} AND ISNULL(TotalStock, 0) <= 0"
        cols = [f"SUM(CASE WHEN {live} THEN 1 ELSE 0 END)",
                f"SUM(CASE WHEN {live} AND ProductTypeName = 'Pharma' THEN 1 ELSE 0 END)",
                f"SUM(CASE WHEN {live} AND ProductTypeName <> 'Pharma' THEN 1 ELSE 0 END)"]
        classes = {"fast": f"ISNULL(Frequence, 0) >= {st['fast_bills']}",
                   "medium": f"ISNULL(Frequence, 0) >= {st['medium_bills']} AND ISNULL(Frequence, 0) < {st['fast_bills']}",
                   "slow": f"ISNULL(Frequence, 0) >= {st['slow_bills']} AND ISNULL(Frequence, 0) < {st['medium_bills']}"}
        for cond in classes.values():
            cols.append(f"SUM(CASE WHEN {nil} AND {cond} AND ProductTypeName = 'Pharma' THEN 1 ELSE 0 END)")
            cols.append(f"SUM(CASE WHEN {nil} AND {cond} AND ProductTypeName <> 'Pharma' THEN 1 ELSE 0 END)")
        cols += [f"SUM(CASE WHEN {live} AND WantedType LIKE '%Rare Mo%' THEN 1 ELSE 0 END)",
                 "SUM(CASE WHEN ISNULL(Status, 0) = 2 THEN 1 ELSE 0 END)", "MAX(OrderId)",
                 f"SUM(CASE WHEN {live} AND ISNULL(Frequence, 0) >= 1 THEN 1 ELSE 0 END)"]
        counts = cur.execute(f"SELECT {', '.join(cols)} FROM OrderManagement WHERE StoreName = ?", store_name).fetchone()
        bill = cur.execute(
            "SELECT TOP 1 BNumber, COALESCE(Billtime, BillDate) AS BillAt FROM SaleInformation "
            "WHERE StoreName = ? ORDER BY BillDate DESC, Billtime DESC",
            store_name,
        ).fetchone()
        bills_today = cur.execute(
            "SELECT COUNT(*) FROM SaleInformation WHERE StoreName = ? AND BillDate >= ?",
            store_name, today,
        ).fetchone()[0]
        # grndate is date-only; TransactionTime is the branch's real GRN entry
        # time (owner 2026-12-18: the image showed no GRN time). Older order
        # DBs predate the column.
        has_time = cur.execute("SELECT COL_LENGTH('dbo.PurchaseTrans', 'TransactionTime')").fetchone()[0]
        grn_at = "COALESCE(TransactionTime, grndate)" if has_time else "grndate"
        grn = cur.execute(
            f"SELECT TOP 1 Grnnumber, {grn_at} AS GrnAt FROM PurchaseTrans "
            f"WHERE StoreName = ? AND InvoiceSeries = 'IV' ORDER BY grndate DESC, {grn_at} DESC, ID DESC",
            store_name,
        ).fetchone()
        try:
            pending = cur.execute(
                "SELECT COUNT(*) FROM dbo.StorePendingOrderItems WHERE StoreName = ? AND ClearedAt IS NULL",
                store_name,
            ).fetchone()[0]
        except Exception:  # table not created on this tenant yet
            pending = None
    n = [int(v or 0) for v in counts[:11]]
    compare = result.get("compare") or {}
    try:
        from modules.legacy_order import supplier_whatsapp

        org = supplier_whatsapp.organization_name(store_name)
        full = supplier_whatsapp.store_full_name(store_name)
    except Exception:
        org = None
        full = None
    return {
        "store_name": store_name,
        "organization": org,
        "store_full_name": full or None,
        "order_no": header.get("order_no"),
        "order_id": header.get("order_id") or (str(counts[11]) if counts[11] else None),
        "generated_at": job.get("finished_at") or datetime.datetime.now(),
        "products": n[0], "pharma": n[1], "non_pharma": n[2], "sold_90": int(counts[12] or 0),
        "nil": {"fast": (n[3], n[4]), "medium": (n[5], n[6]), "slow": (n[7], n[8])},
        "rare_review": n[9], "removed": n[10],
        "compare_covered": compare.get("covered"), "compare_reduced": compare.get("reduced"),
        "settings": st,
        "pending_supply": pending,
        "bills_today": int(bills_today or 0),
        "last_bill": str(bill.BNumber).strip() if bill else None,
        "last_bill_at": bill.BillAt if bill else None,
        "last_grn": str(grn.Grnnumber).strip() if grn and grn.Grnnumber is not None else None,
        "last_grn_at": grn.GrnAt if grn else None,
    }


# ---- image --------------------------------------------------------------------

W = 900
PAD = 32
INK = (31, 41, 51)
MUTED = (97, 110, 124)
RULE = (226, 230, 235)
BRAND = (15, 118, 110)       # teal header
PHARMA = (37, 99, 235)       # blue
NONPHARMA = (217, 119, 6)    # amber
ALERT = (190, 18, 60)        # nil-stock red
CARD = (247, 249, 251)


def _font(size, bold=False):
    from PIL import ImageFont

    for name in (["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"] if bold
                 else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(info):
    """PNG bytes of the summary card: order, last bill / GRN, KPIs, compare."""
    from PIL import Image, ImageDraw

    f_store, f_sub, f_tag = _font(38, True), _font(18), _font(14, True)
    f_kpi, f_label = _font(46, True), _font(15)
    f_cap, f_val, f_val_s = _font(13, True), _font(26, True), _font(14)
    f_row, f_row_b, f_foot = _font(18), _font(20, True), _font(13)
    BG, LINE = (238, 242, 245), (214, 222, 229)

    rows = []
    if info.get("compare_covered") is not None or info.get("compare_reduced") is not None or info["removed"]:
        rows += [("Removed — pending supply covers it", info["removed"] or 0),
                 ("Reduced — less pending qty", info.get("compare_reduced") or 0)]
    if info.get("pending_supply") is not None:
        rows.append(("Pending supply items open", info["pending_supply"]))

    O, PADX = 22, 40            # canvas margin, card inner padding
    CW = W - O * 2
    head_h, strip_h, kpi_h, row_h = 166, 104, 132, 52
    card_h = head_h + strip_h + 28 + kpi_h + 34 + (36 + row_h * len(rows) + 8 if rows else 0) + 56
    height = card_h + O * 2
    img = Image.new("RGB", (W, height), BG)
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((O, O, W - O, O + card_h), radius=26, fill="white", outline=BRAND, width=3)
    x0, x1 = O + PADX, W - O - PADX

    # Header: tag, store, order line.
    y = O + 30
    d.rounded_rectangle((x0, y, x0 + 168, y + 28), radius=14, fill=(224, 242, 240))
    d.text((x0 + 16, y + 6), "ORDER GENERATED", font=f_tag, fill=BRAND)
    when = _fmt_at(info["generated_at"])
    d.text((x1 - d.textlength(when, font=f_sub), y + 4), when, font=f_sub, fill=MUTED)
    # Headline = the STORE's own name ("Nathan Medicals C"), not the tenant name.
    title = info.get("store_full_name") or info["store_name"]
    d.text((x0, y + 44), title[:40], font=f_store, fill=INK)
    if info.get("order_no"):
        d.text((x0, y + 92), f"Order #{info['order_no']}", font=f_sub, fill=MUTED)

    # Built on: last bill / last GRN / bills today.
    y = O + head_h
    gap = 14
    cw = (x1 - x0 - gap * 2) // 3
    for i, (cap, val, sub) in enumerate([("LAST BILL", info["last_bill"] or "—", _fmt_at(info["last_bill_at"])),
                                         ("LAST GRN", info["last_grn"] or "—", _fmt_at(info["last_grn_at"])),
                                         ("BILLS TODAY", str(info["bills_today"]), "")]):
        cx = x0 + i * (cw + gap)
        d.rounded_rectangle((cx, y, cx + cw, y + strip_h - 12), radius=16, fill=(247, 249, 251), outline=LINE)
        d.text((cx + 18, y + 14), cap, font=f_cap, fill=MUTED)
        d.text((cx + 18, y + 34), val, font=f_val, fill=INK)
        if sub:
            d.text((cx + 18, y + 68), sub, font=f_val_s, fill=MUTED)

    # KPIs.
    y += strip_h + 28
    gap = 14
    kw = (x1 - x0 - gap * 3) // 4
    kpis = [(info["products"], "Products", INK), (info["pharma"], "Pharma", PHARMA),
            (info["non_pharma"], "Non-Pharma", NONPHARMA), (info.get("sold_90", 0), "Sold in 90 days", BRAND)]
    for i, (val, label, color) in enumerate(kpis):
        kx = x0 + i * (kw + gap)
        d.rounded_rectangle((kx, y, kx + kw, y + kpi_h), radius=16, fill="white", outline=LINE)
        d.rounded_rectangle((kx + 18, y + 16, kx + 52, y + 21), radius=3, fill=color)
        d.text((kx + 18, y + 34), str(val), font=f_kpi, fill=color)
        d.text((kx + 18, y + kpi_h - 34), label, font=f_label, fill=MUTED)
    y += kpi_h + 34

    # Compare / pending.
    if rows:
        d.text((x0, y), "COMPARE & PENDING", font=f_cap, fill=MUTED)
        y += 32
        for label, val in rows:
            d.line((x0, y, x1, y), fill=LINE, width=1)
            d.text((x0, y + 15), label, font=f_row, fill=INK)
            v = str(val)
            d.text((x1 - d.textlength(v, font=f_row_b), y + 13), v, font=f_row_b, fill=INK)
            y += row_h
        d.line((x0, y, x1, y), fill=LINE, width=1)

    foot = f"Order ID {info.get('order_id') or '—'}"
    d.text((x0, O + card_h - 38), foot, font=f_foot, fill=MUTED)

    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


# ---- send ---------------------------------------------------------------------

def _ho_profile_id():
    from modules.whatsapp import service as wa

    wanted = os.getenv("WHATSAPP_HO_PROFILE_ID", "").strip()
    profiles = wa._load_profiles()
    if wanted and any(p.get("profile_id") == wanted for p in profiles):
        return wanted
    if not profiles:
        return None
    return next((p for p in profiles if p.get("is_default")), profiles[0])["profile_id"]


def ho_can_send():
    """True when HO's own WhatsApp can send unattended (automation engine on
    and a profile linked). .73 had neither on 2026-12-02, so no group got an
    order image that day."""
    from modules.whatsapp import service as wa

    try:
        settings = wa._load_settings()
        return bool(settings.get("delivery_mode") == "selenium" and wa._HAVE_PLAYWRIGHT and _ho_profile_id())
    except Exception:
        return False


def send(store_name, job=None, force=False):
    """Render the image, queue it in the outbox, and send it from HO's
    WhatsApp when HO can; otherwise a signed-in PM's Stock Client sends it
    from the PM's own WhatsApp (claim / report below).
    Returns {"sent": [...], "failed": [...], "skipped": reason|None, "queued": bool}."""
    from modules.legacy_order import auto_order_entry
    from modules.whatsapp import service as wa

    setting = auto_order_entry.get_message_setting(store_name, MESSAGE_TYPE)
    if not force and not setting["enabled"]:
        return {"sent": [], "failed": [], "skipped": "ORDER_GENERATED message is off for this store", "queued": False}
    if not setting["targets"]:
        return {"sent": [], "failed": [], "skipped": "no WhatsApp group/contact linked to ORDER_GENERATED", "queued": False}
    if not force:
        reason = skip_reason(job, store_name)
        if reason:
            return {"sent": [], "failed": [], "skipped": reason, "queued": False}
    info = collect(store_name, job)
    png = render(info)
    order_id = info.get("order_id")
    name = f"order_{store_name}_{order_id}.png" if order_id else f"order_{store_name}_{datetime.datetime.now():%Y%m%d%H%M}.png"
    queued = bool(order_id) and queue(store_name, order_id, setting["targets"], png, force=force)
    if order_id and not queued:
        # This order's image is already in the outbox (sent, or waiting for a
        # PC): announcing it again would post a second copy.
        return {"sent": [], "failed": [], "skipped": f"order {order_id} image already queued/sent", "queued": False}
    if not ho_can_send():
        logger.info("[ORDER_NOTICE] %s order %s queued for the store's WhatsApp (HO cannot send)", store_name, order_id)
        return {"sent": [], "failed": [], "skipped": None, "queued": queued}
    # HO holds the image while it sends; a PC polling the outbox used to send
    # the same image in parallel (two copies in the group).
    if queued and not claim(store_name, order_id, "HO"):
        return {"sent": [], "failed": [], "skipped": None, "queued": True}
    profile_id = _ho_profile_id()
    sent, failed, left = [], [], []
    for target in setting["targets"]:
        try:
            r = wa.send_to_chat(profile_id, target["name"], "", attachment_name=name, attachment_content=png)
            ok = (r or {}).get("status") == "sent"
            (sent if ok else failed).append(target["name"])
        except Exception as exc:
            logger.exception("[ORDER_NOTICE] send failed %s -> %s", store_name, target)
            failed.append(f"{target['name']}: {exc}")
            ok = False
        if not ok:
            left.append(target)
    logger.info("[ORDER_NOTICE] %s order %s: sent=%s failed=%s", store_name, order_id, sent, failed)
    if queued and not failed:
        report(store_name, order_id, "sent", by="HO", via="HO", sent_to=", ".join(sent))
    elif queued:
        # Only the groups HO could not reach go back to the outbox.
        _requeue_targets(store_name, order_id, left, "; ".join(failed))
    return {"sent": sent, "failed": failed, "skipped": None, "queued": queued and bool(failed)}


# ---- outbox: the store's own WhatsApp sends what HO cannot --------------------
# Every announced order is queued here with its image. When HO's WhatsApp did
# not send it, a signed-in PM's Stock Client claims it and sends it from that
# PM's WhatsApp (desktop/supplier-stock-client/src/orderNoticeSender.js), the
# same way the 8 PM day summary goes out.

CLAIM_LEASE_SECONDS = 300
MAX_ATTEMPTS = 5
# An image nobody could send within this is dropped: a late image reads like a
# new order (owner 2026-12-21: the noon images reached every group at 17:14
# once a WhatsApp came back).
SEND_WITHIN_MINUTES = int(os.getenv("ORDER_NOTICE_SEND_WITHIN_MINUTES", "60"))
_OUTBOX_SQL = """
IF OBJECT_ID('dbo.OrderNoticeOutbox', 'U') IS NULL
    CREATE TABLE dbo.OrderNoticeOutbox (
        StoreName NVARCHAR(50) NOT NULL,
        OrderId BIGINT NOT NULL,
        Status VARCHAR(12) NOT NULL DEFAULT 'PENDING',
        TargetsJson NVARCHAR(MAX) NULL,
        ImagePng VARBINARY(MAX) NULL,
        CreatedAt DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        ClaimedBy NVARCHAR(128) NULL,
        ClaimedAt DATETIME2(0) NULL,
        Attempts INT NOT NULL DEFAULT 0,
        SentVia VARCHAR(10) NULL,
        SentBy NVARCHAR(128) NULL,
        SentTo NVARCHAR(400) NULL,
        SentAt DATETIME2(0) NULL,
        LastError NVARCHAR(400) NULL,
        CONSTRAINT PK_OrderNoticeOutbox PRIMARY KEY (StoreName, OrderId)
    );
"""
_OUTBOX_COLS = ("StoreName, OrderId, Status, TargetsJson, CreatedAt, ClaimedBy, ClaimedAt, Attempts, "
                "SentVia, SentBy, SentTo, SentAt, LastError")


def _outbox_row(r):
    import json

    try:
        targets = json.loads(r[3]) if r[3] else []
    except ValueError:
        targets = []
    at = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"store_name": r[0], "order_id": str(r[1]), "status": r[2], "targets": targets,
            "created_at": at(r[4]), "claimed_by": r[5], "claimed_at": at(r[6]), "attempts": int(r[7] or 0),
            "sent_via": r[8], "sent_by": r[9], "sent_to": r[10], "sent_at": at(r[11]), "last_error": r[12]}


def queue(store_name, order_id, targets, png, force=False):
    """Queue this order's image (once per order). Older images of the store
    still waiting are dropped -- a new order replaces them. force (admin
    'send now') re-opens an already sent or failed image."""
    import json

    oid = int(order_id)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        cur.execute(
            "UPDATE dbo.OrderNoticeOutbox SET Status = 'SKIPPED', LastError = ? "
            "WHERE StoreName = ? AND OrderId <> ? AND Status IN ('PENDING', 'CLAIMED')",
            f"replaced by order {oid}", store_name, oid)
        exists = cur.execute("SELECT Status FROM dbo.OrderNoticeOutbox WHERE StoreName = ? AND OrderId = ?",
                             store_name, oid).fetchone()
        if not exists:
            cur.execute(
                "INSERT INTO dbo.OrderNoticeOutbox (StoreName, OrderId, TargetsJson, ImagePng) VALUES (?, ?, ?, ?)",
                store_name, oid, json.dumps(targets or []), png)
        elif force:
            cur.execute(
                "UPDATE dbo.OrderNoticeOutbox SET Status = 'PENDING', TargetsJson = ?, ImagePng = ?, Attempts = 0, "
                "CreatedAt = SYSDATETIME(), ClaimedBy = NULL, ClaimedAt = NULL, LastError = NULL "
                "WHERE StoreName = ? AND OrderId = ?",
                json.dumps(targets or []), png, store_name, oid)
        conn.commit()
    return not exists or force


def _note_error(store_name, order_id, error):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        cur.execute("UPDATE dbo.OrderNoticeOutbox SET LastError = ? WHERE StoreName = ? AND OrderId = ?",
                    str(error)[:400], store_name, int(order_id))
        conn.commit()


def _requeue_targets(store_name, order_id, targets, error):
    """HO's send missed some groups: hand just those back to the outbox."""
    import json

    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        cur.execute(
            "UPDATE dbo.OrderNoticeOutbox SET Status = 'PENDING', TargetsJson = ?, ClaimedAt = NULL, LastError = ? "
            "WHERE StoreName = ? AND OrderId = ? AND Status = 'CLAIMED'",
            json.dumps(targets or []), str(f"HO: {error}")[:400], store_name, int(order_id))
        conn.commit()


def _drop_late(cur):
    cur.execute(
        "UPDATE dbo.OrderNoticeOutbox SET Status = 'SKIPPED', LastError = ? "
        "WHERE Status IN ('PENDING', 'CLAIMED') AND CreatedAt < DATEADD(minute, ?, SYSDATETIME())",
        f"not sent within {SEND_WITHIN_MINUTES} min", -SEND_WITHIN_MINUTES)


def pending(store_name):
    """The store's image waiting for a WhatsApp, or None: the newest one, not
    sent, not held by another PC (lease), tries left, still recent."""
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        _drop_late(cur)
        conn.commit()
        r = cur.execute(
            f"SELECT TOP 1 {_OUTBOX_COLS} FROM dbo.OrderNoticeOutbox "
            "WHERE StoreName = ? AND Attempts < ? "
            "AND (Status = 'PENDING' OR (Status = 'CLAIMED' AND ClaimedAt < DATEADD(second, ?, SYSDATETIME()))) "
            "ORDER BY OrderId DESC",
            store_name, MAX_ATTEMPTS, -CLAIM_LEASE_SECONDS).fetchone()
    return _outbox_row(r) if r else None


def pending_any():
    """Owner ruling 2026-12-03: order images go out only from the super admin's
    WhatsApp, ONE image per store per day. The newest waiting image of any
    store, created today, for a store that has not already had one sent today."""
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        _drop_late(cur)
        conn.commit()
        r = cur.execute(
            f"SELECT TOP 1 {_OUTBOX_COLS} FROM dbo.OrderNoticeOutbox o "
            "WHERE Attempts < ? "
            "AND (Status = 'PENDING' OR (Status = 'CLAIMED' AND ClaimedAt < DATEADD(second, ?, SYSDATETIME()))) "
            "AND NOT EXISTS (SELECT 1 FROM dbo.OrderNoticeOutbox s WHERE s.StoreName = o.StoreName "
            "AND s.Status = 'SENT' AND s.SentAt >= CAST(CAST(SYSDATETIME() AS DATE) AS DATETIME2(0))) "
            "ORDER BY OrderId DESC",
            MAX_ATTEMPTS, -CLAIM_LEASE_SECONDS).fetchone()
    return _outbox_row(r) if r else None


def claim(store_name, order_id, by):
    """Take the image for this PC's WhatsApp. Returns the row, or None when
    another PC already took it (or it was sent / replaced)."""
    oid = int(order_id)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        n = cur.execute(
            "UPDATE dbo.OrderNoticeOutbox SET Status = 'CLAIMED', ClaimedBy = ?, ClaimedAt = SYSDATETIME(), "
            "Attempts = Attempts + 1 WHERE StoreName = ? AND OrderId = ? AND Attempts < ? "
            "AND CreatedAt >= DATEADD(minute, ?, SYSDATETIME()) "
            "AND (Status = 'PENDING' OR (Status = 'CLAIMED' AND ClaimedAt < DATEADD(second, ?, SYSDATETIME())))",
            str(by or "")[:128], store_name, oid, MAX_ATTEMPTS, -SEND_WITHIN_MINUTES, -CLAIM_LEASE_SECONDS).rowcount
        conn.commit()
        if not n:
            return None
        r = cur.execute(f"SELECT {_OUTBOX_COLS} FROM dbo.OrderNoticeOutbox WHERE StoreName = ? AND OrderId = ?",
                        store_name, oid).fetchone()
    return _outbox_row(r) if r else None


def image(store_name, order_id):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        conn.commit()
        r = cur.execute("SELECT ImagePng FROM dbo.OrderNoticeOutbox WHERE StoreName = ? AND OrderId = ?",
                        store_name, int(order_id)).fetchone()
    return bytes(r[0]) if r and r[0] else None


def report(store_name, order_id, status, by=None, via="STORE", sent_to=None, error=None):
    """The sender's result: sent -> SENT; failed -> back to PENDING for the
    next try (FAILED once the tries are used up)."""
    oid = int(order_id)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        if status == "sent":
            cur.execute(
                "UPDATE dbo.OrderNoticeOutbox SET Status = 'SENT', SentVia = ?, SentBy = ?, SentTo = ?, "
                "SentAt = SYSDATETIME(), LastError = NULL WHERE StoreName = ? AND OrderId = ?",
                via, str(by or "")[:128], str(sent_to or "")[:400], store_name, oid)
        else:
            cur.execute(
                "UPDATE dbo.OrderNoticeOutbox SET Status = CASE WHEN Attempts >= ? THEN 'FAILED' ELSE 'PENDING' END, "
                "LastError = ?, ClaimedAt = NULL WHERE StoreName = ? AND OrderId = ? AND Status <> 'SENT'",
                MAX_ATTEMPTS, f"{by or ''}: {error or 'send failed'}"[:400], store_name, oid)
        conn.commit()
        r = cur.execute(f"SELECT {_OUTBOX_COLS} FROM dbo.OrderNoticeOutbox WHERE StoreName = ? AND OrderId = ?",
                        store_name, oid).fetchone()
    return _outbox_row(r) if r else None


def outbox(days=7, store_name=None):
    """Admin view: every queued image of the last `days` days, newest first."""
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_OUTBOX_SQL)
        conn.commit()
        sql = (f"SELECT TOP 500 {_OUTBOX_COLS} FROM dbo.OrderNoticeOutbox "
               "WHERE CreatedAt >= DATEADD(day, ?, SYSDATETIME())")
        args = [-int(days)]
        if store_name:
            sql += " AND StoreName = ?"
            args.append(store_name)
        rows = cur.execute(sql + " ORDER BY CreatedAt DESC", *args).fetchall()
    return [_outbox_row(r) for r in rows]


def open_store_clients(store_name):
    """Order ready: open the Stock Client on the store's PCs (Device
    Controller 'start' launches it on the logged-on user's desktop; a running
    client is left as is -- it switches itself to Procurement > Qty Check when
    it sees the new order). Returns the device names asked."""
    from modules.device_controller import service as dc_service
    from modules.legacy_order import morning_repair

    asked = []
    for device, _ in morning_repair.store_devices(store_name):
        apps = {a.get("app_key"): a for a in device.get("apps") or []}
        client = apps.get("stock_client") or {}
        if not device.get("online") or not client.get("installed") or client.get("status") == "running":
            continue
        try:
            dc_service.create_command(device["device_id"], "stock_client", "start", {}, "order-ready")
            asked.append(device.get("hostname") or device.get("machine_name") or device["device_id"])
        except Exception:
            logger.warning("[ORDER_NOTICE] could not open the Stock Client on %s", device.get("hostname"), exc_info=True)
    return asked


def send_async(store_name, job_id=None):
    """Fire-and-forget from the order job (tenant carried over to the thread)."""
    from modules.legacy_order import service

    tenant = database._active_tenant_id.get()

    def run():
        token = database.set_active_tenant(tenant)
        try:
            job = service.get_job(job_id) if job_id else None
            # An HO / warehouse order announces nothing and opens nothing.
            reason = skip_reason(job, store_name)
            if reason:
                if job_id:
                    service._log(job_id, f"Order summary image not sent: {reason}.")
                return
            opened = []
            try:
                opened = open_store_clients(store_name)
                if job_id and opened:
                    service._log(job_id, f"Opening the Stock Client on {', '.join(opened)}.")
            except Exception:
                logger.exception("[ORDER_NOTICE] open clients failed for %s", store_name)
            if (job or {}).get("result", {}).get("order_cache_blocked"):
                if job_id:
                    service._log(job_id, "Order summary image held: order cache update is blocked.")
                return
            if opened:
                time.sleep(OPEN_APP_WAIT_SECONDS)
            result = send(store_name, job)
            if job_id and result.get("sent"):
                service._log(job_id, f"Order summary image sent to {', '.join(result['sent'])}.")
            elif job_id and result.get("skipped"):
                service._log(job_id, f"Order summary image not sent: {result['skipped']}.")
            elif job_id and result.get("failed") and not result.get("queued"):
                service._log(job_id, f"Order summary image NOT sent: {'; '.join(result['failed'])}.")
            if job_id and result.get("queued"):
                service._log(job_id, "Order summary image queued: the store PM's app sends it from their WhatsApp.")
        except Exception:
            logger.exception("[ORDER_NOTICE] %s failed", store_name)
        finally:
            database.reset_active_tenant(token)

    threading.Thread(target=run, name=f"order-notice-{store_name}", daemon=True).start()


# ---- drain: this HO's WhatsApp sends images another HO queued -------------------
# 2026-12-14: orders run from MediQ on .73, which cannot send WhatsApp and only
# queues the image, and MediQ has no order-image sender, so NMG/NMA/NMS/NMC
# waited unsent for up to an hour. .80 reads the same OrderNMC outbox and has a
# linked WhatsApp, so it sends them -- once: the claim keeps any Stock Client
# off the same image. Opt-in per HO: ORDER_NOTICE_DRAIN_TENANTS=<tenant id>,...

DRAIN_SECONDS = 30
_WA_NOT_READY = "HO WhatsApp is not logged in: scan the QR (WhatsApp > profile > Launch)"
_drain_started = False


def _drain_tenants():
    raw = os.getenv("ORDER_NOTICE_DRAIN_TENANTS", "")
    return [t.strip() for t in raw.replace(";", ",").split(",") if t.strip()]


def _drain_item(wa, profile_id, item):
    store_name, order_id = item["store_name"], item["order_id"]
    row = claim(store_name, order_id, "HO")
    if not row:
        return False
    png = image(store_name, order_id)
    sent, failed, left = [], [], []
    for target in row["targets"]:
        try:
            r = wa.send_to_chat(profile_id, target["name"], "", attachment_name=f"order_{store_name}_{order_id}.png",
                                attachment_content=png)
            ok = (r or {}).get("status") == "sent"
            (sent if ok else failed).append(target["name"] if ok else f"{target['name']}: {(r or {}).get('message')}")
        except Exception as exc:
            logger.exception("[ORDER_NOTICE] drain send failed %s -> %s", store_name, target)
            failed.append(f"{target['name']}: {exc}")
            ok = False
        if not ok:
            left.append(target)
    logger.info("[ORDER_NOTICE] drained %s order %s: sent=%s failed=%s", store_name, order_id, sent, failed)
    if not failed:
        report(store_name, order_id, "sent", by="HO", via="HO", sent_to=", ".join(sent))
    else:
        _requeue_targets(store_name, order_id, left, "; ".join(failed))
    return True


def drain_once():
    """Send every image waiting today (drain tenants) from HO's WhatsApp.
    Returns how many were taken."""
    from modules.whatsapp import service as wa

    tenants = _drain_tenants()
    if not tenants or not ho_can_send():
        return 0
    profile_id = _ho_profile_id()
    done = 0
    for tenant in tenants:
        token = database.set_active_tenant(tenant)
        try:
            seen = set()
            for _ in range(10):
                item = pending_any()
                # A group that failed waits for the next round, not 5 tries now.
                if not item or not item.get("targets") or (item["store_name"], item["order_id"]) in seen:
                    break
                seen.add((item["store_name"], item["order_id"]))
                # Not linked / still loading: leave it waiting, try next round.
                state = wa.check_status(profile_id).get("state")
                if state != "ready":
                    # 2026-12-17 the profile was logged out all day and nothing
                    # said so: the waiting image now carries the reason.
                    if item.get("last_error") != _WA_NOT_READY:
                        _note_error(item["store_name"], item["order_id"], _WA_NOT_READY)
                        logger.warning("[ORDER_NOTICE] %s order %s waits: HO WhatsApp state %s",
                                       item["store_name"], item["order_id"], state)
                    return done
                if not _drain_item(wa, profile_id, item):
                    break
                done += 1
        except Exception:
            logger.exception("[ORDER_NOTICE] drain failed for tenant %s", tenant)
        finally:
            database.reset_active_tenant(token)
    return done


def start_drain_loop():
    global _drain_started
    if _drain_started or not _drain_tenants():
        return
    _drain_started = True

    def loop():
        while True:
            try:
                drain_once()
            except Exception:
                logger.exception("[ORDER_NOTICE] drain loop error")
            time.sleep(DRAIN_SECONDS)

    threading.Thread(target=loop, name="order-notice-drain", daemon=True).start()
    print(f"[ORDER_NOTICE] drain started: this HO's WhatsApp sends queued order images ({', '.join(_drain_tenants())})")
