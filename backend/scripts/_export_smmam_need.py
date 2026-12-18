"""Export: a supplier's stock imported into NMW (default SMMAM) - NMW nil requirement vs
today's NMW order, today's new mappings, and what is still not mapped.

  Sheet 1 - NMW nil requirement: mapped rows where the supplier has stock, NMW has
            none and the retail stores sold it in the last 30 days.  Per store:
            stock, 30 day sales and need = max(0, sales - stock) / SaleUnit
            (rounded up); requirement = sum of the store needs.  Then today's
            NMW order line (OrderNMC.OrderManagement, latest NMW OrderId today):
            qty, supplier, and the balance still to order = requirement minus
            the qty already assigned to a supplier, capped at the supplier's stock.
  Sheet 2 - Mapped today: SupplierProductMatch rows written by MAPPED_BY.
  Sheet 3 - Not mapped - moving: SupplierStock rows with no StoreProductCode
            that moved at NMW (sale + transfer-out) or sold in any store.

Stock = latest sync.ProductTrans StockInHand (store_stock_expr), store sales =
order engine filter (sales series, valid, not DontConsiderInOrder), NMW
movement = series 1 + 11 (transfer-out), all in strips (qty / SaleUnit).
Store matching as in _export_smmam_mapping_trans.py: same code with similar
name, else exact normalised name, else fuzzy >= 90 with identical strength
numbers - fuzzy hits are listed in a "check" column and never counted.
Read-only.
Output: E:\\Nexora\\Export\\procurement\\NMW_SMMAM_need_<date>.xlsx

    python scripts/_export_smmam_need.py [SUPPLIER_CODE]    (SMMAM, 1391)
"""
import math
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
from modules.procurement._dbutil import store_stock_expr
from modules.rate_analysis.repository import sales_qty
from modules.rate_analysis.service import _dt, norm_key

TENANT_ID = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
STORE = "NMW"
SUPPLIER = sys.argv[1] if len(sys.argv) > 1 else "SMMAM"
SALE_STORES = ["NMC", "NMA", "NMG", "NMS", "NMV"]
SALES_DAYS = 30
MAPPED_BY = {"SMMAM": "SMMAM exact map 14-12", "1391": "THANTHAI exact map 14-12"}.get(SUPPLIER, "")
OUT_DIR = Path(__file__).resolve().parents[2] / "Export" / "procurement"

sales_to = date.today() + timedelta(days=1)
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
        f"""SELECT s.store_code, CAST(s.store_id AS varchar(36)), p.ProductCode, RTRIM(p.ProductName),
                   {store_stock_expr('p')}, ISNULL(NULLIF(p.SaleUnit, 0), 1)
              FROM sync.Products p JOIN dbo.stores s ON s.store_id = p.store_id
             WHERE CAST(s.tenant_id AS varchar(40)) = ? AND s.store_code IN ({','.join('?' * (1 + len(SALE_STORES)))})""",
        TENANT_ID, STORE, *SALE_STORES)
    products = cur.fetchall()
    cur.execute(
        """SELECT x.ProductCode, SUM(x.Quantity)
             FROM sync.ProductSaleInformation x JOIN dbo.stores s ON s.store_id = x.store_id
            WHERE s.store_code = ? AND x.SeriesTransID IN (1, 11) AND x.TransactionValidity = 0
              AND x.TransactionDate >= ? AND x.TransactionDate < ?
            GROUP BY x.ProductCode""",
        STORE, _dt(sales_from), _dt(sales_to))
    nmw_moved = {int(c): float(q or 0) for c, q in cur.fetchall()}
    cur.execute(
        """SELECT ProductCode, OrderQty, RTRIM(OrSupplierCode), RTRIM(OrSupplier), Status, RTRIM(Remarks), OrderId
             FROM OrderNMC.dbo.OrderManagement
            WHERE StoreName = ? AND OrderId = (SELECT MAX(OrderId) FROM OrderNMC.dbo.OrderManagement
                                                WHERE StoreName = ? AND WantedDate >= CAST(GETDATE() AS date))""",
        STORE, STORE)
    order_rows = cur.fetchall()
    cur.execute(
        """SELECT RTRIM(SupplierProductCode), RTRIM(SupplierProductName), ProductCode, LastModifiedDate
             FROM OrderNMC.dbo.SupplierProductMatch WHERE StoreName = ? AND SupplierCode = ? AND UserName = ?""",
        STORE, SUPPLIER, MAPPED_BY)
    mapped_today = cur.fetchall()
finally:
    conn.close()
if not stock_rows:
    sys.exit(f"No SupplierStock rows for {STORE}/{SUPPLIER}")
order = {int(r[0]): r for r in order_rows}
order_id = order_rows[0][6] if order_rows else None

