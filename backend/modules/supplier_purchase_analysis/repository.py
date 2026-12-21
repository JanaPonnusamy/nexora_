"""Data access for Supplier Purchase Analysis — read-only over NEXORA_PLATFORM
sync.* tables. Reuses the Rate Analysis readers; adds stock and warehouse
despatch, which that module does not need."""

from config.database import get_connection
from modules.rate_analysis.repository import _load_codes, _rows, all_products, purchase_lines, tenant_stores

__all__ = ["tenant_stores", "purchase_lines", "all_products", "warehouse_suppliers", "supplier_purchase_lines",
           "stock_qty", "live_stock", "despatch_by_store", "monthly_sales_qty", "recent_sales", "month_to_date",
           "lookup_products"]


def supplier_purchase_lines(tenant_id, store_ids, supplier_codes, date_from, date_to):
    """rate_analysis.purchase_lines for the given suppliers only -- the filter
    runs in SQL instead of reading every supplier's lines (~22k a year at NMW)."""
    if not store_ids or not supplier_codes:
        return []
    sph = ",".join("?" * len(store_ids))
    cph = ",".join("?" * len(supplier_codes))
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""SELECT CAST(t.store_id AS VARCHAR(36)) AS store_id, t.ProductCode AS product_code,
                       RTRIM(p.ProductName) AS product_name, ISNULL(p.SaleUnit, 1) AS sale_unit,
                       RTRIM(t.SupplierCode) AS supplier_code,
                       t.grndate AS grn_date, t.Grnnumber AS grn_no, t.mrp,
                       t.stockreceived AS qty, ISNULL(t.FreeQty, 0) AS free_qty,
                       t.purchaseprice AS ptr, ISNULL(t.ProductDiscPercent, 0) AS disc_pct
                  FROM sync.PurchaseTrans t
                  JOIN sync.Products p ON p.store_id = t.store_id AND p.ProductCode = t.ProductCode
                 WHERE t.tenant_id = ? AND t.store_id IN ({sph}) AND RTRIM(t.SupplierCode) IN ({cph})
                   AND t.InvoiceSeries = 'IV' AND t.grndate >= ? AND t.grndate < ?
                   AND t.purchaseprice > 0 AND t.stockreceived > 0""",
            tenant_id, *store_ids, *[str(c).strip() for c in supplier_codes], date_from, date_to)
        return _rows(cur)
    finally:
        conn.close()


def warehouse_suppliers(tenant_id, store_ids, date_from, date_to):
    """Suppliers that billed the given (warehouse) stores in the window."""
    ph = ",".join("?" * len(store_ids))
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""SELECT RTRIM(t.SupplierCode) AS supplier_code,
                       MAX(RTRIM(ISNULL(sp.suppliername, t.SupplierCode))) AS supplier_name,
                       COUNT(DISTINCT t.Grnnumber) AS bills, COUNT(DISTINCT t.ProductCode) AS products,
                       SUM(t.purchaseprice * (1 - ISNULL(t.ProductDiscPercent, 0) / 100.0) * t.stockreceived) AS value
                  FROM sync.PurchaseTrans t
                  LEFT JOIN sync.Suppliers sp ON sp.store_id = t.store_id AND sp.suppliercode = t.SupplierCode
                 WHERE t.tenant_id = ? AND t.store_id IN ({ph}) AND t.InvoiceSeries = 'IV'
                   AND t.grndate >= ? AND t.grndate < ? AND t.stockreceived > 0
                 GROUP BY RTRIM(t.SupplierCode)""",
            tenant_id, *store_ids, date_from, date_to)
        return _rows(cur)
    finally:
        conn.close()


def stock_qty(codes):
    """Loose-unit stock per (store_id, product_code): latest-month
    ProductTrans.StockInHand, else Products.TotalStock (the platform rule)."""
    codes = list({(str(s).upper(), int(c)) for s, c in codes})
    if not codes:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, codes)
        cur.execute(
            """SELECT CAST(r.store_id AS VARCHAR(36)), r.ProductCode,
                      COALESCE((SELECT TOP 1 pt.StockInHand FROM sync.ProductTrans pt
                                 WHERE pt.store_id = r.store_id AND pt.ProductCode = r.ProductCode
                                 ORDER BY pt.MonthOfStatistics DESC), p.TotalStock, 0)
                 FROM #rc r
                 LEFT JOIN sync.Products p ON p.store_id = r.store_id AND p.ProductCode = r.ProductCode""")
        return {(s.upper(), int(c)): float(q or 0) for s, c, q in cur.fetchall()}
    finally:
        conn.close()


