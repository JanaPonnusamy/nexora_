"""Per-user preferences kept in NEXORA_PLATFORM (dbo.user_prefs), edited by a
super admin in User Management and read by the user's own app.

default_product_type: 'Pharma' | 'Non Pharma' | NULL (= all). Owner ruling
2026-11-27: a store has two PMs, one Pharma one Non-Pharma, but every PM role
can see every product -- this only PRESETS the Procurement product filter,
which the user may change to All / the other type.
whatsapp_enabled: the user links and uses their own WhatsApp in the app.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException

from config.database import get_connection
from dependencies.auth import get_current_user
from dependencies.store_scope import require_super_admin

router = APIRouter(prefix="/api/user-prefs", tags=["User preferences"])

_SCHEMA = """
IF OBJECT_ID('dbo.user_prefs', 'U') IS NULL
    CREATE TABLE dbo.user_prefs (
        user_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY,
        default_product_type VARCHAR(12) NULL,
        whatsapp_enabled BIT NOT NULL DEFAULT 1,
        updated_at DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        updated_by NVARCHAR(128) NULL
    );
"""


def _clean_type(value):
    t = str(value or "").strip().lower().replace("_", " ").replace("-", " ")
    if t in ("", "all", "any", "none"):
        return None
    if t == "pharma":
        return "Pharma"
    if t in ("non pharma", "nonpharma"):
        return "Non Pharma"
    raise HTTPException(status_code=400, detail="Product type must be Pharma, Non Pharma or All.")


def read_prefs(user_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        conn.commit()
        row = cur.execute(
            "SELECT default_product_type, whatsapp_enabled FROM dbo.user_prefs WHERE user_id = TRY_CAST(? AS uniqueidentifier)",
            str(user_id),
        ).fetchone()
    finally:
        conn.close()
    return {"user_id": str(user_id), "default_product_type": row[0] if row else None,
            "whatsapp_enabled": bool(row[1]) if row else True}


@router.get("/me")
def my_prefs(current_user: dict = Depends(get_current_user)):
    return read_prefs(current_user.get("sub"))


@router.get("/{user_id}")
def get_prefs(user_id: str, _: dict = Depends(require_super_admin)):
    return read_prefs(user_id)


@router.put("/{user_id}")
def set_prefs(user_id: str, body: dict, current_user: dict = Depends(require_super_admin)):
    ptype = _clean_type((body or {}).get("default_product_type"))
    wa = 1 if (body or {}).get("whatsapp_enabled", True) else 0
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_SCHEMA)
        n = cur.execute(
            "UPDATE dbo.user_prefs SET default_product_type = ?, whatsapp_enabled = ?, updated_at = SYSUTCDATETIME(), updated_by = ? "
            "WHERE user_id = TRY_CAST(? AS uniqueidentifier)",
            ptype, wa, current_user.get("username"), user_id,
        ).rowcount
        if not n:
            cur.execute(
                "INSERT INTO dbo.user_prefs (user_id, default_product_type, whatsapp_enabled, updated_by) "
                "VALUES (TRY_CAST(? AS uniqueidentifier), ?, ?, ?)",
                user_id, ptype, wa, current_user.get("username"),
            )
        conn.commit()
    finally:
        conn.close()
    return read_prefs(user_id)
