"""Godown check -> dispatch -> store reply (owner request 2026-12-02).

1. A generated NMW bill shows at once for the NMW (godown) logins.
2. Once the stock is ready the godown checks it: they pick a store, tick the
   bills they checked, mark any bill (or line) with a mistake, then Update.
   Every checked bill WITHOUT a mistake is approved (dispatched) there and then
   and shows for the store's PM, products included; a bill with a mistake stays
   back (status 'mistake') until it is fixed and checked again.
3. Dispatching queues one WhatsApp text per store (dbo.nmw_bill_notice) for the
   store's group -- Order Automation message type WAREHOUSE_BILL, else the
   store's ORDER_GENERATED group -- sent from the checker's own WhatsApp by the
   Stock Client (desktop/supplier-stock-client/src/warehouseBillNotices.js),
   which then watches that group for the store's answer.
4. The store's PM replies -- in that group (a message carrying the notice's
   reference, typed or quoted) or with the app's Received OK / Shortage
   buttons, which also post the answer to the group from the PM's WhatsApp:
   - no mistake -> the bill's Excel download opens;
   - shortage   -> it stays locked until NMW modifies the bill (its lines
     change in the mirror, see refresh_corrections), then it opens.

Bills approved before this flow (reply_required = 0) keep working as before.
"""
from __future__ import annotations

import json
import logging
from datetime import datetime

from config.database import get_connection

logger = logging.getLogger(__name__)

MESSAGE_TYPE = "WAREHOUSE_BILL"
FALLBACK_MESSAGE_TYPE = "ORDER_GENERATED"
CLAIM_LEASE_SECONDS = 300
MAX_ATTEMPTS = 5
# A notice made from the web / MediQ (no WhatsApp there) waits this long for
# its checker's Stock Client before any other godown PC may send it.
CREATOR_GRACE_SECONDS = 180
# How long a sent notice is watched for the store's reply.
WATCH_DAYS = 3
REF_PREFIX = "WB"

_schema_ready = False
_SCHEMA_SQL = """
IF COL_LENGTH('dbo.nmw_sales_dispatch_approval', 'mistake_note') IS NULL
    ALTER TABLE dbo.nmw_sales_dispatch_approval ADD
        mistake_note    nvarchar(500) NULL,
        mistake_lines   nvarchar(max) NULL,
        checked_by      varchar(200)  NULL,
        checked_at      datetime      NULL,
        reply_required  bit NOT NULL CONSTRAINT DF_nmw_dispatch_reply_required DEFAULT (0),
        notice_id       int           NULL;

IF COL_LENGTH('dbo.nmw_sales_dispatch_approval', 'store_reply') IS NULL
    ALTER TABLE dbo.nmw_sales_dispatch_approval ADD
        store_reply      varchar(12)    NULL,   -- ok | shortage
        store_reply_at   datetime       NULL,
        store_reply_by   nvarchar(200)  NULL,
        store_reply_note nvarchar(1000) NULL,
        lines_sig        varchar(40)    NULL,   -- the bill's lines when the shortage came in
        corrected_at     datetime       NULL;   -- NMW modified the bill after the shortage

IF COL_LENGTH('dbo.nmw_sales_dispatch_approval', 'corrected_note') IS NULL
    ALTER TABLE dbo.nmw_sales_dispatch_approval ADD
        corrected_note  nvarchar(500) NULL,   -- what NMW did to settle the shortage
        corrected_by    varchar(200)  NULL;

IF OBJECT_ID('dbo.nmw_bill_notice') IS NULL
    CREATE TABLE dbo.nmw_bill_notice (
        notice_id       int IDENTITY(1,1) NOT NULL CONSTRAINT PK_nmw_bill_notice PRIMARY KEY,
        tenant_id       uniqueidentifier NOT NULL,
        source_store_id uniqueidentifier NOT NULL,
        dest_store_id   uniqueidentifier NULL,
        dest_store_code varchar(50)   NULL,
        ref_code        varchar(20)   NULL,
        bills_json      nvarchar(max) NULL,
        message_text    nvarchar(max) NULL,
        targets_json    nvarchar(max) NULL,
        status          varchar(12)   NOT NULL CONSTRAINT DF_nmw_bill_notice_status DEFAULT ('PENDING'),
        created_by      varchar(200)  NULL,
        created_at      datetime      NOT NULL CONSTRAINT DF_nmw_bill_notice_created DEFAULT (GETDATE()),
        claimed_by      varchar(200)  NULL,
        claimed_at      datetime      NULL,
        attempts        int           NOT NULL CONSTRAINT DF_nmw_bill_notice_attempts DEFAULT (0),
        sent_by         varchar(200)  NULL,
        sent_to         nvarchar(400) NULL,
        sent_at         datetime      NULL,
        last_error      nvarchar(400) NULL,
        reply_checked_at datetime     NULL,
        replied_at      datetime      NULL,
        reply_text      nvarchar(500) NULL,
        reply_by        nvarchar(200) NULL,
        reply_via       varchar(20)   NULL
    );

IF OBJECT_ID('dbo.nmw_bill_notice') IS NOT NULL AND COL_LENGTH('dbo.nmw_bill_notice', 'done_notice_id') IS NULL
    ALTER TABLE dbo.nmw_bill_notice ADD done_notice_id int NULL;  -- the "all entries finished" notice sent for this one
"""

