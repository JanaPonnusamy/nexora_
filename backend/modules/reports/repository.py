"""Data access for the Reports module — read-only, over the synced `sync.*`
tables in NEXORA_PLATFORM.

Every query is scoped by tenant_id + store_id (the legacy WinForms reports ran
against a single store's live DB; here the same store lives in `sync.*` keyed by
tenant_id/store_id). Adapted faithfully from the legacy `Reports.vb` SQL; the
only structural change is the tenant/store scoping and — where a legacy source
table is not synced — an equivalent derived from a synced table (noted inline).

All functions return ``(columns, rows)`` where ``columns`` is the ordered list of
column names as returned by SQL Server and ``rows`` is a list of dicts. This lets
the service render dynamic-column reports (Monthly, EYRUS) uniformly.
"""

from config.database import get_connection


def _run(sql, params):
    """Run a read query and return (ordered column names, list-of-dict rows)."""
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(sql, params)
        columns = [d[0] for d in cursor.description]
        rows = [dict(zip(columns, r)) for r in cursor.fetchall()]
        return columns, rows
    finally:
        conn.close()


def exec_proc(proc, params):
    """EXEC a rpt.* stored procedure (positional params) -> (columns, rows)."""
    marks = ", ".join("?" for _ in params)
    return _run(f"EXEC {proc} {marks}", tuple(params))


# ---------------------------------------------------------------------------
# Supplier lookup (for Non-Moving / Purchased-Not-Sold filters)
# ---------------------------------------------------------------------------

def search_suppliers(tenant_id, store_id, query, limit=30):
    q = (query or "").strip()
    sql = f"""
        SELECT TOP ({int(limit)})
            CAST(suppliercode AS VARCHAR(100)) AS supplier_code,
            CAST(suppliername AS VARCHAR(300)) AS supplier_name
        FROM sync.Suppliers
        WHERE tenant_id = ? AND store_id = ?
          AND ( ? = '' OR suppliername LIKE '%' + ? + '%' )
        ORDER BY suppliername
    """
    _, rows = _run(sql, (tenant_id, store_id, q, q))
    return rows


# ---------------------------------------------------------------------------
# 1. Stock Adjustment Report  (legacy GenerateReport)
# ---------------------------------------------------------------------------

