"""NMA / NMV review (owner 23-12) - extra data, read only (head-office copy): every sale bill of the focus stores since the start of the
month 3 months back, with its time, salesman, billing user, items, value, discount, customer code and cancellation, and each bill's
net value and cost from its lines (margin per salesman); the salesman names.
usage: python pm_focus_data.py OUT.pkl [STORES]   (STORES default NMA,NMV)"""
import os, sys, pickle, time
import _env  # noqa: E402  (backend .env + backend on sys.path)
import pandas as pd
from config.database import get_connection
import params

T = params.TENANT
STORES = (sys.argv[2] if len(sys.argv) > 2 else "NMA,NMV").split(",")
D_FROM = (params.MONTH - 2).start_time.date().isoformat()          # 3 full months + this month to date
D_TO = (params.TODAY + pd.Timedelta(days=1)).date().isoformat()
conn = get_connection(); cur = conn.cursor()


def q(sql, *a):
    t = time.time()
    cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df


J = "JOIN dbo.stores s ON s.store_id = x.store_id"
IN = ",".join("?" * len(STORES))
out = {"stores": STORES, "from": D_FROM, "to": D_TO}
# one row per sale bill (series C counter, M / W / X other sale series); returns (R) and adjustments left out
out["bills"] = q(f"""SELECT s.store_code st, CAST(x.BillDate AS date) d, x.Billtime t, RTRIM(x.SeriesName) ser, x.BNumber bn,
                            LTRIM(RTRIM(CAST(x.DeliverySalesRep AS varchar(20)))) rep, LTRIM(RTRIM(ISNULL(x.Username, ''))) usr,
                            MAX(x.Totalitems) items, MAX(x.BillAmount) amt, MAX(ISNULL(x.Discountamount, 0)) disc,
                            MAX(CASE WHEN NULLIF(LTRIM(RTRIM(x.CustomerCode)), '') IS NOT NULL AND LTRIM(RTRIM(x.CustomerCode)) <> '0' THEN 1 ELSE 0 END) cust,
                            MAX(CASE WHEN x.Cancelleddate IS NOT NULL OR ISNULL(x.Transactionvalidity, 0) <> 0 THEN 1 ELSE 0 END) cancelled,
                            MAX(LTRIM(RTRIM(ISNULL(x.Usercancelled, '')))) ucancel
                     FROM sync.SaleInformation x {J}
                     WHERE x.tenant_id = ? AND s.store_code IN ({IN}) AND x.BillDate >= ? AND x.BillDate < ?
                       AND RTRIM(x.SeriesName) IN ('C', 'M', 'W', 'X')
                     GROUP BY s.store_code, CAST(x.BillDate AS date), x.Billtime, RTRIM(x.SeriesName), x.BNumber, x.DeliverySalesRep, x.Username""",
                 T, *STORES, D_FROM, D_TO)
# each bill's net value and cost of sales from its lines (valid lines only)
out["lines"] = q(f"""SELECT s.store_code st, RTRIM(x.SeriesName) ser, x.Bnumber bn, CAST(x.TransactionDate AS date) d,
                            SUM(x.Transactionamount) net, SUM(x.CostOfSales) cos, COUNT(*) n
                     FROM sync.ProductSaleInformation x {J}
                     WHERE x.tenant_id = ? AND s.store_code IN ({IN}) AND x.TransactionDate >= ? AND x.TransactionDate < ?
                       AND RTRIM(x.SeriesName) IN ('C', 'M', 'W', 'X') AND ISNULL(x.TransactionValidity, 0) = 0
                     GROUP BY s.store_code, RTRIM(x.SeriesName), x.Bnumber, CAST(x.TransactionDate AS date)""", T, *STORES, D_FROM, D_TO)
out["returns"] = q(f"""SELECT s.store_code st, CAST(x.BillDate AS date) d, LTRIM(RTRIM(CAST(x.DeliverySalesRep AS varchar(20)))) rep,
                              COUNT(DISTINCT x.BNumber) n, -SUM(x.BillAmount) amt
                       FROM sync.SaleInformation x {J}
                       WHERE x.tenant_id = ? AND s.store_code IN ({IN}) AND x.BillDate >= ? AND x.BillDate < ? AND RTRIM(x.SeriesName) = 'R'
                       GROUP BY s.store_code, CAST(x.BillDate AS date), x.DeliverySalesRep""", T, *STORES, D_FROM, D_TO)
out["reps"] = q(f"""SELECT s.store_code st, LTRIM(RTRIM(CAST(x.Salesmancode AS varchar(20)))) rep, MAX(LTRIM(RTRIM(x.Salesmanname))) rname
                    FROM sync.SalesRep x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, x.Salesmancode""", T)
conn.close()
for k in ("bills", "lines", "returns"):
    out[k]["d"] = pd.to_datetime(out[k]["d"])
out["bills"]["t"] = pd.to_datetime(out["bills"]["t"])
pickle.dump(out, open(sys.argv[1], "wb"))
print("saved", sys.argv[1], flush=True)
