"""EYRUS / RG LIFESCIENCES 7-day sales, store by store.

The product list is the warehouse's (NMW): its active products whose supplier
is RG LIFESCIENCES, found by GSTIN. Each retail store's own code for every
product comes from the shared warehouse->store matcher (mapping -> name ->
fuzzy, supplier_purchase_analysis.matching).

Per store: valid sale qty for each of the last 7 days (today included), the
7-day total, current stock and a remarks column (no sale, nil / low stock,
returns, short expiry, expired). Left out (owner rules 2026-12-06): a
product the store does not carry, and one with no stock in the store when
NMW has none either or the store sold none in the last 15 days. render() draws the sheet as a PNG with the legacy
WinForms DataGridView colours, for download and for the store's WhatsApp group
(the group linked to ORDER_GENERATED in Order Automation)."""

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
SKIP_DAYS = 15            # no stock and no sale in this many days -> not listed
SHORT_EXPIRY_DAYS = 90    # same window as the Non-Moving near-expiry
GROUP_MESSAGE_TYPE = "ORDER_GENERATED"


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


def _qty(v):
    if v is None:
        return "—"
    return str(int(v)) if float(v).is_integer() else f"{v:.1f}"


def _remarks(row, sale15, exp):
    """The points shown in the Remarks column."""
    stock, sold = row["Stock"], row["SaleQty"]
    out = []
    if row["Dead"]:
        out.append(f"No sale in 7 days, stock {_qty(stock)}" if sale15 > 0
                   else f"No sale in {SKIP_DAYS} days, stock {_qty(stock)}")
    elif stock <= 0:
        out.append("Nil stock – reorder")
    elif stock < sold:
        cover = max(1, round(stock / (sold / DAYS)))
        out.append(f"Low stock – about {cover} day{'s' if cover > 1 else ''} cover")
    returns = -sum(row[k] for k in row["_days"] if row[k] < 0)
    if returns > 0:
        out.append(f"Return {_qty(returns)}")
    if exp.get("short_qty"):
        out.append(f"Short expiry {_qty(exp['short_qty'])} by {exp['short_first']:%b %Y}")
    if exp.get("expired_qty"):
        out.append(f"Expired {_qty(exp['expired_qty'])} in stock")
    return out


def build(tenant_id, store_id):
    wh, all_stores = _stores(tenant_id)
    store = next((s for s in all_stores if s["store_id"].upper() == str(store_id).upper()), None)
    if not store:
        raise HTTPException(status_code=404, detail="Store not found in this tenant")
    today = datetime.date.today()
    days = [today - datetime.timedelta(days=i) for i in range(DAYS - 1, -1, -1)]
    day_keys = [d.isoformat() for d in days]
    since = today - datetime.timedelta(days=SKIP_DAYS - 1)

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
    sales, stock, expiry = repo.sheet_facts(tenant_id, store["store_id"], all_codes, since, today,
                                            today + datetime.timedelta(days=SHORT_EXPIRY_DAYS))

    rows, skipped = [], 0
    totals = {k: 0.0 for k in day_keys}
    for p in products:
        mine = local.get(int(p["ProductCode"]), [])
        st = sum(stock.get(c, 0.0) for c in mine)
        sale15 = sum(q for (c, _), q in sales.items() if c in mine and q > 0)
        if not mine or (st <= 0 and (sale15 <= 0 or float(p["Stock"] or 0) <= 0)):
            skipped += 1
            continue
        row = {"ProductCode": mine[0], "ProductName": p["ProductName"], "_days": day_keys}
        for d, k in zip(days, day_keys):
            row[k] = sum(sales.get((c, d), 0.0) for c in mine)
            totals[k] += row[k]
        row["SaleQty"] = sum(row[k] for k in day_keys)
        row["Stock"] = st
        row["Dead"] = st > 0 and not any(row[k] > 0 for k in day_keys)
        exp = {}
        for c in mine:
            e = expiry.get(c)
            if e:
                exp["expired_qty"] = exp.get("expired_qty", 0) + e["expired_qty"]
                exp["short_qty"] = exp.get("short_qty", 0) + e["short_qty"]
                if e["short_first"] and (not exp.get("short_first") or e["short_first"] < exp["short_first"]):
                    exp["short_first"] = e["short_first"]
        row["Expiry"] = bool(exp.get("short_qty") or exp.get("expired_qty"))
        row["Remarks"] = " • ".join(_remarks(row, sale15, exp))
        del row["_days"]
        rows.append(row)

    columns = ([{"key": "ProductCode", "label": "ProductCode", "align": "left", "format": None},
                {"key": "ProductName", "label": "ProductName", "align": "left", "format": None}]
               + [{"key": k, "label": d.strftime("%b %d"), "align": "right", "format": "int"}
                  for d, k in zip(days, day_keys)]
               + [{"key": "SaleQty", "label": "SaleQty", "align": "right", "format": "int"},
                  {"key": "Stock", "label": "Stock", "align": "right", "format": "int"},
                  {"key": "Remarks", "label": "Remarks", "align": "left", "format": None}])
    summary = {"ProductName": "Total", **totals, "SaleQty": sum(totals.values()),
               "Stock": sum(r["Stock"] for r in rows),
               "Remarks": f"{sum(r['Dead'] for r in rows)} no sale · {sum(r['Expiry'] for r in rows)} expiry"} if rows else None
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
                 "listed": len(rows), "skipped": skipped, "skip_days": SKIP_DAYS,
                 "no_sale": sum(r["Dead"] for r in rows),
                 "short_expiry_days": SHORT_EXPIRY_DAYS},
    }


