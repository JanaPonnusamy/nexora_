"""Lock a user's sign-in on named PCs until that user's password changes
(owner request 2026-12-21: the super admin was being used from store PCs).

A lock names a username and a PC (hostname as the Device Controller knows it).
While it is active:
  - a sign-in as that user from the PC is refused, and
  - a token of that user already in use on the PC stops working (sign-out).
Both show the same plain message: "Number of logins reached maximum".

The PC is recognised by its X-Nexora-Host header (MediQ sends it) or by the
request's IP being the PC's LAN or public IP from its Device Controller
heartbeat (dbo.dc_devices) -- the Stock Client sends no PC name. PCs behind one
public IP share it, so a lock covers that whole network for the user.

The lock ends by itself when the user's password changes: it keeps a digest of
the password hash at lock time and is active only while the hash is unchanged
(every change path rewrites the hash, not all of them stamp
password_changed_at). It can also be released by hand.

Table in NEXORA_PLATFORM: dbo.login_system_lock. Times are UTC.
"""
from __future__ import annotations

import hashlib
import logging
import threading
import time

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from config.database import get_connection
from dependencies.store_scope import require_super_admin

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/api/login-locks", tags=["Login locks"])

MESSAGE = "Number of logins reached maximum"
_CACHE_SECONDS = 30

_SCHEMA = """
IF OBJECT_ID('dbo.login_system_lock', 'U') IS NULL
    CREATE TABLE dbo.login_system_lock (
        lock_id INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        username NVARCHAR(128) NOT NULL,
        hostname NVARCHAR(64) NOT NULL,
        pw_digest CHAR(64) NOT NULL,
        reason NVARCHAR(200) NULL,
        locked_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        locked_by NVARCHAR(128) NULL,
        released_at DATETIME2(0) NULL,
        released_by NVARCHAR(128) NULL
    );
"""

_schema_ready = False
_cache = {"until": 0.0, "locks": {}}
_cache_lock = threading.Lock()


def _digest(password_hash):
    return hashlib.sha256((password_hash or "").encode("utf-8")).hexdigest()


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    conn = get_connection()
    try:
        conn.cursor().execute(_SCHEMA)
        conn.commit()
    finally:
        conn.close()
    _schema_ready = True


def _table_exists(cur, name):
    return cur.execute("SELECT OBJECT_ID(?, 'U')", name).fetchone()[0] is not None


def _load_active():
    """{username_lower: [{"lock_id", "hostname", "ips"}]} for the locks still in
    force (not released, password unchanged since)."""
    ensure_schema()
    conn = get_connection()
    try:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT l.lock_id, l.username, l.hostname, l.pw_digest, u.password_hash "
            "FROM dbo.login_system_lock l JOIN dbo.users u ON LOWER(u.username) = LOWER(l.username) "
            "WHERE l.released_at IS NULL"
        ).fetchall()
        ips = {}
        if _table_exists(cur, "dbo.dc_devices"):
            for host, lip, oip in cur.execute(
                "SELECT hostname, local_ip, observed_ip FROM dbo.dc_devices"
            ).fetchall():
                bucket = ips.setdefault((host or "").strip().upper(), set())
                for ip in (lip, oip):
                    if ip and ip.strip():
                        bucket.add(ip.strip())
    finally:
        conn.close()
    out = {}
    for lock_id, username, hostname, pw_digest, password_hash in rows:
        if _digest(password_hash) != pw_digest:
            continue  # password changed since the lock: it no longer applies
        host = hostname.strip().upper()
        out.setdefault(username.strip().lower(), []).append(
            {"lock_id": int(lock_id), "hostname": host, "ips": sorted(ips.get(host, ()))})
    return out


def active_locks(force=False):
    now = time.monotonic()
    with _cache_lock:
        if not force and _cache["until"] > now:
            return _cache["locks"]
    try:
        locks = _load_active()
    except Exception:  # noqa: BLE001 - a DB hiccup must not lock everyone out
        logger.exception("[LOGIN_LOCK] could not read the locks")
        with _cache_lock:
            return _cache["locks"]
    with _cache_lock:
        _cache["locks"] = locks
        _cache["until"] = now + _CACHE_SECONDS
    return locks


def _client(request):
    ip = request.client.host if request.client else ""
    host = (request.headers.get("x-nexora-host") or "").strip().upper()
    return ip, host


def match(username, request, locks=None):
    """The active lock that covers this user on the request's PC, or None."""
    if not username:
        return None
    mine = (active_locks() if locks is None else locks).get(username.strip().lower())
    if not mine:
        return None
    ip, host = _client(request)
    for lock in mine:
        if (host and host == lock["hostname"]) or (ip and ip in lock["ips"]):
            return lock
    return None


# ---- super admin API ---------------------------------------------------------

class LockRequest(BaseModel):
    username: str
    hostnames: list[str]
    reason: str | None = None


def _actor(user):
    return user.get("username") or user.get("sub")


@router.get("")
def list_locks(current_user: dict = Depends(require_super_admin)):
    ensure_schema()
    active = {l["lock_id"] for v in active_locks(force=True).values() for l in v}
    conn = get_connection()
    try:
        rows = conn.cursor().execute(
            "SELECT TOP 200 lock_id, username, hostname, reason, locked_at, locked_by, released_at, released_by "
            "FROM dbo.login_system_lock ORDER BY lock_id DESC"
        ).fetchall()
    finally:
        conn.close()
    return [{
        "lock_id": int(r.lock_id), "username": r.username, "hostname": r.hostname, "reason": r.reason,
        "locked_at": r.locked_at.isoformat() if r.locked_at else None, "locked_by": r.locked_by,
        "released_at": r.released_at.isoformat() if r.released_at else None, "released_by": r.released_by,
        "active": int(r.lock_id) in active,
    } for r in rows]


@router.post("")
def add_locks(payload: LockRequest, current_user: dict = Depends(require_super_admin)):
    ensure_schema()
    hosts = sorted({h.strip().upper() for h in payload.hostnames if h and h.strip()})
    if not hosts:
        raise HTTPException(status_code=400, detail="Name at least one PC")
    conn = get_connection()
    try:
        cur = conn.cursor()
        row = cur.execute("SELECT username, password_hash FROM dbo.users WHERE LOWER(username) = LOWER(?)",
                          payload.username.strip()).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="No such user")
        for host in hosts:
            if cur.execute("SELECT 1 FROM dbo.login_system_lock WHERE LOWER(username) = LOWER(?) AND hostname = ? "
                           "AND released_at IS NULL AND pw_digest = ?", row.username, host,
                           _digest(row.password_hash)).fetchone():
                continue
            cur.execute("INSERT INTO dbo.login_system_lock (username, hostname, pw_digest, reason, locked_by) "
                        "VALUES (?, ?, ?, ?, ?)", row.username, host, _digest(row.password_hash),
                        (payload.reason or "")[:200] or None, _actor(current_user))
        conn.commit()
    finally:
        conn.close()
    active_locks(force=True)
    return list_locks(current_user)


@router.delete("/{lock_id}")
def release_lock(lock_id: int, current_user: dict = Depends(require_super_admin)):
    ensure_schema()
    conn = get_connection()
    try:
        conn.cursor().execute("UPDATE dbo.login_system_lock SET released_at = SYSUTCDATETIME(), released_by = ? "
                              "WHERE lock_id = ? AND released_at IS NULL", _actor(current_user), lock_id)
        conn.commit()
    finally:
        conn.close()
    active_locks(force=True)
    return list_locks(current_user)
