"""EYRUS / RG LIFESCIENCES 7-day sales, store by store.

The product list is the warehouse's (NMW): its active products whose supplier
is RG LIFESCIENCES, found by GSTIN. Each retail store's own code for every
product comes from the shared warehouse->store matcher (mapping -> name ->
fuzzy, supplier_purchase_analysis.matching); a product the store does not
carry stays in the list, greyed, so every store's sheet has the same rows.

Per store: valid sale qty for each of the last 7 days (today included), the
7-day total and current stock. render() draws the sheet as a PNG with the
legacy WinForms DataGridView colours, for download and for the store's
WhatsApp group (the group linked to ORDER_GENERATED in Order Automation)."""

import datetime
import io
import logging

from fastapi import HTTPException

from modules.rate_analysis.repository import tenant_stores
from modules.reports import repository as repo
from modules.supplier_purchase_analysis import matching

logger = logging.getLogger(__name__)

SUPPLIER_LABEL = "RG LIFESCIENCES"
SUPPLIER_GSTIN = "04LBPPK6212B1ZT"
SUPPLIER_NAME_LIKE = "RG LIFE%"
DAYS = 7
GROUP_MESSAGE_TYPE = "ORDER_GENERATED"


def _days():
    today = datetime.date.today()
    return [today - datetime.timedelta(days=i) for i in range(DAYS - 1, -1, -1)]


def _stores(tenant_id):
    stores = tenant_stores(tenant_id, include_warehouse=True)
    wh = next((s for s in stores if s["is_warehouse"]), None)
    if not wh:
        raise HTTPException(status_code=404, detail="This tenant has no warehouse store")
    return wh, stores


def store_group(store_code):
    """The store's WhatsApp group (or first contact) from Order Automation."""
    try:
        from modules.legacy_order import auto_order_entry

        targets = auto_order_entry.get_message_setting(store_code, GROUP_MESSAGE_TYPE)["targets"]
        return targets[0]["name"] if targets else None
    except Exception:
        logger.exception("[RG_SALES] group lookup failed for %s", store_code)
        return None


def stores(tenant_id):
    """Retail stores the sheet goes to, each with its WhatsApp group."""
    _, all_stores = _stores(tenant_id)
    return {"stores": [{"store_id": s["store_id"], "store_code": s["store_code"], "store_name": s["store_name"],
                        "group_name": store_group(s["store_code"])}
                       for s in all_stores if not s["is_warehouse"]]}


