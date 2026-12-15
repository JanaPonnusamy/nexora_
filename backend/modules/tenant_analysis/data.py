"""Read-only loader: one tenant's sync.* rows into pandas frames.

Every query is scoped by tenant_id and returns the store CODE as `st`, so the
engine never has to know store ids. Nothing here writes.
"""
from __future__ import annotations

import datetime as dt
import time

import pandas as pd

J = "JOIN dbo.stores s ON s.store_id = x.store_id"


def _df(cur, sql, *args):
    cur.execute(sql, *args)
    cols = [c[0] for c in cur.description]
    return pd.DataFrame.from_records(cur.fetchall(), columns=cols)


def tenant(cur, tenant_ref):
    """tenant_ref = tenant_id or tenant_code -> (tenant_id, tenant_code, tenant_name)."""
    cur.execute("SELECT CAST(tenant_id AS varchar(40)), tenant_code, tenant_name FROM dbo.tenants "
                "WHERE CAST(tenant_id AS varchar(40)) = ? OR tenant_code = ?", str(tenant_ref), str(tenant_ref))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"Tenant not found: {tenant_ref}")
    return str(row[0]).upper(), row[1], row[2]


def stores(cur, tenant_id):
    return _df(cur, """SELECT store_code st, CAST(store_id AS varchar(40)) store_id, store_name, is_active
                       FROM dbo.stores WHERE tenant_id = ? ORDER BY store_code""", tenant_id)


def sync_status(cur, tenant_id):
    """Last finished sync per store (COMPLETED), plus any sync now running."""
    return _df(cur, """
        SELECT s.store_code st, CAST(s.store_id AS varchar(40)) store_id, s.store_name, s.is_active,
               (SELECT MAX(e.completed_at) FROM dbo.sync_execution e
                 WHERE e.store_id = s.store_id AND e.execution_status = 'COMPLETED') last_completed,
               (SELECT COUNT(*) FROM dbo.sync_execution e
                 WHERE e.store_id = s.store_id AND e.execution_status IN ('RUNNING', 'QUEUED', 'PENDING')
                   AND e.started_at >= DATEADD(hour, -2, GETDATE())) open_runs
        FROM dbo.stores s WHERE s.tenant_id = ? ORDER BY s.store_code""", tenant_id)


def load(cur, tenant_id, asof: dt.date, log=print):
    """All frames the engine needs. asof = analysis date (sales windows end here)."""
    a = asof.isoformat()
    out = {}

    def q(name, sql, *args):
        t = time.time()
        out[name] = _df(cur, sql, *args)
        log(f"loaded {name}: {len(out[name]):,} rows in {time.time() - t:.1f}s")

    q("stores", "SELECT store_code st, CAST(store_id AS varchar(40)) store_id, store_name FROM dbo.stores "
                "WHERE tenant_id = ? AND is_active = 1", tenant_id)
    q("products", f"""SELECT s.store_code st, x.ProductCode pc, x.ProductName name, x.MRP mrp, x.TotalStock stock,
                             x.ItemCost cost, x.SaleUnit su, x.ProductType ptype, x.isActive act
                      FROM sync.Products x {J} WHERE x.tenant_id = ? AND s.is_active = 1""", tenant_id)
    # A store's head-office copy can hold the same bill line twice under new IDs (SMGH, Dec 2026:
    # ~29% of Nov lines), so sale lines are de-duplicated on their content first.
    lines = f"""SELECT DISTINCT s.store_code st, x.ProductCode pc, x.TransactionDate d, RTRIM(x.SeriesName) ser, x.Bnumber bn,
                       x.Batchcode bc, x.Quantity qty, x.Transactionamount amt, x.CostOfSales cost
                FROM sync.ProductSaleInformation x {J}
                WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
                  AND x.Quantity > 0 AND x.TransactionDate <= ?"""
    q("sales", f"""SELECT st, pc, MAX(d) last_sale,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN qty ELSE 0 END) q90,
        COUNT(DISTINCT CASE WHEN d > DATEADD(day, -90, ?) THEN CONCAT(ser, '|', bn) END) b90,
        SUM(CASE WHEN d > DATEADD(day, -30, ?) THEN qty ELSE 0 END) q30,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN amt ELSE 0 END) amt90,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN cost ELSE 0 END) cost90
        FROM ({lines}) u GROUP BY st, pc""", a, a, a, a, a, tenant_id, a)
    q("dupes", f"""SELECT s.store_code st, COUNT(*) n FROM sync.ProductSaleInformation x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
          AND x.Quantity > 0 AND x.TransactionDate > DATEADD(day, -90, ?) AND x.TransactionDate <= ? GROUP BY s.store_code""",
      tenant_id, a, a)
    q("distinct", f"""SELECT st, COUNT(*) n FROM ({lines} AND x.TransactionDate > DATEADD(day, -90, ?)) u GROUP BY st""", tenant_id, a, a)
    q("series", f"""SELECT s.store_code st, RTRIM(x.SeriesName) ser, COUNT(*) n
        FROM sync.ProductSaleInformation x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
          AND x.TransactionDate > DATEADD(day, -90, ?) GROUP BY s.store_code, RTRIM(x.SeriesName)""", tenant_id, a)
    q("pt_last", f"""SELECT s.store_code st, x.ProductCode pc, MAX(x.LastBillDate) last_bill, MAX(x.LastGrnDate) last_grn
        FROM sync.ProductTrans x {J} WHERE x.tenant_id = ? AND s.is_active = 1 GROUP BY s.store_code, x.ProductCode""", tenant_id)
    q("months", f"""SELECT s.store_code st, x.MonthOfStatistics m, SUM(x.SaleValue) sale, SUM(x.CostOfSales) cost
        FROM sync.ProductTrans x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.MonthOfStatistics > DATEADD(month, -13, ?)
        GROUP BY s.store_code, x.MonthOfStatistics""", tenant_id, a)
    q("purch", f"""SELECT s.store_code st, x.ProductCode pc, x.grndate, RTRIM(x.InvoiceSeries) ser, x.Grnnumber grn,
                          LTRIM(RTRIM(x.SupplierCode)) sup, x.stockreceived qty, x.FreeQty free, x.itemcost cost,
                          x.mrp, x.ID id
        FROM sync.PurchaseTrans x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate > DATEADD(day, -365, ?) AND x.grndate <= ?""",
      tenant_id, a, a)
    q("batches", f"""SELECT s.store_code st, x.ProductCode pc, x.Stock stock, x.SaleUnit su, x.ItemCost cost,
                            x.ExpiryDate exp, x.LastSaleDate last_sale
        FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.Stock > 0""", tenant_id)
    q("suppliers", f"""SELECT s.store_code st, LTRIM(RTRIM(x.suppliercode)) sup, LTRIM(RTRIM(x.suppliername)) sname
        FROM sync.Suppliers x {J} WHERE x.tenant_id = ?""", tenant_id)
    for k in ("sales", "pt_last", "purch", "batches"):
        for c in ("last_sale", "last_bill", "last_grn", "grndate", "exp"):
            if c in out[k]:
                out[k][c] = pd.to_datetime(out[k][c], errors="coerce")
    out["months"]["m"] = pd.to_datetime(out["months"]["m"], errors="coerce")
    return out
