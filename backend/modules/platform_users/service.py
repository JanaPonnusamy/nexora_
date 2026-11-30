"""Tenant/store users on THIS HO, managed from the platform HO.

The platform page (modules/platform_hub) decides which HO owns a tenant and
calls these functions in-process (own HO) or through /api/platform-users on the
owning HO (a peer). Users stay in that HO's own dbo.users / dbo.user_store_roles,
so sign-in, Device Control and the store agents keep working exactly as before.
"""
from __future__ import annotations

import re
import secrets
import uuid

import bcrypt

from config.database import get_connection
from modules.password_reset.service import validate_password_strength

_USERNAME = re.compile(r"^[A-Za-z0-9._-]{3,50}$")
_ALPHABET = "abcdefghjkmnpqrstuvwxyzABCDEFGHJKLMNPQRSTUVWXYZ23456789"


class UserError(ValueError):
    """A request the caller can fix (shown to the operator as-is)."""


def generate_password(length: int = 12) -> str:
    """Random, readable (no 0/O/1/l/I), always with a letter and a digit."""
    while True:
        pw = "".join(secrets.choice(_ALPHABET) for _ in range(length))
        if validate_password_strength(pw) is None:
            return pw


def _hash(password: str) -> str:
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def list_roles() -> list[dict]:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT role_id, role_name FROM dbo.roles WHERE ISNULL(is_active,1)=1 ORDER BY role_name")
        return [{"role_id": str(r[0]).lower(), "role_name": r[1]} for r in cur.fetchall()]
    except Exception:
        cur.execute("SELECT role_id, role_name FROM dbo.roles ORDER BY role_name")
        return [{"role_id": str(r[0]).lower(), "role_name": r[1]} for r in cur.fetchall()]
    finally:
        conn.close()