def build(tenant_id, store_id):
    wh, all_stores = _stores(tenant_id)
    store = next((s for s in all_stores if s["store_id"].upper() == str(store_id).upper()), None)
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in this tenant")
    days = _days()
    day_keys = [d.isoformat() for d in days]

    codes = repo.supplier_codes(tenant_id, wh["store_id"], SUPPLIER_GSTIN, SUPPLIER_NAME_LIKE)
    products = repo.supplier_products(tenant_id, wh["store_id"], codes)

    # Warehouse code -> the store's own codes ([] = not carried there).
    if store["store_id"].upper() == wh["store_id"].upper():
        local = {int(p["ProductCode"]): [int(p["ProductCode"])] for p in products}
    else:
        resolved = matching.resolve_many(tenant_id, wh["store_id"], [p["ProductCode"] for p in products],
                                         [store["store_id"]])
        sid = store["store_id"].upper()
        local = {c: [code for code, _ in m[sid]["codes"]] if sid in m else [] for c, m in resolved.items()}
    all_codes = {c for v in local.values() for c in v}
    sales, stock = repo.daily_sales_and_stock(tenant_id, store["store_id"], all_codes, days[0], days[-1])

    rows = []
    totals = {k: 0.0 for k in day_keys}
    for p in products:
        mine = local.get(int(p["ProductCode"]), [])
        row = {"ProductCode": mine[0] if mine else p["ProductCode"], "ProductName": p["ProductName"],
               "InStore": bool(mine)}
        for d, k in zip(days, day_keys):
            q = sum(sales.get((c, d), 0.0) for c in mine)
            row[k] = q
            totals[k] += q
        row["SaleQty"] = sum(row[k] for k in day_keys)
        row["Stock"] = sum(stock.get(c, 0.0) for c in mine) if mine else None
        rows.append(row)

    columns = ([{"key": "ProductCode", "label": "ProductCode", "align": "left", "format": None},
                {"key": "ProductName", "label": "ProductName", "align": "left", "format": None}]
               + [{"key": k, "label": d.strftime("%b %d"), "align": "right", "format": "int"}
                  for d, k in zip(days, day_keys)]
               + [{"key": "SaleQty", "label": "SaleQty", "align": "right", "format": "int"},
                  {"key": "Stock", "label": "Stock", "align": "right", "format": "int"}])
    summary = {"ProductName": "Total", **totals, "SaleQty": sum(totals.values()),
               "Stock": sum(r["Stock"] or 0 for r in rows)} if rows else None
    return {
        "report": "eyrus-7day",
        "title": f"EYRUS (7-Day Sales) · {SUPPLIER_LABEL}",
        "columns": columns,
        "rows": rows,
        "summary": summary,
        "meta": {"supplier": SUPPLIER_LABEL, "supplier_codes": codes, "warehouse": wh["store_code"],
                 "store_code": store["store_code"], "store_name": store["store_name"],
                 "group_name": store_group(store["store_code"]),
                 "from": day_keys[0], "to": day_keys[-1], "days": day_keys,
                 "not_in_store": sum(1 for r in rows if not r["InStore"])},
    }


# ---- image -------------------------------------------------------------------
# Legacy DataGridView colours (System.Drawing.Color names).
LIGHT_STEEL_BLUE = (176, 196, 222)   # header
LIGHT_CYAN = (224, 255, 255)         # alternate rows
LIGHT_GREEN = (144, 238, 144)        # sold that day
LIGHT_YELLOW = (255, 255, 224)       # 7-day total
RED = (255, 0, 0)                    # nil stock
ORANGE = (255, 165, 0)               # stock below the week's sale
LIGHT_GRAY = (211, 211, 211)         # not carried in this store
LIGHT_PINK = (255, 182, 193)         # net return (negative qty)
BEIGE = (245, 245, 220)              # total row
DARK_BLUE = (0, 0, 139)
GRID = (192, 192, 192)
INK, MUTED = (20, 24, 31), (90, 98, 110)


def cell_style(row, key):
    """(background, text colour, bold) for one cell -- shared by the PNG and,
    by the same rules, the web grid (ReportsPage eyrusCellClass)."""
    if not row.get("InStore", True):
        return LIGHT_GRAY, MUTED, False
    if key == "Stock":
        stock, sold = row.get("Stock") or 0, row.get("SaleQty") or 0
        if stock <= 0:
            return RED, (255, 255, 255), True
        if stock < sold:
            return ORANGE, INK, True
        return None, INK, False
    if key == "SaleQty" or (len(key) == 10 and key[4] == "-"):   # 7-day total / a day
        q = row.get(key) or 0
        if q < 0:
            return LIGHT_PINK, INK, True
        if q > 0:
            return (LIGHT_YELLOW if key == "SaleQty" else LIGHT_GREEN), INK, True
        return None, MUTED, False
    return None, INK, False


