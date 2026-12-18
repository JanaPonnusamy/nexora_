"""WhatsApp sends HO could not make itself, handed to the super admin's desktop
app (owner request 2026-12-13).

HO sends from its own headless WhatsApp Web (service.py), a separate linked
device that can get logged out. Until someone re-scans its QR, every
distribution Excel and RG sheet failed, although the super admin's Stock
Client was linked with the same number. Now a send that finds the HO session
logged out is queued here; the super admin's Stock Client (orderNoticeSender.js)
claims it, sends it from its own WhatsApp, and reports back. A distribution
item's WhatsApp status is updated from that result.

Tables live in NEXORA_PLATFORM (dbo.wa_desktop_outbox, dbo.wa_desktop_outbox_file).
"""
from __future__ import annotations

from config.database import get_connection

# A claimed message not reported back within this long can be claimed again.
LEASE_MINUTES = 5
MAX_ATTEMPTS = 5

# procurement.distribution_run_item.whatsapp_status while the desktop app has it.
DESKTOP_PENDING = "desktop_pending"

_SCHEMA = """
IF OBJECT_ID('dbo.wa_desktop_outbox', 'U') IS NULL
    CREATE TABLE dbo.wa_desktop_outbox (
        outbox_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        source VARCHAR(40) NOT NULL,
        chat NVARCHAR(200) NOT NULL,
        text NVARCHAR(MAX) NULL,
        ref_kind VARCHAR(40) NULL,
        ref_id NVARCHAR(64) NULL,
        status VARCHAR(12) NOT NULL DEFAULT 'PENDING',
        attempts INT NOT NULL DEFAULT 0,
        created_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        claimed_at DATETIME2(0) NULL,
        claimed_by NVARCHAR(128) NULL,
        finished_at DATETIME2(0) NULL,
        error NVARCHAR(1000) NULL
    );
IF OBJECT_ID('dbo.wa_desktop_outbox_file', 'U') IS NULL
    CREATE TABLE dbo.wa_desktop_outbox_file (
        outbox_id BIGINT NOT NULL,
        file_no INT NOT NULL,
        file_name NVARCHAR(260) NOT NULL,
        content VARBINARY(MAX) NOT NULL,
        CONSTRAINT PK_wa_desktop_outbox_file PRIMARY KEY (outbox_id, file_no)
    );
"""
_ready = False


def _conn():
    global _ready
    conn = get_connection()
    if not _ready:
        conn.cursor().execute(_SCHEMA)
        conn.commit()
        _ready = True
    return conn


def queue(chat, text, files, source, ref_kind=None, ref_id=None):
    """Queue one message (text + any files, as [(name, bytes)]) for `chat`.
    A newer message for the same ref replaces an unsent older one."""
    conn = _conn()
    try:
        cur = conn.cursor()
        if ref_kind and ref_id:
            cur.execute(
                "UPDATE dbo.wa_desktop_outbox SET status = 'REPLACED', finished_at = SYSUTCDATETIME() "
                "WHERE ref_kind = ? AND ref_id = ? AND status IN ('PENDING', 'CLAIMED')",
                (ref_kind, ref_id),
            )
        cur.execute(
            "INSERT INTO dbo.wa_desktop_outbox (source, chat, text, ref_kind, ref_id) "
            "OUTPUT INSERTED.outbox_id VALUES (?, ?, ?, ?, ?)",
            (source, chat, text or "", ref_kind, ref_id),
        )
        outbox_id = int(cur.fetchone()[0])
        for no, (name, content) in enumerate(files or [], start=1):
            cur.execute(
                "INSERT INTO dbo.wa_desktop_outbox_file (outbox_id, file_no, file_name, content) VALUES (?, ?, ?, ?)",
                (outbox_id, no, name, content),
            )
        conn.commit()
        return outbox_id
    finally:
        conn.close()


def _claimable_sql():
    return (
        "(status = 'PENDING' OR (status = 'CLAIMED' AND claimed_at < DATEADD(MINUTE, -%d, SYSUTCDATETIME()))) "
        "AND attempts < %d" % (LEASE_MINUTES, MAX_ATTEMPTS)
    )


def _row(r):
    return {
        "outbox_id": int(r[0]), "source": r[1], "chat": r[2], "text": r[3] or "",
        "status": r[4], "attempts": int(r[5]),
        "created_at": r[6].isoformat() + "Z" if r[6] else None,
        "files": [],
    }