_NOTICE_COLS = ("notice_id, CAST(tenant_id AS varchar(50)), CAST(dest_store_id AS varchar(50)), dest_store_code, "
                "ref_code, bills_json, message_text, targets_json, status, created_by, created_at, claimed_by, "
                "claimed_at, attempts, sent_by, sent_to, sent_at, last_error, replied_at, reply_text, reply_by, reply_via")


def ensure_schema(cur):
    global _schema_ready
    if _schema_ready:
        return
    cur.execute(_SCHEMA_SQL)
    cur.connection.commit()
    _schema_ready = True


def _at(value):
    return value.isoformat() if value else None


def _notice_row(r):
    def load(text):
        try:
            return json.loads(text) if text else []
        except ValueError:
            return []
    return {
        "notice_id": r[0], "tenant_id": r[1], "dest_store_id": r[2], "dest_store_code": r[3], "ref_code": r[4],
        "bills": load(r[5]), "message_text": r[6], "targets": load(r[7]), "status": r[8], "created_by": r[9],
        "created_at": _at(r[10]), "claimed_by": r[11], "claimed_at": _at(r[12]), "attempts": int(r[13] or 0),
        "sent_by": r[14], "sent_to": r[15], "sent_at": _at(r[16]), "last_error": r[17],
        "replied_at": _at(r[18]), "reply_text": r[19], "reply_by": r[20], "reply_via": r[21],
    }


# ---- check + approve ------------------------------------------------------------

# Routing join shared with repository.list_bills: a TO (transfer) bill routes by
# the store's ho_transfer_code, every other series by ho_cust_code.
_ROUTED_BILLS_SQL = """
SELECT TOP (1) si.BNumber, CAST(si.BillDate AS DATE), ISNULL(si.BillAmount, 0),
       CAST(dst.store_id AS varchar(50)), dst.store_code, dst.store_name,
       (SELECT COUNT(*) FROM sync.ProductSaleInformation psi
         WHERE psi.tenant_id = si.tenant_id AND psi.store_id = si.store_id AND psi.Bnumber = si.BNumber) AS lines
FROM sync.SaleInformation si
JOIN dbo.stores dst ON dst.tenant_id = si.tenant_id AND (
     ((LTRIM(RTRIM(ISNULL(si.SeriesName, ''))) = 'TO' OR si.BNumber LIKE 'TO%')
      AND NULLIF(LTRIM(RTRIM(dst.ho_transfer_code)), '') = LTRIM(RTRIM(si.CustomerCode)))
  OR (NOT (LTRIM(RTRIM(ISNULL(si.SeriesName, ''))) = 'TO' OR si.BNumber LIKE 'TO%')
      AND NULLIF(LTRIM(RTRIM(dst.ho_cust_code)), '') = LTRIM(RTRIM(si.CustomerCode))))
WHERE si.tenant_id = ? AND si.store_id = ? AND si.BNumber = ? AND CAST(si.BillDate AS DATE) = CAST(? AS DATE)
"""