# ---- image -------------------------------------------------------------------
# Legacy DataGridView colours (System.Drawing.Color names).
LIGHT_STEEL_BLUE = (176, 196, 222)   # header
LIGHT_CYAN = (224, 255, 255)         # alternate rows
LIGHT_GREEN = (144, 238, 144)        # sold that day
LIGHT_YELLOW = (255, 255, 224)       # 7-day total
RED = (255, 0, 0)                    # no sale in 7 days with stock on hand
MISTY_ROSE = (255, 210, 210)         # remarks of a no-sale row
DARK_ORANGE = (255, 140, 0)          # nil stock
GOLD = (255, 215, 0)                 # stock below the week's sale
LIGHT_PINK = (255, 182, 193)         # net return (negative qty)
PLUM = (221, 160, 221)               # remarks with short expiry / expired stock
BEIGE = (245, 245, 220)              # total row
DARK_BLUE = (0, 0, 139)
WHITE = (255, 255, 255)
GRID = (192, 192, 192)
INK, MUTED = (20, 24, 31), (90, 98, 110)


def _is_day(key):
    return len(key) == 10 and key[4] == "-"


def cell_style(row, key):
    """(background, text colour, bold) for one cell -- the web grid follows the
    same rules (ReportsPage eyrusCellClass)."""
    dead = row.get("Dead")
    if key == "Remarks":
        if row.get("Expiry"):
            return PLUM, INK, True
        return (MISTY_ROSE if dead else None), INK, False
    if dead and key != "ProductCode":   # the whole week, total and stock in red
        return RED, WHITE, True
    if key == "Stock":
        stock, sold = row.get("Stock") or 0, row.get("SaleQty") or 0
        if stock <= 0:
            return DARK_ORANGE, WHITE, True
        if stock < sold:
            return GOLD, INK, True
        return None, INK, False
    if key == "SaleQty" or _is_day(key):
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


def _wrap(d, text, font, width):
    """Lines of text that fit width (word wrap)."""
    lines, line = [], ""
    for word in (text or "").split(" "):
        trial = f"{line} {word}".strip()
        if line and d.textlength(trial, font=font) > width:
            lines.append(line)
            line = word
        else:
            line = trial
    if line:
        lines.append(line)
    return lines or [""]


