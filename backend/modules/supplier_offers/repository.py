"""Data access for the Supplier Offer List.

Offers are kept per tenant in NEXORA_PLATFORM ``dbo.supplier_offer`` (one row per supplier offer on one product):

* ``PURCHASE`` -- offers the group actually got: purchase lines with free goods (sync.PurchaseTrans);
* ``PORTAL``   -- schemes on the supplier stock lists harvested from web portals / mail (the tenant's
                   legacy ``SupplierStock``: sch + free);
* ``FILE``     -- an offer list a supplier sends (txt / csv / Excel), imported by the purchase manager.

PURCHASE and PORTAL rows are rebuilt by ``refresh``; FILE rows are replaced per supplier on each import.
Everything is read-only against the stores' synced data.
"""
from __future__ import annotations

import re
import threading

from config.database import get_connection
from modules.legacy_order import database as legacy_database
from modules.procurement._dbutil import rows_to_dicts

SOURCES = ("PURCHASE", "PORTAL", "FILE")

# Tenant defaults (settings saved in dbo.supplier_offer_settings win). own_supplier_pattern = suppliers that
# belong to the group itself: their lines are not "missed offers" against outside suppliers.
DEFAULTS = {
    "lot_days": 45,          # the offer lot (base + free) must sell within this many days across the stores
    "exclude_days": 90,      # items the warehouse bought or sold in this window are left to the warehouse
    "purchase_days": 90,     # how far back purchase offers / missed offers are read
    "own_supplier_pattern": "",
}
TENANT_DEFAULTS = {
    "SMS": {"own_supplier_pattern": "WESTERN MEDICARE|SHARADHA HOSPITAL|SHARADA HOSPITAL"},
}

_SCHEMA = """
IF OBJECT_ID('dbo.supplier_offer', 'U') IS NULL
BEGIN
    CREATE TABLE dbo.supplier_offer (
        offer_id INT IDENTITY(1, 1) NOT NULL PRIMARY KEY,
        tenant_id UNIQUEIDENTIFIER NOT NULL,
        source VARCHAR(12) NOT NULL,
        supplier_code NVARCHAR(60) NULL,
        supplier_name NVARCHAR(200) NULL,
        product_name NVARCHAR(300) NOT NULL,
        product_key VARCHAR(160) NOT NULL,
        store_code VARCHAR(20) NULL,
        product_code VARCHAR(50) NULL,
        mrp DECIMAL(14, 2) NULL,
        ptr DECIMAL(14, 4) NULL,
        net_rate DECIMAL(14, 4) NULL,
        base_qty DECIMAL(12, 2) NOT NULL,
        free_qty DECIMAL(12, 2) NOT NULL,
        supplier_stock DECIMAL(14, 2) NULL,
        offer_date DATE NULL,
        valid_to DATE NULL,
        source_ref NVARCHAR(160) NULL,
        imported_at DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        imported_by NVARCHAR(128) NULL
    );
    CREATE INDEX IX_supplier_offer_key ON dbo.supplier_offer (tenant_id, product_key);
END
IF OBJECT_ID('dbo.supplier_offer_settings', 'U') IS NULL
    CREATE TABLE dbo.supplier_offer_settings (
        tenant_id UNIQUEIDENTIFIER NOT NULL PRIMARY KEY,
        lot_days INT NULL,
        exclude_days INT NULL,
        purchase_days INT NULL,
        own_supplier_pattern NVARCHAR(400) NULL,
        updated_by NVARCHAR(128) NULL,
        updated_at DATETIME2(0) NOT NULL DEFAULT SYSDATETIME()
    );
"""
_schema_ready = False
_schema_lock = threading.Lock()


def connect():
    global _schema_ready
    conn = get_connection()
    if not _schema_ready:
        with _schema_lock:
            if not _schema_ready:
                conn.cursor().execute(_SCHEMA)
                conn.commit()
                _schema_ready = True
    return conn


def product_key(name):
    """Same item across stores and suppliers: upper-case letters and digits only."""
    return re.sub(r"[^A-Z0-9]", "", str(name or "").upper())[:160]


def _fetch(sql, params=()):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return rows_to_dicts(cur)
    finally:
        conn.close()


# ------------------------------------------------------------------ tenant, stores, settings
def tenant_code(tenant_id):
    rows = _fetch("SELECT tenant_code FROM dbo.tenants WHERE tenant_id = ?", (tenant_id,))
    return (rows[0]["tenant_code"] or "").strip().upper() if rows else ""


def stores(tenant_id):
    """Active stores of the tenant with the warehouse flag (central supply)."""
    return _fetch("""SELECT CAST(store_id AS VARCHAR(40)) AS store_id, store_code, store_name, ISNULL(is_warehouse, 0) AS is_warehouse
                     FROM dbo.stores WHERE tenant_id = ? AND is_active = 1 ORDER BY store_code""", (tenant_id,))