def _upsert(cur, tenant_id, nmw_store_id, bill, status, actor, note, lines, reply_required):
    cur.execute(
        """
        MERGE dbo.nmw_sales_dispatch_approval AS t
        USING (SELECT ? AS tenant_id, ? AS source_store_id, CAST(? AS DATETIME) AS bill_date, ? AS bnumber) AS s
            ON t.tenant_id = s.tenant_id AND t.source_store_id = s.source_store_id
           AND t.bill_date = s.bill_date AND t.bnumber = s.bnumber
        WHEN MATCHED THEN UPDATE SET status = ?, approved_by = ?, approved_at = GETDATE(), remarks = ?,
            mistake_note = ?, mistake_lines = ?, checked_by = ?, checked_at = GETDATE(),
            reply_required = ?, notice_id = NULL, store_reply = NULL, store_reply_at = NULL,
            store_reply_by = NULL, store_reply_note = NULL, lines_sig = NULL, corrected_at = NULL
        WHEN NOT MATCHED THEN INSERT (tenant_id, source_store_id, bill_date, bnumber, status, approved_by,
            approved_at, remarks, mistake_note, mistake_lines, checked_by, checked_at, reply_required)
            VALUES (s.tenant_id, s.source_store_id, s.bill_date, s.bnumber, ?, ?, GETDATE(), ?, ?, ?, ?, GETDATE(), ?);
        """,
        (tenant_id, nmw_store_id, bill["bill_date"], bill["bill_no"],
         status, actor, note, note if status == "mistake" else None, lines, actor, 1 if reply_required else 0,
         status, actor, note, note if status == "mistake" else None, lines, actor, 1 if reply_required else 0),
    )


def check_bills(tenant_id, nmw_store_id, bills, actor):
    """bills: [{bill_date, bill_no, mistake: bool, note, lines: [...]}].
    Mistake-free bills are approved and announced to their store's group;
    bills with a mistake are kept back. Returns counts + the queued notices."""
    approved, mistakes = [], []
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        for b in bills:
            lines = b.get("lines") or []
            has_mistake = bool(b.get("mistake")) or bool(lines)
            note = (b.get("note") or "").strip()[:500] or None
            lines_json = json.dumps(lines, ensure_ascii=False)[:20000] if lines else None
            if has_mistake:
                _upsert(cur, tenant_id, nmw_store_id, b, "mistake", actor, note or "Mistake marked", lines_json, False)
                mistakes.append(b)
            else:
                _upsert(cur, tenant_id, nmw_store_id, b, "approved", actor, note, None, True)
                approved.append(b)
        conn.commit()
    finally:
        cur.close()
        conn.close()
    notices = queue_notices(tenant_id, nmw_store_id, approved, actor) if approved else []
    return {"approved": len(approved), "mistakes": len(mistakes), "notices": notices}


def approve_with_notice(tenant_id, nmw_store_id, bills, actor, remarks=None):
    """Super admin's direct Approve: the same as a clean godown check."""
    return check_bills(tenant_id, nmw_store_id,
                       [{"bill_date": b["bill_date"], "bill_no": b["bill_no"], "note": remarks} for b in bills], actor)


# ---- WhatsApp notice ------------------------------------------------------------

def _store_targets(store_code):
    from modules.legacy_order import auto_order_entry

    for mt in (MESSAGE_TYPE, FALLBACK_MESSAGE_TYPE):
        try:
            setting = auto_order_entry.get_message_setting(store_code, mt)
        except Exception:
            logger.warning("[NMW_BILL_NOTICE] message setting lookup failed for %s", store_code, exc_info=True)
            return []
        if mt == MESSAGE_TYPE and setting.get("updated_at") is not None and not setting["enabled"]:
            return []  # WAREHOUSE_BILL saved and switched off for this store
        if setting["targets"] and (setting["enabled"] or mt == FALLBACK_MESSAGE_TYPE):
            return setting["targets"]
    return []


def _money(v):
    return f"Rs {float(v or 0):,.2f}"


def _message(ref, source_code, store_code, rows, actor):
    now = datetime.now()
    lines = [f"{ref} · {source_code} → {store_code} bills checked & approved",
             f"{now:%d/%m/%Y} {now.strftime('%I:%M %p').lstrip('0')} · Sent by {actor}", ""]
    total = 0.0
    for i, r in enumerate(rows, 1):
        total += float(r["amount"] or 0)
        lines.append(f"{i}. {r['bill_no']} · {r['bill_date']:%d/%m} · {r['lines']} items · {_money(r['amount'])}")
    lines += ["", f"Total {len(rows)} bill(s) · {_money(total)}", "",
              f"After checking the stock, reply to this message (or send {ref}): "
              "\"OK no mistake\", or \"shortage\" with the bill no / item. "
              "The Excel download opens after an OK, or once a short bill is modified."]
    return "\n".join(lines)


