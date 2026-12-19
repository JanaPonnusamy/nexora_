"""Customer Enquiry -- customer master.

Two sources, both inside the user's tenant only:
  * dbo.enquiry_customer (NEXORA_PLATFORM): our own list. Every enquiry's
    customer is saved here (name + mobile are required), so a customer not in
    the store POS is still found next time.
  * sync.Customers: the store POS Customers master, synced by the store agents
    once ensure_customer_sync() has registered it (Phone / CPPhone /
    WhatsAppNumber are all searched).
"""
from __future__ import annotations

import logging
import os
import re
import threading

logger = logging.getLogger(__name__)

_SCHEMA = """
IF OBJECT_ID('dbo.enquiry_customer', 'U') IS NULL
    CREATE TABLE dbo.enquiry_customer (
        customer_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY DEFAULT NEWID(),
        tenant_id UNIQUEIDENTIFIER NOT NULL,
        mobile VARCHAR(20) NOT NULL,
        customer_name NVARCHAR(200) NOT NULL,
        store_id UNIQUEIDENTIFIER NULL,
        store_name NVARCHAR(200) NULL,
        pos_customer_code VARCHAR(30) NULL,
        source VARCHAR(10) NOT NULL DEFAULT 'ENQUIRY',
        created_by NVARCHAR(128) NULL,
        created_at DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        updated_at DATETIME2(0) NULL,
        last_enquiry_at DATETIME2(0) NULL
    );
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_enquiry_customer_mobile')
    CREATE UNIQUE INDEX UX_enquiry_customer_mobile ON dbo.enquiry_customer (tenant_id, mobile);
"""

_sync_ready = False
_sync_lock = threading.Lock()


def clean_mobile(value):
    digits = re.sub(r"\D", "", str(value or ""))
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return digits


def ensure_schema(cur):
    cur.execute(_SCHEMA)


def ensure_customer_sync(conn):
    """Register the POS Customers table for store sync (once per process).
    Never raises: the enquiry screen must work on an HO whose sync tables are
    missing or locked down."""
    global _sync_ready
    if _sync_ready:
        return
    with _sync_lock:
        if _sync_ready:
            return
        try:
            cur = conn.cursor()
            if cur.execute("SELECT OBJECT_ID('sync.sync_table_master', 'U')").fetchone()[0] is None:
                _sync_ready = True
                return
            path = os.path.join(os.path.dirname(__file__), "sql", "0001_customers_sync.sql")
            with open(path, encoding="utf-8") as fh:
                cur.execute(fh.read())
            conn.commit()
            _sync_ready = True
        except Exception:  # noqa: BLE001 - retried on the next call
            logger.exception("[CUSTOMER_ENQUIRY] could not register Customers for sync")
            try:
                conn.rollback()
            except Exception:  # noqa: BLE001
                pass


def _sync_customers_ready(cur):
    return cur.execute("SELECT OBJECT_ID('sync.Customers', 'U')").fetchone()[0] is not None


# Phone columns of the POS master: free text ("98765 43210", "+91-98765...").
_PHONE_COLS = ("Phone", "CPPhone", "WhatsAppNumber")


def _digits_sql(col):
    expr = f"ISNULL(c.[{col}], '')"
    for ch in (" ", "-", "+", "(", ")", "/", "."):
        expr = f"REPLACE({expr}, '{ch}', '')"
    return expr


def _pos_columns(cur):
    rows = cur.execute(
        "SELECT name FROM sys.columns WHERE object_id = OBJECT_ID('sync.Customers', 'U')").fetchall()
    return {str(r[0]).lower() for r in rows}