store_ids, by_code, by_name, by_prefix = {}, {}, {}, {}
for store, sid, code, name, stock, unit in products:
    store_ids[store] = sid.upper()
    if code is None:
        continue
    p = dict(code=int(code), name=name, stock=float(stock or 0), unit=float(unit))
    by_code[(store, p["code"])] = p
    k = norm_key(name)
    by_name.setdefault((store, k), p)
    by_prefix.setdefault((store, k[:4]), []).append((k, p))


def match(store, name, code):
    if code is not None:
        p = by_code.get((store, code))
        if p and (store == STORE or fuzz.token_sort_ratio(norm_key(p["name"]), norm_key(name)) >= 80):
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


def store_name(row):
    """Branch matching runs on the mapped NMW product's name when there is one."""
    nmw = by_code.get((STORE, row[6])) if row[6] is not None else None
    return nmw["name"] if nmw else row[1]


def order_cells(code):
    o = order.get(code)
    if o is None:
        return [None, "Not in order", 0.0]
    qty = float(o[1] or 0)
    if o[4] == "1" and o[2]:
        return [qty, f"{o[2]} {o[3] or ''}".strip(), qty]
    return [qty, "In order - " + (o[5] if o[5] == "Don't Want to Order" else "no supplier"), 0.0]


matches = {}
for row in stock_rows:
    nmw_code = row[6] if (STORE, row[6]) in by_code else None
    for store in SALE_STORES:
        matches[(row[0], row[1], store)] = match(store, store_name(row), nmw_code)
qty = sales_qty([(store_ids[st], p["code"]) for (_, _, st), (p, _) in matches.items() if p],
                _dt(sales_from), _dt(sales_to))

unmapped, need_rows = [], []
n_mapped = n_unmapped_still = 0
for row in stock_rows:
    sp_code, sp_name, packing, stock, ptr, mrp, mapped_code, _ = row
    cells, possible = [], []
    tot_sale = tot_stock = tot_need = 0.0
    for store in SALE_STORES:
        p, fuzzy = matches[(sp_code, sp_name, store)]
        sale = qty.get((store_ids[store], p["code"]), 0.0) / p["unit"] if p else 0.0
        if fuzzy:
            if sale > 0:
                possible.append(f"{store}: {p['name']} ({sale:.0f})")
            p, sale = None, 0.0
        st = max(p["stock"], 0) / p["unit"] if p else 0.0
        need = math.ceil(round(sale - st, 3)) if sale > st else 0
        tot_sale, tot_stock, tot_need = tot_sale + sale, tot_stock + st, tot_need + need
        cells += [round(st, 1) if p else None, round(sale, 1) if sale else None, need or None]
    base = [sp_code, sp_name, packing, float(stock), float(ptr or 0), float(mrp or 0)]
    nmw = by_code.get((STORE, mapped_code)) if mapped_code is not None else None
    if nmw is None:
        n_unmapped_still += 1
        sug, sug_fuzzy = match(STORE, sp_name, None)
        nmw_mv = round(nmw_moved.get(sug["code"], 0.0) / sug["unit"], 1) if sug and not sug_fuzzy else 0.0
        if nmw_mv > 0 or tot_sale > 0:
            unmapped.append(base + [sug["code"] if sug else None, sug["name"] if sug else None,
                                    ("Possible" if sug_fuzzy else "Name") if sug else "",
                                    nmw_mv or None] + cells + [round(tot_sale, 1), "; ".join(possible)])
        continue
    n_mapped += 1
    if stock > 0 and nmw["stock"] <= 0 and tot_sale > 0:
        o_qty, o_sup, o_assigned = order_cells(nmw["code"])
        balance = int(min(max(tot_need - o_assigned, 0), float(stock)))
        need_rows.append(base + [nmw["code"], nmw["name"], nmw["unit"], round(nmw["stock"] / nmw["unit"], 1),
                                 round(nmw_moved.get(nmw["code"], 0.0) / nmw["unit"], 1) or None]
                         + cells + [round(tot_stock, 1), round(tot_sale, 1), int(tot_need),
                                    o_qty, o_sup, balance or None, "; ".join(possible)])

unmapped.sort(key=lambda r: -r[-2])
need_rows.sort(key=lambda r: (-(r[-2] or 0), -r[-5]))
nmw_names = {c: p["name"] for (s, c), p in by_code.items() if s == STORE}
stock_by_code = {r[0]: r for r in stock_rows}
mapped_list = sorted(([sp, nm, (stock_by_code.get(sp) or [None] * 4)[3], pc, nmw_names.get(int(pc)), dt]
                      for sp, nm, pc, dt in mapped_today), key=lambda r: r[1])