def despatch_by_store(tenant_id, wh_store_id, codes, date_from, date_to):
    """Loose-unit qty (incl. free) the warehouse despatched, per
    (warehouse product_code, destination store_id). Routing is the NMW Sales
    Report's: a 'TO' transfer bill's CustomerCode is a store code
    (stores.ho_transfer_code), any other series is a customer code
    (stores.ho_cust_code). Non-cancelled bills only (IssuedDate is not reliably synced, so it is not used)."""
    codes = sorted({int(c) for _, c in codes})
    if not codes:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("CREATE TABLE #pc (ProductCode INT PRIMARY KEY)")
        cur.fast_executemany = True
        cur.executemany("INSERT INTO #pc VALUES (?)", [(c,) for c in codes])
        cur.execute(
            """;WITH bills AS (
                   SELECT si.tenant_id, si.store_id, si.BNumber, si.BillNumber, CAST(si.BillDate AS DATE) AS BillDate,
                          LTRIM(RTRIM(si.CustomerCode)) AS cust,
                          CASE WHEN LTRIM(RTRIM(ISNULL(si.SeriesName, ''))) = 'TO' OR si.BNumber LIKE 'TO%'
                               THEN 1 ELSE 0 END AS is_transfer
                     FROM sync.SaleInformation si
                    WHERE si.tenant_id = ? AND si.store_id = ?
                      AND ISNULL(si.Transactionvalidity, 0) = 0 AND si.Cancelleddate IS NULL
                      AND si.BillDate >= ? AND si.BillDate < ?)
               SELECT psi.ProductCode, CAST(dst.store_id AS VARCHAR(36)),
                      SUM(ISNULL(psi.Quantity, 0) + ISNULL(psi.Freequantity, 0))
                 FROM bills b
                 JOIN dbo.stores dst ON dst.tenant_id = b.tenant_id
                  AND ((b.is_transfer = 1 AND NULLIF(LTRIM(RTRIM(dst.ho_transfer_code)), '') = b.cust)
                    OR (b.is_transfer = 0 AND NULLIF(LTRIM(RTRIM(dst.ho_cust_code)), '') = b.cust))
                 JOIN sync.ProductSaleInformation psi ON psi.tenant_id = b.tenant_id AND psi.store_id = b.store_id
                  AND psi.BillNumber = b.BillNumber AND psi.Bnumber = b.BNumber
                  AND CAST(psi.TransactionDate AS DATE) = b.BillDate
                 JOIN #pc ON #pc.ProductCode = psi.ProductCode
                WHERE ISNULL(psi.TransactionValidity, 0) = 0
                GROUP BY psi.ProductCode, dst.store_id""",
            tenant_id, wh_store_id, date_from, date_to)
        return {(int(c), s.upper()): float(q or 0) for c, s, q in cur.fetchall()}
    finally:
        conn.close()


def monthly_sales_qty(codes, month_from):
    """Loose-unit sales per (store_id, product_code) from the monthly
    ProductTrans roll-up (clustered on store, product, month — seconds, where
    the bill-line table takes ~a minute), for months >= month_from."""
    codes = list({(str(s).upper(), int(c)) for s, c in codes})
    if not codes:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, codes)
        cur.execute(
            """SELECT CAST(pt.store_id AS VARCHAR(36)), pt.ProductCode, SUM(ISNULL(pt.SaleQuantity, 0))
                 FROM #rc r
                 JOIN sync.ProductTrans pt ON pt.store_id = r.store_id AND pt.ProductCode = r.ProductCode
                WHERE pt.MonthOfStatistics >= ?
                GROUP BY pt.store_id, pt.ProductCode""",
            month_from)
        return {(s.upper(), int(c)): float(q or 0) for s, c, q in cur.fetchall()}
    finally:
        conn.close()


def live_stock(codes):
    """Current stock exactly as the Supplier Stock Analysis detail shows it:
    sync.Products.TotalStock per (store_id, product_code), no unit conversion."""
    codes = list({(str(s).upper(), int(c)) for s, c in codes})
    if not codes:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, codes)
        cur.execute(
            """SELECT CAST(r.store_id AS VARCHAR(36)), r.ProductCode, ISNULL(p.TotalStock, 0)
                 FROM #rc r
                 LEFT JOIN sync.Products p ON p.store_id = r.store_id AND p.ProductCode = r.ProductCode""")
        return {(s.upper(), int(c)): float(q or 0) for s, c, q in cur.fetchall()}
    finally:
        conn.close()