def stock_adj(tenant_id, store_id, from_date, to_date):
    sql = """
        SELECT
            ROW_NUMBER() OVER (ORDER BY p.ProductName) AS SNo,
            p.ProductName,
            SUM(ps.Quantity)                 AS TotalQuantity,
            MIN(ps.Expirydate)               AS Expirydate,
            MAX(p.SaleUnit)                  AS SaleUnit,
            MAX(p.PurchasePrice)             AS PurchasePrice,
            MAX(ps.MRP)                      AS MRP,
            SUM(ps.Transactionamount)        AS Amount,
            CASE ps.SeriesName
                WHEN 'SA' THEN 'Stock Adj'
                WHEN 'ER' THEN 'Expiry Return'
                WHEN 'N'  THEN 'Normal'
                ELSE 'Unknown'
            END AS SeriesName
        FROM sync.ProductSaleInformation ps
        INNER JOIN sync.Products p
            ON p.tenant_id = ps.tenant_id AND p.store_id = ps.store_id
           AND p.ProductCode = ps.ProductCode
        WHERE ps.tenant_id = ? AND ps.store_id = ?
          AND CAST(ps.TransactionDate AS DATE) BETWEEN ? AND ?
          AND ps.SeriesName IN ('SA', 'ER', 'N')
        GROUP BY p.ProductName, ps.SeriesName
        HAVING SUM(ps.Quantity) <> 0
        ORDER BY p.ProductName
    """
    return _run(sql, (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# 2. Sales (Discount) Report  (legacy GeneratesalesReport)
# ---------------------------------------------------------------------------

def sales_discount(tenant_id, store_id, from_date, to_date):
    sql = """
        WITH DiscountSummary AS (
            SELECT DiscountPercentage,
                   SUM(Transactionamount) AS TotalTransactionAmount
            FROM sync.ProductSaleInformation
            WHERE tenant_id = ? AND store_id = ?
              AND CAST(TransactionDate AS DATE) BETWEEN ? AND ?
            GROUP BY DiscountPercentage
        ), WithTotal AS (
            SELECT DiscountPercentage, TotalTransactionAmount,
                   SUM(TotalTransactionAmount) OVER () AS TotalSalesAmount
            FROM DiscountSummary
        )
        SELECT
            CASE WHEN DiscountPercentage IS NULL THEN 'Total'
                 ELSE CONCAT(CAST(DiscountPercentage AS VARCHAR(20)), '%') END AS Discount,
            CAST(ROUND(SUM(TotalTransactionAmount), 2) AS DECIMAL(18,2)) AS Amount,
            CASE WHEN GROUPING(DiscountPercentage) = 1 THEN 100
                 WHEN MAX(TotalSalesAmount) = 0 THEN 0
                 ELSE CAST(ROUND((SUM(TotalTransactionAmount) / MAX(TotalSalesAmount)) * 100, 0) AS INT)
            END AS Percentage
        FROM WithTotal
        GROUP BY ROLLUP(DiscountPercentage)
        ORDER BY CASE WHEN DiscountPercentage IS NULL THEN 1 ELSE 0 END, DiscountPercentage
    """
    return _run(sql, (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# 3. Monthly Sales Report  (legacy GenerateMonthlyReport)
#    Legacy pivoted saleinformation.Billamount by SeriesName; sync.SaleInformation
#    carries no SeriesName, so we derive the day/series matrix from
#    ProductSaleInformation.Transactionamount (single synced source of truth).
# ---------------------------------------------------------------------------

def monthly_sales(tenant_id, store_id, from_date, to_date):
    sql = """
        SELECT
            CAST(TransactionDate AS DATE) AS ReportDate,
            SeriesName,
            SUM(Transactionamount)        AS Amount
        FROM sync.ProductSaleInformation
        WHERE tenant_id = ? AND store_id = ?
          AND CAST(TransactionDate AS DATE) BETWEEN ? AND ?
          AND TransactionValidity = 0
        GROUP BY CAST(TransactionDate AS DATE), SeriesName
        ORDER BY ReportDate
    """
    return _run(sql, (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# 4. Margin Report  (legacy GenerateMarginReport)
# ---------------------------------------------------------------------------

def margin(tenant_id, store_id, from_date, to_date):
    sql = """
        SELECT
            RTRIM(seriesname) AS SeriesName,
            CAST(ROUND(SUM(Transactionamount), 0) AS INT)                      AS TotalTransactionAmount,
            CAST(ROUND(SUM(CostOfSales), 0) AS INT)                           AS TotalItemCost,
            CAST(ROUND(SUM(Quantity), 0) AS INT)                              AS TotalQuantity,
            COUNT(DISTINCT BillNumber)                                        AS NumberOfBills,
            CAST(ROUND(SUM(Transactionamount) - SUM(CostOfSales), 0) AS INT)   AS ProfitValue,
            CASE
                WHEN SUM(CostOfSales) = 0 OR SUM(Transactionamount) = 0 THEN 0
                ELSE CAST(ROUND(((SUM(Transactionamount)) - SUM(CostOfSales)) / SUM(CostOfSales) * 100, 0) AS INT)
            END AS MarginPercentage
        FROM sync.ProductSaleInformation
        WHERE tenant_id = ? AND store_id = ?
          AND CAST(TransactionDate AS DATE) BETWEEN ? AND ?
          AND seriesname NOT IN ('n', 'sa', 'er')
          AND TransactionValidity = 0
        GROUP BY seriesname
        ORDER BY seriesname ASC
    """
    return _run(sql, (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# 5. Daily Margin Report  (legacy DailyMarginReport)
# ---------------------------------------------------------------------------

def daily_margin(tenant_id, store_id, from_date, to_date):
    sql = """
        SELECT
            CONVERT(VARCHAR(10), CONVERT(DATE, TransactionDate), 105) AS ReportDate,
            ISNULL(ROUND(SUM(CASE WHEN seriesname = 'C' THEN Transactionamount END), 2), 0) AS C_Bills,
            ISNULL(ROUND(SUM(CASE WHEN seriesname = 'M' THEN Transactionamount END), 2), 0) AS M_Bills,
            ISNULL(ROUND(SUM(CASE WHEN seriesname = 'R' THEN Transactionamount END), 2), 0) AS R_Bills,
            ISNULL(ROUND(SUM(CASE WHEN seriesname = 'W' THEN Transactionamount END), 2), 0) AS W_Bills,
            ISNULL(ROUND(SUM(CASE WHEN seriesname NOT IN ('C','M','R','W','n','sa','er') THEN Transactionamount END), 2), 0) AS Other_Txn,
            ISNULL(ROUND(SUM(Transactionamount), 2), 0) AS TransactionAmount,
            ISNULL(ROUND(SUM(CostOfSales), 2), 0)       AS TotalItemCost,
            ISNULL(ROUND(SUM(Transactionamount) - SUM(CostOfSales), 2), 0) AS ProfitValue,
            ISNULL(ROUND(
                CASE WHEN SUM(CASE WHEN seriesname = 'C' THEN CostOfSales END) = 0 THEN 0
                ELSE (SUM(CASE WHEN seriesname = 'C' THEN Transactionamount END) - SUM(CASE WHEN seriesname = 'C' THEN CostOfSales END))
                     / SUM(CASE WHEN seriesname = 'C' THEN CostOfSales END) * 100 END, 2), 0) AS C_Margin_Pct
        FROM sync.ProductSaleInformation
        WHERE tenant_id = ? AND store_id = ?
          AND CAST(TransactionDate AS DATE) BETWEEN ? AND ?
          AND seriesname NOT IN ('n','sa','er')
          AND TransactionValidity = 0
        GROUP BY CONVERT(DATE, TransactionDate)
        ORDER BY CONVERT(DATE, TransactionDate) ASC
    """
    return _run(sql, (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# Non-Moving family (legacy LoadNMReport / LoadNMNSReport). `having_clause`
# selects between "not sold for N days" and "purchased but never sold".
# ---------------------------------------------------------------------------

_NM_SELECT = """
    SELECT
        s.suppliername                        AS SupplierName,
        p.SubLocation,
        p.ProductCode,
        p.ProductName,
        COALESCE((
            SELECT TOP (1) pt4.StockInHand
            FROM sync.ProductTrans pt4
            WHERE pt4.tenant_id = p.tenant_id AND pt4.store_id = p.store_id AND pt4.ProductCode = p.ProductCode
            ORDER BY pt4.MonthOfStatistics DESC
        ), p.TotalStock, 0)                   AS TotalStock,
        b.Stock                               AS Batch_Stock,
        ROUND(COALESCE((
            SELECT TOP (1) pt5.StockInHand
            FROM sync.ProductTrans pt5
            WHERE pt5.tenant_id = p.tenant_id AND pt5.store_id = p.store_id AND pt5.ProductCode = p.ProductCode
            ORDER BY pt5.MonthOfStatistics DESC
        ), p.TotalStock, 0) / NULLIF(p.SaleUnit, 0), 0) AS StripQty,
        b.ExpiryDate,
        b.BatchCode                           AS BatchNo,
        p.SaleUnit                            AS SaleUnit,
        p.PurchasePrice                       AS PurchasePrice,
        b.ItemCost                            AS PTR,
        p.MRP                                 AS MRP,
        p.UnitDescription                     AS UnitDesc,
        pt.LastBillDate                       AS LastBillDate,
        pt.LastGrnDate                        AS LastGRNDate,
        DATEDIFF(DAY, pt.LastBillDate, GETDATE()) AS SalesAge,
        DATEDIFF(DAY, pt.LastGrnDate, GETDATE())  AS PurAge
    FROM sync.Products p
    INNER JOIN (
        -- ProductTrans carries one row per product per statistics month, so it
        -- must be collapsed to one row per product *before* joining to Batches —
        -- joining the raw table fans every batch out across every monthly row
        -- (confirmed: ~480k rows for ~15k qualifying products on a single store).
        SELECT tenant_id, store_id, ProductCode,
               MAX(LastBillDate) AS LastBillDate,
               MAX(LastGrnDate)  AS LastGrnDate
        FROM sync.ProductTrans
        WHERE tenant_id = ? AND store_id = ?
        GROUP BY tenant_id, store_id, ProductCode
    ) pt ON pt.tenant_id = p.tenant_id AND pt.store_id = p.store_id AND pt.ProductCode = p.ProductCode
    INNER JOIN sync.Batches b
        ON b.tenant_id = p.tenant_id AND b.store_id = p.store_id AND b.ProductCode = p.ProductCode
    INNER JOIN sync.Suppliers s
        ON s.tenant_id = b.tenant_id AND s.store_id = b.store_id AND s.suppliercode = b.SupplierCode
    WHERE p.tenant_id = ? AND p.store_id = ?
      AND COALESCE((
            SELECT TOP (1) pt6.StockInHand
            FROM sync.ProductTrans pt6
            WHERE pt6.tenant_id = p.tenant_id AND pt6.store_id = p.store_id AND pt6.ProductCode = p.ProductCode
            ORDER BY pt6.MonthOfStatistics DESC
          ), p.TotalStock, 0) > 0
      AND p.isActive = 1 AND b.Stock > 0
"""


def _nm_query(tenant_id, store_id, dwell_days, supplier_code, extra_where, order_by):
    sql = _NM_SELECT
    params = [tenant_id, store_id, tenant_id, store_id]
    if supplier_code:
        sql += " AND b.SupplierCode = ? "
        params.append(supplier_code)
    sql += extra_where + order_by
    params.append(int(dwell_days))
    return _run(sql, tuple(params))


def non_moving(tenant_id, store_id, dwell_days, supplier_code=None):
    return _nm_query(
        tenant_id, store_id, dwell_days, supplier_code,
        extra_where=" AND (DATEDIFF(DAY, pt.LastBillDate, GETDATE()) > ? OR pt.LastBillDate IS NULL) ",
        order_by=" ORDER BY p.ProductName ",
    )


def purchased_not_sold(tenant_id, store_id, dwell_days, supplier_code=None):
    return _nm_query(
        tenant_id, store_id, dwell_days, supplier_code,
        extra_where=" AND (pt.LastBillDate IS NULL AND DATEDIFF(DAY, pt.LastGrnDate, GETDATE()) < ?) ",
        order_by=" ORDER BY s.suppliername, p.ProductName ",
    )


def non_moving_highlights(tenant_id, store_id, dwell_days, min_pur_age=10, limit=50):
    """Lean variant of non_moving(): pushes the PurAge filter and a TOP N cap
    into SQL so callers that only need a handful of high-value rows (e.g. a
    rotating highlight panel) don't pay for the full unfiltered report."""
    sql = _NM_SELECT.replace("SELECT", "SELECT TOP (%d)" % int(limit), 1)
    sql += """
        AND (DATEDIFF(DAY, pt.LastBillDate, GETDATE()) > ? OR pt.LastBillDate IS NULL)
        AND DATEDIFF(DAY, pt.LastGrnDate, GETDATE()) >= ?
        ORDER BY (ISNULL(b.Stock, 0) * ISNULL(b.ItemCost, 0)) DESC, p.ProductName
    """
    params = (tenant_id, store_id, tenant_id, store_id, int(dwell_days), int(min_pur_age))
    return _run(sql, params)


def non_moving_totals(tenant_id, store_id, sales_age=90, grn_age=10):
    """Store-level NM / expiry valuation totals for the NM bar summary readout.

    The NM bucket aggregates the **exact same product set as the non-moving list**
    (see ``non_moving`` / ``non_moving_highlights``), uncapped — so the "Total NM
    Value" equals the stock value of *every* non-moving product in the store, not a
    stricter subset. Non-moving gate (product-level, from the collapsed
    ``ProductTrans``): not sold for > ``sales_age`` days (or never sold) AND last
    GRN >= ``grn_age`` days ago. Stock value = ``Stock * ItemCost`` (batch cost),
    the same basis the list sorts by; summed over each qualifying product's
    in-stock batches.

    Expiry bucket = batches expiring on/before the end of the current month
    ("Ex upto current month"), same ``Stock * ItemCost`` basis. Closing-stock
    denominator = every active in-stock batch on the same basis, so NM% / Ex% are
    directly comparable."""
    sql = """
        SELECT
            ISNULL(SUM(v.val), 0)                                     AS StockValue,
            ISNULL(SUM(CASE WHEN v.nm = 1 THEN v.val ELSE 0 END), 0)  AS NmValue,
            ISNULL(SUM(CASE WHEN v.ex = 1 THEN v.val ELSE 0 END), 0)  AS ExValue,
            SUM(CASE WHEN v.nm = 1 THEN 1 ELSE 0 END)                 AS NmItems,
            COUNT(*)                                                  AS TotalItems
        FROM (
            SELECT
                ISNULL(b.Stock, 0) * ISNULL(b.ItemCost, 0) AS val,
                CASE WHEN (DATEDIFF(DAY, pt.LastBillDate, GETDATE()) > ? OR pt.LastBillDate IS NULL)
                      AND DATEDIFF(DAY, pt.LastGrnDate, GETDATE()) >= ?
                     THEN 1 ELSE 0 END AS nm,
                CASE WHEN b.ExpiryDate IS NOT NULL
                      AND b.ExpiryDate <= EOMONTH(GETDATE())
                     THEN 1 ELSE 0 END AS ex
            FROM sync.Products p
            INNER JOIN (
                -- Collapse ProductTrans to one row per product (it carries one row
                -- per statistics month); joining raw fans batches across months.
                SELECT tenant_id, store_id, ProductCode,
                       MAX(LastBillDate) AS LastBillDate,
                       MAX(LastGrnDate)  AS LastGrnDate
                FROM sync.ProductTrans
                WHERE tenant_id = ? AND store_id = ?
                GROUP BY tenant_id, store_id, ProductCode
            ) pt ON pt.tenant_id = p.tenant_id AND pt.store_id = p.store_id
                AND pt.ProductCode = p.ProductCode
            INNER JOIN sync.Batches b
                ON b.tenant_id = p.tenant_id AND b.store_id = p.store_id
               AND b.ProductCode = p.ProductCode
            WHERE p.tenant_id = ? AND p.store_id = ?
              AND p.isActive = 1
              AND ISNULL(b.Stock, 0) > 0
        ) v
    """
    params = (int(sales_age), int(grn_age), tenant_id, store_id, tenant_id, store_id)
    _, rows = _run(sql, params)
    return rows[0] if rows else {}


# ---------------------------------------------------------------------------
# 8. EYRUS — 7-day sales of one supplier's range (RG LIFESCIENCES).
#    The product list comes from the warehouse (NMW): its products whose
#    supplier is RG, found by GSTIN (supplier codes are store-local -- NMG's
#    1388 is a different supplier). rg_sales.py maps that list to each store's
#    own codes (supplier_purchase_analysis.matching) and reads the store's
#    daily sales, stock and batch expiry through the readers below.
# ---------------------------------------------------------------------------

def supplier_codes(tenant_id, store_id, gstin, name_like):
    """Supplier codes in one store matching the GSTIN, or failing that the name."""
    sql = """
        SELECT RTRIM(CAST(suppliercode AS VARCHAR(50))) AS code,
               CASE WHEN ? <> '' AND REPLACE(UPPER(ISNULL(GSTNumber, '')), ' ', '') = ? THEN 0 ELSE 1 END AS rank_
        FROM sync.Suppliers
        WHERE tenant_id = ? AND store_id = ?
          AND ((? <> '' AND REPLACE(UPPER(ISNULL(GSTNumber, '')), ' ', '') = ?)
               OR (? <> '' AND suppliername LIKE ?))
    """
    g, n = (gstin or "").replace(" ", "").upper(), (name_like or "").strip()
    _, rows = _run(sql, (g, g, tenant_id, store_id, g, g, n, n))
    by_gst = [r["code"] for r in rows if r["rank_"] == 0]
    return by_gst or [r["code"] for r in rows]


def supplier_products(tenant_id, store_id, codes):
    """Active products of these suppliers in one store: the product master's
    supplier, plus anything billed by them (purchase invoices)."""
    if not codes:
        return []
    ph = ",".join("?" * len(codes))
    sql = f"""
        SELECT p.ProductCode, RTRIM(p.ProductName) AS ProductName, ISNULL(p.TotalStock, 0) AS Stock
        FROM sync.Products p
        WHERE p.tenant_id = ? AND p.store_id = ? AND ISNULL(p.isActive, 1) = 1
          AND (RTRIM(p.SupplierCode) IN ({ph})
               OR p.ProductCode IN (SELECT t.ProductCode FROM sync.PurchaseTrans t
                                     WHERE t.tenant_id = ? AND t.store_id = ? AND t.InvoiceSeries = 'IV'
                                       AND RTRIM(t.SupplierCode) IN ({ph})))
        ORDER BY p.ProductName
    """
    _, rows = _run(sql, (tenant_id, store_id, *codes, tenant_id, store_id, *codes))
    return rows


def sheet_facts(tenant_id, store_id, codes, from_date, to_date, short_expiry_before):
    """One store's facts for these codes: ({(code, date): qty} valid sale qty
    per day, {code: stock}, {code: {expired_qty, short_qty, short_first}}) --
    short = batch stock expiring from today up to short_expiry_before."""
    codes = sorted({int(c) for c in codes})
    if not codes:
        return {}, {}, {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.fast_executemany = True
        cur.execute("CREATE TABLE #ec (ProductCode INT PRIMARY KEY)")
        cur.executemany("INSERT INTO #ec VALUES (?)", [(c,) for c in codes])
        cur.execute(
            """SELECT s.ProductCode, CAST(s.TransactionDate AS DATE), SUM(s.Quantity)
                 FROM #ec JOIN sync.ProductSaleInformation s
                   ON s.tenant_id = ? AND s.store_id = ? AND s.ProductCode = #ec.ProductCode
                WHERE s.TransactionDate >= ? AND s.TransactionDate < DATEADD(DAY, 1, CAST(? AS DATE))
                  AND s.TransactionValidity = 0
                GROUP BY s.ProductCode, CAST(s.TransactionDate AS DATE)""",
            tenant_id, store_id, from_date, to_date)
        sales = {(int(c), d): float(q or 0) for c, d, q in cur.fetchall()}
        cur.execute(
            """SELECT p.ProductCode, ISNULL(p.TotalStock, 0)
                 FROM #ec JOIN sync.Products p
                   ON p.tenant_id = ? AND p.store_id = ? AND p.ProductCode = #ec.ProductCode""",
            tenant_id, store_id)
        stock = {int(c): float(q or 0) for c, q in cur.fetchall()}
        cur.execute(
            """SELECT b.ProductCode,
                      SUM(CASE WHEN b.ExpiryDate < CAST(GETDATE() AS DATE) THEN b.Stock ELSE 0 END),
                      SUM(CASE WHEN b.ExpiryDate >= CAST(GETDATE() AS DATE) AND b.ExpiryDate < ? THEN b.Stock ELSE 0 END),
                      MIN(CASE WHEN b.ExpiryDate >= CAST(GETDATE() AS DATE) AND b.ExpiryDate < ? THEN b.ExpiryDate END)
                 FROM #ec JOIN sync.Batches b
                   ON b.tenant_id = ? AND b.store_id = ? AND b.ProductCode = #ec.ProductCode
                WHERE b.Stock > 0 AND b.ExpiryDate IS NOT NULL
                GROUP BY b.ProductCode""",
            short_expiry_before, short_expiry_before, tenant_id, store_id)
        expiry = {int(c): {"expired_qty": float(e or 0), "short_qty": float(q or 0), "short_first": f}
                  for c, e, q, f in cur.fetchall()}
        return sales, stock, expiry
    finally:
        conn.close()


def sales_lines(tenant_id, store_id, codes, from_date, to_date):
    """One store's valid sales of these codes from from_date to to_date
    (both inclusive): ({(code, date): (qty, value, cost)}, {date: bills}) -- bills
    = distinct bill numbers with at least one of the codes on them."""
    codes = sorted({int(c) for c in codes})
    if not codes:
        return {}, {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.fast_executemany = True
        cur.execute("CREATE TABLE #rs (ProductCode INT PRIMARY KEY)")
        cur.executemany("INSERT INTO #rs VALUES (?)", [(c,) for c in codes])
        cur.execute(
            """SELECT s.ProductCode, CAST(s.TransactionDate AS DATE) AS d,
                      SUM(s.Quantity), SUM(ISNULL(s.Transactionamount, 0)), SUM(ISNULL(s.CostOfSales, 0))
                 FROM #rs JOIN sync.ProductSaleInformation s
                   ON s.tenant_id = ? AND s.store_id = ? AND s.ProductCode = #rs.ProductCode
                WHERE s.TransactionDate >= ? AND s.TransactionDate < DATEADD(DAY, 1, CAST(? AS DATE))
                  AND s.TransactionValidity = 0
                GROUP BY s.ProductCode, CAST(s.TransactionDate AS DATE)""",
            tenant_id, store_id, from_date, to_date)
        lines = {(int(c), d): (float(q or 0), float(v or 0), float(k or 0)) for c, d, q, v, k in cur.fetchall()}
        cur.execute(
            """SELECT CAST(s.TransactionDate AS DATE), COUNT(DISTINCT s.BillNumber)
                 FROM #rs JOIN sync.ProductSaleInformation s
                   ON s.tenant_id = ? AND s.store_id = ? AND s.ProductCode = #rs.ProductCode
                WHERE s.TransactionDate >= ? AND s.TransactionDate < DATEADD(DAY, 1, CAST(? AS DATE))
                  AND s.TransactionValidity = 0 AND s.Quantity > 0
                GROUP BY CAST(s.TransactionDate AS DATE)""",
            tenant_id, store_id, from_date, to_date)
        bills = {d: int(n or 0) for d, n in cur.fetchall()}
        return lines, bills
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Expiry — Supplier expiry returns (Given / Received / Pending).
#
# Source is the supplier acknowledgement flow synced from Shopaid:
#   sync.SupplierAckHeader     — one row per acknowledgement (Ackno)
#       Quantity      = expiry qty GIVEN/issued to the supplier
#       AcceptedQty   = qty RECEIVED/accepted (credit given)
#       TotalAmount   = value given ; AdjustedValue = value credited back
#       Balance       = value acknowledged but not yet credited (pending)
#   sync.SupplierPendingProducts — items given but NOT yet acknowledged
#       (the legacy "Supplier Pending Issue Report" — not-claimed items)
# ---------------------------------------------------------------------------

def expiry_pending_supplier(tenant_id, store_id, from_date=None, to_date=None,
                            supplier_code=None):
    """Supplier-wise expiry Given / Received / Pending, with value columns."""
    where = ["h.tenant_id = ?", "h.store_id = ?"]
    params = [tenant_id, store_id]
    if from_date and to_date:
        where.append("CAST(h.AckDate AS DATE) BETWEEN ? AND ?")
        params += [from_date, to_date]
    if supplier_code:
        where.append("h.SupplierCode = ?")
        params.append(supplier_code)
    sql = f"""
        SELECT
            RTRIM(COALESCE(s.suppliername, CAST(h.SupplierCode AS VARCHAR(50)))) AS SupplierName,
            COUNT(*)                                                       AS Acks,
            SUM(h.Quantity)                                                AS GivenQty,
            SUM(h.AcceptedQty)                                            AS ReceivedQty,
            SUM(h.Quantity - h.AcceptedQty - ISNULL(h.RejectedQty, 0))     AS PendingQty,
            SUM(h.TotalAmount)                                            AS GivenValue,
            SUM(h.AdjustedValue)                                          AS ReceivedValue,
            SUM(h.Balance)                                                AS BalanceValue
        FROM sync.SupplierAckHeader h
        LEFT JOIN sync.Suppliers s
            ON s.tenant_id = h.tenant_id AND s.store_id = h.store_id
           AND s.suppliercode = h.SupplierCode
        WHERE {' AND '.join(where)}
        GROUP BY RTRIM(COALESCE(s.suppliername, CAST(h.SupplierCode AS VARCHAR(50))))
        ORDER BY GivenValue DESC
    """
    return _run(sql, tuple(params))


def expiry_not_claimed(tenant_id, store_id, from_date=None, to_date=None,
                       supplier_code=None):
    """Product-wise items given to the supplier but not yet claimed/received."""
    where = ["p.tenant_id = ?", "p.store_id = ?"]
    params = [tenant_id, store_id]
    if from_date and to_date:
        where.append("CAST(p.AckDate AS DATE) BETWEEN ? AND ?")
        params += [from_date, to_date]
    if supplier_code:
        where.append("p.SupplierCode = ?")
        params.append(supplier_code)
    sql = f"""
        SELECT
            RTRIM(COALESCE(s.suppliername, CAST(p.SupplierCode AS VARCHAR(50)))) AS SupplierName,
            CAST(p.ProductCode AS VARCHAR(50))                           AS ProductCode,
            pr.ProductName,
            p.BatchDescription                                           AS Batch,
            p.ExpiryDate,
            p.AckNumber,
            p.AckDate,
            p.Quantity                                                   AS Qty,
            p.FreeQty                                                    AS Free,
            p.Rate,
            p.MRP,
            p.TotalAmount                                                AS Value,
            DATEDIFF(DAY, p.AckDate, GETDATE())                          AS DaysPending,
            p.Remarks
        FROM sync.SupplierPendingProducts p
        LEFT JOIN sync.Suppliers s
            ON s.tenant_id = p.tenant_id AND s.store_id = p.store_id
           AND s.suppliercode = p.SupplierCode
        LEFT JOIN sync.Products pr
            ON pr.tenant_id = p.tenant_id AND pr.store_id = p.store_id
           AND pr.ProductCode = p.ProductCode
        WHERE {' AND '.join(where)}
        ORDER BY p.AckDate, SupplierName
    """
    return _run(sql, tuple(params))


# ---------------------------------------------------------------------------
# Purchase Contribution  (legacy GenerateSupplierContributionReport)
#   Supplier-wise invoice value, discount and share of total purchases.
# ---------------------------------------------------------------------------

def purchase_contribution(tenant_id, store_id, from_date, to_date):
    return exec_proc("rpt.usp_PurchaseContribution", (tenant_id, store_id, from_date, to_date))


# ---------------------------------------------------------------------------
# Supplier Overview  (key report: supplier-wise stock + sales + margin + aging)
#   Stock is attributed to the supplier on each in-stock batch, valued with
#   _BATCH_COST (the POS's own stock value at cost -- same basis as the Non
#   Moving totals). Sales are attributed through
#   the batch each sale line drew from. store_id=None means every store of the
#   tenant, grouped by supplier name.
# ---------------------------------------------------------------------------

# Value of one batch's stock at cost. Batches.Stock is in LOOSE units (tablets)
# while ItemCost / PurchasePrice are per PACK, so raw Stock x ItemCost overstated
# retail-store stock ~7x (warehouse stock is already in packs, so it looked
# right there). Same validated rule as nonmoving_analysis.repository: the POS's
# own GrsStkValueatCost, else Stock x cost / SaleUnit (PTR when no ItemCost).
_BATCH_COST = ("COALESCE(b.GrsStkValueatCost, "
               "b.Stock * COALESCE(NULLIF(b.ItemCost, 0), b.PurchasePrice) / NULLIF(b.SaleUnit, 0), 0)")


# Batch stock at MRP (Stock is in loose units, MRP per pack -- hence / SaleUnit).
_BATCH_MRP = "ISNULL(b.Stock * b.MRP / NULLIF(b.SaleUnit, 0), 0)"


def supplier_overview(tenant_id, store_id, from_date, to_date, nm_days=90, expiry_days=90,
                      expiry_from=None, expiry_to=None):
    """...plus expiry returns to each supplier (sync.SupplierAckHeader/Detail)
    acknowledged between expiry_from and expiry_to (default: the sales period):
    value GIVEN at cost and at MRP (from the lines: Quantity is loose units,
    prices per pack -- the header TotalAmount is at the claim rate, usually
    MRP) and value RECEIVED = the share of each claim actually credited
    (AdjustedValue / TotalAmount, capped 0..1) applied to the same values.
    Cancelled acknowledgements (TransactionValidity = 1) are left out."""
    sc = " AND {a}.store_id = ? " if store_id else ""
    sf = lambda a: (sc.format(a=a), [store_id] if store_id else [])
    b_sql, b_p = sf("b")
    p_sql, p_p = sf("p")
    t_sql, t_p = sf("pt")
    s_sql, s_p = sf("ps")
    bb_sql, bb_p = sf("bx")
    o_sql, o_p = sf("st")
    e_sql, e_p = sf("h")
    expiry_from = expiry_from or from_date
    expiry_to = expiry_to or to_date

    sql = f"""
        WITH ptc AS (
            SELECT tenant_id, store_id, ProductCode,
                   MAX(LastBillDate) AS LastBillDate, MAX(LastGrnDate) AS LastGrnDate
            FROM sync.ProductTrans pt
            WHERE pt.tenant_id = ? {t_sql}
            GROUP BY tenant_id, store_id, ProductCode
        ),
        stock AS (
            SELECT
                COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)') AS Supplier,
                COUNT(DISTINCT b.ProductCode) AS Items,
                SUM({_BATCH_COST}) AS StockValue,
                SUM({_BATCH_MRP}) AS StockMrpValue,
                SUM(CASE WHEN (DATEDIFF(DAY, ptc.LastBillDate, GETDATE()) > ? OR ptc.LastBillDate IS NULL)
                          AND DATEDIFF(DAY, ptc.LastGrnDate, GETDATE()) >= 10
                         THEN {_BATCH_COST} ELSE 0 END) AS NonMovingValue,
                SUM(CASE WHEN b.ExpiryDate IS NOT NULL AND b.ExpiryDate < CAST(GETDATE() AS DATE)
                         THEN {_BATCH_COST} ELSE 0 END) AS ExpiredValue,
                SUM(CASE WHEN b.ExpiryDate IS NOT NULL AND b.ExpiryDate >= CAST(GETDATE() AS DATE)
                          AND b.ExpiryDate <= DATEADD(DAY, ?, CAST(GETDATE() AS DATE))
                         THEN {_BATCH_COST} ELSE 0 END) AS ExpiringValue
            FROM sync.Batches b
            INNER JOIN sync.Products p
                ON p.tenant_id = b.tenant_id AND p.store_id = b.store_id AND p.ProductCode = b.ProductCode
            LEFT JOIN ptc
                ON ptc.tenant_id = b.tenant_id AND ptc.store_id = b.store_id AND ptc.ProductCode = b.ProductCode
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = b.tenant_id AND sp.store_id = b.store_id AND sp.suppliercode = b.SupplierCode
            WHERE b.tenant_id = ? {b_sql}
              AND p.isActive = 1 AND ISNULL(b.Stock, 0) > 0
            GROUP BY COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)')
        ),
        bsup AS (
            SELECT bx.tenant_id, bx.store_id, bx.ProductCode, bx.BatchCode, MAX(bx.SupplierCode) AS SupplierCode
            FROM sync.Batches bx
            WHERE bx.tenant_id = ? {bb_sql}
            GROUP BY bx.tenant_id, bx.store_id, bx.ProductCode, bx.BatchCode
        ),
        sales AS (
            SELECT
                COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)') AS Supplier,
                SUM(ps.Transactionamount) AS Sales,
                SUM(ps.CostOfSales) AS SalesCost
            FROM sync.ProductSaleInformation ps
            LEFT JOIN bsup
                ON bsup.tenant_id = ps.tenant_id AND bsup.store_id = ps.store_id
               AND bsup.ProductCode = ps.Productcode AND bsup.BatchCode = ps.Batchcode
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = ps.tenant_id AND sp.store_id = ps.store_id AND sp.suppliercode = bsup.SupplierCode
            WHERE ps.tenant_id = ? {s_sql}
              AND CAST(ps.TransactionDate AS DATE) BETWEEN ? AND ?
              AND ps.seriesname NOT IN ('n', 'sa', 'er')
              AND ps.TransactionValidity = 0
            GROUP BY COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)')
        ),
        outs AS (
            -- Supplier outstanding = ClosingBalance on each supplier's latest SupplierTrans month
            SELECT COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)') AS Supplier,
                   SUM(x.Closingbalance) AS Outstanding,
                   SUM(x.NoOfPendingInvoices) AS PendingInvoices
            FROM (
                SELECT st.tenant_id, st.store_id, st.Suppliercode, st.Closingbalance, st.NoOfPendingInvoices,
                       ROW_NUMBER() OVER (PARTITION BY st.tenant_id, st.store_id, st.Suppliercode
                                          ORDER BY st.MonthOfStatistics DESC) AS rn
                FROM sync.SupplierTrans st
                WHERE st.tenant_id = ? {o_sql}
            ) x
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = x.tenant_id AND sp.store_id = x.store_id AND sp.suppliercode = x.Suppliercode
            WHERE x.rn = 1
            GROUP BY COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)')
        ),
        expr AS (
            SELECT COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)') AS Supplier,
                   SUM(x.GivenCost)                 AS ExpiryGivenCost,
                   SUM(x.GivenMrp)                  AS ExpiryGivenMrp,
                   SUM(x.GivenCost * x.CreditRatio) AS ExpiryReceivedCost,
                   SUM(x.GivenMrp * x.CreditRatio)  AS ExpiryReceivedMrp
            FROM (
                SELECT h.tenant_id, h.store_id, h.SupplierCode,
                       ISNULL(d.GivenCost, 0) AS GivenCost,
                       ISNULL(d.GivenMrp, 0)  AS GivenMrp,
                       CASE WHEN ISNULL(h.TotalAmount, 0) <= 0 OR ISNULL(h.AdjustedValue, 0) <= 0 THEN 0.0
                            WHEN h.AdjustedValue >= h.TotalAmount THEN 1.0
                            ELSE h.AdjustedValue / h.TotalAmount END AS CreditRatio
                FROM sync.SupplierAckHeader h
                OUTER APPLY (
                    SELECT SUM(dd.Quantity * COALESCE(NULLIF(dd.ItemCost, 0), dd.PurchasePrice) / NULLIF(dd.SaleUnit, 0)) AS GivenCost,
                           SUM(dd.Quantity * dd.Mrp / NULLIF(dd.SaleUnit, 0)) AS GivenMrp
                    FROM sync.SupplierAckDetail dd
                    WHERE dd.tenant_id = h.tenant_id AND dd.store_id = h.store_id
                      AND dd.AckNumber = h.AckNumber AND dd.SeriesTransId = h.SeriesTransId
                ) d
                WHERE h.tenant_id = ? {e_sql}
                  AND ISNULL(h.TransactionValidity, 0) = 0
                  AND CAST(h.AckDate AS DATE) BETWEEN ? AND ?
            ) x
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = x.tenant_id AND sp.store_id = x.store_id AND sp.suppliercode = x.SupplierCode
            GROUP BY COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), '(Unknown supplier)')
        ),
        names AS (
            SELECT Supplier FROM stock UNION SELECT Supplier FROM sales UNION SELECT Supplier FROM outs
            UNION SELECT Supplier FROM expr
        )
        SELECT
            n.Supplier                      AS Supplier,
            ISNULL(stock.Items, 0)          AS Items,
            ISNULL(stock.StockValue, 0)     AS StockValue,
            ISNULL(stock.StockMrpValue, 0)  AS StockMrpValue,
            ISNULL(sales.Sales, 0)          AS Sales,
            ISNULL(sales.SalesCost, 0)      AS SalesCost,
            ISNULL(stock.NonMovingValue, 0) AS NonMovingValue,
            ISNULL(stock.ExpiringValue, 0)  AS ExpiringValue,
            ISNULL(stock.ExpiredValue, 0)   AS ExpiredValue,
            ISNULL(outs.Outstanding, 0)     AS Outstanding,
            ISNULL(outs.PendingInvoices, 0) AS PendingInvoices,
            ISNULL(expr.ExpiryGivenCost, 0)    AS ExpiryGivenCost,
            ISNULL(expr.ExpiryGivenMrp, 0)     AS ExpiryGivenMrp,
            ISNULL(expr.ExpiryReceivedCost, 0) AS ExpiryReceivedCost,
            ISNULL(expr.ExpiryReceivedMrp, 0)  AS ExpiryReceivedMrp
        FROM names n
        LEFT JOIN stock ON stock.Supplier = n.Supplier
        LEFT JOIN sales ON sales.Supplier = n.Supplier
        LEFT JOIN outs  ON outs.Supplier  = n.Supplier
        LEFT JOIN expr  ON expr.Supplier  = n.Supplier
    """
    params = ([tenant_id] + t_p + [int(nm_days), int(expiry_days), tenant_id] + b_p
              + [tenant_id] + bb_p + [tenant_id] + s_p + [from_date, to_date] + [tenant_id] + o_p
              + [tenant_id] + e_p + [expiry_from, expiry_to])
    return _run(sql, tuple(params))


# ---------------------------------------------------------------------------
# Supplier Stock & Sales  (supplier x store: stock value, sales, cost of sales)
#   Same attribution as Supplier Overview (stock by the supplier on each
#   in-stock batch at Stock x ItemCost; sales through the batch each sale line
#   drew from) but kept per store so the service can show whole / store-wise /
#   both. store_id=None reads every store of the tenant.
#   A batch with no SupplierCode (NMC books every warehouse transfer that way)
#   is resolved through its PurchaseTrans row: a normal purchase gives the
#   supplier code, a TI transfer goes to the warehouse's supplier found by GST
#   (warehouse_supplier_name) instead of "(Unknown supplier)".
# ---------------------------------------------------------------------------

def warehouse_supplier_name(tenant_id):
    """Name the stores use for the tenant warehouse as a supplier, found by GST:
    the GSTIN on the supplier each normal-purchase store maps to the warehouse
    (procurement.store_supplier_map), then the commonest supplier name carrying
    that GSTIN anywhere in the tenant (Nathan: 33AAMFN9491J1ZM -> "NATHAN
    MEDICALS C", the same row NMA/NMS/NMV/NMG purchases already land on).
    Falls back to the warehouse store's name, or None with no warehouse."""
    sql = """
        WITH wh AS (
            SELECT TOP 1 store_code, store_name FROM dbo.stores
            WHERE tenant_id = ? AND is_warehouse = 1
        ),
        gst AS (
            SELECT TOP 1 REPLACE(UPPER(sp.GSTNumber), ' ', '') AS Gst
            FROM procurement.store_supplier_map m
            INNER JOIN wh ON wh.store_code = m.source_store_code
            INNER JOIN sync.Suppliers sp
                ON sp.tenant_id = m.tenant_id AND sp.store_id = m.store_id
               AND sp.suppliercode = LTRIM(RTRIM(m.local_supplier_code))
            WHERE m.tenant_id = ? AND m.local_supplier_code NOT LIKE 'ST[_]%'
              AND LEN(REPLACE(sp.GSTNumber, ' ', '')) = 15
            GROUP BY REPLACE(UPPER(sp.GSTNumber), ' ', '')
            ORDER BY COUNT(*) DESC
        )
        SELECT (SELECT TOP 1 RTRIM(sp.suppliername)
                FROM sync.Suppliers sp
                INNER JOIN gst ON REPLACE(UPPER(sp.GSTNumber), ' ', '') = gst.Gst
                WHERE sp.tenant_id = ? AND NULLIF(RTRIM(sp.suppliername), '') IS NOT NULL
                GROUP BY RTRIM(sp.suppliername)
                ORDER BY COUNT(*) DESC) AS ByGst,
               (SELECT store_name FROM wh) AS StoreName
    """
    try:
        _, rows = _run(sql, (tenant_id, tenant_id, tenant_id))
    except Exception:
        return None
    r = rows[0] if rows else {}
    return r.get("ByGst") or r.get("StoreName")


def supplier_stock_sales(tenant_id, store_id, from_date, to_date):
    sc = " AND {a}.store_id = ? " if store_id else ""
    sf = lambda a: (sc.format(a=a), [store_id] if store_id else [])
    b_sql, b_p = sf("b")
    s_sql, s_p = sf("ps")
    bb_sql, bb_p = sf("bx")
    z_sql, z_p = sf("bz")
    name = ("COALESCE(NULLIF(RTRIM(sp.Suppliername), ''), "
            "CASE WHEN ptsrc.IsTransfer = 1 THEN wh.Name END, '(Unknown supplier)')")

    # How each code-less batch came in, built once (~2 s warm) into a temp
    # table: as a CTE it was evaluated for both stock and sales and doubled
    # the report's run time. Driven from the batches (= '' also matches
    # all-space codes) so the IX_Batches_Supplier_GrnDate seek keeps it small.
    # The table is created by an unparameterised batch: a parameterised one
    # runs through sp_executesql and its temp table dies with it.
    create = """
        CREATE TABLE #ptsrc (store_id UNIQUEIDENTIFIER, ProductCode INT, BatchCode INT,
                             IsTransfer INT, SupplierCode VARCHAR(15));
        CREATE CLUSTERED INDEX IX_ptsrc ON #ptsrc (store_id, ProductCode, BatchCode);
    """
    prep = f"""
        INSERT INTO #ptsrc (store_id, ProductCode, BatchCode, IsTransfer, SupplierCode)
        SELECT bz.store_id, bz.ProductCode, bz.BatchCode,
               MAX(CASE WHEN LTRIM(RTRIM(pt.InvoiceSeries)) = 'TI' THEN 1 ELSE 0 END) AS IsTransfer,
               MAX(CASE WHEN LTRIM(RTRIM(pt.InvoiceSeries)) <> 'TI'
                        THEN NULLIF(RTRIM(pt.SupplierCode), '') END) AS SupplierCode
        FROM sync.Batches bz
        INNER JOIN sync.PurchaseTrans pt
            ON pt.tenant_id = bz.tenant_id AND pt.store_id = bz.store_id
           AND pt.ProductCode = bz.ProductCode AND pt.BatchCode = bz.BatchCode
        WHERE bz.tenant_id = ? {z_sql} AND (bz.SupplierCode = '' OR bz.SupplierCode IS NULL)
        GROUP BY bz.store_id, bz.ProductCode, bz.BatchCode
    """

    sql = f"""
        WITH wh AS (SELECT CAST(? AS NVARCHAR(200)) AS Name),
        ptsrc AS (SELECT * FROM #ptsrc),
        stock AS (
            SELECT b.store_id, {name} AS Supplier,
                   COUNT(DISTINCT b.ProductCode) AS Items,
                   SUM({_BATCH_COST}) AS StockValue
            FROM sync.Batches b
            CROSS JOIN wh
            INNER JOIN sync.Products p
                ON p.tenant_id = b.tenant_id AND p.store_id = b.store_id AND p.ProductCode = b.ProductCode
            LEFT JOIN ptsrc
                ON NULLIF(RTRIM(b.SupplierCode), '') IS NULL
               AND ptsrc.store_id = b.store_id AND ptsrc.ProductCode = b.ProductCode AND ptsrc.BatchCode = b.BatchCode
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = b.tenant_id AND sp.store_id = b.store_id
               AND sp.suppliercode = COALESCE(NULLIF(RTRIM(b.SupplierCode), ''), ptsrc.SupplierCode)
            WHERE b.tenant_id = ? {b_sql}
              AND p.isActive = 1 AND ISNULL(b.Stock, 0) > 0
            GROUP BY b.store_id, {name}
        ),
        bsup AS (
            SELECT bx.tenant_id, bx.store_id, bx.ProductCode, bx.BatchCode, MAX(bx.SupplierCode) AS SupplierCode
            FROM sync.Batches bx
            WHERE bx.tenant_id = ? {bb_sql}
            GROUP BY bx.tenant_id, bx.store_id, bx.ProductCode, bx.BatchCode
        ),
        sales AS (
            SELECT ps.store_id, {name} AS Supplier,
                   SUM(ps.Transactionamount) AS Sales,
                   SUM(ps.CostOfSales) AS SalesCost
            FROM sync.ProductSaleInformation ps
            CROSS JOIN wh
            LEFT JOIN bsup
                ON bsup.tenant_id = ps.tenant_id AND bsup.store_id = ps.store_id
               AND bsup.ProductCode = ps.Productcode AND bsup.BatchCode = ps.Batchcode
            LEFT JOIN ptsrc
                ON NULLIF(RTRIM(bsup.SupplierCode), '') IS NULL
               AND ptsrc.store_id = ps.store_id AND ptsrc.ProductCode = ps.Productcode AND ptsrc.BatchCode = ps.Batchcode
            LEFT JOIN sync.Suppliers sp
                ON sp.tenant_id = ps.tenant_id AND sp.store_id = ps.store_id
               AND sp.suppliercode = COALESCE(NULLIF(RTRIM(bsup.SupplierCode), ''), ptsrc.SupplierCode)
            WHERE ps.tenant_id = ? {s_sql}
              AND CAST(ps.TransactionDate AS DATE) BETWEEN ? AND ?
              AND ps.seriesname NOT IN ('n', 'sa', 'er')
              AND ps.TransactionValidity = 0
            GROUP BY ps.store_id, {name}
        ),
        keys AS (
            SELECT store_id, Supplier FROM stock UNION SELECT store_id, Supplier FROM sales
        )
        SELECT CAST(k.store_id AS VARCHAR(50)) AS StoreId, k.Supplier AS Supplier,
               ISNULL(stock.Items, 0) AS Items, ISNULL(stock.StockValue, 0) AS StockValue,
               ISNULL(sales.Sales, 0) AS Sales, ISNULL(sales.SalesCost, 0) AS SalesCost
        FROM keys k
        LEFT JOIN stock ON stock.store_id = k.store_id AND stock.Supplier = k.Supplier
        LEFT JOIN sales ON sales.store_id = k.store_id AND sales.Supplier = k.Supplier
    """
    params = ([warehouse_supplier_name(tenant_id), tenant_id] + b_p
              + [tenant_id] + bb_p + [tenant_id] + s_p + [from_date, to_date])
    conn = get_connection()
    try:
        cursor = conn.cursor()
        cursor.execute(create)
        cursor.execute(prep, tuple([tenant_id] + z_p))
        cursor.execute(sql, tuple(params))
        columns = [d[0] for d in cursor.description]
        return columns, [dict(zip(columns, r)) for r in cursor.fetchall()]
    finally:
        conn.close()
