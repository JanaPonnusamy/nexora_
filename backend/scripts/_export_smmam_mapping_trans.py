"""Export: SMMAM supplier stock imported into NMW vs group store movement.

  Sheet 1 - Not mapped, store movement: SupplierStock rows with no
            StoreProductCode that sold in at least one store in the last 30 days.
  Sheet 2 - Mapped, NMW nil stock, store movement: mapped rows whose NMW
            product has no stock but sold in at least one store.

Movement = last 30 days sales (sales series, valid, not DontConsiderInOrder -
same filter as the order engine) in the retail stores, in strips
(loose qty / that store's Products.SaleUnit). NMW's own despatch is not counted.

Matching per store: the mapped NMW code when that store's product of the same
code has a similar name (NMV has its own codes; codes can collide), else exact
normalised name, else fuzzy >= 90 with identical strength numbers. Fuzzy hits
can be another variant (HAEM UP SYP -> HAEMUP Z CAP), so they are listed in a
"check" column and never counted.
Read-only.
Output: E:\\Nexora\\Export\\procurement\\NMW_SMMAM_store_movement_<date>.xlsx

    python scripts/_export_smmam_mapping_trans.py
"""
import re
import sys
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from rapidfuzz import fuzz

from config.database import get_connection
from modules.rate_analysis.repository import sales_qty
from modules.rate_analysis.service import _dt, norm_key

TENANT_ID = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
STORE = "NMW"
SUPPLIER = "SMMAM"
SALE_STORES = ["NMC", "NMA", "NMG", "NMS", "NMV"]
SALES_DAYS = 30
OUT_DIR = Path(__file__).resolve().parents[2] / "Export" / "procurement"

sales_to = date.today()
sales_from = sales_to - timedelta(days=SALES_DAYS)


def digits(name):
    return sorted(re.findall(r"\d+(?:\.\d+)?", name or ""))


conn = get_connection()
try:
    cur = conn.cursor()
    cur.execute(
        """SELECT RTRIM(supplierproductcode), RTRIM(supplierproductname), RTRIM(packing), ISNULL(stock, 0), ptr, mrp,
                  TRY_CAST(NULLIF(LTRIM(RTRIM(StoreProductCode)), '') AS INT), transactiondate
             FROM OrderNMC.dbo.SupplierStock WHERE storename = ? AND suppliercode = ?""",
        STORE, SUPPLIER)
    stock_rows = cur.fetchall()
    cur.execute(
        """SELECT s.store_code, CAST(s.store_id AS varchar(36)), p.ProductCode, RTRIM(p.ProductName),
                  ISNULL(p.TotalStock, 0), ISNULL(NULLIF(p.SaleUnit, 0), 1)
             FROM sync.Products p JOIN dbo.stores s ON s.store_id = p.store_id
            WHERE CAST(s.tenant_id AS varchar(40)) = ?""", TENANT_ID)
    products = cur.fetchall()
finally:
    conn.close()
if not stock_rows:
    sys.exit(f"No SupplierStock rows for {STORE}/{SUPPLIER}")

store_ids, by_code, by_name, by_prefix = {}, {}, {}, {}
for store, sid, code, name, stock, unit in products:
    store_ids[store] = sid.upper()
    if code is None:
        continue
    p = dict(code=int(code), name=name, stock=float(stock), unit=float(unit))
    by_code[(store, p["code"])] = p
    k = norm_key(name)
    by_name.setdefault((store, k), p)
    by_prefix.setdefault((store, k[:4]), []).append((k, p))


def match(store, name, code):
    if code is not None:
        p = by_code.get((store, code))
        if p and fuzz.token_sort_ratio(norm_key(p["name"]), norm_key(name)) >= 80:
            return p, False
    k = norm_key(name)
    p = by_name.get((store, k))
    if p:
        return p, False
    best, score = None, 0
    want = digits(name)
    for ck, cp in by_prefix.get((store, k[:4]), []):
        s = fuzz.token_sort_ratio(ck, k)
        if s > score and digits(cp["name"]) == want:
            best, score = cp, s
    return (best, True) if best and score >= 90 else (None, False)


matches = {}
for row in stock_rows:
    for store in [STORE] + SALE_STORES:
        matches[(row[0], row[1], store)] = match(store, row[1], row[6])
qty = sales_qty([(store_ids[st], p["code"]) for (_, _, st), (p, _) in matches.items() if p],
                _dt(sales_from), _dt(sales_to))


def strips(store, p):
    return qty.get((store_ids[store], p["code"]), 0.0) / p["unit"]