def _files(cur, outbox_id):
    cur.execute(
        "SELECT file_no, file_name FROM dbo.wa_desktop_outbox_file WHERE outbox_id = ? ORDER BY file_no",
        (outbox_id,),
    )
    return [{"file_no": int(no), "name": name} for no, name in cur.fetchall()]


def pending():
    """The oldest message waiting for a desktop app, or None."""
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT TOP 1 outbox_id, source, chat, text, status, attempts, created_at "
            "FROM dbo.wa_desktop_outbox WHERE " + _claimable_sql() + " ORDER BY outbox_id"
        )
        r = cur.fetchone()
        if not r:
            return None
        item = _row(r)
        item["files"] = _files(cur, item["outbox_id"])
        return item
    finally:
        conn.close()


def claim(outbox_id, claimed_by):
    """Lease one message to one app; None if another app already has it."""
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.wa_desktop_outbox SET status = 'CLAIMED', claimed_at = SYSUTCDATETIME(), "
            "claimed_by = ?, attempts = attempts + 1 WHERE outbox_id = ? AND " + _claimable_sql(),
            (claimed_by, outbox_id),
        )
        if cur.rowcount != 1:
            conn.rollback()
            return None
        conn.commit()
        cur.execute(
            "SELECT outbox_id, source, chat, text, status, attempts, created_at "
            "FROM dbo.wa_desktop_outbox WHERE outbox_id = ?",
            (outbox_id,),
        )
        item = _row(cur.fetchone())
        item["files"] = _files(cur, outbox_id)
        return item
    finally:
        conn.close()


def file_content(outbox_id, file_no):
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT file_name, content FROM dbo.wa_desktop_outbox_file WHERE outbox_id = ? AND file_no = ?",
            (outbox_id, file_no),
        )
        r = cur.fetchone()
        return (r[0], bytes(r[1])) if r else None
    finally:
        conn.close()


def report(outbox_id, sent, error, reported_by):
    """Record the desktop app's result. A failure goes back to PENDING until
    MAX_ATTEMPTS; the linked distribution item follows the final outcome."""
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT status, attempts, ref_kind, ref_id FROM dbo.wa_desktop_outbox WHERE outbox_id = ?",
            (outbox_id,),
        )
        r = cur.fetchone()
        if not r:
            return None
        if r[0] not in ("CLAIMED", "PENDING"):
            return {"outbox_id": outbox_id, "status": r[0]}   # replaced or already final
        final = sent or int(r[1]) >= MAX_ATTEMPTS
        status = "SENT" if sent else ("FAILED" if final else "PENDING")
        cur.execute(
            "UPDATE dbo.wa_desktop_outbox SET status = ?, error = ?, claimed_by = ?, "
            "finished_at = CASE WHEN ? = 1 THEN SYSUTCDATETIME() ELSE NULL END WHERE outbox_id = ?",
            (status, (error or None) and str(error)[:1000], reported_by, 1 if final else 0, outbox_id),
        )
        if final and r[2] == "distribution_item":
            wa_status = "sent" if sent else "failed"
            wa_error = None if sent else (str(error or "not sent")[:1000])
            cur.execute(
                "UPDATE procurement.distribution_run_item SET whatsapp_status = ?, whatsapp_error = ? "
                "WHERE run_item_id = ?",
                (wa_status, wa_error, r[3]),
            )
            cur.execute(
                "UPDATE procurement.distribution_queue SET status = ?, error_message = ?, "
                "sent_at = CASE WHEN ? = 'sent' THEN GETDATE() ELSE sent_at END WHERE run_item_id = ?",
                (wa_status, wa_error, wa_status, r[3]),
            )
        conn.commit()
        return {"outbox_id": outbox_id, "status": status}
    finally:
        conn.close()


def recent(days=3):
    conn = _conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT outbox_id, source, chat, status, attempts, created_at, claimed_by, finished_at, error "
            "FROM dbo.wa_desktop_outbox WHERE created_at >= DATEADD(DAY, -?, SYSUTCDATETIME()) "
            "ORDER BY outbox_id DESC",
            (int(days),),
        )
        return [
            {"outbox_id": int(r[0]), "source": r[1], "chat": r[2], "status": r[3], "attempts": int(r[4]),
             "created_at": r[5].isoformat() + "Z" if r[5] else None, "claimed_by": r[6],
             "finished_at": r[7].isoformat() + "Z" if r[7] else None, "error": r[8]}
            for r in cur.fetchall()
        ]
    finally:
        conn.close()
