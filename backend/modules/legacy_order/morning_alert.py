"""Morning auto order WhatsApp alerts (owner request 2026-12-09, .32 SMS).

One text per store per day and kind, to the tenant's morning `alert_chat`:
  CUTOFF     the store has no order at the last start time (`until`);
  FAILED     the morning run gave up on the store;
  LATE_DONE  a store that got a CUTOFF alert has its order after all.

HO's own WhatsApp cannot send unattended, so the alerts wait in the tenant's
OrderNMC (dbo.LegacyMorningAlert) for the super admin's Stock Client, which
sends them from the super admin's WhatsApp -- the same claim/result lease as
the order images (order_notice outbox). Each tenant's alerts stay in its own
database; nothing is copied to another HO or tenant.
"""
from __future__ import annotations

import datetime
import logging
import re

from modules.legacy_order import database

logger = logging.getLogger(__name__)

CUTOFF, FAILED, LATE_DONE = "CUTOFF", "FAILED", "LATE_DONE"
CLAIM_LEASE_SECONDS = 300
MAX_ATTEMPTS = 5

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.LegacyMorningAlert', 'U') IS NULL
    CREATE TABLE dbo.LegacyMorningAlert (
        AlertId INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        StoreName NVARCHAR(50) NOT NULL,
        RunDate DATE NOT NULL,
        Kind VARCHAR(12) NOT NULL,
        Chat NVARCHAR(200) NOT NULL,
        Text NVARCHAR(1000) NOT NULL,
        Status VARCHAR(12) NOT NULL DEFAULT 'PENDING',
        Attempts INT NOT NULL DEFAULT 0,
        CreatedAt DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        ClaimedBy NVARCHAR(128) NULL,
        ClaimedAt DATETIME2(0) NULL,
        SentAt DATETIME2(0) NULL,
        LastError NVARCHAR(400) NULL,
        CONSTRAINT UQ_LegacyMorningAlert UNIQUE (StoreName, RunDate, Kind)
    );
"""
_COLS = "AlertId, StoreName, RunDate, Kind, Chat, Text, Status, Attempts, CreatedAt, ClaimedBy, SentAt, LastError"

# (database, store, day, kind) already queued by this process: the cut-off
# check runs every scheduler pass, this keeps it to one query per alert.
_queued: set = set()


def _row(r):
    at = lambda v: v.isoformat() if v else None  # noqa: E731
    return {"alert_id": int(r[0]), "store_name": r[1], "run_date": at(r[2]), "kind": r[3], "chat": r[4],
            "text": r[5], "status": r[6], "attempts": int(r[7] or 0), "created_at": at(r[8]),
            "claimed_by": r[9], "sent_at": at(r[10]), "last_error": r[11]}


def label(tenant):
    """'SMS' for OrderSMS: the tenant's name, else its database without 'Order'."""
    return tenant.get("tenant_name") or re.sub(r"^order", "", tenant.get("database") or "", flags=re.I) or "HO"


def text_for(kind, tenant, store_name, settings, message=None, rows=None, at=None):
    head = f"{label(tenant)} morning order - {store_name}"
    detail = f" Last: {message}" if message else ""
    if kind == CUTOFF:
        tail = (f" Still retrying every {settings['retry_minutes']} min until the order is generated."
                if settings.get("extend") else " No more automatic tries today.")
        return f"{head}: no order at {settings['until']}.{detail}{tail}"
    if kind == FAILED:
        return f"{head}: gave up, no order today.{detail}"
    return f"{head}: order generated at {(at or datetime.datetime.now()):%H:%M}" + (f" ({rows} rows)." if rows else ".")


def queue(store_name, day, kind, chat, text):
    """Queue the alert once per store/day/kind (current tenant). True if new."""
    if not chat:
        return False
    key = (database.active_database_name().upper(), store_name.strip().upper(), day, kind)
    if key in _queued:
        return False
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        n = cur.execute(
            "INSERT INTO dbo.LegacyMorningAlert (StoreName, RunDate, Kind, Chat, Text) "
            "SELECT ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM dbo.LegacyMorningAlert "
            "WHERE StoreName = ? AND RunDate = ? AND Kind = ?)",
            store_name, day, kind, chat[:200], text[:1000], store_name, day, kind).rowcount
        conn.commit()
    _queued.add(key)
    if n:
        logger.info("[MORNING_ALERT] %s %s %s queued for %s", store_name, day, kind, chat)
    return bool(n)


def alerted(store_name, day, kind):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        conn.commit()
        return cur.execute("SELECT 1 FROM dbo.LegacyMorningAlert WHERE StoreName = ? AND RunDate = ? AND Kind = ?",
                           store_name, day, kind).fetchone() is not None


def pending():
    """The oldest alert of today still waiting for a WhatsApp (current tenant)."""
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        conn.commit()
        r = cur.execute(
            f"SELECT TOP 1 {_COLS} FROM dbo.LegacyMorningAlert "
            "WHERE RunDate = CAST(SYSDATETIME() AS DATE) AND Attempts < ? "
            "AND (Status = 'PENDING' OR (Status = 'CLAIMED' AND ClaimedAt < DATEADD(second, ?, SYSDATETIME()))) "
            "ORDER BY AlertId",
            MAX_ATTEMPTS, -CLAIM_LEASE_SECONDS).fetchone()
    return _row(r) if r else None


def claim(alert_id, by):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        n = cur.execute(
            "UPDATE dbo.LegacyMorningAlert SET Status = 'CLAIMED', ClaimedBy = ?, ClaimedAt = SYSDATETIME(), "
            "Attempts = Attempts + 1 WHERE AlertId = ? AND Attempts < ? "
            "AND (Status = 'PENDING' OR (Status = 'CLAIMED' AND ClaimedAt < DATEADD(second, ?, SYSDATETIME())))",
            str(by or "")[:128], int(alert_id), MAX_ATTEMPTS, -CLAIM_LEASE_SECONDS).rowcount
        conn.commit()
        if not n:
            return None
        r = cur.execute(f"SELECT {_COLS} FROM dbo.LegacyMorningAlert WHERE AlertId = ?", int(alert_id)).fetchone()
    return _row(r) if r else None


def report(alert_id, status, by=None, error=None):
    """sent -> SENT; failed -> PENDING again (FAILED once the tries are used up)."""
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        if status == "sent":
            cur.execute("UPDATE dbo.LegacyMorningAlert SET Status = 'SENT', SentAt = SYSDATETIME(), LastError = NULL "
                        "WHERE AlertId = ?", int(alert_id))
        else:
            cur.execute(
                "UPDATE dbo.LegacyMorningAlert SET Status = CASE WHEN Attempts >= ? THEN 'FAILED' ELSE 'PENDING' END, "
                "LastError = ?, ClaimedAt = NULL WHERE AlertId = ? AND Status <> 'SENT'",
                MAX_ATTEMPTS, f"{by or ''}: {error or 'send failed'}"[:400], int(alert_id))
        conn.commit()
        r = cur.execute(f"SELECT {_COLS} FROM dbo.LegacyMorningAlert WHERE AlertId = ?", int(alert_id)).fetchone()
    return _row(r) if r else None


def recent(days=7):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        conn.commit()
        rows = cur.execute(f"SELECT TOP 200 {_COLS} FROM dbo.LegacyMorningAlert "
                           "WHERE RunDate >= DATEADD(day, ?, CAST(SYSDATETIME() AS DATE)) ORDER BY AlertId DESC",
                           -int(days)).fetchall()
    return [_row(r) for r in rows]