def queue_notices(tenant_id, nmw_store_id, bills, actor):
    """One notice per destination store for these just-approved bills."""
    conn = get_connection()
    cur = conn.cursor()
    out = []
    try:
        ensure_schema(cur)
        by_store = {}
        for b in bills:
            r = cur.execute(_ROUTED_BILLS_SQL, (tenant_id, nmw_store_id, b["bill_no"], b["bill_date"])).fetchone()
            if not r:
                continue
            by_store.setdefault((r[3], r[4], r[5]), []).append(
                {"bill_no": r[0], "bill_date": r[1], "amount": float(r[2] or 0), "lines": int(r[6] or 0)})
        for (store_id, store_code, _name), rows in by_store.items():
            targets = _store_targets(store_code)
            bills_json = json.dumps([{**r, "bill_date": r["bill_date"].isoformat()} for r in rows])
            cur.execute(
                "INSERT INTO dbo.nmw_bill_notice (tenant_id, source_store_id, dest_store_id, dest_store_code, "
                "bills_json, targets_json, status, created_by, last_error) OUTPUT INSERTED.notice_id "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (tenant_id, nmw_store_id, store_id, store_code, bills_json, json.dumps(targets),
                 "PENDING" if targets else "FAILED", actor,
                 None if targets else f"No WhatsApp group linked for {store_code} (Order Automation > Warehouse bills)."),
            )
            notice_id = int(cur.fetchone()[0])
            ref = f"{REF_PREFIX}{notice_id}"
            cur.execute("UPDATE dbo.nmw_bill_notice SET ref_code = ?, message_text = ? WHERE notice_id = ?",
                        (ref, _message(ref, "NMW", store_code, rows, actor), notice_id))
            for r in rows:
                cur.execute(
                    "UPDATE dbo.nmw_sales_dispatch_approval SET notice_id = ? WHERE tenant_id = ? "
                    "AND source_store_id = ? AND bnumber = ? AND CAST(bill_date AS DATE) = ?",
                    (notice_id, tenant_id, nmw_store_id, r["bill_no"], r["bill_date"]),
                )
            out.append({"notice_id": notice_id, "ref_code": ref, "store_code": store_code,
                        "bills": len(rows), "status": "PENDING" if targets else "FAILED"})
        conn.commit()
    finally:
        cur.close()
        conn.close()
    logger.info("[NMW_BILL_NOTICE] queued %s", out)
    return out


def _fetch(cur, notice_id):
    r = cur.execute(f"SELECT {_NOTICE_COLS} FROM dbo.nmw_bill_notice WHERE notice_id = ?", (notice_id,)).fetchone()
    return _notice_row(r) if r else None


def is_completion_ref(ref_code):
    """Completion notices ("all entries finished") carry a D suffix, solve notices an S."""
    return str(ref_code or "").upper().endswith("D")


