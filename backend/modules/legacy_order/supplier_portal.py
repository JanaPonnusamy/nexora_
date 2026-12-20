"""Per-supplier web-order portal, stored on the supplier row.

Owner 2026-11-05 (simplified from the earlier shared-portal tables): each
supplier has its OWN ordering site and login -- nothing is shared across
suppliers or stores. So the portal lives as columns on dbo.OrderSuppliers
(keyed by UnifiedSupplierCODE + StoreName, the same key Procurement's By
Supplier screen uses):

  * PortalUrl         -- the supplier's ordering site
  * PortalUserName    -- the login username
  * PortalPasswordEnc -- the password, Fernet-encrypted with the platform key
                         (as dbo.stores); never stored or returned in plain text
  * PortalAutoSubmit  -- submit the login form automatically
  * WhatsAppNumber    -- the supplier's own order WhatsApp number (owner
                         2026-12-20: one dedicated number per supplier, set
                         once and used by every store; see save_whatsapp)

The columns are added once by sync_engine._ensure_supplier_portal_columns and
carried to the remote OrderNMC DBs by the mirror. When a store order selects a
supplier and clicks Website, the client reads this row and signs in.
"""
import re
import sys
from pathlib import Path

import pyodbc
from cryptography.fernet import InvalidToken

from modules.legacy_order import database
from services.store_crypto_service import StoreCryptoService

# Same key as dbo.stores and the OrderNMC mirror targets.
_KEY_FILE = Path(__file__).resolve().parents[3] / "store_agent" / "config" / "fernet.key"
URL_MAX, USERNAME_MAX, PASSWORD_MAX = 1000, 200, 200


def _key_bytes():
    """The key file: the repo's store_agent/config, or -- in the frozen HO exe,
    where the source tree is gone -- the copy HO_Backend.spec bundles into
    _internal/store_agent/config (a portal save/login 500'd with
    FileNotFoundError on .32 until 2026-12-18)."""
    candidates = [_KEY_FILE]
    if getattr(sys, "frozen", False):
        candidates.append(Path(getattr(sys, "_MEIPASS", "")) / "store_agent" / "config" / "fernet.key")
        candidates.append(Path(sys.executable).resolve().parent / "store_agent" / "config" / "fernet.key")
    for path in candidates:
        if path.is_file():
            return path.read_bytes()
    raise FileNotFoundError(f"fernet.key not found (looked in {', '.join(str(p) for p in candidates)})")


def _encrypt(password):
    return pyodbc.Binary(StoreCryptoService.encrypt_password(password, _key_bytes()))


def _decrypt(blob):
    """None when the value can't be read (another key): treated as no password."""
    try:
        return StoreCryptoService.decrypt_password(bytes(blob), _key_bytes())
    except (InvalidToken, TypeError, ValueError):
        return None


def _store(store_name):
    store = str(store_name or "").strip()
    if not store or len(store) > 50:
        raise ValueError("Pick a store first.")
    return store


def _code(supplier_code):
    code = str(supplier_code or "").strip()
    if not code or len(code) > 200:
        raise ValueError("Pick a supplier first.")
    return code


def clean_url(text):
    """A web address only; https:// is assumed when the scheme is left out.
    Blank is allowed -- it clears the portal."""
    url = str(text or "").strip()
    if not url:
        return ""
    if not re.match(r"^[a-z][a-z0-9+.-]*://", url, re.I):
        url = f"https://{url}"
    if len(url) > URL_MAX or not re.match(r"^https?://[^\s/?#]+\S*$", url, re.I):
        raise ValueError("Enter the portal's web address, e.g. https://portal.example.com")
    return url


_WA_READY = set()


def _ensure_whatsapp_column(cur):
    """WhatsAppNumber is on the Nathan OrderSuppliers from the legacy schema;
    add it where it is missing (other tenants' order DBs, store mirrors)."""
    key = database.active_tenant() or ""
    if key in _WA_READY:
        return
    cur.execute("IF COL_LENGTH('dbo.OrderSuppliers', 'WhatsAppNumber') IS NULL "
                "ALTER TABLE dbo.OrderSuppliers ADD WhatsAppNumber NVARCHAR(510) NULL")
    cur.connection.commit()
    _WA_READY.add(key)


