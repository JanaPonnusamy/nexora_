"""Nathan NMA / NMV focus - data (read only, .73 head-office copy): every purchase line of 12 months with the stock in
hand before it (StockAtPurchase), supplier name and user, and the monthly sale quantity per store-item (15 months).
usage: python focus_data.py OUT.pkl"""
import os, sys, pickle, time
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
out["pl"] = q("""SELECT s.store_code st, x.ProductCode pc, CAST(x.grndate AS date) d, RTRIM(ISNULL(x.InvoiceSeries, 'IV')) ser,
                        CAST(x.Grnnumber AS varchar(30)) grn, LTRIM(RTRIM(x.SupplierCode)) sup, MAX(LTRIM(RTRIM(su.suppliername))) sname,
                        MAX(LTRIM(RTRIM(ISNULL(x.Username, '')))) usr, SUM(x.stockreceived) qty, SUM(ISNULL(x.FreeQty, 0)) free,
                        MAX(ISNULL(NULLIF(x.SaleUnit, 0), 1)) su, SUM(x.stockreceived * x.itemcost) v, MAX(x.mrp) mrp,
                        MIN(x.StockAtPurchase) sap
                 FROM sync.PurchaseTrans x JOIN dbo.stores s ON s.store_id = x.store_id
                 LEFT JOIN sync.Suppliers su ON su.store_id = x.store_id AND LTRIM(RTRIM(su.suppliercode)) = LTRIM(RTRIM(x.SupplierCode))
                 WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate > DATEADD(day, -365, GETDATE()) AND x.stockreceived > 0
                 GROUP BY s.store_code, x.ProductCode, CAST(x.grndate AS date), RTRIM(ISNULL(x.InvoiceSeries, 'IV')), CAST(x.Grnnumber AS varchar(30)),
                          LTRIM(RTRIM(x.SupplierCode))""", T)
out["ms"] = q("""SELECT s.store_code st, x.ProductCode pc, CAST(x.MonthOfStatistics AS date) m, SUM(x.SaleQuantity) sq
                 FROM sync.ProductTrans x JOIN dbo.stores s ON s.store_id = x.store_id
                 WHERE x.tenant_id = ? AND s.is_active = 1 AND x.MonthOfStatistics >= DATEADD(month, -15, GETDATE()) AND x.SaleQuantity > 0
                 GROUP BY s.store_code, x.ProductCode, CAST(x.MonthOfStatistics AS date)""", T)
conn.close()
out["pl"]["d"] = pd.to_datetime(out["pl"]["d"])
out["ms"]["m"] = pd.to_datetime(out["ms"]["m"])
pickle.dump(out, open(sys.argv[1], "wb"))
print("saved", flush=True)