def pending_notices(tenant_id, actor, store_ids=None):
    """Notices this PC may send now. The godown (store_ids None): its own
    dispatch notices at once, anyone's after the grace; completion notices are
    never the godown's. A store PM (store_ids given): only the completion
    notices of its own store(s), sent from the PM's own WhatsApp."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        base = (f"SELECT TOP 20 {_NOTICE_COLS} FROM dbo.nmw_bill_notice WHERE tenant_id = ? AND attempts < ? "
                "AND created_at >= DATEADD(day, -?, GETDATE()) "
                "AND (status = 'PENDING' OR (status = 'CLAIMED' AND claimed_at < DATEADD(second, -?, GETDATE()))) ")
        args = [tenant_id, MAX_ATTEMPTS, WATCH_DAYS, CLAIM_LEASE_SECONDS]
        if store_ids is None:
            sql = (base + "AND ISNULL(ref_code, '') NOT LIKE '%D' "
                   "AND (created_by = ? OR created_at < DATEADD(second, -?, GETDATE())) ORDER BY notice_id")
            args += [actor, CREATOR_GRACE_SECONDS]
        else:
            ids = [str(x) for x in store_ids if x]
            if not ids:
                return []
            marks = ", ".join("?" for _ in ids)
            sql = base + f"AND ref_code LIKE '%D' AND CAST(dest_store_id AS varchar(50)) IN ({marks}) ORDER BY notice_id"
            args += ids
        rows = cur.execute(sql, tuple(args)).fetchall()
        return [_notice_row(r) for r in rows]
    finally:
        cur.close()
        conn.close()


def notice_dest_store_id(notice_id):
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        r = cur.execute("SELECT CAST(dest_store_id AS varchar(50)) FROM dbo.nmw_bill_notice WHERE notice_id = ?",
                        (notice_id,)).fetchone()
        return r[0] if r else None
    finally:
        cur.close()
        conn.close()


def claim(notice_id, actor):
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        n = cur.execute(
            "UPDATE dbo.nmw_bill_notice SET status = 'CLAIMED', claimed_by = ?, claimed_at = GETDATE(), "
            "attempts = attempts + 1 WHERE notice_id = ? AND attempts < ? "
            "AND (status = 'PENDING' OR (status = 'CLAIMED' AND claimed_at < DATEADD(second, -?, GETDATE())))",
            (actor, notice_id, MAX_ATTEMPTS, CLAIM_LEASE_SECONDS),
        ).rowcount
        conn.commit()
        return _fetch(cur, notice_id) if n else None
    finally:
        cur.close()
        conn.close()


def report_sent(notice_id, actor, status, sent_to=None, error=None):
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        if status == "sent":
            cur.execute(
                "UPDATE dbo.nmw_bill_notice SET status = 'SENT', sent_by = ?, sent_to = ?, sent_at = GETDATE(), "
                "last_error = ? WHERE notice_id = ? AND status <> 'REPLIED'",
                (actor, (sent_to or "")[:400], (error or None) and error[:400], notice_id),
            )
        else:
            cur.execute(
                "UPDATE dbo.nmw_bill_notice SET status = CASE WHEN attempts >= ? THEN 'FAILED' ELSE 'PENDING' END, "
                "last_error = ?, claimed_at = NULL WHERE notice_id = ? AND status NOT IN ('SENT', 'REPLIED')",
                (MAX_ATTEMPTS, f"{actor}: {error or 'send failed'}"[:400], notice_id),
            )
        conn.commit()
        return _fetch(cur, notice_id)
    finally:
        cur.close()
        conn.close()


def watch_list(tenant_id, actor):
    """Sent notices still waiting for the store's reply, sent from this login's
    WhatsApp (only that WhatsApp holds the message to be replied to)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        rows = cur.execute(
            f"SELECT TOP 20 {_NOTICE_COLS} FROM dbo.nmw_bill_notice WHERE tenant_id = ? AND status = 'SENT' "
            "AND ISNULL(ref_code, '') NOT LIKE '%D' AND ISNULL(ref_code, '') NOT LIKE '%S' "
            "AND sent_by = ? AND sent_at >= DATEADD(day, -?, GETDATE()) ORDER BY notice_id",
            (tenant_id, actor, WATCH_DAYS),
        ).fetchall()
        cur.execute(
            "UPDATE dbo.nmw_bill_notice SET reply_checked_at = GETDATE() WHERE tenant_id = ? AND status = 'SENT' "
            "AND sent_by = ?", (tenant_id, actor))
        conn.commit()
        return [_notice_row(r) for r in rows]
    finally:
        cur.close()
        conn.close()


def classify(text):
    """'ok' or 'shortage' for a store's free-text answer."""
    import re

    t = (text or "").lower()
    if re.search(r"\b(no|nil|zero|without)\s+(mistakes?|shortages?|short|issues?|problems?|difference)", t):
        return "ok"
    if re.search(r"short|missing|less|not\s+(received|came|come)|damage|broken|excess|wrong|mistake|mismatch", t):
        return "shortage"
    return "ok"


def _lines_sig(cur, tenant_id, source_store_id, bill_no):
    r = cur.execute(
        "SELECT COUNT(*), CHECKSUM_AGG(CHECKSUM(ID)) FROM sync.ProductSaleInformation "
        "WHERE tenant_id = ? AND store_id = ? AND Bnumber = ?", (tenant_id, source_store_id, bill_no)).fetchone()
    return f"{int(r[0] or 0)}:{r[1] or 0}"


