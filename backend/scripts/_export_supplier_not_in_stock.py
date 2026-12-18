"""Export: every product NMW has purchased from SMMAM (SRI MURUGAN MEDICAL
AGENCIES, MADURAI -- at NMW the Erode branch is 589), filled with SMMAM's
current stock from OrderNMC.dbo.SupplierStock and split into Not available /
Available. A product matches a stock row by SupplierStock.StoreProductCode,
else by normalised name. Read-only.
Output: E:\\Nexora\\Export\\procurement\\NMW_SMMAM_supplier_stock_<date>.xlsx

    python scripts/_export_supplier_not_in_stock.py
"""
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from config.database import get_connection
from modules.rate_analysis.service import _dt, norm_key
from modules.supplier_purchase_analysis import repository as repo

TENANT_ID = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
NMW_STORE_ID = "DEB4780E-CA8D-4CCD-9942-3ACE1CC88EE0"
STORE = "NMW"
SUPPLIER = "SMMAM"
SUPPLIER_NAME = "SRI MURUGAN MEDICAL AGENCIES, MADURAI"
OUT_DIR = Path(__file__).resolve().parents[2] / "Export" / "procurement"

conn = get_connection()
try:
    cur = conn.cursor()
    cur.execute(
        """SELECT TRY_CAST(StoreProductCode AS INT), RTRIM(supplierproductcode), RTRIM(supplierproductname),
                  ISNULL(stock, 0), ptr, mrp, RTRIM(packing), transactiondate
             FROM OrderNMC.dbo.SupplierStock WHERE storename = ? AND suppliercode = ?""",
        STORE, SUPPLIER)
    stock_rows = cur.fetchall()
finally:
    conn.close()
if not stock_rows:
    sys.exit(f"No SupplierStock rows for {STORE}/{SUPPLIER}")

by_code, by_name = {}, {}
for r in stock_rows:
    if r[0]:
        by_code.setdefault(r[0], r)
    by_name.setdefault(norm_key(r[2]), r)

lines = repo.supplier_purchase_lines(TENANT_ID, [NMW_STORE_ID], [SUPPLIER], _dt(date(2020, 1, 1)),
                                     _dt(date.today() + timedelta(days=1)))
prod = {}
for r in lines:
    p = prod.setdefault(int(r["product_code"]), {"name": r["product_name"], "qty": 0.0, "bills": set(), "last": None})
    p["qty"] += float(r["qty"] or 0) + float(r["free_qty"] or 0)
    p["bills"].add(r["grn_no"])
    if p["last"] is None or r["grn_date"] > p["last"]:
        p.update(last=r["grn_date"], grn=str(r["grn_no"]).strip(), ptr=float(r["ptr"] or 0), mrp=float(r["mrp"] or 0))

available, not_available = [], []
for code, p in sorted(prod.items(), key=lambda kv: kv[1]["name"]):
    base = [code, p["name"], p["last"].date(), p["grn"], round(p["ptr"], 2), round(p["mrp"], 2),
            round(p["qty"], 1), len(p["bills"])]
    s = by_code.get(code) or by_name.get(norm_key(p["name"]))
    if s and s[3] > 0:
        available.append(base + [s[1], s[2], s[6], float(s[3]), float(s[4] or 0), float(s[5] or 0)])
    else:
        not_available.append(base + ["Listed - zero stock" if s else "Not in supplier stock"])

list_date = max(r[7] for r in stock_rows)
title = f"{STORE} purchases from {SUPPLIER} - {SUPPLIER_NAME}"
note = (f"Supplier stock: {SUPPLIER} list updated {list_date:%d-%m-%Y %H:%M} ({len(stock_rows)} items).  "
        f"{len(prod)} products purchased: {len(available)} available, {len(not_available)} not available.  "
        f"Generated {date.today():%d-%m-%Y}.")
purchase_head = ["Product code", "Product", "Last purchase", "Last GRN no", "Last PTR", "MRP",
                 "Qty purchased (incl free)", "Bills"]


def sheet(ws, head, rows, widths):
    ws.append([title])
    ws.append([note])
    ws.append([])
    ws.append(head)
    ws["A1"].font = Font(bold=True, size=13)
    for cell in ws[4]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1F4E78")
        cell.alignment = Alignment(wrap_text=True, vertical="center")
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for (cell,) in ws.iter_rows(min_row=5, min_col=3, max_col=3):
        cell.number_format = "DD-MM-YYYY"
    ws.freeze_panes = "C5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(head))}{max(ws.max_row, 4)}"


wb = Workbook()
sheet(wb.active, purchase_head + ["Supplier status"], not_available, [11, 40, 13, 12, 10, 10, 13, 8, 22])
wb.active.title = f"Not available ({len(not_available)})"
sheet(wb.create_sheet(f"Available ({len(available)})"),
      purchase_head + ["Supplier product code", "Supplier product name", "Packing", "Supplier stock",
                       "Supplier PTR", "Supplier MRP"],
      available, [11, 40, 13, 12, 10, 10, 13, 8, 12, 36, 10, 11, 11, 11])

OUT_DIR.mkdir(parents=True, exist_ok=True)
out = OUT_DIR / f"{STORE}_{SUPPLIER}_supplier_stock_{date.today():%Y-%m-%d}.xlsx"
wb.save(out)
print(f"PURCHASED={len(prod)} AVAILABLE={len(available)} NOT_AVAILABLE={len(not_available)}")
print(f"PATH={out}")
