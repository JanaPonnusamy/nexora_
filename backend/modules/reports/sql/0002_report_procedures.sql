/* Reports module - stored procedures (schema rpt) in NEXORA_PLATFORM, one copy per HO.
   Source: sync.* tables scoped by tenant_id + store_id. Adapted from the Shopaid
   report SPs (Dsp_RetailDailySalesReportTermAbs, dsp_DoctorWiseSalesAbs,
   Dsp_UserWiseSalesAbs, Dsp_AbcAnalysisReport*, dsp_StockoutReport*,
   dsp_DateWisePurchaseRegister, dsp_supplierwisepurchaseregisterabs).
   SQL Server 2014: no CREATE OR ALTER -> drop + create. Series n/sa/er are
   non-sales series and are excluded, as in the existing reports. */
IF SCHEMA_ID(N'rpt') IS NULL EXEC(N'CREATE SCHEMA rpt');
GO

IF OBJECT_ID(N'rpt.usp_DailySalesSummary', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_DailySalesSummary;
GO
CREATE PROCEDURE rpt.usp_DailySalesSummary @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date
AS
BEGIN
    SET NOCOUNT ON;
    SELECT CONVERT(varchar(10), CONVERT(date, BillDate), 105) AS ReportDate,
           SUM(CASE WHEN Transactionvalidity = 0 AND BillAmount > 0 THEN 1 ELSE 0 END)  AS Bills,
           SUM(CASE WHEN Transactionvalidity = 0 AND BillAmount > 0 THEN BillAmount ELSE 0 END) AS Sales,
           SUM(CASE WHEN Transactionvalidity = 0 AND BillAmount < 0 THEN BillAmount ELSE 0 END) AS Returns,
           SUM(CASE WHEN Transactionvalidity = 0 THEN ISNULL(Discountamount,0) ELSE 0 END) AS Discount,
           SUM(CASE WHEN Transactionvalidity = 0 THEN ISNULL(Splitcashamt,0) ELSE 0 END)   AS Cash,
           SUM(CASE WHEN Transactionvalidity = 0 THEN ISNULL(Splitcardamt,0) ELSE 0 END)   AS Card,
           SUM(CASE WHEN Transactionvalidity = 0 THEN ISNULL(Splitcreditamt,0) ELSE 0 END) AS Credit,
           SUM(CASE WHEN Transactionvalidity = 1 THEN 1 ELSE 0 END)                        AS CancelledBills,
           SUM(CASE WHEN Transactionvalidity = 1 THEN ABS(BillAmount) ELSE 0 END)          AS CancelledAmount,
           SUM(CASE WHEN Transactionvalidity = 0 THEN BillAmount ELSE 0 END)               AS NetSales
    FROM sync.SaleInformation
    WHERE tenant_id = @tenant_id AND store_id = @store_id
      AND CAST(BillDate AS date) BETWEEN @from AND @to
      AND RTRIM(SeriesName) NOT IN ('n','sa','er')
    GROUP BY CONVERT(date, BillDate)
    ORDER BY CONVERT(date, BillDate);
END
GO

IF OBJECT_ID(N'rpt.usp_UserwiseSales', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_UserwiseSales;
GO
CREATE PROCEDURE rpt.usp_UserwiseSales @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date
AS
BEGIN
    SET NOCOUNT ON;
    SELECT ISNULL(NULLIF(RTRIM(Username), ''), '(none)') AS UserName,
           COUNT(DISTINCT Bnumber)                         AS Bills,
           CAST(SUM(Quantity) AS float)                    AS Qty,
           SUM(Transactionamount)                          AS Sales,
           SUM(Discountamount)                             AS Discount,
           SUM(CostOfSales)                                AS Cost,
           SUM(Transactionamount) - SUM(CostOfSales)       AS Profit,
           CASE WHEN SUM(Transactionamount) = 0 THEN 0
                ELSE ROUND((SUM(Transactionamount) - SUM(CostOfSales)) / SUM(Transactionamount) * 100, 2) END AS MarginPct
    FROM sync.ProductSaleInformation
    WHERE tenant_id = @tenant_id AND store_id = @store_id
      AND CAST(TransactionDate AS date) BETWEEN @from AND @to
      AND RTRIM(SeriesName) NOT IN ('n','sa','er') AND TransactionValidity = 0
    GROUP BY ISNULL(NULLIF(RTRIM(Username), ''), '(none)')
    ORDER BY SUM(Transactionamount) DESC;
END
GO

IF OBJECT_ID(N'rpt.usp_DoctorwiseSales', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_DoctorwiseSales;
GO
CREATE PROCEDURE rpt.usp_DoctorwiseSales @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date
AS
BEGIN
    SET NOCOUNT ON;
    SELECT RTRIM(Doctorname) AS Doctor, COUNT(*) AS Bills, SUM(BillAmount) AS Sales,
           SUM(ISNULL(Discountamount,0)) AS Discount, SUM(ISNULL(Totalitems,0)) AS Items
    FROM sync.SaleInformation
    WHERE tenant_id = @tenant_id AND store_id = @store_id
      AND CAST(BillDate AS date) BETWEEN @from AND @to
      AND Transactionvalidity = 0 AND RTRIM(SeriesName) NOT IN ('n','sa','er')
      AND NULLIF(RTRIM(Doctorname), '') IS NOT NULL
    GROUP BY RTRIM(Doctorname)
    ORDER BY SUM(BillAmount) DESC;
END
GO

IF OBJECT_ID(N'rpt.usp_AbcAnalysis', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_AbcAnalysis;
GO
/* Pareto by sales value. Class A = items making the first @a % of value,
   B = the next @b %, C = the rest (Shopaid ABCAnalyse_percentage, default 70/20). */
CREATE PROCEDURE rpt.usp_AbcAnalysis @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date,
                                     @a float = 70, @b float = 20
AS
BEGIN
    SET NOCOUNT ON;
    SELECT s.ProductCode, p.ProductName, s.Qty, s.Value INTO #t
    FROM (SELECT ProductCode, SUM(Quantity) AS Qty, SUM(Transactionamount + ISNULL(Taxamount,0)) AS Value
          FROM sync.ProductSaleInformation
          WHERE tenant_id = @tenant_id AND store_id = @store_id
            AND CAST(TransactionDate AS date) BETWEEN @from AND @to
            AND SeriesTransID = 1 AND TransactionValidity = 0
          GROUP BY ProductCode) s
    LEFT JOIN sync.Products p ON p.tenant_id = @tenant_id AND p.store_id = @store_id AND p.ProductCode = s.ProductCode;
    DECLARE @total float = (SELECT SUM(Value) FROM #t);
    SELECT ROW_NUMBER() OVER (ORDER BY x.Value DESC) AS Rank, x.ProductCode, x.ProductName, x.Qty, x.Value,
           ROUND(x.Value / NULLIF(@total, 0) * 100, 2) AS SharePct,
           ROUND(x.Cum / NULLIF(@total, 0) * 100, 2) AS CumulativePct,
           CASE WHEN (x.Cum - x.Value) / NULLIF(@total, 0) * 100 < @a THEN 'A'
                WHEN (x.Cum - x.Value) / NULLIF(@total, 0) * 100 < @a + @b THEN 'B' ELSE 'C' END AS Class
    FROM (SELECT t.*, SUM(t.Value) OVER (ORDER BY t.Value DESC, t.ProductCode ROWS UNBOUNDED PRECEDING) AS Cum FROM #t t) x
    ORDER BY x.Value DESC;
END
GO

IF OBJECT_ID(N'rpt.usp_StockOut', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_StockOut;
GO
/* Active products that sold in the last @days days but have no stock now. */
CREATE PROCEDURE rpt.usp_StockOut @tenant_id uniqueidentifier, @store_id uniqueidentifier, @days int = 90
AS
BEGIN
    SET NOCOUNT ON;
    SELECT p.ProductCode, p.ProductName, ISNULL(sp.suppliername, '') AS SupplierName, p.SubLocation,
           ISNULL(st.Stock, 0) AS Stock, sl.Qty AS SoldQty, sl.LastSale
    FROM sync.Products p
    JOIN (SELECT ProductCode, SUM(Quantity) AS Qty, MAX(TransactionDate) AS LastSale
          FROM sync.ProductSaleInformation
          WHERE tenant_id = @tenant_id AND store_id = @store_id AND SeriesTransID = 1 AND TransactionValidity = 0
            AND TransactionDate >= DATEADD(day, -@days, GETDATE())
          GROUP BY ProductCode HAVING SUM(Quantity) > 0) sl ON sl.ProductCode = p.ProductCode
    LEFT JOIN (SELECT ProductCode, SUM(Stock) AS Stock FROM sync.Batches
               WHERE tenant_id = @tenant_id AND store_id = @store_id GROUP BY ProductCode) st ON st.ProductCode = p.ProductCode
    LEFT JOIN sync.Suppliers sp ON sp.tenant_id = p.tenant_id AND sp.store_id = p.store_id AND sp.suppliercode = p.SupplierCode
    WHERE p.tenant_id = @tenant_id AND p.store_id = @store_id AND p.isActive = 1 AND ISNULL(st.Stock, 0) <= 0
    ORDER BY sl.Qty DESC;
END
GO

IF OBJECT_ID(N'rpt.usp_PurchaseRegister', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_PurchaseRegister;
GO
CREATE PROCEDURE rpt.usp_PurchaseRegister @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date
AS
BEGIN
    SET NOCOUNT ON;
    SELECT CONVERT(varchar(10), CONVERT(date, i.Grndate), 105) AS GrnDate,
           RTRIM(i.InvoiceSeries) + CAST(i.Grnnumber AS varchar(20)) AS GrnNo,
           s.suppliername AS Supplier, i.Invoicenumber AS InvoiceNo,
           CONVERT(varchar(10), CONVERT(date, i.Invoicedate), 105) AS InvoiceDate,
           i.Totalitems AS Items, i.Grossamount AS Gross,
           ISNULL(i.ProductDiscount,0) + ISNULL(i.Discountamount,0) AS Discount,
           i.Nettax AS Tax, i.Invoiceamount AS InvoiceAmount, i.TotMarginPercentage AS MarginPct
    FROM sync.IndentInformation i
    LEFT JOIN sync.Suppliers s ON s.tenant_id = i.tenant_id AND s.store_id = i.store_id AND s.suppliercode = i.Suppliercode
    WHERE i.tenant_id = @tenant_id AND i.store_id = @store_id AND ISNULL(i.TransactionValidity, 0) = 0
      AND CAST(i.Grndate AS date) BETWEEN @from AND @to AND i.SeriesTransID = 3
    ORDER BY i.Grndate, i.Grnnumber;
END
GO

IF OBJECT_ID(N'rpt.usp_PurchaseContribution', N'P') IS NOT NULL DROP PROCEDURE rpt.usp_PurchaseContribution;
GO
/* Same output columns as the original inline query so the existing
   "others under 1%" shaping in service.py keeps working. */
CREATE PROCEDURE rpt.usp_PurchaseContribution @tenant_id uniqueidentifier, @store_id uniqueidentifier, @from date, @to date
AS
BEGIN
    SET NOCOUNT ON;
    DECLARE @tot float = (SELECT SUM(Invoiceamount) FROM sync.IndentInformation
        WHERE tenant_id = @tenant_id AND store_id = @store_id AND ISNULL(TransactionValidity,0) = 0
          AND SeriesTransID = 3 AND CAST(Invoicedate AS date) BETWEEN @from AND @to);
    SELECT ROW_NUMBER() OVER (ORDER BY SUM(i.Invoiceamount) DESC) AS SerialNo, s.suppliername AS SuppName,
           COUNT(*) AS NoOfInv, SUM(i.Invoiceamount) AS InvAmt,
           SUM(ISNULL(i.ProductDiscount,0)) + SUM(ISNULL(i.Discountamount,0)) AS DiscAmt,
           CASE WHEN SUM(i.Grossamount) + SUM(ISNULL(i.ProductDiscount,0)) + SUM(ISNULL(i.Discountamount,0)) > 0
                THEN ROUND((SUM(ISNULL(i.ProductDiscount,0)) + SUM(ISNULL(i.Discountamount,0)))
                     / (SUM(i.Grossamount) + SUM(ISNULL(i.ProductDiscount,0)) + SUM(ISNULL(i.Discountamount,0))) * 100, 0) ELSE 0 END AS DiscPct,
           CASE WHEN @tot > 0 THEN ROUND(SUM(i.Invoiceamount) / @tot * 100, 0) ELSE 0 END AS SuppContribPct
    FROM sync.IndentInformation i
    JOIN sync.Suppliers s ON s.tenant_id = i.tenant_id AND s.store_id = i.store_id AND s.suppliercode = i.Suppliercode
    WHERE i.tenant_id = @tenant_id AND i.store_id = @store_id AND ISNULL(i.TransactionValidity,0) = 0
      AND i.SeriesTransID = 3 AND CAST(i.Invoicedate AS date) BETWEEN @from AND @to
    GROUP BY s.suppliername
    ORDER BY SUM(i.Invoiceamount) DESC;
END
GO
