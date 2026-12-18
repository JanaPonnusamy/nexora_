"""Load the SMS data needed for the offer-loss analysis (read only) and cache it as pickles.

Sources (local SQL Server):
  NEXORA_PLATFORM  sync.PurchaseTrans / sync.Products / sync.Suppliers / sync.ProductSaleInformation
  OrderSMS         dbo.SupplierProductMatch (Saradha group firm codes for 107 / 108 / 109)

usage: python extract.py <work_dir> [--days 91] [--sale-days 45]
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from db import fetch_df  # noqa: E402

TENANT = "2D5ED813-881C-4CCA-803D-9FC78A15B85A"   # SMS
PLATFORM = "NEXORA_PLATFORM"
ORDER_DB = "OrderSMS"


def purchases(since):
    """IV purchase lines with qty > 0. itemcost = net per received pack after free goods and discount;
    purchaseprice = PTR. One row per synced line (DISTINCT: the sync can hold a line twice)."""
    return fetch_df(PLATFORM, """
        SELECT DISTINCT x.ID AS line_id, s.store_code, CAST(ISNULL(s.is_warehouse, 0) AS INT) AS is_warehouse,
               CAST(x.ProductCode AS VARCHAR(50)) AS product_code, p.ProductName AS product_name,
               CAST(x.grndate AS DATE) AS grn_date, x.Grnnumber AS grn_no, RTRIM(x.SupplierCode) AS supplier_code,
               ISNULL(su.suppliername, x.SupplierCode) AS supplier_name, RTRIM(ISNULL(x.ManufacturerCode, '')) AS company,
               x.stockreceived AS qty, ISNULL(x.FreeQty, 0) AS free, x.itemcost AS net_rate, x.purchaseprice AS ptr,
               x.mrp, ISNULL(p.SaleUnit, x.SaleUnit) AS sale_unit, x.BatchCode AS batch
        FROM sync.PurchaseTrans x
        JOIN dbo.stores s ON s.store_id = x.store_id AND s.is_active = 1
        LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
        OUTER APPLY (SELECT TOP 1 su.suppliername FROM sync.Suppliers su
                     WHERE su.store_id = x.store_id AND su.suppliercode = x.SupplierCode) su
        WHERE x.tenant_id = ? AND x.grndate >= ?
          AND RTRIM(ISNULL(x.InvoiceSeries, 'IV')) = 'IV' AND x.stockreceived > 0 AND x.itemcost > 0""", (TENANT, since))


def sales(days):
    """Packs sold per store product in the last `days` days (valid retail bills, sale units -> packs)."""
    return fetch_df(PLATFORM, f"""
        SELECT s.store_code, CAST(ISNULL(s.is_warehouse, 0) AS INT) AS is_warehouse, CAST(u.ProductCode AS VARCHAR(50)) AS product_code,
               MAX(p.ProductName) AS product_name,
               SUM(u.qty) / MAX(CASE WHEN ISNULL(p.SaleUnit, 0) > 0 THEN p.SaleUnit ELSE 1 END) AS packs
        FROM (SELECT DISTINCT x.store_id, x.ProductCode, x.TransactionDate, RTRIM(x.SeriesName) AS ser, x.Bnumber, x.Batchcode, x.Quantity AS qty
              FROM sync.ProductSaleInformation x
              WHERE x.tenant_id = ? AND x.TransactionDate >= DATEADD(day, -{int(days)}, CAST(GETDATE() AS DATE))
                AND x.TransactionValidity = 0 AND x.Quantity > 0 AND RTRIM(x.SeriesName) IN ('C', 'M', 'W', 'X', 'CR', 'D')) u
        JOIN dbo.stores s ON s.store_id = u.store_id AND s.is_active = 1
        JOIN sync.Products p ON p.store_id = u.store_id AND p.ProductCode = u.ProductCode
        GROUP BY s.store_code, s.is_warehouse, u.ProductCode""", (TENANT,))


def products():
    return fetch_df(PLATFORM, """
        SELECT s.store_code, CAST(p.ProductCode AS VARCHAR(50)) AS product_code, p.ProductName AS product_name,
               p.SaleUnit AS sale_unit, p.MRP AS mrp
        FROM sync.Products p JOIN dbo.stores s ON s.store_id = p.store_id AND s.is_active = 1
        WHERE p.tenant_id = ?""", (TENANT,))


def supplier_match():
    """Saradha group firm codes: SupplierProductCode starts with 1 (Sri Saradha 107), 2 (Barathi 108), 3 (D.S.V & Sons 109)."""
    return fetch_df(ORDER_DB, """
        SELECT DISTINCT RTRIM(m.SupplierCode) AS supplier_code, RTRIM(m.SupplierProductCode) AS firm_code,
               m.SupplierProductName AS firm_name, CAST(m.ProductCode AS VARCHAR(50)) AS product_code, RTRIM(m.StoreName) AS store_code
        FROM dbo.SupplierProductMatch m
        WHERE RTRIM(m.SupplierCode) IN ('107', '108', '109') AND ISNULL(m.SupplierProductName, '') <> ''""")


def main():
    import datetime as dt
    ap = argparse.ArgumentParser()
    ap.add_argument("work_dir")
    ap.add_argument("--since", default="", help="first GRN date (default: today minus 3 months)")
    ap.add_argument("--sale-days", type=int, default=45)
    a = ap.parse_args()
    today = dt.date.today()
    since = dt.date.fromisoformat(a.since) if a.since else (today.replace(year=today.year - (today.month <= 3),
                                                                          month=(today.month - 4) % 12 + 1))
    out = Path(a.work_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, df in (("purchases", purchases(since)), ("sales45", sales(a.sale_days)), ("sales3m", sales((today - since).days)),
                     ("products", products()),
                     ("supplier_match", supplier_match())):
        df.to_pickle(out / f"{name}.pkl")
        print(f"{name}: {len(df)} rows", flush=True)
    (out / "period.txt").write_text(f"{since.isoformat()}\n{today.isoformat()}\n{a.sale_days}\n", encoding="utf-8")
    print("since", since, "to", today)


if __name__ == "__main__":
    main()