def record_reply(notice_id, text, by, via, bills=None):
    """The store answered. bills: [{bill_no, bill_date, kind: ok|shortage, note}]
    from the app's buttons; None = a WhatsApp text, classified here (a shortage
    naming bill numbers marks just those, else every bill of the notice).
    A bill's first WhatsApp answer stands; an app answer may replace it."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        notice = _fetch(cur, notice_id)
        if not notice:
            return None
        src = cur.execute("SELECT CAST(source_store_id AS varchar(50)) FROM dbo.nmw_bill_notice WHERE notice_id = ?",
                          (notice_id,)).fetchone()[0]
        if bills is None:
            kind = classify(text)
            upper = (text or "").upper()
            named = {b["bill_no"] for b in notice["bills"] if b.get("bill_no") and b["bill_no"].upper() in upper}
            bills = [{**b, "kind": "shortage" if kind == "shortage" and (not named or b["bill_no"] in named) else "ok",
                      "note": text} for b in notice["bills"]]
        for b in bills:
            kind = "shortage" if b.get("kind") == "shortage" else "ok"
            sig = _lines_sig(cur, notice["tenant_id"], src, b["bill_no"]) if kind == "shortage" else None
            cur.execute(
                "UPDATE dbo.nmw_sales_dispatch_approval SET store_reply = ?, store_reply_at = GETDATE(), "
                "store_reply_by = ?, store_reply_note = ?, lines_sig = ?, corrected_at = NULL "
                "WHERE tenant_id = ? AND source_store_id = ? AND bnumber = ? AND CAST(bill_date AS DATE) = ? "
                "AND status = 'approved' AND (store_reply IS NULL OR ? = 'APP')",
                (kind, (by or "")[:200], (b.get("note") or text or "")[:1000], sig,
                 notice["tenant_id"], src, b["bill_no"], str(b["bill_date"])[:10], via),
            )
        cur.execute(
            "UPDATE dbo.nmw_bill_notice SET status = 'REPLIED', replied_at = ISNULL(replied_at, GETDATE()), "
            "reply_text = ?, reply_by = ?, reply_via = ? WHERE notice_id = ?",
            ((text or "")[:500], (by or "")[:200], via, notice_id),
        )
        conn.commit()
        return _fetch(cur, notice_id)
    finally:
        cur.close()
        conn.close()


def reply_states(notice_id):
    """The notice's dispatched bills with the store's answer so far:
    [{bill_no, kind: ok|shortage|None, note}]."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        rows = cur.execute(
            "SELECT bnumber, store_reply, store_reply_note FROM dbo.nmw_sales_dispatch_approval "
            "WHERE notice_id = ? AND status = 'approved'", (notice_id,)).fetchall()
        return [{"bill_no": r[0], "kind": r[1], "note": r[2]} for r in rows]
    finally:
        cur.close()
        conn.close()


def refresh_corrections(tenant_id, nmw_store_id):
    """Shortage bills NMW has since modified (their lines changed) open up."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        rows = cur.execute(
            "SELECT bnumber, bill_date, lines_sig FROM dbo.nmw_sales_dispatch_approval WHERE tenant_id = ? "
            "AND source_store_id = ? AND store_reply = 'shortage' AND corrected_at IS NULL",
            (tenant_id, nmw_store_id)).fetchall()
        changed = 0
        for bn, bd, sig in rows:
            if _lines_sig(cur, tenant_id, nmw_store_id, bn) != sig:
                cur.execute(
                    "UPDATE dbo.nmw_sales_dispatch_approval SET corrected_at = GETDATE() WHERE tenant_id = ? "
                    "AND source_store_id = ? AND bnumber = ? AND bill_date = ?", (tenant_id, nmw_store_id, bn, bd))
                changed += 1
        conn.commit()
        return changed
    finally:
        cur.close()
        conn.close()


def mark_corrected(tenant_id, nmw_store_id, bill_no, bill_date, note=None, actor=None):
    """Godown / super admin: the shortage was settled without a bill change. The
    solve details are kept on the bill and told to the store's group."""
    note = (note or "").strip()[:500] or None
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        n = cur.execute(
            "UPDATE dbo.nmw_sales_dispatch_approval SET corrected_at = GETDATE(), corrected_note = ?, corrected_by = ? "
            "WHERE tenant_id = ? AND source_store_id = ? AND bnumber = ? AND CAST(bill_date AS DATE) = ? "
            "AND store_reply = 'shortage'",
            (note, actor, tenant_id, nmw_store_id, bill_no, bill_date)).rowcount
        if n:
            r = cur.execute(_ROUTED_BILLS_SQL, (tenant_id, nmw_store_id, bill_no, bill_date)).fetchone()
            if r:
                targets = _store_targets(r[4])
                text = (f"Issue solved · {r[4]}\nBill {bill_no} ({_money(r[2])}) is settled by NMW"
                        + (f".\nDetails: {note}" if note else ".")
                        + "\nPlease check, receive the stock and confirm your purchase entry.")
                cur.execute(
                    "INSERT INTO dbo.nmw_bill_notice (tenant_id, source_store_id, dest_store_id, dest_store_code, "
                    "bills_json, message_text, targets_json, status, created_by, last_error) OUTPUT INSERTED.notice_id "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    (tenant_id, nmw_store_id, r[3], r[4],
                     json.dumps([{"bill_no": bill_no, "bill_date": str(r[1]), "amount": float(r[2] or 0)}]), text,
                     json.dumps(targets), "PENDING" if targets else "FAILED", actor,
                     None if targets else f"No WhatsApp group linked for {r[4]}."))
                nid = int(cur.fetchone()[0])
                cur.execute("UPDATE dbo.nmw_bill_notice SET ref_code = ? WHERE notice_id = ?", (f"{REF_PREFIX}{nid}S", nid))
        conn.commit()
        return n
    finally:
        cur.close()
        conn.close()