def clean_whatsapp(text):
    """A mobile number as WhatsApp needs it: 10 digits (India) or a full
    international number with its country code. Blank clears it."""
    digits = re.sub(r"\D", "", str(text or ""))
    if not digits:
        return ""
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if len(digits) == 10:
        return digits
    if 11 <= len(digits) <= 15:
        return digits
    raise ValueError("Enter the supplier's WhatsApp mobile number (10 digits).")


def name_key(name):
    """Same firm across stores: letters and digits of the name only."""
    return re.sub(r"[^A-Z0-9]", "", str(name or "").upper().lstrip("~*"))


# UnifiedSupplierCODE is the code the By Supplier screen passes; fall back to
# suppliercode for rows that never got a unified code stamped.
_WHERE = "storename = ? AND (UnifiedSupplierCODE = ? OR suppliercode = ?)"


def get_portal(store_name, supplier_code):
    """The supplier's portal as a page may see it -- never the password."""
    store, code = _store(store_name), _code(supplier_code)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        _ensure_whatsapp_column(cur)
        row = cur.execute(
            "SELECT TOP 1 PortalUrl, PortalUserName, "
            "CAST(CASE WHEN PortalPasswordEnc IS NULL THEN 0 ELSE 1 END AS BIT), PortalAutoSubmit, WhatsAppNumber "
            f"FROM dbo.OrderSuppliers WHERE {_WHERE}", store, code, code,
        ).fetchone()
    if not row:
        return None
    url = (row[0] or "").strip()
    return {
        "url": url,
        "username": (row[1] or "").strip(),
        "has_password": bool(row[2]),
        "auto_submit": True if row[3] is None else bool(row[3]),
        # A supplier's Website option is enabled only when a URL is configured.
        "enabled": bool(url),
        "whatsapp_number": (row[4] or "").strip(),
    }


def list_portals(prefer_store=None):
    """Every supplier that has a web portal saved, across all stores -- one
    query instead of one /portal call per supplier. Rows for prefer_store come
    first; the same supplier+URL saved under several stores is listed once.
    store_name is the row the portal (and its login) is saved under, which is
    what /portal and /portal/login must be called with. Never the password."""
    prefer = str(prefer_store or "").strip()
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT storename, COALESCE(NULLIF(LTRIM(RTRIM(UnifiedSupplierCODE)), ''), suppliercode), "
            "LTRIM(RTRIM(SupplierNAME)), LTRIM(RTRIM(PortalUrl)), "
            "CAST(CASE WHEN PortalUserName IS NULL OR LTRIM(RTRIM(PortalUserName)) = '' THEN 0 ELSE 1 END AS BIT), "
            "CAST(CASE WHEN PortalPasswordEnc IS NULL THEN 0 ELSE 1 END AS BIT) "
            "FROM dbo.OrderSuppliers "
            "WHERE PortalUrl IS NOT NULL AND LTRIM(RTRIM(PortalUrl)) <> '' "
            "ORDER BY CASE WHEN storename = ? THEN 0 ELSE 1 END, SupplierNAME, storename",
            prefer,
        ).fetchall()
    out, seen = [], set()
    for store, code, name, url, has_user, has_password in rows:
        code = str(code or "").strip()
        key = (code, url.lower())
        if not code or key in seen:
            continue
        seen.add(key)
        out.append({
            "store_name": str(store or "").strip(),
            "supplier_code": code,
            "supplier_name": name or code,
            "url": url,
            "has_login": bool(has_user and has_password),
            "own_store": bool(prefer) and str(store or "").strip().upper() == prefer.upper(),
        })
    return out


def get_login(store_name, supplier_code):
    """The portal login WITH its password, for the Stock Client's auto
    sign-in (which keeps it encrypted on the PC). Never log this. None when no
    URL or no readable password is set."""
    store, code = _store(store_name), _code(supplier_code)
    with database.get_central_connection() as conn:
        row = conn.cursor().execute(
            "SELECT TOP 1 PortalUrl, PortalUserName, PortalPasswordEnc, PortalAutoSubmit "
            f"FROM dbo.OrderSuppliers WHERE {_WHERE}", store, code, code,
        ).fetchone()
    if not row or not (row[0] or "").strip():
        return None
    password = _decrypt(row[2]) if row[2] is not None else None
    return {
        "url": row[0].strip(),
        "username": (row[1] or "").strip(),
        "password": password or "",
        "auto_submit": True if row[3] is None else bool(row[3]),
    }