def search(cur, tenant_id, q, store_id=None, limit=15):
    """Customers matching a mobile (4+ digits, anywhere in the number) or a
    name (2+ letters, word start). Ours first, then the POS master; one row per
    mobile number."""
    q = str(q or "").strip()
    digits = clean_mobile(q) if not re.search(r"[A-Za-z]", q) else ""
    name = q if re.search(r"[A-Za-z]", q) else ""
    if len(digits) < 4 and len(name) < 2:
        return []
    out, seen = [], set()

    def add(row):
        mob = clean_mobile(row.get("mobile"))
        key = mob or f"pos:{row.get('pos_customer_code')}|{row.get('store_id')}"
        if key in seen:
            return
        seen.add(key)
        row["mobile"] = mob
        out.append(row)

    if digits:
        where, params = "mobile LIKE '%' + ? + '%'", [digits]
    else:
        where, params = "(customer_name LIKE ? + '%' OR customer_name LIKE '% ' + ? + '%')", [name, name]
    for r in cur.execute(
        f"SELECT TOP {int(limit)} customer_name, mobile, CAST(store_id AS VARCHAR(36)) AS store_id, store_name, "
        f"pos_customer_code, last_enquiry_at FROM dbo.enquiry_customer "
        f"WHERE tenant_id = TRY_CAST(? AS uniqueidentifier) AND {where} "
        f"ORDER BY CASE WHEN mobile = ? THEN 0 ELSE 1 END, last_enquiry_at DESC",
        tenant_id, *params, digits).fetchall():
        add({"source": "NEXORA", "customer_name": r[0], "mobile": r[1], "store_id": r[2], "store_name": r[3],
             "pos_customer_code": r[4], "last_enquiry_at": r[5].isoformat() if r[5] else None})

    if len(out) < limit and _sync_customers_ready(cur):
        cols = _pos_columns(cur)
        phones = [c for c in _PHONE_COLS if c.lower() in cols]
        if phones and "customername" in cols:
            if digits:
                where = " OR ".join(f"{_digits_sql(c)} LIKE '%' + ? + '%'" for c in phones)
                params = [digits] * len(phones)
            else:
                where = "c.Customername LIKE ? + '%' OR c.Customername LIKE '% ' + ? + '%'"
                params = [name, name]
            active = " AND ISNULL(c.isActive, 1) = 1" if "isactive" in cols else ""
            phone_sel = ", ".join(f"c.[{c}]" for c in phones)
            rows = cur.execute(
                f"SELECT TOP {int(limit) * 2} c.Customername, {phone_sel}, CAST(c.Customercode AS VARCHAR(30)), "
                f"CAST(c.store_id AS VARCHAR(36)), s.store_name, s.store_code "
                f"FROM sync.Customers c LEFT JOIN dbo.stores s ON s.store_id = c.store_id "
                f"WHERE c.tenant_id = TRY_CAST(? AS uniqueidentifier){active} AND ({where}) "
                f"ORDER BY CASE WHEN c.store_id = TRY_CAST(? AS uniqueidentifier) THEN 0 ELSE 1 END, c.Customername",
                tenant_id, *params, store_id or None).fetchall()
            for r in rows:
                nums = [clean_mobile(v) for v in r[1:1 + len(phones)]]
                # The number that matched (or the first real mobile), so the
                # WhatsApp goes to the number the user typed.
                pick = next((n for n in nums if digits and digits in n), None) or next((n for n in nums if len(n) >= 10), "")
                code_i = 1 + len(phones)
                add({"source": "POS", "customer_name": str(r[0] or "").strip(), "mobile": pick,
                     "pos_customer_code": r[code_i], "store_id": r[code_i + 1],
                     "store_name": r[code_i + 2] or r[code_i + 3], "last_enquiry_at": None})
                if len(out) >= limit:
                    break
    return out[:limit]


def pos_code_for(cur, tenant_id, store_id, mobile):
    """The POS customer code of this mobile in this store (for the customer
    sale match), or None."""
    mob = clean_mobile(mobile)
    if len(mob) < 10 or not _sync_customers_ready(cur):
        return None
    cols = _pos_columns(cur)
    phones = [c for c in _PHONE_COLS if c.lower() in cols]
    if not phones:
        return None
    where = " OR ".join(f"RIGHT({_digits_sql(c)}, 10) = ?" for c in phones)
    row = cur.execute(
        f"SELECT TOP 1 CAST(c.Customercode AS VARCHAR(30)) FROM sync.Customers c "
        f"WHERE c.tenant_id = TRY_CAST(? AS uniqueidentifier) AND c.store_id = TRY_CAST(? AS uniqueidentifier) AND ({where})",
        tenant_id, store_id, *([mob] * len(phones))).fetchone()
    return row[0] if row else None


def upsert(cur, tenant_id, mobile, name, store_id=None, store_name=None, pos_code=None, actor=None):
    """Save the enquiry's customer in our list (insert when new; a changed
    name or a newly known POS code is kept). Returns customer_id."""
    mob = clean_mobile(mobile)
    row = cur.execute(
        "SELECT CAST(customer_id AS VARCHAR(36)), customer_name, pos_customer_code FROM dbo.enquiry_customer "
        "WHERE tenant_id = TRY_CAST(? AS uniqueidentifier) AND mobile = ?", tenant_id, mob).fetchone()
    if row:
        cur.execute(
            "UPDATE dbo.enquiry_customer SET customer_name = ?, pos_customer_code = COALESCE(?, pos_customer_code), "
            "last_enquiry_at = SYSDATETIME(), updated_at = SYSDATETIME() WHERE customer_id = TRY_CAST(? AS uniqueidentifier)",
            name[:200], (str(pos_code)[:30] if pos_code else None), row[0])
        return row[0]
    return cur.execute(
        "INSERT INTO dbo.enquiry_customer (tenant_id, mobile, customer_name, store_id, store_name, pos_customer_code, "
        "source, created_by, last_enquiry_at) OUTPUT CAST(INSERTED.customer_id AS VARCHAR(36)) "
        "VALUES (TRY_CAST(? AS uniqueidentifier), ?, ?, TRY_CAST(? AS uniqueidentifier), ?, ?, ?, ?, SYSDATETIME())",
        tenant_id, mob, name[:200], store_id or None, (store_name or "")[:200],
        (str(pos_code)[:30] if pos_code else None), "POS" if pos_code else "ENQUIRY", actor,
    ).fetchone()[0]