def queue_missing_notices(tenant_id, nmw_store_id, actor):
    """Bills the godown dispatched without a store notice (older approval path):
    tell each store's group now and open them for the store's reply. Only recent
    approvals are touched so history is never re-sent."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        rows = cur.execute(
            "SELECT bnumber, CAST(bill_date AS DATE) FROM dbo.nmw_sales_dispatch_approval "
            "WHERE tenant_id = ? AND source_store_id = ? AND status = 'approved' AND notice_id IS NULL "
            "AND store_reply IS NULL AND approved_at >= DATEADD(day, -2, GETDATE()) "
            "AND bill_date >= DATEADD(day, -7, GETDATE())", (tenant_id, nmw_store_id)).fetchall()
        bills = [{"bill_no": r[0], "bill_date": r[1]} for r in rows]
        for b in bills:
            cur.execute("UPDATE dbo.nmw_sales_dispatch_approval SET reply_required = 1 WHERE tenant_id = ? "
                        "AND source_store_id = ? AND bnumber = ? AND CAST(bill_date AS DATE) = ?",
                        (tenant_id, nmw_store_id, b["bill_no"], b["bill_date"]))
        conn.commit()
    finally:
        cur.close()
        conn.close()
    return queue_notices(tenant_id, nmw_store_id, bills, actor) if bills else []


def _amt(b):
    return f" ({float(b['amount']):.2f})" if b.get("amount") is not None else ""


def reply_text(store_code, ref, bills, by):
    """The PM's answer as ONE group message: every bill with its amount, the
    no-mistake ones first, then each issue bill with its remark."""
    short = [b for b in bills if b.get("kind") == "shortage"]
    good = [b for b in bills if b.get("kind") != "shortage"]
    lines = [f"{ref} · {store_code} reply by {by}"]
    if good:
        lines.append(f"Received & checked - no mistake ({len(good)} bill(s)):")
        lines += [f"- {b['bill_no']}{_amt(b)}" for b in good]
    if short:
        lines.append(f"Issues reported ({len(short)} bill(s)):")
        lines += [f"- {b['bill_no']}{_amt(b)}: {b.get('note') or 'issue'}" for b in short]
        lines.append("Please modify the bill(s); the download opens once the bill is corrected.")
    return "\n".join(lines)


def notice_for_bill(tenant_id, nmw_store_id, bill_no, bill_date):
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        r = cur.execute(
            "SELECT notice_id FROM dbo.nmw_sales_dispatch_approval WHERE tenant_id = ? AND source_store_id = ? "
            "AND bnumber = ? AND CAST(bill_date AS DATE) = ?", (tenant_id, nmw_store_id, bill_no, bill_date)).fetchone()
        return _fetch(cur, r[0]) if r and r[0] else None
    finally:
        cur.close()
        conn.close()


def get_notice(notice_id):
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        return _fetch(cur, notice_id)
    finally:
        cur.close()
        conn.close()


def resend(notice_id):
    """Put a failed / unanswered notice back in the queue (super admin)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        ensure_schema(cur)
        row = _fetch(cur, notice_id)
        if not row:
            return None
        targets = row["targets"] or _store_targets(row["dest_store_code"])
        cur.execute(
            "UPDATE dbo.nmw_bill_notice SET status = ?, targets_json = ?, attempts = 0, claimed_by = NULL, "
            "claimed_at = NULL, last_error = ? WHERE notice_id = ? AND status <> 'REPLIED'",
            ("PENDING" if targets else "FAILED", json.dumps(targets),
             None if targets else f"No WhatsApp group linked for {row['dest_store_code']}.", notice_id),
        )
        conn.commit()
        return _fetch(cur, notice_id)
    finally:
        cur.close()
        conn.close()


def remind(tenant_id, notice_ids):
    """Re-queue unanswered dispatch notices as a 'stock ready, come and collect'
    reminder. One message per notice (= per store group); answered notices are
    skipped. Returns the notices that were queued."""
    conn = get_connection()
    cur = conn.cursor()
    out = []
    try:
        ensure_schema(cur)
        for nid in notice_ids:
            row = _fetch(cur, nid)
            if not row or row["tenant_id"].lower() != tenant_id.lower() or row["status"] == "REPLIED":
                continue
            targets = row["targets"] or _store_targets(row["dest_store_code"])
            body = (row["message_text"] or "").split("\n\n", 1)[-1] if (row["message_text"] or "").startswith("REMINDER") else (row["message_text"] or "")
            text = (f"REMINDER · {row['ref_code']} · {row['dest_store_code']}: stock is ready, please come and collect "
                    f"and update stock received.\n\n{body}")
            cur.execute(
                "UPDATE dbo.nmw_bill_notice SET message_text = ?, status = ?, targets_json = ?, attempts = 0, "
                "claimed_by = NULL, claimed_at = NULL, last_error = ? WHERE notice_id = ? AND status <> 'REPLIED'",
                (text, "PENDING" if targets else "FAILED", json.dumps(targets),
                 None if targets else f"No WhatsApp group linked for {row['dest_store_code']}.", nid),
            )
            out.append(nid)
        conn.commit()
        return [_fetch(cur, n) for n in out]
    finally:
        cur.close()
        conn.close()


