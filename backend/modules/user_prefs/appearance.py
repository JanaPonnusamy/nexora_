"""Per-user look (theme, custom themes, background, font, watermark) kept in
NEXORA_PLATFORM (dbo.user_appearance), so a login gets the same look on any PC.

The desktop app owns the shape of `settings` (themeLogic.js normalises it on
load); the server only stores it as JSON and checks it is a small object.

A super admin can list every user's saved look, view one, and copy one user's
look onto other users.
"""
from __future__ import annotations

import json

from fastapi import APIRouter, Depends, HTTPException

from config.database import get_connection
from dependencies.auth import get_current_user
from dependencies.store_scope import require_super_admin

router = APIRouter(prefix="/api/user-appearance", tags=["User preferences"])

MAX_BYTES = 64 * 1024

_SCHEMA = """
IF OBJECT_ID('dbo.user_appearance', 'U') IS NULL
    CREATE TABLE dbo.user_appearance (
        user_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY,
        settings NVARCHAR(MAX) NOT NULL,
        updated_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        updated_by NVARCHAR(128) NULL
    );
"""


def _clean_settings(body) -> str:
    settings = (body or {}).get("settings") if isinstance(body, dict) else None
    if not isinstance(settings, dict):
        raise HTTPException(status_code=400, detail="settings must be an object.")
    text = json.dumps(settings, ensure_ascii=False, separators=(",", ":"))
    if len(text.encode("utf-8")) > MAX_BYTES:
        raise HTTPException(status_code=400, detail="Appearance settings are too large.")
    return text


def _row_out(user_id, settings_text, updated_at, updated_by):
    try:
        settings = json.loads(settings_text) if settings_text else None
    except ValueError:
        settings = None
    return {
        "user_id": str(user_id),
        "settings": settings,
        "updated_at": updated_at.isoformat() if updated_at else None,
        "updated_by": updated_by,
    }


def _read(user_id: str):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        conn.commit()
        row = cur.execute(
            "SELECT settings, updated_at, updated_by FROM dbo.user_appearance "
            "WHERE user_id = TRY_CAST(? AS uniqueidentifier)",
            str(user_id),
        ).fetchone()
    finally:
        conn.close()
    if not row:
        return {"user_id": str(user_id), "settings": None, "updated_at": None, "updated_by": None}
    return _row_out(user_id, row[0], row[1], row[2])


def _write(cur, user_id: str, text: str, by: str | None) -> None:
    n = cur.execute(
        "UPDATE dbo.user_appearance SET settings = ?, updated_at = SYSUTCDATETIME(), updated_by = ? "
        "WHERE user_id = TRY_CAST(? AS uniqueidentifier)",
        text, by, str(user_id),
    ).rowcount
    if not n:
        cur.execute(
            "INSERT INTO dbo.user_appearance (user_id, settings, updated_by) "
            "VALUES (TRY_CAST(? AS uniqueidentifier), ?, ?)",
            str(user_id), text, by,
        )


def _save(user_id: str, text: str, by: str | None):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        _write(cur, user_id, text, by)
        conn.commit()
    finally:
        conn.close()
    return _read(user_id)


def _require_user_exists(cur, user_id: str) -> None:
    row = cur.execute(
        "SELECT 1 FROM dbo.users WHERE user_id = TRY_CAST(? AS uniqueidentifier)", str(user_id)
    ).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail=f"User {user_id} not found.")


# ---- The signed-in user's own look --------------------------------------------

@router.get("/me")
def my_appearance(current_user: dict = Depends(get_current_user)):
    return _read(current_user.get("sub"))


@router.put("/me")
def save_my_appearance(body: dict, current_user: dict = Depends(get_current_user)):
    return _save(current_user.get("sub"), _clean_settings(body), current_user.get("username"))


# ---- Super admin: view and copy other users' looks ----------------------------

@router.get("")
def list_appearances(_: dict = Depends(require_super_admin)):
    """Every active user, with their saved look when they have one."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        conn.commit()
        rows = cur.execute(
            "SELECT u.user_id, u.username, "
            "       LTRIM(RTRIM(ISNULL(u.first_name, '') + ISNULL(' ' + u.last_name, ''))) AS full_name, "
            "       u.is_active, "
            "       a.settings, a.updated_at, a.updated_by "
            "FROM dbo.users u "
            "LEFT JOIN dbo.user_appearance a ON a.user_id = u.user_id "
            "ORDER BY u.username"
        ).fetchall()
    finally:
        conn.close()
    out = []
    for r in rows:
        item = _row_out(r[0], r[4], r[5], r[6])
        item.update({"username": r[1], "full_name": r[2], "is_active": bool(r[3])})
        out.append(item)
    return out


@router.post("/copy")
def copy_appearance(body: dict, current_user: dict = Depends(require_super_admin)):
    """Copy one user's saved look onto one or more other users."""
    source = str((body or {}).get("from_user_id") or "").strip()
    targets = [str(t).strip() for t in ((body or {}).get("to_user_ids") or []) if str(t).strip()]
    targets = [t for t in dict.fromkeys(targets) if t.lower() != source.lower()]
    if not source or not targets:
        raise HTTPException(status_code=400, detail="Pick a user to copy from and at least one user to copy to.")
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        row = cur.execute(
            "SELECT settings FROM dbo.user_appearance WHERE user_id = TRY_CAST(? AS uniqueidentifier)", source
        ).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="That user has no saved appearance to copy.")
        for t in targets:
            _require_user_exists(cur, t)
        by = current_user.get("username")
        for t in targets:
            _write(cur, t, row[0], by)
        conn.commit()
    finally:
        conn.close()
    return {"copied": len(targets), "from_user_id": source, "to_user_ids": targets}


@router.get("/{user_id}")
def get_appearance(user_id: str, _: dict = Depends(require_super_admin)):
    return _read(user_id)


@router.put("/{user_id}")
def set_appearance(user_id: str, body: dict, current_user: dict = Depends(require_super_admin)):
    text = _clean_settings(body)
    conn = get_connection()
    try:
        _require_user_exists(conn.cursor(), user_id)
    finally:
        conn.close()
    return _save(user_id, text, current_user.get("username"))