def render(result):
    """PNG bytes of one store's sheet."""
    from PIL import Image, ImageDraw

    meta, rows, summary = result["meta"], result["rows"], result["summary"]
    days = [datetime.date.fromisoformat(k) for k in meta["days"]]
    f_title, f_sub, f_head, f_head_s = _font(30, True), _font(17), _font(16, True), _font(12)
    f_cell, f_cell_b, f_legend = _font(16), _font(16, True), _font(15)

    widths = [120, 440] + [88] * len(days) + [100, 92, 560]
    keys = ["ProductCode", "ProductName"] + meta["days"] + ["SaleQty", "Stock", "Remarks"]
    M, title_h, legend_h, head_h, line_h, pad = 28, 96, 40, 52, 20, 9
    W = M * 2 + sum(widths)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    rem_w = widths[-1] - 16
    # Remarks wrap: one point per line where the line is full.
    heights = [max(1, len(_wrap(probe, r.get("Remarks"), f_cell_b if r.get("Expiry") else f_cell, rem_w))) * line_h
               + pad * 2 for r in rows]
    sum_h = line_h + pad * 2
    H = M + title_h + legend_h + head_h + sum(heights) + (sum_h if summary else 0) + 44 + M
    img = Image.new("RGB", (W, H), (245, 245, 245))
    d = ImageDraw.Draw(img)

    d.text((M, M), f"{meta['store_name']} ({meta['store_code']})  ·  {meta['supplier']}", font=f_title, fill=DARK_BLUE)
    span = f"{days[0]:%d %b %Y} – {days[-1]:%d %b %Y}"
    d.text((M, M + 44), f"Last {len(days)} days sales  ·  {span}  ·  {meta['listed']} products  ·  "
                        f"{meta['no_sale']} with stock but no sale  ·  {meta['skipped']} left out "
                        f"(nil stock / not carried)", font=f_sub, fill=MUTED)

    y = M + title_h
    x = M
    for color, label in ((LIGHT_GREEN, "Sold that day"), (LIGHT_YELLOW, "7-day sale"),
                         (RED, "No sale in 7 days, stock on hand"), (DARK_ORANGE, "Nil stock"),
                         (GOLD, "Stock < 7-day sale"), (LIGHT_PINK, "Return"),
                         (PLUM, f"Short expiry (≤{meta['short_expiry_days']} days) / expired")):
        d.rectangle((x, y + 5, x + 20, y + 23), fill=color, outline=GRID)
        d.text((x + 27, y + 5), label, font=f_legend, fill=INK)
        x += 27 + int(d.textlength(label, font=f_legend)) + 24

    y = M + title_h + legend_h
    x = M
    for key, w in zip(keys, widths):
        d.rectangle((x, y, x + w, y + head_h), fill=LIGHT_STEEL_BLUE, outline=GRID)
        if _is_day(key):
            day = datetime.date.fromisoformat(key)
            for text, font, dy in ((f"{day:%b %d}".upper(), f_head, 8), (f"{day:%a}", f_head_s, 30)):
                d.text((x + (w - d.textlength(text, font=font)) / 2, y + dy), text, font=font, fill=INK)
        else:
            d.text((x + 8, y + 17), key, font=f_head, fill=INK)
        x += w
    y += head_h

    def draw_row(row, y, h, base, total=False):
        x = M
        for key, w in zip(keys, widths):
            bg, fg, bold = (None, DARK_BLUE, True) if total else cell_style(row, key)
            d.rectangle((x, y, x + w, y + h), fill=bg or base, outline=GRID)
            v = row.get(key)
            font = f_cell_b if bold else f_cell
            if key == "Remarks":
                for i, line in enumerate(_wrap(d, v, font, rem_w)):
                    d.text((x + 8, y + pad + i * line_h), line, font=font, fill=fg)
            elif key in ("ProductCode", "ProductName"):
                text = "" if v is None else str(v)
                while text and d.textlength(text, font=font) > w - 14:
                    text = text[:-1]
                d.text((x + 8, y + pad), text, font=font, fill=fg)
            else:
                text = _qty(v)
                d.text((x + w - 8 - d.textlength(text, font=font), y + pad), text, font=font, fill=fg)
            x += w

    for i, (row, h) in enumerate(zip(rows, heights)):
        draw_row(row, y, h, LIGHT_CYAN if i % 2 else WHITE)
        y += h
    if summary:
        draw_row(summary, y, sum_h, BEIGE, total=True)
        y += sum_h

    d.text((M, y + 14), f"Generated {datetime.datetime.now():%d %b %Y %I:%M %p}  ·  product list: "
                        f"{meta['warehouse']} {meta['supplier']}", font=f_legend, fill=MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def image_name(result):
    return f"{result['meta']['store_code']}_RG_7day_{result['meta']['to']}.png"