list_date = max(r[7] for r in stock_rows)
title = f"{STORE} - {SUPPLIER} supplier stock: NMW nil requirement vs today's order, mapping"
note = (f"{SUPPLIER} list imported {list_date:%d-%m-%Y %H:%M}: {len(stock_rows)} rows, {n_mapped} mapped, "
        f"{n_unmapped_still} not mapped.  NMW order {order_id or '-'}.  Sales = {SALES_DAYS} days "
        f"{sales_from:%d-%m-%Y} to {sales_to - timedelta(days=1):%d-%m-%Y}, stores {', '.join(SALE_STORES)}; "
        f"stock + sales in strips (qty / SaleUnit).  Need per store = sales - stock, rounded up, never below 0.  "
        f"Generated {date.today():%d-%m-%Y}.")


def sheet(ws, head, rows, widths, bold_cols, groups=None):
    ws.append([title])
    ws.append([note])
    ws.append([])
    ws.append(groups or [])
    ws.append(head)
    ws["A1"].font = Font(bold=True, size=13)
    for r in (4, 5):
        for cell in ws[r]:
            if cell.value is not None or r == 5:
                cell.font = Font(bold=True, color="FFFFFF")
                cell.fill = PatternFill("solid", fgColor="1F4E78")
                cell.alignment = Alignment(wrap_text=True, vertical="center", horizontal="center" if r == 4 else None)
    for r in rows:
        ws.append(r)
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    for col in bold_cols:
        for (cell,) in ws.iter_rows(min_row=6, min_col=col, max_col=col):
            cell.font = Font(bold=True)
    ws.freeze_panes = "C6"
    ws.auto_filter.ref = f"A5:{get_column_letter(len(head))}{max(ws.max_row, 5)}"
    if groups:
        for i, g in enumerate(groups, 1):
            if g in SALE_STORES:
                ws.merge_cells(start_row=4, start_column=i, end_row=4, end_column=i + 2)


supplier_head = ["Supplier code", "Supplier product", "Packing", f"{SUPPLIER} stock", "PTR", "MRP"]
supplier_widths = [10, 36, 9, 9, 9, 9]
store_head = ["Stock", f"{SALES_DAYS}D sale", "Need"] * len(SALE_STORES)
store_groups = [g for s in SALE_STORES for g in (s, None, None)]
wb = Workbook()

lead = supplier_head + ["NMW code", "NMW product", "NMW sale unit", "NMW stock strips", f"NMW {SALES_DAYS}D out"]
head1 = lead + store_head + ["Total store stock", f"Total {SALES_DAYS}D sale", "Requirement strips",
                             "Today's order qty", "Today's order supplier", f"Balance to order (max {SUPPLIER} stock)",
                             "Possible store match - not counted (check)"]
ws1 = wb.active
ws1.title = f"NMW nil requirement ({len(need_rows)})"
sheet(ws1, head1, need_rows, supplier_widths + [10, 36, 7, 8, 8] + [7, 7, 7] * len(SALE_STORES)
      + [9, 9, 11, 9, 26, 12, 40], [len(head1) - 4, len(head1) - 1], [None] * len(lead) + store_groups)

head2 = ["Supplier code", "Supplier product", f"{SUPPLIER} stock", "NMW code", "NMW product", "Mapped at"]
sheet(wb.create_sheet(f"Mapped today ({len(mapped_list)})"), head2, mapped_list, [10, 36, 9, 10, 36, 17], [4])

lead3 = supplier_head + ["NMW suggested code", "NMW suggested product", "NMW match", f"NMW {SALES_DAYS}D out"]
head3 = lead3 + store_head + [f"Total {SALES_DAYS}D sale", "Possible store match - not counted (check)"]
sheet(wb.create_sheet(f"Not mapped - moving ({len(unmapped)})"), head3, unmapped,
      supplier_widths + [11, 36, 9, 8] + [7, 7, 7] * len(SALE_STORES) + [9, 40], [len(head3) - 1],
      [None] * len(lead3) + store_groups)

OUT_DIR.mkdir(parents=True, exist_ok=True)
out = OUT_DIR / f"{STORE}_{SUPPLIER}_need_{date.today():%Y-%m-%d}.xlsx"
wb.save(out)
print(f"ROWS={len(stock_rows)} MAPPED={n_mapped} NOT_MAPPED={n_unmapped_still} NOT_MAPPED_MOVING={len(unmapped)}")
print(f"ORDER={order_id} LINES={len(order_rows)} MAPPED_TODAY={len(mapped_list)}")
print(f"NMW_NIL_REQ_ROWS={len(need_rows)} REQ_STRIPS={sum(r[-5] for r in need_rows)} "
      f"BALANCE={sum(r[-2] or 0 for r in need_rows)} "
      f"ORDERED_SMMAM={sum(1 for r in need_rows if str(r[-3]).startswith(SUPPLIER))} "
      f"NOT_IN_ORDER={sum(1 for r in need_rows if r[-3] == 'Not in order')}")
for r in need_rows[:12]:
    print(r[1], "| req", r[-5], "| order", r[-4], r[-3], "| bal", r[-2])
print("UNMAPPED:", [(r[1], r[-2], r[9]) for r in unmapped])
print(f"PATH={out}")