def settings(tenant_id):
    out = dict(DEFAULTS)
    out.update(TENANT_DEFAULTS.get(tenant_code(tenant_id), {}))
    rows = _fetch("SELECT lot_days, exclude_days, purchase_days, own_supplier_pattern FROM dbo.supplier_offer_settings WHERE tenant_id = ?", (tenant_id,))
    if rows:
        out.update({k: v for k, v in rows[0].items() if v is not None})
    return out


def save_settings(tenant_id, values, user):
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute("""MERGE dbo.supplier_offer_settings AS t
                       USING (SELECT CAST(? AS UNIQUEIDENTIFIER) AS tenant_id) AS s ON t.tenant_id = s.tenant_id
                       WHEN MATCHED THEN UPDATE SET lot_days = ?, exclude_days = ?, purchase_days = ?, own_supplier_pattern = ?,
                                                    updated_by = ?, updated_at = SYSDATETIME()
                       WHEN NOT MATCHED THEN INSERT (tenant_id, lot_days, exclude_days, purchase_days, own_supplier_pattern, updated_by)
                            VALUES (s.tenant_id, ?, ?, ?, ?, ?);""",
                    (tenant_id, values["lot_days"], values["exclude_days"], values["purchase_days"], values["own_supplier_pattern"], user,
                     values["lot_days"], values["exclude_days"], values["purchase_days"], values["own_supplier_pattern"], user))
        conn.commit()
    finally:
        conn.close()


# ------------------------------------------------------------------ store data (synced, read only)
def purchase_lines(tenant_id, days):
    """Purchase lines of every store of the tenant for the last `days` days, with product and supplier names.
    itemcost is the net rate per pack AFTER free goods (what the purchase entry stores)."""
    return _fetch(f"""
        SELECT DISTINCT x.ID AS line_id, s.store_code, ISNULL(s.is_warehouse, 0) AS is_warehouse, CAST(x.ProductCode AS VARCHAR(50)) AS product_code,
               p.ProductName AS product_name, CAST(x.grndate AS DATE) AS grn_date, x.Grnnumber AS grn_no,
               x.SupplierCode AS supplier_code, ISNULL(su.suppliername, x.SupplierCode) AS supplier_name,
               x.stockreceived AS qty, ISNULL(x.FreeQty, 0) AS free, x.itemcost AS net_rate, x.purchaseprice AS ptr, x.mrp
        FROM sync.PurchaseTrans x
        JOIN dbo.stores s ON s.store_id = x.store_id AND s.is_active = 1
        LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
        OUTER APPLY (SELECT TOP 1 su.suppliername FROM sync.Suppliers su
                     WHERE su.store_id = x.store_id AND su.suppliercode = x.SupplierCode) su
        WHERE x.tenant_id = ? AND x.grndate >= DATEADD(day, -{int(days)}, CAST(GETDATE() AS DATE))
          AND RTRIM(ISNULL(x.InvoiceSeries, 'IV')) = 'IV' AND x.stockreceived > 0 AND x.itemcost > 0""", (tenant_id,))


def sale_packs(tenant_id, days):
    """Packs sold per store item in the last `days` days (valid retail bills; sale qty is in sale units)."""
    return _fetch(f"""
        SELECT s.store_code, ISNULL(s.is_warehouse, 0) AS is_warehouse, p.ProductName AS product_name,
               SUM(u.qty) / MAX(CASE WHEN ISNULL(p.SaleUnit, 0) > 0 THEN p.SaleUnit ELSE 1 END) AS packs
        FROM (SELECT DISTINCT x.store_id, x.ProductCode, x.TransactionDate, RTRIM(x.SeriesName) AS ser, x.Bnumber, x.Batchcode, x.Quantity AS qty
              FROM sync.ProductSaleInformation x
              WHERE x.tenant_id = ? AND x.TransactionDate >= DATEADD(day, -{int(days)}, CAST(GETDATE() AS DATE))
                AND x.TransactionValidity = 0 AND x.Quantity > 0 AND RTRIM(x.SeriesName) IN ('C', 'M', 'W', 'X', 'CR', 'D')) u
        JOIN dbo.stores s ON s.store_id = u.store_id AND s.is_active = 1
        JOIN sync.Products p ON p.store_id = u.store_id AND p.ProductCode = u.ProductCode
        GROUP BY s.store_code, s.is_warehouse, p.ProductName""", (tenant_id,))


def _legacy_db():
    name = legacy_database.active_database_name()
    if not re.fullmatch(r"[A-Za-z0-9_]+", name or ""):
        raise RuntimeError(f"Invalid legacy database name: {name!r}")
    return f"[{name}]"


