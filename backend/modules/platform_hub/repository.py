"""Platform Hub persistence: HO nodes + tenant links (see sql/0001)."""
from __future__ import annotations

import threading
import time
from pathlib import Path

from config.database import get_connection
from modules.platform_hub import crypto

_SCHEMA_FILE = Path(__file__).parent / "sql" / "0001_platform_hub.sql"
_schema_lock = threading.Lock()
_schema_ready = False

# The gateway resolves an HO on every routed request; the backend has no
# connection pool, so cache the (tiny) node list briefly. Writes invalidate.
_CACHE_TTL = 15.0
_cache_lock = threading.Lock()
_nodes_cache: tuple[float, list[dict]] | None = None

_HO_COLS = "ho_id, ho_code, label, lan_url, public_url, is_self, is_active, notes, updated_by, updated_at"
_LINK_COLS = ("l.tenant_id, l.tenant_code, l.tenant_name, l.ho_id, h.ho_code, h.label, h.is_self, "
              "l.db_server, l.db_database, l.db_auth_mode, l.db_username, "
              "CASE WHEN l.db_password_enc IS NULL THEN 0 ELSE 1 END AS has_password, "
              "l.legacy_db_name, l.is_active, l.notes, l.updated_by, l.updated_at")


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        conn = get_connection()
        try:
            cur = conn.cursor()
            script = _SCHEMA_FILE.read_text(encoding="utf-8")
            for batch in (part.strip() for part in script.split("\nGO")):
                if batch:
                    cur.execute(batch)
            conn.commit()
            _schema_ready = True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


def _invalidate():
    global _nodes_cache
    with _cache_lock:
        _nodes_cache = None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else value


def _node(row) -> dict:
    return {
        "ho_id": str(row[0]).lower(), "ho_code": row[1], "label": row[2],
        "lan_url": row[3], "public_url": row[4], "is_self": bool(row[5]),
        "is_active": bool(row[6]), "notes": row[7], "updated_by": row[8],
        "updated_at": _iso(row[9]),
    }


def _link(row) -> dict:
    return {
        "tenant_id": str(row[0]).lower(), "tenant_code": row[1], "tenant_name": row[2],
        "ho_id": str(row[3]).lower(), "ho_code": row[4], "ho_label": row[5], "ho_is_self": bool(row[6]),
        "db_server": row[7], "db_database": row[8], "db_auth_mode": row[9] or "SQL",
        "db_username": row[10], "has_password": bool(row[11]), "legacy_db_name": row[12],
        "is_active": bool(row[13]), "notes": row[14], "updated_by": row[15],
        "updated_at": _iso(row[16]),
    }


# ---- HO nodes ----------------------------------------------------------------

def list_nodes(*, use_cache: bool = False) -> list[dict]:
    global _nodes_cache
    if use_cache:
        with _cache_lock:
            if _nodes_cache and time.monotonic() - _nodes_cache[0] < _CACHE_TTL:
                return [dict(n) for n in _nodes_cache[1]]
    ensure_schema()
    conn = get_connection()
    try:
        rows = conn.cursor().execute(
            f"SELECT {_HO_COLS} FROM dbo.platform_ho_nodes ORDER BY is_self DESC, label"
        ).fetchall()
    finally:
        conn.close()
    nodes = [_node(r) for r in rows]
    with _cache_lock:
        _nodes_cache = (time.monotonic(), nodes)
    return [dict(n) for n in nodes]


def get_node(ho_ref: str, *, use_cache: bool = False) -> dict | None:
    """Look up by ho_id or ho_code (case-insensitive)."""
    ref = str(ho_ref or "").strip().lower()
    if not ref:
        return None
    for node in list_nodes(use_cache=use_cache):
        if node["ho_id"] == ref or str(node["ho_code"] or "").lower() == ref:
            return node
    return None


def self_node() -> dict | None:
    return next((n for n in list_nodes(use_cache=True) if n["is_self"]), None)


