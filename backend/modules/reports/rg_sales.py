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
import json
import logging
from pathlib import Path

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
    """The store's WhatsApp group (or first contact) from Order Automation;
    failing that, a saved WhatsApp group named for the store ("NMV GROUP" --
    NMV has its group saved in WhatsApp Profiles but no ORDER_GENERATED link)."""
    try:
        from modules.legacy_order import auto_order_entry

        targets = auto_order_entry.get_message_setting(store_code, GROUP_MESSAGE_TYPE)["targets"]
        if targets:
            return targets[0]["name"]
    except Exception:
        logger.exception("[RG_SALES] group lookup failed for %s", store_code)
    try:
        from modules.whatsapp import service as wa

        code = str(store_code or "").strip().upper()
        for t in wa._load_targets():
            name = " ".join(str(t.get("target_name") or "").split())
            if (t.get("target_kind") == "group" and t.get("is_active") and t.get("can_send")
                    and name.upper().split(" ")[0] == code):
                return name
    except Exception:
        logger.exception("[RG_SALES] saved-group lookup failed for %s", store_code)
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
               + [{"key": "SaleQty", "label": "7-Day Sale", "align": "right", "format": "int"},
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
# Muted conditional colours (Excel-style tint + dark text) so a mostly unsold
# sheet doesn't turn into a wall of red; column groups carry their own header
# colour and body tint, split by thick rules, inside a thick outer border.
INK, MUTED, WHITE = (20, 24, 31), (110, 118, 130), (255, 255, 255)
GRID, RULE = (205, 210, 218), (45, 55, 72)
ROW_A, ROW_B = (255, 255, 255), (246, 248, 250)
NAME_A, NAME_B = (250, 251, 253), (240, 243, 247)   # product column
TOTAL_A, TOTAL_B = (255, 250, 230), (252, 244, 214)  # 7-day sale column
STOCK_A, STOCK_B = (236, 244, 253), (224, 236, 250)  # stock column
HEAD = {"name": ((70, 90, 120), WHITE), "day": ((176, 196, 222), INK),
        "total": ((233, 211, 120), INK), "stock": ((140, 180, 225), INK), "remarks": ((210, 214, 222), INK)}

GREEN = ((198, 239, 206), (0, 97, 0))          # sold that day
ROSE = ((255, 236, 238), (156, 0, 6))          # no-sale row, quiet
SOFT_RED = ((255, 199, 206), (156, 0, 6))      # no-sale total / stock
PEACH = ((252, 213, 180), (151, 71, 6))        # nil stock
AMBER = ((255, 235, 156), (130, 85, 0))        # stock below the week's sale
RETURN = ((214, 230, 250), (0, 64, 133))       # net return (negative qty)
EXPIRY = ((236, 218, 245), (100, 30, 110))     # short expiry / expired remark
TOTAL_ROW = ((232, 236, 242), (20, 40, 90))


def _is_day(key):
    return len(key) == 10 and key[4] == "-"


def _kind(key):
    if key in ("ProductCode", "ProductName"):
        return "name"
    if _is_day(key):
        return "day"
    return {"SaleQty": "total", "Stock": "stock"}.get(key, "remarks")


def cell_style(row, key):
    """(background or None, text colour, bold) for one cell -- the web grid
    follows the same rules (ReportsPage eyrusCellClass)."""
    dead = row.get("Dead")
    kind = _kind(key)
    if kind == "remarks":
        if row.get("Expiry"):
            return EXPIRY[0], EXPIRY[1], True
        return (ROSE[0] if dead else None), (ROSE[1] if dead else INK), False
    if kind == "name":
        if dead:
            return ROSE[0], ROSE[1], key == "ProductName"
        return None, INK, key == "ProductName"
    if dead:
        return (SOFT_RED[0], SOFT_RED[1], True) if kind in ("total", "stock") else (ROSE[0], ROSE[1], False)
    q = row.get(key) or 0
    if kind == "stock":
        if q <= 0:
            return PEACH[0], PEACH[1], True
        if q < (row.get("SaleQty") or 0):
            return AMBER[0], AMBER[1], True
        return None, INK, True
    if q < 0:
        return RETURN[0], RETURN[1], True
    if kind == "total":
        return None, INK, q > 0
    return (GREEN[0], GREEN[1], True) if q > 0 else (None, MUTED, False)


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


def _base(kind, odd):
    if kind == "name":
        return NAME_B if odd else NAME_A
    if kind == "total":
        return TOTAL_B if odd else TOTAL_A
    if kind == "stock":
        return STOCK_B if odd else STOCK_A
    return ROW_B if odd else ROW_A


def render(result):
    """PNG bytes of one store's sheet."""
    from PIL import Image, ImageDraw

    meta, rows, summary = result["meta"], result["rows"], result["summary"]
    days = [datetime.date.fromisoformat(k) for k in meta["days"]]
    f_title, f_sub, f_head, f_head_s = _font(30, True), _font(17), _font(16, True), _font(12)
    f_cell, f_cell_b, f_legend = _font(16), _font(16, True), _font(15)

    widths = [120, 440] + [88] * len(days) + [110, 96, 560]
    keys = ["ProductCode", "ProductName"] + meta["days"] + ["SaleQty", "Stock", "Remarks"]
    M, title_h, legend_h, head_h, line_h, pad = 28, 96, 40, 52, 20, 9
    W = M * 2 + sum(widths)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    rem_w = widths[-1] - 16
    heights = [max(1, len(_wrap(probe, r.get("Remarks"), f_cell_b if r.get("Expiry") else f_cell, rem_w))) * line_h
               + pad * 2 for r in rows]
    sum_h = line_h + pad * 2
    H = M + title_h + legend_h + head_h + sum(heights) + (sum_h if summary else 0) + 48 + M
    img = Image.new("RGB", (W, H), (245, 246, 248))
    d = ImageDraw.Draw(img)

    d.text((M, M), f"{meta['store_name']} ({meta['store_code']})  ·  {meta['supplier']}", font=f_title, fill=(20, 40, 90))
    span = f"{days[0]:%d %b %Y} – {days[-1]:%d %b %Y}"
    d.text((M, M + 44), f"Last {len(days)} days sales  ·  {span}  ·  {meta['listed']} products  ·  "
                        f"{meta['no_sale']} with stock but no sale  ·  {meta['skipped']} left out "
                        f"(nil stock / not carried)", font=f_sub, fill=MUTED)

    y = M + title_h
    x = M
    for (bg, fg), label in ((GREEN, "Sold that day"), (ROSE, "No sale in 7 days, stock on hand"),
                            (PEACH, "Nil stock"), (AMBER, "Stock < 7-day sale"), (RETURN, "Return"),
                            (EXPIRY, f"Short expiry (≤{meta['short_expiry_days']} days) / expired")):
        d.rectangle((x, y + 5, x + 20, y + 23), fill=bg, outline=fg)
        d.text((x + 27, y + 5), label, font=f_legend, fill=INK)
        x += 27 + int(d.textlength(label, font=f_legend)) + 24

    top = y = M + title_h + legend_h
    x = M
    for key, w in zip(keys, widths):
        bg, fg = HEAD[_kind(key)]
        d.rectangle((x, y, x + w, y + head_h), fill=bg, outline=GRID)
        if _is_day(key):
            day = datetime.date.fromisoformat(key)
            for text, font, dy in ((f"{day:%b %d}".upper(), f_head, 8), (f"{day:%a}", f_head_s, 30)):
                d.text((x + (w - d.textlength(text, font=font)) / 2, y + dy), text, font=font, fill=fg)
        elif key in ("SaleQty", "Stock"):
            label = "7-Day Sale" if key == "SaleQty" else "Stock"
            d.text((x + (w - d.textlength(label, font=f_head)) / 2, y + 17), label, font=f_head, fill=fg)
        else:
            d.text((x + 8, y + 17), key, font=f_head, fill=fg)
        x += w
    y += head_h

    def draw_row(row, y, h, odd, total=False):
        x = M
        for key, w in zip(keys, widths):
            bg, fg, bold = (TOTAL_ROW[0], TOTAL_ROW[1], True) if total else cell_style(row, key)
            d.rectangle((x, y, x + w, y + h), fill=bg or _base(_kind(key), odd), outline=GRID)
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
        draw_row(row, y, h, i % 2 == 1)
        y += h
    if summary:
        draw_row(summary, y, sum_h, False, total=True)
        d.line((M, y, W - M, y), fill=RULE, width=3)
        y += sum_h

    # Group rules (product | days | 7-day sale | stock | remarks), header rule,
    # thick outer border.
    x = M
    for i, key in enumerate(keys[:-1]):
        x += widths[i]
        if _kind(key) != _kind(keys[i + 1]):
            d.line((x, top, x, y), fill=RULE, width=3)
    d.line((M, top + head_h, W - M, top + head_h), fill=RULE, width=3)
    d.rectangle((M - 2, top - 2, W - M + 2, y + 2), outline=RULE, width=4)

    d.text((M, y + 18), f"Generated {datetime.datetime.now():%d %b %Y %I:%M %p}  ·  product list: "
                        f"{meta['warehouse']} {meta['supplier']}", font=f_legend, fill=MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def image_name(result):
    return f"{result['meta']['store_code']}_RG_7day_{result['meta']['to']}.png"


# ---- RG Life Sales: periodic / daily, store-wise + summary --------------------
# Same product list and store matching as the 7-day sheet, over any date range.
# Value = Transactionamount, margin = value - CostOfSales (% on sale), valid
# (TransactionValidity = 0) lines only; returns net off as negative qty/value.
SALES_VIEWS = ("summary", "daily", "products")
SALES_MEASURES = {"value": ("Value", "money"), "qty": ("Qty", "int"), "margin": ("Margin", "money")}
MAX_SPAN_DAYS = 366


def _col(key, label, align="right", fmt=None):
    return {"key": key, "label": label, "align": align, "format": fmt}


def _pct(part, whole):
    return round(part / whole * 100, 1) if whole else None


def _figures(qty, value, cost):
    margin = value - cost
    return {"Qty": qty, "Value": round(value, 2), "Cost": round(cost, 2), "Margin": round(margin, 2),
            "MarginPct": _pct(margin, value)}


_FIGURE_COLS = [_col("Qty", "Qty", fmt="int"), _col("Value", "Sale Value", fmt="money"),
                _col("Cost", "Cost", fmt="money"), _col("Margin", "Margin", fmt="money"),
                _col("MarginPct", "Margin %")]


def _total(items):
    """(qty, value, cost) summed over [qty, value, cost] accumulators."""
    q = v = k = 0.0
    for a in items:
        q, v, k = q + a[0], v + a[1], k + a[2]
    return q, v, k


def sales_report(tenant_id, from_date, to_date, view="summary", store_id=None, measure="value"):
    """RG LIFESCIENCES sales for a period: store summary, day by day, or
    product by product -- every retail store (store_id empty) or one store.
    With all stores, the daily / product views show one column per store of
    the chosen measure (value, qty or margin) next to the totals."""
    if view not in SALES_VIEWS:
        raise HTTPException(status_code=400, detail=f"view must be one of {', '.join(SALES_VIEWS)}")
    if measure not in SALES_MEASURES:
        raise HTTPException(status_code=400, detail=f"measure must be one of {', '.join(SALES_MEASURES)}")
    try:
        start, end = datetime.date.fromisoformat(from_date), datetime.date.fromisoformat(to_date)
    except (TypeError, ValueError):
        raise HTTPException(status_code=400, detail="from and to must be YYYY-MM-DD dates")
    if end < start:
        raise HTTPException(status_code=400, detail="To date is before From date")
    if (end - start).days + 1 > MAX_SPAN_DAYS:
        raise HTTPException(status_code=400, detail=f"Date range is limited to {MAX_SPAN_DAYS} days")
    days = [start + datetime.timedelta(days=i) for i in range((end - start).days + 1)]

    wh, all_stores = _stores(tenant_id)
    if store_id:
        picked = [s for s in all_stores if s["store_id"].upper() == str(store_id).upper()]
        if not picked:
            raise HTTPException(status_code=404, detail="Store not found in this tenant")
    else:
        picked = [s for s in all_stores if not s["is_warehouse"]]

    codes = repo.supplier_codes(tenant_id, wh["store_id"], SUPPLIER_GSTIN, SUPPLIER_NAME_LIKE)
    products = repo.supplier_products(tenant_id, wh["store_id"], codes)
    wh_codes = [int(p["ProductCode"]) for p in products]
    names = {int(p["ProductCode"]): p["ProductName"] for p in products}
    retail_ids = [s["store_id"] for s in picked if not s["is_warehouse"]]
    resolved = matching.resolve_many(tenant_id, wh["store_id"], wh_codes, retail_ids) if retail_ids else {}

    # facts[store][(wh_code, day)] = [qty, value, cost]; bills[store][day]
    facts, bills = {}, {}
    for s in picked:
        sid = s["store_id"].upper()
        if s["is_warehouse"]:
            owner = {c: c for c in wh_codes}
        else:
            owner = {code: c for c in wh_codes
                     for code, _ in resolved.get(c, {}).get(sid, {}).get("codes", [])}
        lines, day_bills = repo.sales_lines(tenant_id, s["store_id"], owner.keys(), start, end)
        mine = facts[s["store_code"]] = {}
        for (lc, d), fig in lines.items():
            acc = mine.setdefault((owner[lc], d), [0.0, 0.0, 0.0])
            for i in range(3):
                acc[i] += fig[i]
        bills[s["store_code"]] = day_bills

    store_codes = [s["store_code"] for s in picked]
    single = len(picked) == 1
    m_label, m_fmt = SALES_MEASURES[measure]

    def measure_of(items):
        q, v, k = _total(items)
        return {"qty": q, "value": round(v, 2), "margin": round(v - k, 2)}[measure]

    def store_cols():
        return [_col(f"s_{sc}", f"{sc} {m_label}", fmt=m_fmt) for sc in store_codes]

    def sold(pred):
        return len({c for sc in store_codes for (c, d), a in facts[sc].items() if a[0] > 0 and pred(c, d)})

    grand = _total(a for sc in store_codes for a in facts[sc].values())

    if view == "summary":
        rows = []
        for s in picked:
            f = facts[s["store_code"]]
            q, v, k = _total(f.values())
            rows.append({"Store": s["store_code"], "StoreName": s["store_name"],
                         "Products": len({c for (c, _), a in f.items() if a[0] > 0}),
                         "Bills": sum(bills[s["store_code"]].values()), **_figures(q, v, k),
                         "AvgDay": round(v / len(days), 2), "Share": _pct(v, grand[1])})
        columns = ([_col("Store", "Store", "left"), _col("StoreName", "Store Name", "left"),
                    _col("Products", "Products Sold", fmt="int"), _col("Bills", "Bills", fmt="int")]
                   + _FIGURE_COLS + [_col("AvgDay", "Avg Sale / Day", fmt="money"), _col("Share", "Share %")])
        summary = {"Store": "Total", "Products": sold(lambda c, d: True),
                   "Bills": sum(r["Bills"] for r in rows), **_figures(*grand),
                   "AvgDay": round(grand[1] / len(days), 2), "Share": 100.0 if grand[1] else None}

    elif view == "daily":
        by_day = {}
        for sc in store_codes:
            for (_, dd), a in facts[sc].items():
                by_day.setdefault(dd, {}).setdefault(sc, []).append(a)
        rows = []
        for d in days:
            per = {sc: by_day.get(d, {}).get(sc, []) for sc in store_codes}
            row = {"Date": d.isoformat(), "Day": f"{d:%a}"}
            if single:
                row["Products"] = sold(lambda c, dd: dd == d)
                row["Bills"] = bills[store_codes[0]].get(d, 0)
            else:
                row.update({f"s_{sc}": measure_of(per[sc]) for sc in store_codes})
            row.update(_figures(*_total(a for items in per.values() for a in items)))
            rows.append(row)
        lead = ([_col("Products", "Products Sold", fmt="int"), _col("Bills", "Bills", fmt="int")]
                if single else store_cols())
        columns = [_col("Date", "Date", "left", "date"), _col("Day", "Day", "left")] + lead + _FIGURE_COLS
        summary = {"Day": "Total", **_figures(*grand)}
        if single:
            summary["Products"] = sold(lambda c, d: True)
            summary["Bills"] = sum(bills[store_codes[0]].values())
        else:
            summary.update({f"s_{sc}": measure_of(facts[sc].values()) for sc in store_codes})

    else:  # products: one row per RG product sold, store-wise
        rows = []
        for c in wh_codes:
            per = {sc: [a for (cc, _), a in facts[sc].items() if cc == c] for sc in store_codes}
            if not any(per.values()):
                continue
            row = {"ProductCode": c, "ProductName": names[c]}
            if single:
                row["DaysSold"] = len({d for (cc, d), a in facts[store_codes[0]].items() if cc == c and a[0] > 0})
            else:
                row.update({f"s_{sc}": measure_of(per[sc]) if per[sc] else None for sc in store_codes})
            row.update(_figures(*_total(a for items in per.values() for a in items)))
            rows.append(row)
        rows.sort(key=lambda r: -r["Value"])
        lead = [_col("DaysSold", "Days Sold", fmt="int")] if single else store_cols()
        columns = ([_col("ProductCode", f"{wh['store_code']} Code", "left"), _col("ProductName", "Product", "left")]
                   + lead + _FIGURE_COLS)
        summary = {"ProductName": f"Total ({len(rows)} products)", **_figures(*grand)}
        if not single:
            summary.update({f"s_{sc}": measure_of(facts[sc].values()) for sc in store_codes})

    view_label = {"summary": "Store Summary", "daily": "Daily", "products": "Product-wise"}[view]
    return {
        "report": "rg-sales",
        "title": f"RG Life Sales · {view_label} · {store_codes[0] if single else 'All stores'}",
        "columns": columns,
        "rows": rows,
        "summary": summary if rows else None,
        "meta": {"supplier": SUPPLIER_LABEL, "warehouse": wh["store_code"], "stores": store_codes,
                 "view": view, "measure": measure, "from": start.isoformat(), "to": end.isoformat(),
                 "days": len(days), "products_listed": len(products)},
    }


# ---- RG Life Sales image + MD WhatsApp -----------------------------------------
# The on-screen view as a PNG (download / WhatsApp), and a saved MD mobile the
# report goes to straight from HO's WhatsApp (no WhatsApp Web on the user's PC).
SALES_SETTINGS_FILE = Path(__file__).resolve().parents[2] / "storage" / "reports" / "rg_sales.json"
FIGURE_KEYS = ("Value", "Cost", "Margin")   # tinted money group in the image


def _inr(v, money=True):
    """12,34,567.89 (Indian grouping); money -> 2 decimals with the ₹ sign."""
    if v is None or v == "":
        return "—" if money else ""
    v = float(v)
    sign = "-" if v < 0 else ""
    whole, frac = f"{abs(v):.2f}".split(".") if money else (f"{abs(round(v)):d}", "")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    text = ",".join(groups + [tail])
    return f"{sign}₹{text}.{frac}" if money else f"{sign}{text}"


def _text(v, col):
    fmt = col.get("format")
    if fmt == "money":
        return _inr(v)
    if fmt == "int":
        return _inr(v, money=False)
    if fmt == "date" and v:
        return f"{datetime.date.fromisoformat(str(v)[:10]):%d %b %Y}"
    if col["key"] in ("MarginPct", "Share"):
        return "" if v is None else f"{float(v):.1f}%"
    return "" if v is None else str(v)


def sales_render(result):
    """PNG bytes of an RG Life Sales result (any view)."""
    from PIL import Image, ImageDraw

    meta, cols, rows, summary = result["meta"], result["columns"], result["rows"], result["summary"]
    f_title, f_sub, f_head, f_cell, f_cell_b = _font(28, True), _font(17), _font(15, True), _font(16), _font(16, True)
    probe = ImageDraw.Draw(Image.new("RGB", (1, 1)))
    body = rows + ([summary] if summary else [])
    widths = []
    for c in cols:
        w = probe.textlength(c["label"], font=f_head)
        for r in body:
            w = max(w, probe.textlength(_text(r.get(c["key"]), c), font=f_cell_b))
        widths.append(int(min(w, 460)) + 24)

    M, title_h, head_h, row_h = 28, 92, 40, 32
    W = max(M * 2 + sum(widths), 900)
    H = M + title_h + head_h + row_h * len(body) + 48 + M
    img = Image.new("RGB", (W, H), (245, 246, 248))
    d = ImageDraw.Draw(img)

    d.text((M, M), result["title"].replace("RG Life Sales", f"{SUPPLIER_LABEL} Sales"), font=f_title, fill=(20, 40, 90))
    start, end = datetime.date.fromisoformat(meta["from"]), datetime.date.fromisoformat(meta["to"])
    d.text((M, M + 42), f"{start:%d %b %Y} – {end:%d %b %Y}  ·  {meta['days']} day{'s' if meta['days'] > 1 else ''}"
                        f"  ·  margin = sale value − cost of sales", font=f_sub, fill=MUTED)

    top = y = M + title_h
    x = M
    for c, w in zip(cols, widths):
        bg, fg = HEAD["total"] if c["key"] in FIGURE_KEYS else HEAD["name"] if c["align"] == "left" else HEAD["day"]
        d.rectangle((x, y, x + w, y + head_h), fill=bg, outline=GRID)
        tw = d.textlength(c["label"], font=f_head)
        d.text((x + 10 if c["align"] == "left" else x + w - 10 - tw, y + 11), c["label"], font=f_head, fill=fg)
        x += w
    y += head_h

    for i, r in enumerate(body):
        total = summary is not None and i == len(body) - 1
        x = M
        for c, w in zip(cols, widths):
            if total:
                bg, fg, font = TOTAL_ROW[0], TOTAL_ROW[1], f_cell_b
            else:
                odd = i % 2 == 1
                bg = (TOTAL_B if odd else TOTAL_A) if c["key"] in FIGURE_KEYS else (ROW_B if odd else ROW_A)
                v = r.get(c["key"])
                neg = isinstance(v, (int, float)) and v < 0
                fg = RETURN[1] if neg else INK
                font = f_cell_b if c["key"] in ("Value", "Margin", "Store", "ProductName") else f_cell
            d.rectangle((x, y, x + w, y + row_h), fill=bg, outline=GRID)
            text = _text(r.get(c["key"]), c)
            while text and d.textlength(text, font=font) > w - 16:
                text = text[:-1]
            tw = d.textlength(text, font=font)
            d.text((x + 10 if c["align"] == "left" else x + w - 10 - tw, y + 7), text, font=font, fill=fg)
            x += w
        y += row_h
    if summary:
        d.line((M, y - row_h, M + sum(widths), y - row_h), fill=RULE, width=3)
    d.line((M, top + head_h, M + sum(widths), top + head_h), fill=RULE, width=3)
    d.rectangle((M - 2, top - 2, M + sum(widths) + 2, y + 2), outline=RULE, width=4)
    d.text((M, y + 18), f"Generated {datetime.datetime.now():%d %b %Y %I:%M %p}  ·  product list: "
                        f"{meta['warehouse']} {meta['supplier']}", font=_font(15), fill=MUTED)
    out = io.BytesIO()
    img.save(out, "PNG", optimize=True)
    return out.getvalue()


def sales_image_name(result):
    m = result["meta"]
    scope = m["stores"][0] if len(m["stores"]) == 1 else "ALL"
    return f"RG_Sales_{m['view']}_{scope}_{m['from']}_{m['to']}.png"


def sales_caption(result):
    m = result["meta"]
    s = result["summary"] or {}
    start, end = datetime.date.fromisoformat(m["from"]), datetime.date.fromisoformat(m["to"])
    return (f"{result['title'].replace('RG Life Sales', SUPPLIER_LABEL + ' Sales')} | {start:%d %b} – {end:%d %b %Y}"
            f" | Sale {_inr(s.get('Value'))} · Cost {_inr(s.get('Cost'))} · Margin {_inr(s.get('Margin'))}"
            f" ({_text(s.get('MarginPct'), {'key': 'MarginPct'})})")


def _phone(raw):
    """Digits with the country code (a 10-digit Indian mobile gets 91)."""
    digits = "".join(ch for ch in str(raw or "") if ch.isdigit())
    if len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    return "91" + digits if len(digits) == 10 else digits


def sales_settings():
    try:
        data = json.loads(SALES_SETTINGS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = {}
    return {"md_name": data.get("md_name") or "MD", "md_phone": data.get("md_phone") or ""}


def save_sales_settings(md_name, md_phone, actor=None):
    phone = _phone(md_phone)
    if md_phone and len(phone) < 11:
        raise HTTPException(status_code=400, detail="Enter the MD's mobile number with 10 digits")
    data = {"md_name": (md_name or "MD").strip()[:60], "md_phone": phone,
            "updated_by": actor, "updated_at": datetime.datetime.now().isoformat(timespec="seconds")}
    SALES_SETTINGS_FILE.parent.mkdir(parents=True, exist_ok=True)
    SALES_SETTINGS_FILE.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return sales_settings()


def send_to_md(result):
    """Send the report image to the saved MD mobile from HO's WhatsApp."""
    from modules.legacy_order import order_notice
    from modules.whatsapp import service as wa

    md = sales_settings()
    if not md["md_phone"]:
        raise HTTPException(status_code=400, detail="Save the MD's mobile number first")
    if not order_notice.ho_can_send():
        raise HTTPException(status_code=503, detail="This server's WhatsApp is not linked or not ready to send")
    r = wa.send_to_chat(order_notice._ho_profile_id(), md["md_phone"], sales_caption(result),
                        attachment_name=sales_image_name(result), attachment_content=sales_render(result))
    if (r or {}).get("status") != "sent":
        detail = (r or {}).get("error") or (r or {}).get("message") or "WhatsApp could not send the image"
        raise HTTPException(status_code=502, detail=str(detail))
    logger.info("[RG_SALES] %s sent to %s (%s)", sales_image_name(result), md["md_name"], md["md_phone"])
    return {"sent_to": md["md_name"], "phone": md["md_phone"]}
