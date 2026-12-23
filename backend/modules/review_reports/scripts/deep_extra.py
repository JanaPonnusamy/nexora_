"""Nathan deep analysis - extra frames (read only): expiry returns (12 months), purchases incl. warehouse transfers
(90 days), month-end stock by product type (13 months). usage: python deep_extra.py OUT.pkl"""
import os, sys, pickle, time, datetime as dt
import _env  # noqa: E402  (backend .env + backend on sys.path)
import pandas as pd
from config.database import get_connection

T = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
conn = get_connection(); cur = conn.cursor()


def q(sql, *a):
    t = time.time()
    cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df


out = {}
# expiry / supplier returns booked as ER (stock out); cost per unit = item cost / sale unit
out["er"] = q("""SELECT s.store_code st, x.ProductCode pc, CAST(x.TransactionDate AS date) d, x.Expirydate exp,
                        -x.Quantity units, -x.Quantity * x.Itemcost / NULLIF(p.SaleUnit, 0) cost
                 FROM sync.ProductSaleInformation x JOIN dbo.stores s ON s.store_id = x.store_id
                 LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
                 WHERE x.tenant_id = ? AND s.is_active = 1 AND RTRIM(x.SeriesName) = 'ER' AND x.TransactionValidity = 0
                   AND x.TransactionDate > DATEADD(month, -12, GETDATE())""", T)
# every purchase line incl. warehouse transfers in (TI), 120 days
out["pur"] = q("""SELECT s.store_code st, x.ProductCode pc, CAST(x.grndate AS date) d, RTRIM(ISNULL(x.InvoiceSeries, 'IV')) ser,
                         LTRIM(RTRIM(x.SupplierCode)) sup, x.stockreceived qty, ISNULL(x.FreeQty, 0) free, x.itemcost cost
                  FROM sync.PurchaseTrans x JOIN dbo.stores s ON s.store_id = x.store_id
                  WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate > DATEADD(day, -120, GETDATE()) AND x.stockreceived > 0""", T)
# month-end stock at cost by product type (0 = non-pharma)
out["close"] = q("""SELECT s.store_code st, x.MonthOfStatistics m, CASE WHEN p.ProductType = 0 THEN 'Non-pharma' ELSE 'Pharma' END cat,
                           SUM(CASE WHEN x.StockInHand > 0 THEN x.StockInHand ELSE 0 END * p.ItemCost / NULLIF(p.SaleUnit, 0)) v,
                           SUM(x.SaleValue) sale, SUM(x.CostOfSales) cos
                    FROM sync.ProductTrans x JOIN dbo.stores s ON s.store_id = x.store_id
                    JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
                    WHERE x.tenant_id = ? AND s.is_active = 1 AND x.MonthOfStatistics >= DATEADD(month, -13, GETDATE())
                    GROUP BY s.store_code, x.MonthOfStatistics, CASE WHEN p.ProductType = 0 THEN 'Non-pharma' ELSE 'Pharma' END""", T)
# bills of 90 days with a customer code / a typed name (follow-up page of the deep analysis)
out["cust"] = q("""SELECT s.store_code st, COUNT(*) bills,
                          SUM(CASE WHEN NULLIF(LTRIM(RTRIM(x.CustomerCode)), '') IS NOT NULL AND LTRIM(RTRIM(x.CustomerCode)) <> '0' THEN 1 ELSE 0 END) with_code,
                          SUM(CASE WHEN NULLIF(LTRIM(RTRIM(x.CustomerName)), '') IS NOT NULL THEN 1 ELSE 0 END) with_name,
                          COUNT(DISTINCT x.CustomerCode) codes, COUNT(DISTINCT x.CustomerName) names
                   FROM sync.SaleInformation x JOIN dbo.stores s ON s.store_id = x.store_id
                   WHERE x.tenant_id = ? AND x.BillDate > DATEADD(day, -90, GETDATE())
                   GROUP BY s.store_code""", T)
conn.close()
for k in ("er", "pur"):
    out[k]["d"] = pd.to_datetime(out[k]["d"])
out["er"]["exp"] = pd.to_datetime(out["er"]["exp"], errors="coerce")
out["close"]["m"] = pd.to_datetime(out["close"]["m"])
pickle.dump(out, open(sys.argv[1], "wb"))
print("saved", flush=True)