unmapped, mapped_gap = [], []
n_unmapped = n_mapped = 0
for sp_code, sp_name, packing, stock, ptr, mrp, mapped_code, _ in stock_rows:
    per_store, possible = [], []
    for store in SALE_STORES:
        p, fuzzy = matches[(sp_code, sp_name, store)]
        s = strips(store, p) if p else 0.0
        if fuzzy and s > 0:
            possible.append(f"{store}: {p['name']} ({s:.0f})")
            s = 0.0
        per_store.append(round(s, 1) if s > 0 else None)
    total = round(sum(x or 0 for x in per_store), 1)
    nmw, nmw_fuzzy = matches[(sp_code, sp_name, STORE)]
    base = [sp_code, sp_name, packing, float(stock), float(ptr or 0), float(mrp or 0)]
    tail = per_store + [total, sum(1 for x in per_store if x), "; ".join(possible)]
    if mapped_code is None:
        n_unmapped += 1
        if total > 0:
            unmapped.append(base + [nmw["code"] if nmw else None, nmw["name"] if nmw else None,
                                    ("Possible" if nmw_fuzzy else "Name") if nmw else ""] + tail)
    else:
        n_mapped += 1
        nmw_stock = by_code.get((STORE, mapped_code))
        if total > 0 and (nmw_stock is None or nmw_stock["stock"] <= 0):
            mapped_gap.append(base + [mapped_code, nmw_stock["name"] if nmw_stock else "(code not in NMW products)",
                                      round(nmw_stock["stock"] / nmw_stock["unit"], 1) if nmw_stock else 0] + tail)

TOTAL_COL = -3
unmapped.sort(key=lambda r: -r[TOTAL_COL])
mapped_gap.sort(key=lambda r: -r[TOTAL_COL])
list_date = max(r[7] for r in stock_rows)
title = f"{STORE} - {SUPPLIER} supplier stock vs group store movement"
note = (f"{SUPPLIER} list imported {list_date:%d-%m-%Y %H:%M}: {len(stock_rows)} rows, {n_mapped} mapped, "
        f"{n_unmapped} not mapped.  Sales = {SALES_DAYS} days {sales_from:%d-%m-%Y} to "
        f"{sales_to - timedelta(days=1):%d-%m-%Y}, in strips (qty / SaleUnit), stores {', '.join(SALE_STORES)}.  "
        f"Generated {date.today():%d-%m-%Y}.")
sales_head = [f"{s} strips" for s in SALE_STORES] + [f"Total {SALES_DAYS}D strips", "Stores selling",
                                                      "Possible match - not counted (check)"]
sales_widths = [9] * len(SALE_STORES) + [11, 8, 45]


def sheet(ws, head, rows, widths, total_col):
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
    for (cell,) in ws.iter_rows(min_row=5, min_col=total_col, max_col=total_col):
        cell.font = Font(bold=True)
    ws.freeze_panes = "C5"
    ws.auto_filter.ref = f"A4:{get_column_letter(len(head))}{max(ws.max_row, 4)}"


supplier_head = ["Supplier code", "Supplier product", "Packing", "Supplier stock", "PTR", "MRP"]
supplier_widths = [10, 36, 9, 9, 9, 9]
wb = Workbook()
head1 = supplier_head + ["NMW suggested code", "NMW suggested product", "NMW match"] + sales_head
sheet(wb.active, head1, unmapped, supplier_widths + [11, 36, 9] + sales_widths, len(head1) + TOTAL_COL + 1)
wb.active.title = f"Not mapped - moving ({len(unmapped)})"
head2 = supplier_head + ["NMW code", "NMW product", "NMW stock strips"] + sales_head
sheet(wb.create_sheet(f"Mapped NMW nil - moving ({len(mapped_gap)})"), head2, mapped_gap,
      supplier_widths + [10, 36, 9] + sales_widths, len(head2) + TOTAL_COL + 1)

OUT_DIR.mkdir(parents=True, exist_ok=True)
out = OUT_DIR / f"{STORE}_{SUPPLIER}_store_movement_{date.today():%Y-%m-%d}.xlsx"
wb.save(out)
print(f"ROWS={len(stock_rows)} MAPPED={n_mapped} UNMAPPED={n_unmapped}")
print(f"UNMAPPED_MOVING={len(unmapped)} STRIPS={sum(r[TOTAL_COL] for r in unmapped):.0f}")
print(f"MAPPED_NMW_NIL_MOVING={len(mapped_gap)} STRIPS={sum(r[TOTAL_COL] for r in mapped_gap):.0f}")
print(f"PATH={out}")