def _fmt_time(value):
    try:
        return f"{value:%d/%m/%Y} {value.strftime('%I:%M %p').lstrip('0')}"
    except Exception:
        return str(value or "-")[:16]


def notify_completion(tenant_id, nmw_store_id, bills):
    """When EVERY bill of a dispatch notice is received by the store AND its
    purchase entry is completed, queue ONE text for that store's WhatsApp group:
    all warehouse bill entries finished, bill count, total value, received time
    and completed time. Sent once per notice (done_notice_id). `bills` is the
    just-listed bill rows; a notice is judged only when all of its bills are in
    the list. Returns the number of completion notices queued."""
    by_notice = {}
    for b in bills:
        if b.get("notice_id"):
            by_notice.setdefault(b["notice_id"], []).append(b)
    if not by_notice:
        return 0
    conn = get_connection()
    cur = conn.cursor()
    queued = 0
    try:
        ensure_schema(cur)
        for notice_id, rows in by_notice.items():
            notice = _fetch(cur, notice_id)
            if not notice or notice["tenant_id"].lower() != tenant_id.lower():
                continue
            if cur.execute("SELECT done_notice_id FROM dbo.nmw_bill_notice WHERE notice_id = ?", (notice_id,)).fetchone()[0]:
                continue
            expected = {(x.get("bill_no"), str(x.get("bill_date"))[:10]) for x in notice["bills"]}
            live = [r for r in rows if not r.get("is_cancelled")]
            have = {(r.get("bill_no"), str(r.get("bill_date"))[:10]) for r in live}
            if not expected or not expected.issubset(have):
                continue
            mine = [r for r in live if (r.get("bill_no"), str(r.get("bill_date"))[:10]) in expected]
            if not all(r.get("store_reply") and r.get("purchase_status") == "completed"
                       and (r.get("store_reply") == "ok" or r.get("corrected_at")) for r in mine):
                continue
            targets = notice["targets"] or _store_targets(notice["dest_store_code"])
            if not targets:
                continue
            # Take the notice first (-1 = being queued): two bill lists loaded at
            # the same moment both passed the check above and queued WB35D twice
            # (2026-12-12, notices 37 + 38).
            if not cur.execute("UPDATE dbo.nmw_bill_notice SET done_notice_id = -1 "
                               "WHERE notice_id = ? AND done_notice_id IS NULL", (notice_id,)).rowcount:
                conn.commit()
                continue
            total = sum(float(r.get("bill_amount") or 0) for r in mine)
            received_at = max((r["store_reply_at"] for r in mine if r.get("store_reply_at")), default=None)
            now = datetime.now()
            ref = f"{notice['ref_code']}D"
            lines = [f"{ref} · {notice['dest_store_code']}: ALL warehouse bill entries finished",
                     f"Bills: {len(mine)}",
                     f"Total bill value: {_money(total)}",
                     f"Received: {_fmt_time(received_at) if received_at else '-'}",
                     f"Entry completed: {_fmt_time(now)}", ""]
            for i, r in enumerate(mine, 1):
                lines.append(f"{i}. {r['bill_no']} · {_money(r.get('bill_amount'))}")
            cur.execute(
                "INSERT INTO dbo.nmw_bill_notice (tenant_id, source_store_id, dest_store_id, dest_store_code, ref_code, "
                "bills_json, message_text, targets_json, status, created_by) OUTPUT INSERTED.notice_id "
                "SELECT tenant_id, source_store_id, dest_store_id, dest_store_code, ?, bills_json, ?, ?, 'PENDING', 'system' "
                "FROM dbo.nmw_bill_notice WHERE notice_id = ?",
                (ref, chr(10).join(lines), json.dumps(targets), notice_id),
            )
            done_id = int(cur.fetchone()[0])
            cur.execute("UPDATE dbo.nmw_bill_notice SET done_notice_id = ? WHERE notice_id = ?", (done_id, notice_id))
            conn.commit()
            queued += 1
        return queued
    finally:
        cur.close()
        conn.close()