def save_portal(store_name, supplier_code, url, username, password, auto_submit=True, clear=False, actor=None):
    """Set (or clear) the supplier's portal URL + login. A blank password keeps
    the saved one; clear wipes the whole portal. actor is accepted for symmetry
    with the other writers (OrderSuppliers has no audit columns)."""
    store, code = _store(store_name), _code(supplier_code)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        if not cur.execute(f"SELECT TOP 1 1 FROM dbo.OrderSuppliers WHERE {_WHERE}", store, code, code).fetchone():
            raise LookupError("That supplier is not in this store's list.")
        if clear:
            cur.execute(
                "UPDATE dbo.OrderSuppliers SET PortalUrl = NULL, PortalUserName = NULL, "
                f"PortalPasswordEnc = NULL, PortalAutoSubmit = NULL WHERE {_WHERE}",
                store, code, code,
            )
            conn.commit()
            return get_portal(store, code)

        clean = clean_url(url)
        username = str(username or "").strip()
        if len(username) > USERNAME_MAX or len(password or "") > PASSWORD_MAX:
            raise ValueError("That username or password is too long.")
        sets = ["PortalUrl = ?", "PortalUserName = ?", "PortalAutoSubmit = ?"]
        vals = [clean or None, username or None, 1 if auto_submit else 0]
        if password:
            sets.append("PortalPasswordEnc = ?")
            vals.append(_encrypt(password))
        elif not clean:
            # URL cleared without a new password: drop the stored password too.
            sets.append("PortalPasswordEnc = NULL")
        cur.execute(
            f"UPDATE dbo.OrderSuppliers SET {', '.join(sets)} WHERE {_WHERE}",
            *vals, store, code, code,
        )
        conn.commit()
    return get_portal(store, code)


def save_whatsapp(store_name, supplier_code, number, all_stores=True):
    """Set (blank clears) the supplier's dedicated WhatsApp number. One number
    per supplier: with all_stores it is written to the same firm's row in
    every store (same name, letters and digits only), not just this store's.
    Returns the number saved and how many store rows carry it."""
    store, code = _store(store_name), _code(supplier_code)
    clean = clean_whatsapp(number)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        _ensure_whatsapp_column(cur)
        row = cur.execute(f"SELECT TOP 1 SupplierNAME FROM dbo.OrderSuppliers WHERE {_WHERE}", store, code, code).fetchone()
        if not row:
            raise LookupError("That supplier is not in this store's list.")
        n = cur.execute(f"UPDATE dbo.OrderSuppliers SET WhatsAppNumber = ? WHERE {_WHERE}",
                        clean or None, store, code, code).rowcount
        key = name_key(row[0])
        if all_stores and len(key) >= 4:
            others = [r for r in cur.execute(
                "SELECT storename, suppliercode, SupplierNAME FROM dbo.OrderSuppliers WHERE storename <> ?", store,
            ).fetchall() if name_key(r[2]) == key]
            for other_store, other_code, _name in others:
                n += cur.execute(
                    "UPDATE dbo.OrderSuppliers SET WhatsAppNumber = ? WHERE storename = ? AND suppliercode = ?",
                    clean or None, other_store, other_code,
                ).rowcount
        conn.commit()
    return {"whatsapp_number": clean, "rows": n}


def whatsapp_numbers(store_name):
    """{supplier code: number} of this store's suppliers with a number."""
    store = _store(store_name)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        _ensure_whatsapp_column(cur)
        rows = cur.execute(
            "SELECT COALESCE(NULLIF(LTRIM(RTRIM(UnifiedSupplierCODE)), ''), suppliercode), LTRIM(RTRIM(SupplierNAME)), "
            "LTRIM(RTRIM(WhatsAppNumber)) FROM dbo.OrderSuppliers "
            "WHERE storename = ? AND WhatsAppNumber IS NOT NULL AND LTRIM(RTRIM(WhatsAppNumber)) <> ''", store,
        ).fetchall()
    return {str(r[0]).strip(): {"supplier_name": r[1], "whatsapp_number": r[2]} for r in rows}
