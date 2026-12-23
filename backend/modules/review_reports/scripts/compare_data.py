"""Monthly compare export, any tenant (read only). Sale, closing stock, GP and supplier pending per store and month come from the live
MediQ "Monthly Sales Analysis" code (modules.procurement.reports.ReportService), so the totals are the ones MediQ shows; the warehouse is kept
apart (internal) and the position (stock - supplier pending, store dues to the warehouse counted as paid) follows MediQ's Compare Months summary.
Item-month rows (non-moving, nil), expiry returns and bills are read for the retail stores only.

The two-month comparison itself ("cmp") is MediQ's Compare Months payload (ReportService.compare, see mediq_compare.py), Month A = --from,
Month B = --to unless --month-a / --month-b are given.

usage: python compare_data.py OUT.pkl [--tenant ID_OR_NAME] [--from YYYY-MM] [--to YYYY-MM] [--month-a YYYY-MM] [--month-b YYYY-MM] [--db-server HOST]
       default tenant Nathan Medicals, Apr 2025 to the last full month; --db-server 192.168.10.32 for SMS / SUCCESS.
       --compare-only adds / refreshes "cmp" in an existing OUT.pkl without re-reading the months."""
import os, sys, pickle, time, argparse
import datetime as dt

ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--tenant", default="A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D")
ap.add_argument("--from", dest="m_from", default="2025-04")
ap.add_argument("--to", dest="m_to", default=None)
ap.add_argument("--db-server", default=None)
ap.add_argument("--month-a", default=None)
ap.add_argument("--month-b", default=None)
ap.add_argument("--compare-only", action="store_true")
A = ap.parse_args()

import _env                                # backend .env + the backend's report code (MediQ's numbers) on sys.path
BACKEND = _env.BACKEND
if A.db_server:
    os.environ["DB_SERVER"] = A.db_server
sys.path.insert(0, BACKEND)
import pandas as pd
from config.database import get_connection
from modules.procurement.reports.report_service import ReportService
from modules.rate_analysis.repository import tenant_stores
import mediq_compare

today = dt.date.today()
last_full = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
M_FROM, M_TO = A.m_from, A.m_to or last_full
MA, MB = A.month_a or M_FROM, A.month_b or M_TO
D_FROM = f"{M_FROM}-01"
D_TO = (pd.Period(M_TO, "M") + 1).to_timestamp().date().isoformat()          # exclusive

conn = get_connection(); cur = conn.cursor()
tenant = A.tenant
if len(tenant) != 36:
    cur.execute("SELECT CONVERT(varchar(40), tenant_id), tenant_name FROM dbo.tenants WHERE tenant_name LIKE ?", f"%{tenant}%")
    hits = cur.fetchall()
    if len(hits) != 1:
        sys.exit(f"tenant '{tenant}': {len(hits)} matches {[h[1] for h in hits]}")
    tenant = hits[0][0]
cur.execute("SELECT tenant_name FROM dbo.tenants WHERE tenant_id = ?", tenant)
tname = (cur.fetchone() or ["?"])[0]


def q(sql, *a):
    t = time.time()
    cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df




def fetch_cmp():
    t0 = time.time()
    c = mediq_compare.fetch(ReportService(), tenant, MA, MB)
    v = mediq_compare.view(c)
    print(f"Compare Months {MA} vs {MB} ({time.time() - t0:.0f}s): sales {v['total']['SalesA']:,.0f} -> {v['total']['SalesB']:,.0f}, "
          f"stock {v['total']['StockA']:,.0f} -> {v['total']['StockB']:,.0f}, net {v['summary']['a']['net']:,.0f} -> {v['summary']['b']['net']:,.0f}", flush=True)
    return c


if A.compare_only:
    O = pickle.load(open(A.out, "rb"))
    O["cmp"] = fetch_cmp()
    pickle.dump(O, open(A.out, "wb"))
    sys.exit(f"saved {A.out}")

# ------------------------------------------------------------------ stores: retail network + internal warehouse (as MediQ splits them)
stores = tenant_stores(tenant, include_warehouse=True)
for s in stores:
    s["internal"] = bool(s["is_warehouse"]) or s["store_code"].strip().upper() in ReportService.WAREHOUSE_CODES
retail = [s for s in stores if not s["internal"]]
print(f"{tname}: {len(retail)} stores + {len(stores) - len(retail)} warehouse, {M_FROM} to {M_TO}")

# ------------------------------------------------------------------ MediQ monthly figures per store (same code path as the report)
svc = ReportService()
KEEP = ("Sales", "Purchase", "PurchaseReturn", "OpeningStock", "TransferInValue", "TransferOutValue", "Adjustment", "ClosingStock",
        "CostOfSales", "GP", "GPPercent", "GPSales", "TOInSales", "PendingAmount", "PendingInvoices", "PendingNMW")