def _font(size, bold=False):
    from PIL import ImageFont

    for name in (["arialbd.ttf", "segoeuib.ttf", "DejaVuSans-Bold.ttf"] if bold
                 else ["arial.ttf", "segoeui.ttf", "DejaVuSans.ttf"]):
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _qty(v):
    if v is None:
        return "—"
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def render(result):
    """PNG bytes of one store's sheet."""
    from PIL import Image, ImageDraw

    meta, rows, summary = result["meta"], result["rows"], result["summary"]
    days = [datetime.date.fromisoformat(k) for k in meta["days"]]
    f_title, f_sub, f_head, f_head_s = _font(26, True), _font(15), _font(14, True), _font(11)
    f_cell, f_cell_b, f_legend = _font(14), _font(14, True), _font(13)

    widths = [106, 360] + [74] * len(days) + [84, 78]
    keys = ["ProductCode", "ProductName"] + meta["days"] + ["SaleQty", "Stock"]
    M, title_h, legend_h, head_h, row_h = 24, 86, 34, 46, 30
    W = M * 2 + sum(widths)
    n = len(rows) + (1 if summary else 0)
    H = M + title_h + legend_h + head_h + row_h * max(n, 1) + 40 + M
    img = Image.new("RGB", (W, H), (245, 245, 245))
    d = ImageDraw.Draw(img)

    d.text((M, M), f"{meta['store_name']} ({meta['store_code']})  ·  {meta['supplier']}", font=f_title, fill=DARK_BLUE)
    span = f"{days[0]:%d %b %Y} – {days[-1]:%d %b %Y}"
    d.text((M, M + 38), f"Last {len(days)} days sales  ·  {span}  ·  {len(rows)} products", font=f_sub, fill=MUTED)

    # Legend.
    y = M + title_h
    x = M
    for color, label in ((LIGHT_GREEN, "Sold that day"), (LIGHT_YELLOW, "7-day sale"), (RED, "Nil stock"),
                         (ORANGE, "Stock < 7-day sale"), (LIGHT_PINK, "Return"),
                         (LIGHT_GRAY, "Not in this store")):
        d.rectangle((x, y + 4, x + 18, y + 20), fill=color, outline=GRID)
        d.text((x + 24, y + 4), label, font=f_legend, fill=INK)
        x += 24 + int(d.textlength(label, font=f_legend)) + 22

    # Header.
    y = M + title_h + legend_h
    x = M
    for key, w in zip(keys, widths):
        d.rectangle((x, y, x + w, y + head_h), fill=LIGHT_STEEL_BLUE, outline=GRID)
        if len(key) == 10 and key[4] == "-":
            day = datetime.date.fromisoformat(key)
            for text, font, dy in ((f"{day:%b %d}".upper(), f_head, 7), (f"{day:%a}", f_head_s, 26)):
                d.text((x + (w - d.textlength(text, font=font)) / 2, y + dy), text, font=font, fill=INK)
        else:
            d.text((x + 8, y + 15), key, font=f_head, fill=INK)
        x += w
    y += head_h

    def draw_row(row, y, base, bold_all=False):
        x = M
        for key, w in zip(keys, widths):
            bg, fg, bold = cell_style(row, key) if not bold_all else (None, DARK_BLUE, True)
            d.rectangle((x, y, x + w, y + row_h), fill=bg or base, outline=GRID)
            v = row.get(key)
            if key in ("ProductCode", "ProductName"):
                text = "" if v is None else str(v)
                font = f_cell_b if bold_all else f_cell
                while key == "ProductName" and text and d.textlength(text, font=font) > w - 14:
                    text = text[:-1]
                d.text((x + 8, y + 7), text, font=font, fill=fg)
            else:
                text = _qty(v) if row.get("InStore", True) else ("—" if key == "Stock" else "")
                font = f_cell_b if bold else f_cell
                d.text((x + w - 8 - d.textlength(text, font=font), y + 7), text, font=font, fill=fg)
            x += w

    for i, row in enumerate(rows):
        draw_row(row, y, LIGHT_CYAN if i % 2 else (255, 255, 255))
        y += row_h
    if summary:
        draw_row(summary, y, BEIGE, bold_all=True)
        y += row_h

    d.text((M, y + 12), f"Generated {datetime.datetime.now():%d %b %Y %I:%M %p}  ·  product list: "
                        f"{meta['warehouse']} {meta['supplier']}", font=f_legend, fill=MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def image_name(result):
    return f"{result['meta']['store_code']}_RG_7day_{result['meta']['to']}.png"