def recent_sales(tenant_id, pairs, per_store=6):
    """Latest `per_store` sale lines per (store_id, product_code) — a light
    replacement for the Supplier Stock Analysis billing history, which groups a
    product's whole sales history before ranking (about 5 s per product)."""
    pairs = [(str(s), int(c)) for s, c in pairs if s and c]
    if not pairs:
        return []
    values = ", ".join(["(CAST(? AS UNIQUEIDENTIFIER), CAST(? AS INT))"] * len(pairs))
    params = []
    for sid, code in pairs:
        params.extend([sid, code])
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""WITH target(store_id, product_code) AS (SELECT * FROM (VALUES {values}) v(store_id, product_code))
                SELECT CAST(x.store_id AS VARCHAR(36)) AS store_id, x.BillNumber AS bill_no, x.TransactionDate AS bill_date,
                       x.Quantity AS qty, x.DiscountPercentage AS discount, x.MRP AS mrp, x.SeriesName AS bill_type,
                       (SELECT TOP 1 si.CUSTOMERNAME FROM sync.SaleInformation si
                         WHERE si.tenant_id = x.tenant_id AND si.store_id = x.store_id AND si.billnumber = x.BillNumber) AS customer_name
                  FROM target t
                 CROSS APPLY (SELECT TOP ({int(per_store)}) psi.*
                                FROM sync.ProductSaleInformation psi
                               WHERE psi.tenant_id = ? AND psi.store_id = t.store_id AND psi.ProductCode = t.product_code
                                 AND ISNULL(psi.TransactionValidity, 0) = 0
                               ORDER BY psi.TransactionDate DESC, psi.BillNumber DESC) x""",
            *params, tenant_id)
        return _rows(cur)
    finally:
        conn.close()


def month_to_date(tenant_id, pairs, date_from, date_to):
    """Live purchase / transfer-in / sales quantity this month per
    (store_id, product_code), straight from the transaction tables. The monthly
    ProductTrans roll-up can lag behind today's GRNs and bills."""
    pairs = [(str(s), int(c)) for s, c in pairs if s and c]
    if not pairs:
        return {}
    values = ", ".join(["(CAST(? AS UNIQUEIDENTIFIER), CAST(? AS INT))"] * len(pairs))
    params = []
    for sid, code in pairs:
        params.extend([sid, code])
    out = {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            f"""WITH target(store_id, product_code) AS (SELECT * FROM (VALUES {values}) v(store_id, product_code))
                SELECT CAST(t.store_id AS VARCHAR(36)),
                       SUM(CASE WHEN p.InvoiceSeries = 'TI' THEN 0 ELSE ISNULL(p.stockreceived, 0) + ISNULL(p.FreeQty, 0) END),
                       SUM(CASE WHEN p.InvoiceSeries = 'TI' THEN ISNULL(p.stockreceived, 0) + ISNULL(p.FreeQty, 0) ELSE 0 END)
                  FROM target t
                  JOIN sync.PurchaseTrans p ON p.tenant_id = ? AND p.store_id = t.store_id AND p.ProductCode = t.product_code
                 WHERE p.grndate >= ? AND p.grndate < ? AND p.stockreceived > 0
                 GROUP BY t.store_id""",
            *params, tenant_id, date_from, date_to)
        for sid, pur, tin in cur.fetchall():
            out.setdefault(sid.upper(), {})["purchase_qty"] = float(pur or 0)
            out[sid.upper()]["transfer_in_qty"] = float(tin or 0)
        cur.execute(
            f"""WITH target(store_id, product_code) AS (SELECT * FROM (VALUES {values}) v(store_id, product_code))
                SELECT CAST(t.store_id AS VARCHAR(36)), SUM(ISNULL(x.Quantity, 0))
                  FROM target t
                  JOIN sync.ProductSaleInformation x ON x.tenant_id = ? AND x.store_id = t.store_id AND x.ProductCode = t.product_code
                 WHERE ISNULL(x.TransactionValidity, 0) = 0 AND x.Quantity > 0
                   AND x.TransactionDate >= ? AND x.TransactionDate < ?
                 GROUP BY t.store_id""",
            *params, tenant_id, date_from, date_to)
        for sid, q in cur.fetchall():
            out.setdefault(sid.upper(), {})["sale_qty"] = float(q or 0)
        return out
    finally:
        conn.close()


def lookup_products(tenant_id, store_id, codes, names):
    """One store's products for an Excel product list: by product code, and by
    exact (trimmed, upper-case) name for rows that came without a code."""
    codes = sorted({int(c) for c in codes})
    names = sorted({str(n).strip().upper()[:200] for n in names if str(n or "").strip()})
    if not codes and not names:
        return []
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.fast_executemany = True
        cur.execute("CREATE TABLE #lc (ProductCode INT PRIMARY KEY)")
        if codes:
            cur.executemany("INSERT INTO #lc VALUES (?)", [(c,) for c in codes])
        cur.execute("CREATE TABLE #ln (name VARCHAR(200) COLLATE DATABASE_DEFAULT PRIMARY KEY)")
        if names:
            cur.executemany("INSERT INTO #ln VALUES (?)", [(n,) for n in names])
        cur.execute(
            """SELECT p.ProductCode AS product_code, RTRIM(p.ProductName) AS product_name,
                      ISNULL(p.TotalStock, 0) AS total_stock, p.MRP AS mrp, p.PurchasePrice AS ptr,
                      ISNULL(p.SaleUnit, 1) AS sale_unit, RTRIM(p.UnitDescription) AS unit_description,
                      CAST(ISNULL(p.isActive, 1) AS INT) AS is_active
                 FROM sync.Products p
                WHERE p.tenant_id = ? AND p.store_id = ?
                  AND (p.ProductCode IN (SELECT ProductCode FROM #lc)
                       OR UPPER(LTRIM(RTRIM(p.ProductName))) IN (SELECT name FROM #ln))""",
            tenant_id, store_id)
        return _rows(cur)
    finally:
        conn.close()
