"""WhatsApp profiles of the desktop apps, and every message they send
(owner request 2026-12-02).

A Stock Client runs WhatsApp Web itself (electron/whatsapp.cjs): either the
store PC's own WhatsApp (STORE profile, nobody signed in) or the signed-in
user's own WhatsApp (USER profile, per PC). Each app reports here every
minute -- link state, which account, its stores -- and uploads its local send
log, so a super admin can see from one place which stores / users can send,
what was sent, and what failed, and can switch a profile's automatic sending
(order image, day summary) off.

Tables live in NEXORA_PLATFORM (dbo.wa_client_profiles, dbo.wa_client_messages).
Times are UTC.
"""
from __future__ import annotations

import datetime

from fastapi import APIRouter, Depends, HTTPException

from config.database import get_connection
from dependencies.auth import get_current_user
from dependencies.store_scope import require_super_admin

router = APIRouter(prefix="/api/wa-clients", tags=["WhatsApp clients"])

ONLINE_SECONDS = 180
MAX_ENTRIES = 200

_SCHEMA = """
IF OBJECT_ID('dbo.wa_client_profiles', 'U') IS NULL
    CREATE TABLE dbo.wa_client_profiles (
        profile_key NVARCHAR(200) NOT NULL PRIMARY KEY,
        scope VARCHAR(8) NOT NULL,
        machine_name NVARCHAR(100) NOT NULL,
        fingerprint NVARCHAR(80) NULL,
        username NVARCHAR(128) NULL,
        tenant_id NVARCHAR(64) NULL,
        store_codes NVARCHAR(200) NULL,
        app_name NVARCHAR(40) NULL,
        app_version NVARCHAR(20) NULL,
        wa_state VARCHAR(20) NULL,
        wa_enabled BIT NOT NULL DEFAULT 0,
        wa_account NVARCHAR(120) NULL,
        sending_enabled BIT NOT NULL DEFAULT 1,
        note NVARCHAR(300) NULL,
        first_seen_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        last_seen_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        last_sent_at DATETIME2(0) NULL,
        updated_by NVARCHAR(128) NULL
    );
IF OBJECT_ID('dbo.wa_client_messages', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.wa_client_messages (
        message_id BIGINT IDENTITY(1,1) NOT NULL PRIMARY KEY,
        profile_key NVARCHAR(200) NOT NULL,
        scope VARCHAR(8) NOT NULL,
        username NVARCHAR(128) NULL,
        machine_name NVARCHAR(100) NULL,
        store_codes NVARCHAR(200) NULL,
        chat NVARCHAR(200) NULL,
        source VARCHAR(40) NULL,
        status VARCHAR(12) NOT NULL,
        error NVARCHAR(400) NULL,
        files NVARCHAR(400) NULL,
        text_preview NVARCHAR(200) NULL,
        sent_at DATETIME2(0) NOT NULL,
        received_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME()
    );
    CREATE INDEX IX_wa_client_messages_sent ON dbo.wa_client_messages (sent_at DESC);
    CREATE INDEX IX_wa_client_messages_profile ON dbo.wa_client_messages (profile_key, sent_at);
END
"""
_ready = False


def _conn():
    global _ready
    conn = get_connection()
    if not _ready:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        conn.commit()
        _ready = True
    return conn


def _text(value, limit):
    value = str(value or "").strip()
    return value[:limit] or None


def _iso(value):
    return value.isoformat() + "Z" if value else None


def _parse_at(value):
    """A client ISO time (UTC, 'Z') -> naive UTC; now when missing or bad."""
    try:
        at = datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if at.tzinfo:
            at = at.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return at.replace(microsecond=0)
    except (TypeError, ValueError):
        return datetime.datetime.utcnow().replace(microsecond=0)


def _identity(body: dict, user: dict):
    """(profile_key, scope, username, machine). A USER profile is the signed-in
    user's own WhatsApp on that PC; a STORE profile is the PC's shared one."""
    machine = _text(body.get("machine_name"), 100)
    if not machine:
        raise HTTPException(status_code=400, detail="machine_name is required.")
    username = _text(user.get("username"), 128) if body.get("user_profile") else None
    scope = "USER" if username else "STORE"
    key = f"{scope}:{machine}" + (f":{username.lower()}" if username else "")
    return key, scope, username, machine


def _codes(body):
    codes = [str(c).strip().upper() for c in (body.get("store_codes") or []) if str(c).strip()]
    return _text(",".join(sorted(set(codes))), 200)


# ---- the apps report ------------------------------------------------------------