def list_users(tenant_ids: list[str] | None = None) -> list[dict]:
    """Non-platform users of this HO (optionally only some tenants) with their
    per-store role assignments."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        where, args = "WHERE ISNULL(u.is_platform_user,0)=0", []
        if tenant_ids:
            where += f" AND u.tenant_id IN ({','.join('?' * len(tenant_ids))})"
            args += list(tenant_ids)
        cur.execute(
            "SELECT u.user_id, u.username, u.first_name, u.last_name, u.tenant_id, u.is_active "
            f"FROM dbo.users u {where} ORDER BY u.username", *args)
        users = {}
        for r in cur.fetchall():
            users[str(r[0]).lower()] = {
                "user_id": str(r[0]).lower(), "username": r[1], "first_name": r[2] or "", "last_name": r[3] or "",
                "tenant_id": str(r[4]).lower() if r[4] else None, "is_active": bool(r[5]), "assignments": [],
            }
        if users:
            cur.execute(
                "SELECT usr.user_id, usr.store_id, s.store_code, s.store_name, usr.role_id, ro.role_name, usr.is_active "
                "FROM dbo.user_store_roles usr "
                "JOIN dbo.stores s ON s.store_id = usr.store_id "
                "JOIN dbo.roles ro ON ro.role_id = usr.role_id")
            for r in cur.fetchall():
                u = users.get(str(r[0]).lower())
                if u is not None:
                    u["assignments"].append({
                        "store_id": str(r[1]).lower(), "store_code": r[2], "store_name": r[3],
                        "role_id": str(r[4]).lower(), "role_name": r[5], "is_active": bool(r[6]),
                    })
        return list(users.values())
    finally:
        conn.close()


def _resolve_assignments(cur, tenant_id: str, assignments: list[dict]) -> list[tuple[str, str]]:
    out = []
    for a in assignments or []:
        role = str(a.get("role_name") or "").strip()
        store_id = str(a.get("store_id") or "").strip()
        if not role or not store_id:
            raise UserError("Every assignment needs a store and a role")
        cur.execute("SELECT role_id FROM dbo.roles WHERE role_name=?", role)
        rrow = cur.fetchone()
        if not rrow:
            raise UserError(f"Role '{role}' does not exist on this HO")
        cur.execute("SELECT store_id FROM dbo.stores WHERE store_id=? AND tenant_id=?", store_id, tenant_id)
        srow = cur.fetchone()
        if not srow:
            raise UserError(f"Store {store_id} is not a store of this tenant on this HO")
        out.append((str(srow[0]), str(rrow[0])))
    return out


def upsert_user(spec: dict) -> dict:
    """Create the user (or update the one with this username/user_id) and make
    its active store-role set exactly `assignments`. Returns the user plus the
    initial password when one was generated (shown once, never stored)."""
    username = str(spec.get("username") or "").strip()
    if not _USERNAME.match(username):
        raise UserError("Username must be 3-50 letters, digits, dot, dash or underscore")
    tenant_id = str(spec.get("tenant_id") or "").strip()
    if not tenant_id:
        raise UserError("tenant_id is required")
    first_name = str(spec.get("first_name") or "").strip()[:100]
    last_name = str(spec.get("last_name") or "").strip()[:100]
    is_active = 1 if spec.get("is_active", True) else 0
    force_change = 1 if spec.get("force_password_change", True) else 0

    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT tenant_id FROM dbo.tenants WHERE tenant_id=?", tenant_id)
        if not cur.fetchone():
            raise UserError("This HO does not hold that tenant")
        wanted = _resolve_assignments(cur, tenant_id, spec.get("assignments") or [])

        user_id = str(spec.get("user_id") or "").strip()
        if user_id:
            cur.execute("SELECT user_id FROM dbo.users WHERE user_id=?", user_id)
        else:
            cur.execute("SELECT user_id FROM dbo.users WHERE username=?", username)
        row = cur.fetchone()
        password = None
        if row:
            user_id = str(row[0])
            cur.execute("SELECT COUNT(*) FROM dbo.users WHERE username=? AND user_id<>?", username, user_id)
            if cur.fetchone()[0]:
                raise UserError(f"Username '{username}' is already used by another user")
            cur.execute(
                "UPDATE dbo.users SET username=?, first_name=?, last_name=?, tenant_id=?, is_active=?, "
                "updated_at=GETDATE() WHERE user_id=?",
                username, first_name, last_name, tenant_id, is_active, user_id)
            created = False
        else:
            password = str(spec.get("password") or "").strip() or generate_password()
            weak = validate_password_strength(password)
            if weak:
                raise UserError(weak)
            user_id = str(uuid.uuid4())
            cur.execute(
                "INSERT INTO dbo.users (user_id,username,password_hash,first_name,last_name,tenant_id,"
                "is_platform_user,is_active,created_at,failed_login_attempts,force_password_change,"
                "password_changed_at) VALUES (?,?,?,?,?,?,0,?,GETDATE(),0,?,GETDATE())",
                user_id, username, _hash(password), first_name, last_name, tenant_id, is_active, force_change)
            created = True

        # Active assignments become exactly the wanted set.
        cur.execute("SELECT store_id, role_id FROM dbo.user_store_roles WHERE user_id=?", user_id)
        have = {(str(r[0]).lower(), str(r[1]).lower()) for r in cur.fetchall()}
        want_keys = {(s.lower(), r.lower()) for s, r in wanted}
        for store_id, role_id in wanted:
            if (store_id.lower(), role_id.lower()) in have:
                cur.execute("UPDATE dbo.user_store_roles SET is_active=1 WHERE user_id=? AND store_id=? AND role_id=?",
                            user_id, store_id, role_id)
            else:
                cur.execute("INSERT INTO dbo.user_store_roles (user_id,store_id,role_id,is_active) VALUES (?,?,?,1)",
                            user_id, store_id, role_id)
        for store_id, role_id in have - want_keys:
            cur.execute("UPDATE dbo.user_store_roles SET is_active=0 WHERE user_id=? AND store_id=? AND role_id=?",
                        user_id, store_id, role_id)
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    user = next((u for u in list_users([tenant_id]) if u["user_id"] == user_id.lower()), None)
    return {"user": user, "created": created, "initial_password": password}


def set_password(user_id: str, password: str | None, force_change: bool = True) -> dict:
    """Admin password change. Blank password = generate one. Signs the user out
    everywhere (clears the active session) so the old password stops working."""
    password = (password or "").strip() or generate_password()
    weak = validate_password_strength(password)
    if weak:
        raise UserError(weak)
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.users SET password_hash=?, force_password_change=?, password_changed_at=GETDATE(), "
            "failed_login_attempts=0, locked_until=NULL, active_session_id=NULL, updated_at=GETDATE() "
            "WHERE user_id=? AND ISNULL(is_platform_user,0)=0",
            _hash(password), 1 if force_change else 0, user_id)
        if cur.rowcount != 1:
            conn.rollback()
            raise UserError("User not found on this HO")
        conn.commit()
    finally:
        conn.close()
    return {"user_id": user_id.lower(), "password": password}


def set_active(user_id: str, is_active: bool) -> dict:
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.users SET is_active=?, updated_at=GETDATE() WHERE user_id=? AND ISNULL(is_platform_user,0)=0",
            1 if is_active else 0, user_id)
        if cur.rowcount != 1:
            conn.rollback()
            raise UserError("User not found on this HO")
        if not is_active:
            cur.execute("UPDATE dbo.users SET active_session_id=NULL WHERE user_id=?", user_id)
        conn.commit()
    finally:
        conn.close()
    return {"user_id": user_id.lower(), "is_active": bool(is_active)}
