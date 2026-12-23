"""Nathan - data for the supplier contribution report and the buying findings (read only, head-office copy + OrderNMC):
Nov 2026 sale / cost by the supplier of the batch sold, stock and Nov purchases by supplier, supplier GST numbers, and the order lines
of 120 days (what each store ordered, from whom). usage: python findings_data.py OUT.pkl"""
import os, sys, pickle, time
import _env  # noqa: E402  (backend .env + backend on sys.path)
import pandas as pd
from config.database import get_connection

T = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
from params import M_FROM, M_TO
conn = get_connection(); cur = conn.cursor()


def q(sql, *a):
    t = time.time()
    cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df


J = "JOIN dbo.stores s ON s.store_id = x.store_id"
out = {}
# sale of Nov by the supplier of the batch sold (sale returns count against it; expiry / stock adjustments / purchase returns left out)
out["sale"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(ISNULL(b.SupplierCode, ''))) sup, SUM(x.Transactionamount) v, SUM(x.CostOfSales) c, COUNT(*) lines
                    FROM sync.ProductSaleInformation x {J}
                    LEFT JOIN sync.Batches b ON b.store_id = x.store_id AND b.BatchCode = x.Batchcode AND b.ProductCode = x.ProductCode
                    WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionDate >= ? AND x.TransactionDate < ? AND x.TransactionValidity = 0
                      AND RTRIM(x.SeriesName) NOT IN ('ER', 'SA', 'SEA', 'PR')
                    GROUP BY s.store_code, LTRIM(RTRIM(ISNULL(b.SupplierCode, '')))""", T, M_FROM, M_TO)
out["stock"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(ISNULL(x.SupplierCode, ''))) sup, SUM(x.Stock * x.ItemCost / NULLIF(x.SaleUnit, 0)) v, COUNT(*) batches
                     FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.Stock > 0
                     GROUP BY s.store_code, LTRIM(RTRIM(ISNULL(x.SupplierCode, '')))""", T)
out["pur"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(x.SupplierCode)) sup, SUM(x.stockreceived * x.itemcost) v
                   FROM sync.PurchaseTrans x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate >= ? AND x.grndate < ? AND x.stockreceived > 0
                   GROUP BY s.store_code, LTRIM(RTRIM(x.SupplierCode))""", T, M_FROM, M_TO)
out["sup"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(x.suppliercode)) sup, MAX(LTRIM(RTRIM(x.suppliername))) sname,
                          MAX(UPPER(REPLACE(LTRIM(RTRIM(ISNULL(x.GSTNumber, ''))), ' ', ''))) gst
                   FROM sync.Suppliers x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, LTRIM(RTRIM(x.suppliercode))""", T)
# order lines of 120 days: what each store ordered and to whom (OrderNMC backup; StoreCode 5 NMW, 6 NMS, 7 NMC, 8 NMG, 9 NMA, 10 NMV)
out["ord"] = q("""SELECT CAST(StoreCode AS int) sc, CAST(ProductCode AS bigint) pc, CONVERT(date, LEFT(CAST(CAST(OrderId AS bigint) AS varchar(20)), 8), 112) d,
                         LTRIM(RTRIM(ISNULL(OrSupplier, ''))) osname, SUM(OrderQty) oq
                  FROM OrderNMC.dbo.OrderManagementBackup
                  WHERE OrderId >= CAST(CONVERT(char(8), DATEADD(day, -120, GETDATE()), 112) + '000000' AS bigint) AND OrderQty > 0
                  GROUP BY StoreCode, ProductCode, CONVERT(date, LEFT(CAST(CAST(OrderId AS bigint) AS varchar(20)), 8), 112), LTRIM(RTRIM(ISNULL(OrSupplier, '')))""")
conn.close()
out["ord"]["st"] = out["ord"].sc.map({5: "NMW", 6: "NMS", 7: "NMC", 8: "NMG", 9: "NMA", 10: "NMV"})
pickle.dump(out, open(sys.argv[1], "wb"))
print("saved")