@router.post("/heartbeat")
def heartbeat(body: dict, current_user: dict = Depends(get_current_user)):
    """Every minute from each app: its WhatsApp state. Answers whether this
    profile may send automatically (an admin can switch it off)."""
    body = body or {}
    key, scope, username, machine = _identity(body, current_user)
    values = (
        _text(body.get("fingerprint"), 80), _text(current_user.get("tenant_id"), 64), _codes(body),
        _text(body.get("app_name"), 40), _text(body.get("app_version"), 20),
        _text(body.get("state"), 20), 1 if body.get("enabled") else 0, _text(body.get("account"), 120),
    )
    conn = _conn()
    try:
        cur = conn.cursor()
        n = cur.execute(
            "UPDATE dbo.wa_client_profiles SET fingerprint = ?, tenant_id = ?, store_codes = ?, app_name = ?, "
            "app_version = ?, wa_state = ?, wa_enabled = ?, wa_account = COALESCE(?, wa_account), "
            "last_seen_at = SYSUTCDATETIME() WHERE profile_key = ?",
            *values, key).rowcount
        if not n:
            cur.execute(
                "INSERT INTO dbo.wa_client_profiles (profile_key, scope, machine_name, username, fingerprint, "
                "tenant_id, store_codes, app_name, app_version, wa_state, wa_enabled, wa_account) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                key, scope, machine, username, *values)
        row = cur.execute("SELECT sending_enabled FROM dbo.wa_client_profiles WHERE profile_key = ?", key).fetchone()
        conn.commit()
    finally:
        conn.close()
    return {"profile_key": key, "scope": scope, "sending_enabled": bool(row[0]) if row else True}


@router.post("/messages")
def upload_messages(body: dict, current_user: dict = Depends(get_current_user)):
    """The app's local send log since its last upload (one row per send).
    Re-sent entries are ignored, so a retried upload never duplicates."""
    body = body or {}
    key, scope, username, machine = _identity(body, current_user)
    entries = [e for e in (body.get("entries") or [])[:MAX_ENTRIES] if isinstance(e, dict)]
    codes = _codes(body)
    added, last_sent = 0, None
    conn = _conn()
    try:
        cur = conn.cursor()
        for e in entries:
            at = _parse_at(e.get("at"))
            chat = _text(e.get("chat"), 200)
            status = "sent" if e.get("status") == "sent" else "failed"
            if cur.execute(
                "SELECT 1 FROM dbo.wa_client_messages WHERE profile_key = ? AND sent_at = ? "
                "AND ISNULL(chat, '') = ISNULL(?, '') AND status = ?",
                key, at, chat, status).fetchone():
                continue
            files = e.get("files")
            files = ", ".join(str(f) for f in files) if isinstance(files, list) else files
            cur.execute(
                "INSERT INTO dbo.wa_client_messages (profile_key, scope, username, machine_name, store_codes, chat, "
                "source, status, error, files, text_preview, sent_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                key, scope, username, machine, codes, chat, _text(e.get("source"), 40), status,
                _text(e.get("error"), 400), _text(files, 400), _text(e.get("text"), 200), at)
            added += 1
            if status == "sent" and (last_sent is None or at > last_sent):
                last_sent = at
        if last_sent:
            cur.execute(
                "UPDATE dbo.wa_client_profiles SET last_sent_at = ? WHERE profile_key = ? "
                "AND (last_sent_at IS NULL OR last_sent_at < ?)", last_sent, key, last_sent)
        conn.commit()
    finally:
        conn.close()
    return {"profile_key": key, "added": added}


# ---- super admin: maintain profiles, read the log -----------------------------

_PROFILE_COLS = ("p.profile_key, p.scope, p.machine_name, p.username, p.tenant_id, p.store_codes, p.app_name, "
                 "p.app_version, p.wa_state, p.wa_enabled, p.wa_account, p.sending_enabled, p.note, "
                 "p.first_seen_at, p.last_seen_at, p.last_sent_at, p.updated_by")


def _profile_out(r, sent=0, failed=0):
    now = datetime.datetime.utcnow()
    return {
        "profile_key": r[0], "scope": r[1], "machine_name": r[2], "username": r[3], "tenant_id": r[4],
        "store_codes": [c for c in (r[5] or "").split(",") if c], "app_name": r[6], "app_version": r[7],
        "wa_state": r[8], "wa_enabled": bool(r[9]), "wa_account": r[10], "sending_enabled": bool(r[11]),
        "note": r[12], "first_seen_at": _iso(r[13]), "last_seen_at": _iso(r[14]), "last_sent_at": _iso(r[15]),
        "updated_by": r[16], "online": bool(r[14] and (now - r[14]).total_seconds() <= ONLINE_SECONDS),
        "sent_24h": int(sent or 0), "failed_24h": int(failed or 0),
    }


@router.get("/profiles")
def list_profiles(_: dict = Depends(require_super_admin)):
    conn = _conn()
    try:
        rows = conn.cursor().execute(
            f"SELECT {_PROFILE_COLS}, m.sent, m.failed FROM dbo.wa_client_profiles p "
            "LEFT JOIN (SELECT profile_key, SUM(CASE WHEN status = 'sent' THEN 1 ELSE 0 END) AS sent, "
            "SUM(CASE WHEN status = 'failed' THEN 1 ELSE 0 END) AS failed FROM dbo.wa_client_messages "
            "WHERE sent_at >= DATEADD(hour, -24, SYSUTCDATETIME()) GROUP BY profile_key) m "
            "ON m.profile_key = p.profile_key ORDER BY p.last_seen_at DESC").fetchall()
    finally:
        conn.close()
    return [_profile_out(r[:17], r[17], r[18]) for r in rows]


@router.put("/profiles/{profile_key}")
def update_profile(profile_key: str, body: dict, user: dict = Depends(require_super_admin)):
    """{sending_enabled?, note?}: switch a profile's automatic sending."""
    body = body or {}
    sets, args = [], []
    if "sending_enabled" in body:
        sets.append("sending_enabled = ?")
        args.append(1 if body.get("sending_enabled") else 0)
    if "note" in body:
        sets.append("note = ?")
        args.append(_text(body.get("note"), 300))
    if not sets:
        raise HTTPException(status_code=400, detail="Nothing to change.")
    conn = _conn()
    try:
        cur = conn.cursor()
        n = cur.execute(f"UPDATE dbo.wa_client_profiles SET {', '.join(sets)}, updated_by = ? WHERE profile_key = ?",
                        *args, user.get("username"), profile_key).rowcount
        conn.commit()
        if not n:
            raise HTTPException(status_code=404, detail="Profile not found.")
        r = cur.execute(f"SELECT {_PROFILE_COLS} FROM dbo.wa_client_profiles p WHERE p.profile_key = ?",
                        profile_key).fetchone()
    finally:
        conn.close()
    return _profile_out(r)


@router.delete("/profiles/{profile_key}")
def delete_profile(profile_key: str, _: dict = Depends(require_super_admin)):
    """Forget a profile (a PC that is gone). Its messages stay in the log; an
    app that reports again comes back as a new profile."""
    conn = _conn()
    try:
        n = conn.cursor().execute("DELETE FROM dbo.wa_client_profiles WHERE profile_key = ?", profile_key).rowcount
        conn.commit()
    finally:
        conn.close()
    return {"deleted": bool(n)}


@router.get("/messages")
def list_messages(profile_key: str | None = None, store_code: str | None = None, username: str | None = None,
                  status: str | None = None, source: str | None = None, days: int = 7, limit: int = 500,
                  _: dict = Depends(require_super_admin)):
    where, args = ["sent_at >= DATEADD(day, ?, SYSUTCDATETIME())"], [-max(1, min(int(days), 90))]
    if profile_key:
        where.append("profile_key = ?")
        args.append(profile_key)
    if store_code:
        where.append("(',' + ISNULL(store_codes, '') + ',') LIKE ?")
        args.append(f"%,{store_code.strip().upper()},%")
    if username:
        where.append("username = ?")
        args.append(username)
    if status in ("sent", "failed"):
        where.append("status = ?")
        args.append(status)
    if source:
        where.append("source = ?")
        args.append(source)
    conn = _conn()
    try:
        rows = conn.cursor().execute(
            f"SELECT TOP {max(1, min(int(limit), 2000))} message_id, profile_key, scope, username, machine_name, "
            "store_codes, chat, source, status, error, files, text_preview, sent_at, received_at "
            f"FROM dbo.wa_client_messages WHERE {' AND '.join(where)} ORDER BY sent_at DESC, message_id DESC",
            *args).fetchall()
    finally:
        conn.close()
    return [{"message_id": r[0], "profile_key": r[1], "scope": r[2], "username": r[3], "machine_name": r[4],
             "store_codes": [c for c in (r[5] or "").split(",") if c], "chat": r[6], "source": r[7],
             "status": r[8], "error": r[9], "files": r[10], "text": r[11],
             "sent_at": _iso(r[12]), "received_at": _iso(r[13])} for r in rows]