def portal_schemes(tenant_id):
    """Scheme offers on the supplier stock lists (web portal / mail harvest) of the tenant's stores.
    The caller must have the tenant set active (legacy_database.set_active_tenant)."""
    return _fetch(f"""
        SELECT s.storename COLLATE DATABASE_DEFAULT AS store_code, s.suppliercode COLLATE DATABASE_DEFAULT AS supplier_code,
               s.supplierproductname COLLATE DATABASE_DEFAULT AS product_name, CAST(s.StoreProductCode AS VARCHAR(50)) AS product_code,
               s.mrp, s.ptr, s.sch AS base_qty, s.free AS free_qty, s.stock AS supplier_stock, s.transactiondate AS offer_date
        FROM {_legacy_db()}.dbo.SupplierStock s
        JOIN dbo.stores st ON st.store_code = s.storename COLLATE DATABASE_DEFAULT AND st.tenant_id = ?
        WHERE ISNULL(s.sch, 0) > 0 AND ISNULL(s.free, 0) > 0""", (tenant_id,))


def supplier_list(tenant_id):
    """Suppliers of the tenant's stores (synced supplier master), one row per code."""
    rows = _fetch("""SELECT x.suppliercode AS supplier_code, MAX(x.suppliername) AS supplier_name FROM sync.Suppliers x
                     WHERE x.tenant_id = ? AND x.suppliercode IS NOT NULL AND ISNULL(x.suppliername, '') <> ''
                     GROUP BY x.suppliercode ORDER BY MAX(x.suppliername)""", (tenant_id,))
    return [{"supplier_code": str(r["supplier_code"]).strip(), "supplier_name": str(r["supplier_name"]).strip()} for r in rows]


def supplier_names(tenant_id):
    rows = _fetch("""SELECT DISTINCT x.suppliercode AS code, x.suppliername AS name FROM sync.Suppliers x
                     WHERE x.tenant_id = ? AND x.suppliername IS NOT NULL""", (tenant_id,))
    return {str(r["code"]).strip(): str(r["name"]).strip() for r in rows if r["code"]}


# ------------------------------------------------------------------ offer rows
_INSERT = """INSERT INTO dbo.supplier_offer (tenant_id, source, supplier_code, supplier_name, product_name, product_key, store_code,
             product_code, mrp, ptr, net_rate, base_qty, free_qty, supplier_stock, offer_date, valid_to, source_ref, imported_by)
             VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
_FIELDS = ("supplier_code", "supplier_name", "product_name", "product_key", "store_code", "product_code", "mrp", "ptr", "net_rate",
           "base_qty", "free_qty", "supplier_stock", "offer_date", "valid_to", "source_ref")


def replace_offers(tenant_id, source, rows, user, supplier_code=None):
    """Replace one source's rows for the tenant (FILE: only that supplier's rows) in one transaction."""
    conn = connect()
    try:
        cur = conn.cursor()
        if supplier_code is None:
            cur.execute("DELETE FROM dbo.supplier_offer WHERE tenant_id = ? AND source = ?", (tenant_id, source))
        else:
            cur.execute("DELETE FROM dbo.supplier_offer WHERE tenant_id = ? AND source = ? AND supplier_code = ?", (tenant_id, source, supplier_code))
        cur.fast_executemany = True
        data = [(tenant_id, source) + tuple(r.get(f) for f in _FIELDS) + (user,) for r in rows]
        for i in range(0, len(data), 1000):
            cur.executemany(_INSERT, data[i:i + 1000])
        conn.commit()
        return len(data)
    finally:
        conn.close()


def list_offers(tenant_id, source="", search="", limit=20000):
    term = (search or "").strip()
    return _fetch(f"""
        SELECT TOP {int(limit)} offer_id, source, supplier_code, supplier_name, product_name, product_key, store_code, product_code,
               mrp, ptr, net_rate, base_qty, free_qty, supplier_stock, offer_date, valid_to, source_ref, imported_at, imported_by
        FROM dbo.supplier_offer
        WHERE tenant_id = ? AND (? = '' OR source = ?) AND (? = '' OR product_name LIKE '%' + ? + '%' OR supplier_name LIKE '%' + ? + '%')
          AND (valid_to IS NULL OR valid_to >= CAST(GETDATE() AS DATE))
        ORDER BY product_name, free_qty * 1.0 / NULLIF(base_qty, 0) DESC""",
                  (tenant_id, source or "", source or "", term, term, term))


def offer_counts(tenant_id):
    return _fetch("""SELECT source, COUNT(*) AS offers, COUNT(DISTINCT product_key) AS items, COUNT(DISTINCT supplier_code) AS suppliers,
                            MAX(imported_at) AS last_update
                     FROM dbo.supplier_offer WHERE tenant_id = ? GROUP BY source""", (tenant_id,))