rows = []
for s in stores:
    t0 = time.time()
    for r in svc.build_store_monthly_report(tenant, s["store_id"], M_FROM, M_TO, "NEXORA"):
        m = pd.Timestamp(r["MonthOfStatistics"]).to_period("M").to_timestamp()
        rows.append({"st": s["store_code"], "store": s["store_name"], "internal": s["internal"], "m": m, **{k: float(r.get(k) or 0) for k in KEEP}})
    print(f"  {s['store_code']}: {time.time() - t0:.1f}s", flush=True)
mon = pd.DataFrame(rows)

# ------------------------------------------------------------------ item-month rows (non-moving, nil), expiry returns, bills: retail stores only
ids = [s["store_id"] for s in retail]
IN = ",".join("?" * len(ids))
J = "JOIN dbo.stores s ON s.store_id = x.store_id"
pt = q(f"""SELECT s.store_code st, x.ProductCode pc, CAST(x.MonthOfStatistics AS date) m, ISNULL(p.ProductType, 1) ptype,
                  x.SaleQuantity sq, x.StockInHand stock, x.StockValueAtCostPrice sv, x.SaleValue sale, x.CostOfSales cos,
                  x.PurchaseValue pur, x.TransferInValue tin, x.TransferOutValue tout, x.PurchaseReturnValue prv, x.SaleTransactionCount tx
           FROM sync.ProductTrans x {J}
           LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
           WHERE x.tenant_id = ? AND x.store_id IN ({IN}) AND x.MonthOfStatistics >= ? AND x.MonthOfStatistics < ?""", tenant, *ids, D_FROM, D_TO)
er = q(f"""SELECT s.store_code st, DATEFROMPARTS(YEAR(x.TransactionDate), MONTH(x.TransactionDate), 1) m,
                  SUM(-x.Quantity * x.Itemcost / NULLIF(p.SaleUnit, 0)) er
           FROM sync.ProductSaleInformation x {J}
           LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
           WHERE x.tenant_id = ? AND x.store_id IN ({IN}) AND RTRIM(x.SeriesName) = 'ER' AND x.TransactionValidity = 0
             AND x.TransactionDate >= ? AND x.TransactionDate < ?
           GROUP BY s.store_code, DATEFROMPARTS(YEAR(x.TransactionDate), MONTH(x.TransactionDate), 1)""", tenant, *ids, D_FROM, D_TO)
bills = q(f"""SELECT s.store_code st, DATEFROMPARTS(YEAR(x.BillDate), MONTH(x.BillDate), 1) m, COUNT(DISTINCT CONCAT(RTRIM(x.SeriesName), '|', x.BNumber)) bills
              FROM sync.SaleInformation x {J}
              WHERE x.tenant_id = ? AND x.store_id IN ({IN}) AND x.BillDate >= ? AND x.BillDate < ?
                AND RTRIM(x.SeriesName) NOT IN ('SA', 'ER', 'SEA', 'R', 'N', 'PR')
              GROUP BY s.store_code, DATEFROMPARTS(YEAR(x.BillDate), MONTH(x.BillDate), 1)""", tenant, *ids, D_FROM, D_TO)
conn.close()
for df in (pt, er, bills):
    df["m"] = pd.to_datetime(df["m"])


# ------------------------------------------------------------------ MediQ position (Compare Months summary) for any two months
def position(m):
    m = pd.Timestamp(m)
    x = mon[mon.m == m]
    st_, wh = x[~x.internal], x[x.internal]
    owed = st_.PendingNMW.sum()
    stock = st_.ClosingStock.sum() + wh.ClosingStock.sum()
    pend = st_.PendingAmount.sum() - owed + wh.PendingAmount.sum()
    return dict(sales=st_.Sales.sum(), stock_stores=st_.ClosingStock.sum(), stock_wh=wh.ClosingStock.sum(), stock=stock,
                pend_stores=st_.PendingAmount.sum() - owed, pend_wh=wh.PendingAmount.sum(), pending=pend, net=stock - pend)


first, last = mon.m.min(), mon.m.max()
for m in (first, last):
    p_ = position(m)
    print(f"{m:%b %y}: " + ", ".join(f"{k} {v:,.0f}" for k, v in p_.items()))
pickle.dump({"tenant": tenant, "tenant_name": tname, "stores": stores, "from": M_FROM, "to": M_TO, "mon": mon, "pt": pt, "er": er, "bills": bills,
             "cmp": fetch_cmp()},
            open(A.out, "wb"))
print("saved", A.out)