def save_node(data: dict, actor: str, ho_id: str | None = None) -> dict:
    ensure_schema()
    conn = get_connection()
    try:
        cur = conn.cursor()
        if data.get("is_self"):
            # Exactly one row describes the platform HO itself.
            cur.execute("UPDATE dbo.platform_ho_nodes SET is_self = 0 WHERE is_self = 1 AND (? IS NULL OR ho_id <> ?)",
                        ho_id, ho_id)
        params = (data["ho_code"], data["label"], data.get("lan_url"), data.get("public_url"),
                  1 if data.get("is_self") else 0, 1 if data.get("is_active", True) else 0,
                  data.get("notes"), actor)
        if ho_id:
            cur.execute(
                "UPDATE dbo.platform_ho_nodes SET ho_code=?, label=?, lan_url=?, public_url=?, is_self=?, "
                "is_active=?, notes=?, updated_by=?, updated_at=SYSUTCDATETIME() WHERE ho_id=?",
                *params, ho_id,
            )
            if cur.rowcount == 0:
                raise KeyError("HO not found")
            new_id = ho_id
        else:
            new_id = cur.execute(
                "INSERT INTO dbo.platform_ho_nodes (ho_code, label, lan_url, public_url, is_self, is_active, notes, updated_by) "
                "OUTPUT INSERTED.ho_id VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                *params,
            ).fetchone()[0]
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _invalidate()
    return get_node(str(new_id))


def delete_node(ho_id: str) -> bool:
    ensure_schema()
    conn = get_connection()
    try:
        cur = conn.cursor()
        used = cur.execute("SELECT COUNT(*) FROM dbo.platform_tenant_links WHERE ho_id = ?", ho_id).fetchone()[0]
        if used:
            raise ValueError(f"{used} tenant(s) are still linked to this HO; move or remove them first")
        cur.execute("DELETE FROM dbo.platform_ho_nodes WHERE ho_id = ?", ho_id)
        deleted = cur.rowcount > 0
        conn.commit()
    finally:
        conn.close()
    _invalidate()
    return deleted


# ---- tenant links --------------------------------------------------------------

def list_links() -> list[dict]:
    ensure_schema()
    conn = get_connection()
    try:
        rows = conn.cursor().execute(
            f"SELECT {_LINK_COLS} FROM dbo.platform_tenant_links l "
            "JOIN dbo.platform_ho_nodes h ON h.ho_id = l.ho_id ORDER BY l.tenant_name"
        ).fetchall()
    finally:
        conn.close()
    return [_link(r) for r in rows]


def get_link(tenant_id: str) -> dict | None:
    ref = str(tenant_id or "").strip().lower()
    return next((l for l in list_links() if l["tenant_id"] == ref), None)


def save_link(tenant_id: str, data: dict, actor: str) -> dict:
    """Upsert a tenant link. `db_password`: None keeps the stored password,
    "" clears it, anything else replaces it (encrypted)."""
    ensure_schema()
    password = data.get("db_password")
    conn = get_connection()
    try:
        cur = conn.cursor()
        exists = cur.execute("SELECT COUNT(*) FROM dbo.platform_tenant_links WHERE tenant_id = ?",
                             tenant_id).fetchone()[0]
        fields = (data["tenant_code"], data["tenant_name"], data["ho_id"], data.get("db_server"),
                  data.get("db_database"), (data.get("db_auth_mode") or "SQL").upper(),
                  data.get("db_username"), data.get("legacy_db_name"),
                  1 if data.get("is_active", True) else 0, data.get("notes"), actor)
        if exists:
            cur.execute(
                "UPDATE dbo.platform_tenant_links SET tenant_code=?, tenant_name=?, ho_id=?, db_server=?, "
                "db_database=?, db_auth_mode=?, db_username=?, legacy_db_name=?, is_active=?, notes=?, "
                "updated_by=?, updated_at=SYSUTCDATETIME() WHERE tenant_id=?",
                *fields, tenant_id,
            )
        else:
            cur.execute(
                "INSERT INTO dbo.platform_tenant_links (tenant_code, tenant_name, ho_id, db_server, db_database, "
                "db_auth_mode, db_username, legacy_db_name, is_active, notes, updated_by, tenant_id) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                *fields, tenant_id,
            )
        if password is not None:
            cur.execute("UPDATE dbo.platform_tenant_links SET db_password_enc = ? WHERE tenant_id = ?",
                        crypto.encrypt(password) if password else None, tenant_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    return get_link(tenant_id)


def delete_link(tenant_id: str) -> bool:
    ensure_schema()
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("DELETE FROM dbo.platform_tenant_links WHERE tenant_id = ?", tenant_id)
        deleted = cur.rowcount > 0
        conn.commit()
    finally:
        conn.close()
    return deleted


def link_db_password(tenant_id: str) -> str | None:
    """Decrypted DB password -- server-side use only, never returned by the API."""
    ensure_schema()
    conn = get_connection()
    try:
        row = conn.cursor().execute(
            "SELECT db_password_enc FROM dbo.platform_tenant_links WHERE tenant_id = ?", tenant_id
        ).fetchone()
    finally:
        conn.close()
    return crypto.decrypt(row[0]) if row else None
