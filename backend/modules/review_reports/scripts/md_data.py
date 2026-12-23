"""Nathan MD pack - extra data (read only, head-office copy): salesman work in a month (bills, items, value per DeliverySalesRep) and
purchase entry delay per GRN (invoice date on the batches the GRN created -> GRN date, entry time). usage: python md_data.py OUT.pkl"""
import os, sys, pickle, time
import _env  # noqa: E402  (backend .env + backend on sys.path)
import pandas as pd
from config.database import get_connection

T = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
from params import M_FROM, M_TO
G_FROM = "2026-10-01"
conn = get_connection(); cur = conn.cursor()


def q(sql, *a):
    t = time.time()
    cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df


J = "JOIN dbo.stores s ON s.store_id = x.store_id"
out = {}
# one row per bill (de-duplicated), returns / adjustments left out
out["bills"] = q(f"""SELECT DISTINCT s.store_code st, CAST(x.BillDate AS date) d, RTRIM(x.SeriesName) ser, x.BNumber bn,
                            LTRIM(RTRIM(CAST(x.DeliverySalesRep AS varchar(20)))) rep, LTRIM(RTRIM(ISNULL(x.Username, ''))) usr,
                            x.Totalitems items, x.BillAmount amt
                     FROM sync.SaleInformation x {J}
                     WHERE x.tenant_id = ? AND s.is_active = 1 AND s.store_code <> 'NMW' AND x.BillDate >= ? AND x.BillDate < ?
                       AND RTRIM(x.SeriesName) NOT IN ('SA', 'ER', 'SEA', 'R', 'N', 'PR') AND ISNULL(x.Transactionvalidity, 0) = 0""", T, M_FROM, M_TO)
out["reps"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(CAST(x.Salesmancode AS varchar(20)))) rep, MAX(LTRIM(RTRIM(x.Salesmanname))) rname
                    FROM sync.SalesRep x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, x.Salesmancode""", T)
# purchase entries (supplier bills, not transfers) with their entry time
out["grn"] = q(f"""SELECT s.store_code st, CAST(x.Grnnumber AS varchar(30)) grn, CAST(MIN(x.grndate) AS date) grn_d, MAX(x.TransactionTime) entry_t,
                          MAX(LTRIM(RTRIM(x.SupplierCode))) sup, COUNT(*) lines, SUM(x.stockreceived * x.itemcost) v, MAX(LTRIM(RTRIM(ISNULL(x.Username, '')))) usr
                   FROM sync.PurchaseTrans x {J}
                   WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate >= ? AND RTRIM(ISNULL(x.InvoiceSeries, 'IV')) = 'IV' AND x.stockreceived > 0
                   GROUP BY s.store_code, CAST(x.Grnnumber AS varchar(30))""", T, G_FROM)
out["inv"] = q(f"""SELECT s.store_code st, CAST(x.GrnNumber AS varchar(30)) grn, CAST(MIN(x.InvoiceDate) AS date) inv_d, CAST(MAX(x.InvoiceDate) AS date) inv_d2,
                          MAX(LTRIM(RTRIM(ISNULL(x.InvoiceNumber, '')))) inv
                   FROM sync.Batches x {J}
                   WHERE x.tenant_id = ? AND s.is_active = 1 AND x.GrnDate >= ? GROUP BY s.store_code, CAST(x.GrnNumber AS varchar(30))""", T, G_FROM)
out["sup"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(x.suppliercode)) sup, MAX(LTRIM(RTRIM(x.suppliername))) sname
                   FROM sync.Suppliers x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, LTRIM(RTRIM(x.suppliercode))""", T)
conn.close()
pickle.dump(out, open(sys.argv[1], "wb"))
print("saved")
