"""Tenant Analysis Excel: one workbook per run, same colours as the PDF.
Sheets: Summary, Nil items, Stopped selling, Stock ageing, Rate lines, Own warehouse cheaper,
Possible entry errors, Margin by month, Margin items, Read Me."""
from __future__ import annotations

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from modules.tenant_analysis.engine import CORE, DEFAULT_SECTIONS, shown_in, view

DARK = PatternFill("solid", fgColor="1E5B45")
LIGHT = PatternFill("solid", fgColor="E3EFE8")
COP = PatternFill("solid", fgColor="F8E9DC")
REDF = PatternFill("solid", fgColor="F6DFE2")
_thin = Side(style="thin", color="D9D3C4")
BOX = Border(left=_thin, right=_thin, top=_thin, bottom=_thin)


def _v(v):
    if v is None or isinstance(v, (list, dict, tuple)):
        return None if v is None else str(v)
    if isinstance(v, pd.Timestamp):
        return None if pd.isna(v) else v.to_pydatetime()
    try:
        if pd.isna(v):
            return None
    except (TypeError, ValueError):
        pass
    return v


def sheet(wb, name, recs, widths=None, mark=None, first=False, totals=()):
    sh = wb.active if first else wb.create_sheet(name[:31])
    sh.title = name[:31]
    if not recs:
        sh.cell(1, 1, "No rows")
        return sh
    cols = list(recs[0])
    for i, h in enumerate(cols, 1):
        c = sh.cell(1, i, h)
        c.fill, c.font, c.border = DARK, Font(bold=True, color="FFFFFF", size=9), BOX
        c.alignment = Alignment(wrap_text=True, horizontal="center", vertical="center")
    for r, x in enumerate(recs, 2):
        for i, h in enumerate(cols, 1):
            c = sh.cell(r, i, _v(x[h]))
            c.border, c.font = BOX, Font(size=9)
            if isinstance(c.value, pd.Timestamp) or hasattr(c.value, "strftime"):
                c.number_format = "dd-mm-yyyy"
        for col, fill in (mark(x) if mark else []):
            sh.cell(r, cols.index(col) + 1).fill = fill
    if totals:
        r = len(recs) + 2
        sh.cell(r, 1, "Total").font = Font(bold=True, size=9)
        for h in totals:
            c = sh.cell(r, cols.index(h) + 1, round(sum(float(_v(x[h]) or 0) for x in recs), 2))
            c.font, c.border = Font(bold=True, size=9), BOX
    for i, h in enumerate(cols, 1):
        sh.column_dimensions[get_column_letter(i)].width = (widths or {}).get(h, 13)
    sh.row_dimensions[1].height = 36
    sh.freeze_panes = "C2"
    sh.auto_filter.ref = f"A1:{get_column_letter(len(cols))}{len(recs) + 1}"
    return sh


def _oth(lst, sold_idx=2, label="sold"):
    return "; ".join(f"{o[0]} {o[1]:g} ({'no sale 90d' if o[sold_idx] == 0 else f'{label} {o[sold_idx]:g}'})" for o in lst)


def _sup(lst):
    return "; ".join(f"{o[0]} {o[1]:g}" for o in lst) if isinstance(lst, list) else ""


def build(res, meta, path):
    names = meta.get("names") or {}
    nm = lambda s: names.get(s) or s
    ctx, nil, ageing, rate, mg, summ = res["ctx"], res["nil"], res["ageing"], res["rate"], res["margin"], res["summary"]
    secs = [k for k in (res.get("sections") or list(DEFAULT_SECTIONS)) if shown_in(res.get("settings") or {}, k, "xlsx")]
    wb = Workbook()
    recs = [{"Store": nm(r.st), "Code": r.st, "Type": r.kind, "Stock at cost": round(r.stock_value), "Non-moving 91-180 d": round(r.nonmoving),
             "Dead > 180 d / no sale": round(r.dead), "Expired in stock": round(r.expired), "Expires < 4 months": round(r.exp4),
             "Nil items": int(r.nil_items), "Nil - move from branch": int(r.nil_move), "Outside purchases 90 d": round(r.purchases),
             "Own warehouse purchases 90 d": round(r.own_purchases), "Above best rate": round(r.above_best),
             "Sales 90 d": round(r.sales90), "Gross margin 90 d": round(r.gp90), "Margin %": None if pd.isna(r.gp_pct) else round(r.gp_pct, 2)}
            for r in summ.itertuples()]
    sh = sheet(wb, "Summary", recs, {"Store": 30}, first=True)
    sh.insert_rows(1, 2)
    sh["A1"] = f"{meta.get('tenant_name')} - Tenant Analysis {pd.Timestamp(meta['asof']):%d-%m-%Y}"
    sh["A1"].font = Font(bold=True, size=14, color="1E5B45")
    a_ = pd.Timestamp(meta["asof"])
    sh["A2"] = (f"Stock as on {a_:%d-%m-%Y}; sales, purchases and rates {a_ - pd.Timedelta(days=89):%d-%m-%Y} to {a_:%d-%m-%Y}. "
                "Nexora engine, head-office copy of each store's billing data (read only). " + " ".join(meta.get("notes") or []))
    sh["A2"].font = Font(size=9, color="5E6B63")
    sh.freeze_panes = "B4"
    sh.auto_filter.ref = None

    if "nil" in secs:
        V = view(res, "nil")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        recs = [{"Store": r.st, "Code": r.pc, "Product": r["name"], "MRP": r.mrp, "Regular (2+ bills/week)": "Yes" if r.regular else "",
                 "At zero since": r.get("nil_from"), "Days at zero": None if pd.isna(r.get("nil_days")) else int(r.get("nil_days")),
                 "Supplier stock lists": _sup(r.get("portal")), "Suppliers with stock": len(r.get("portal")) if isinstance(r.get("portal"), list) else 0,
                 "90d qty": r.q90, "90d bills": int(r.b90), "30d qty": r.q30, "Last sold": r.last_sold, "Stock now": r.stock,
                 "Last bought": r.l_grndate, "Last supplier": r.l_sname if pd.notna(r.l_grndate) else "", "Last cost": r.l_cost,
                 "Warehouse stock": "; ".join(f"{o[0]} {o[1]:g}" for o in r.wh_stock), "Other branches": _oth(r.branches),
                 "Branch can move (no sale 90d)": ", ".join(o[0] for o in r.move), "Best source": r.source} for _, r in nil.iterrows()]
        sheet(wb, "Nil items", recs, {"Product": 32, "Last supplier": 28, "Other branches": 40, "Best source": 22, "Supplier stock lists": 34},
              mark=lambda x: [("Other branches", COP)] if x["Branch can move (no sale 90d)"] else [])
        st = V["stopped"]
        recs = [{"Store": r.st, "Code": r.pc, "Product": r["name"], "MRP": r.mrp, "Stock now": r.stock, "Stock value": round(r.value, 2),
                 "Last cost": r.l_cost, "90d qty": r.q90, "90d bills": int(r.b90), "90d sale value": round(r.amt90),
                 "Last sold": r.last_sold, "Last bought": r.l_grndate, "Last supplier": r.l_sname if pd.notna(r.l_grndate) else "",
                 "Stock in other stores": _oth(r.elsewhere) if isinstance(r.get("elsewhere"), list) else "",
                 "Other stores stock qty": r.get("grp_stock", 0), "Other stores stock value": round(r.get("grp_value", 0) or 0)}
                for _, r in st.iterrows()]
        sheet(wb, "Stopped selling", recs, {"Product": 32, "Last supplier": 28, "Stock in other stores": 40},
              totals=("Stock now", "Stock value", "90d qty", "90d bills", "90d sale value", "Other stores stock qty", "Other stores stock value"))
        npd = V.get("nil_period")
        if npd is not None:
            span = f"{pd.Timestamp(npd['d_from']):%d-%m-%Y} to {pd.Timestamp(npd['d_to']):%d-%m-%Y}"
            recs = [{"Store": nm(r.st), "Items at zero some days": int(r["items"]), "Store-days at zero": int(r.store_days),
                     "Frequent sellers (2+/wk)": int(r.frequent), "Their days at zero": int(r.frequent_days), "Times ran out": int(r.times),
                     "Refills": int(r.refills), "Avg days to refill": None if pd.isna(r.refill) else round(r.refill, 1), "At zero now": int(r.now_nil),
                     "Sale lost (est.)": round(r.lost)} for _, r in npd["summary"].iterrows()]
            sh_ = sheet(wb, "Nil days by store", recs, {"Store": 30})
            sh_.insert_rows(1, 1)
            sh_["A1"] = f"Nil stock days {span}: store-days at zero stock (end-of-day stock 0 or below), items that sell on at least the chosen number of bills in 90 days."
            sh_.auto_filter.ref = None
            recs = [{"Store": r.st, "Code": r.pc, "Product": r["name"], "MRP": r.mrp, "Frequent (2+ bills/week)": "Yes" if r.frequent else "",
                     "90d qty": r.q90, "90d bills": int(r.b90), "Period days": int(r.period_days), "Days at zero": int(r.nil_days),
                     "Share of period %": round(r.nil_pct, 1), "Bills missed (est.)": round(r.bills_missed, 1), "Times ran out": int(r.times),
                     "Avg days to refill": None if pd.isna(r.refill_days) else round(r.refill_days, 1),
                     "At zero now since": r.nil_from if r.now_nil else None, "Sale per day in stock": round(r.per_day, 2),
                     "Sale lost qty (est.)": round(r.lost_qty, 1), "Sale lost value (est.)": round(r.lost_value, 2),
                     "Suggested min stock": r.keep_min, "Stock now": r.stock, "Last sold": r.last_sold,
                     "Last bought": r.l_grndate, "Last supplier": r.l_sname if pd.notna(r.l_grndate) else "",
                     "Supplier stock lists": _sup(r.get("portal"))} for _, r in npd["items"].iterrows()]
            sh_ = sheet(wb, "Nil days items", recs, {"Product": 32, "Last supplier": 26, "Supplier stock lists": 34},
                        mark=lambda x: [("Days at zero", REDF)] if x["Share of period %"] >= 30 else [])
            sh_.insert_rows(1, 1)
            sh_["A1"] = (f"Nil stock days {span}. Sale lost = days at zero x sale per day when in stock (estimate). "
                         "Suggested min = sale per day x (usual days to refill + 50%), for the order rule book.")
            sh_.freeze_panes = "D3"
            sh_.auto_filter.ref = None
            unc = npd.get("unchecked")
            if unc is not None and len(unc):
                recs = [{"Store": r.st, "Code": r.pc, "Product": r["name"], "Stock now": r.stock, "90d qty": r.q90, "90d bills": int(r.b90),
                         "Last sold": r.last_sold} for _, r in unc.iterrows()]
                sh_ = sheet(wb, "Nil days - check stock", recs, {"Product": 34})
                sh_.insert_rows(1, 1)
                sh_["A1"] = ("Opening stock + bill / purchase lines of a month do not give that month's closing stock in the billing software "
                             "(often a purchase keyed in loose units instead of packs): check the stock before ordering.")
                sh_.auto_filter.ref = None

    if "ageing" in secs:
        V = view(res, "ageing")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        keep = ageing[ageing.band != "Moving"].sort_values(["st", "value"], ascending=[True, False])
        recs = [{"Store": r.st, "Code": r.pc, "Product": r["name"], "Band": r.band, "Stock (units)": r.stock, "Sale unit": r.su,
                 "Stock (packs)": round(r.stock / r.su, 2), "Cost per pack": r.cost, "Value at cost": round(r.value, 2), "MRP": r.mrp,
                 "Last sold": r.last_sold, "Days no sale": None if pd.isna(r.ds) else int(r.ds), "Last received": r.last_in,
                 "Last supplier": r.l_sname if pd.notna(r.l_sname) else "", "Nearest expiry": r.exp_min,
                 "Expired value": round(r.exp_val, 2) or None, "Expires < 4 months value": round(r.exp4_val, 2) or None,
                 "Sells at (last 30 days qty)": ", ".join(f"{o[0]} {o[3]:g}" for o in r.sells_at),
                 "Value >= 25,000 - count it": "Yes" if r.value >= 25000 and r.band in CORE else ""} for _, r in keep.iterrows()]
        sheet(wb, "Stock ageing", recs, {"Product": 32, "Band": 24, "Last supplier": 26, "Sells at (last 30 days qty)": 26},
              mark=lambda x: ([("Sells at (last 30 days qty)", COP)] if x["Sells at (last 30 days qty)"] and x["Band"] in CORE else []) +
              ([("Expired value", REDF)] if x["Expired value"] else []))

    if "rate" in secs:
        V = view(res, "rate")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        dear = rate[rate.extra > 0].sort_values("extra", ascending=False)
        recs = [{"Store": x.st, "Bill date": x.grndate, "GRN": x.grn, "Code": x.pc, "Product": x["name"], "MRP": x.mrp, "Supplier": x.sname,
                 "Packs": x.qty, "Free": x.free, "Net rate": round(x.cost, 2), "Best rate": round(x.b_cost, 2), "Best store": x.b_st,
                 "Best supplier": x.b_sname, "Best date": x.b_grndate, "Above best per pack": round(x.extra_u, 2), "Above best": round(x.extra, 2),
                 "Type": x.kind, "Own warehouse rate": None if pd.isna(x.w_cost) else round(x.w_cost, 2)} for _, x in dear.iterrows()]
        sheet(wb, "Rate lines", recs, {"Product": 30, "Supplier": 28, "Best supplier": 28, "Type": 30})
        whc = rate[rate.wh_cheaper]
        recs = [{"Store": x.st, "Bill date": x.grndate, "Product": x["name"], "MRP": x.mrp, "Supplier": x.sname, "Packs": x.qty, "Net rate": round(x.cost, 2),
                 "Own warehouse rate": round(x.w_cost, 2), "Own warehouse": x.w_sname, "Difference": round((x.cost - x.w_cost) * x.qty, 2)}
                for _, x in whc.sort_values("cost", ascending=False).iterrows()]
        sheet(wb, "Own warehouse cheaper", recs, {"Product": 30, "Supplier": 28, "Own warehouse": 28})
        recs = [{"Store": x.st, "Bill date": x.grndate, "Product": x["name"], "MRP": x.mrp, "Supplier": x.sname, "Packs": x.qty, "Net rate": round(x.cost, 2),
                 "Usual rate (median)": round(x.med, 2)} for _, x in rate[rate.entry_err].iterrows()]
        sheet(wb, "Possible entry errors", recs, {"Product": 30, "Supplier": 28})

    if "margin" in secs:
        V = view(res, "margin")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        m = mg["months"].sort_values(["st", "m"])
        recs = [{"Store": nm(r.st), "Month": r.m, "Sale value": round(r.sale), "Cost of sales": round(r.cost), "Gross margin": round(r.gp),
                 "Margin %": round(r.pct, 2)} for r in m.itertuples()]
        sheet(wb, "Margin by month", recs, {"Store": 30})
        it = pd.concat([mg["below"].assign(flag="Sold below cost"), mg["low"].assign(flag="Margin under 5%"), mg["top"].assign(flag="Top gross margin")])
        recs = [{"Flag": r.flag, "Store": r.st, "Code": r.pc, "Product": r["name"], "Qty 90 d": r.q90, "Sales 90 d": round(r.amt90, 2),
                 "Cost 90 d": round(r.cost90, 2), "Margin": round(r.gp, 2), "Margin %": round(r.pct, 2)} for _, r in it.iterrows()]
        sheet(wb, "Margin items", recs, {"Product": 32, "Flag": 18}, mark=lambda x: [("Margin", REDF)] if x["Margin"] < 0 else [])
        bl = (V.get("below_cost") or {}).get("lines")
        if bl is not None and len(bl):
            names_ = mg["below"].set_index(["st", "pc"]).name
            recs = [{"Store": r.st, "Code": r.pc, "Product": names_.get((r.st, r.pc), ""), "Bill date": r.d, "Time": r.t, "Bill no": r.bn, "Series": r.ser,
                     "Billed by": r.usr, "Batch": r.bc, "Qty": r.qty, "MRP billed": r.mrp, "Batch MRP": r.b_mrp, "Disc %": r.dpct,
                     "Sale ex-GST": round(r.amt, 2), "Cost of sales": round(r.cos, 2), "Loss": round(r.loss, 2), "Batch cost": r.ic, "PTR": r.pp,
                     "Break-even disc %": None if pd.isna(r.breakeven) else round(r.breakeven, 1), "Cause": r.cause, "Detail": r.why,
                     "Below-cost block": r.cost_check, "Purchase cost change": r.cost_change, "Change log (store)": r.change_log} for r in bl.itertuples()]
            sheet(wb, "Below cost bills", recs, {"Product": 30, "Cause": 26, "Detail": 34, "Purchase cost change": 36, "Change log (store)": 60})

    if "ratechange" in secs and res.get("ratechange") is not None:
        V = view(res, "ratechange")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        rc = V["ratechange"]
        recs = [{"Store": r.st, "Product": r["name"], "MRP": r.mrp, "Supplier": r.sname, "Previous bill": r.prev_grndate, "Previous GRN": r.prev_grn,
                 "Previous rate": round(r.prev_rate, 2), "This bill": r.grndate, "GRN": r.grn, "Rate": round(r.rate, 2), "Change per pack": round(r.chg, 2),
                 "Change %": round(r.pct, 2), "Packs (paid + free)": r.units, "Free": r.free, "Previous free": r.prev_free,
                 "PTR before": None if pd.isna(r.prev_ptr) else round(r.prev_ptr, 2), "PTR now": None if pd.isna(r.ptr) else round(r.ptr, 2),
                 "Impact (+ paid more)": round(r.impact, 2), "Type": r.kind} for _, r in rc.iterrows()]
        sheet(wb, "Rate change", recs, {"Product": 30, "Supplier": 28, "Type": 30},
              mark=lambda x: [("Impact (+ paid more)", REDF)] if x["Impact (+ paid more)"] > 0 and x["Type"].startswith("Rate up") else [])
    if "excess" in secs and res.get("excess") is not None:
        V = view(res, "excess")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        ex = V["excess"]
        recs = [{"Store": r.st, "Warehouse": "Yes" if r.warehouse else "", "Code": r.pc, "Product": r["name"], "Status": r.status,
                 "Sale / month (90 d avg)": round(r.monthly_avg, 2), "Last 30 d qty": r.q30, "Keep (30 days)": r.keep, "Stock": r.stock,
                 "Excess units": r.excess_units, "Months of stock": None if pd.isna(r.months_of_stock) else round(r.months_of_stock, 1),
                 "Stock value": round(r.value, 2), "Excess value": round(r.excess_value, 2), "Last sold": r.last_sold,
                 "Last supplier": r.l_sname if pd.notna(r.l_sname) else ""} for _, r in ex.iterrows()]
        sheet(wb, "Excess stock", recs, {"Product": 32, "Status": 26, "Last supplier": 26})
    if "month" in secs and res.get("month") is not None:
        V = view(res, "month")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        recs = [{"Store": nm(r.st), "Month": str(r.m), "To date": "Yes" if r.partial else "", "Sale value": round(r.sale), "Cost of sales": round(r.cost),
                 "Gross margin": round(r.gp), "Margin %": None if pd.isna(r.gp_pct) else round(r.gp_pct, 2), "Purchases": round(r.purchase),
                 "of it own warehouse / transfer": round(r.own_purchase)} for r in V["month"].itertuples()]
        sheet(wb, "Month comparison", recs, {"Store": 30})
    if "salesman" in secs and res.get("salesman"):
        V = view(res, "salesman")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        sm = V["salesman"]
        cl, pl = sm["cur"].strftime("%b %Y"), sm["prev"].strftime("%b %Y")
        recs = [{"Store": r.st, "Salesman (code)": r.salesman, f"Bills {pl}": r.bills_prev, f"Bills {cl}": r.bills_now, "Change": r.change,
                 "Change %": None if pd.isna(r.change_pct) else round(r.change_pct, 1), f"Lines {pl}": r.lines_prev, f"Lines {cl}": r.lines_now,
                 f"Products {pl}": r.products_prev, f"Products {cl}": r.products_now, f"Share of bills {cl} %": None if pd.isna(r.share_pct) else round(r.share_pct, 1),
                 f"Listed ({sm['min_bills']}+ bills)": "Yes" if r.listed else ""} for r in sm["table"].itertuples()]
        sheet(wb, "Salesman", recs, {"Salesman (code)": 30})
    if "suppliers" in secs and res.get("suppliers"):
        V = view(res, "suppliers")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        sp = V["suppliers"]
        recs = [{"#": i + 1, "Supplier": r.supplier, "Own group": "Yes" if r.own else "", "High-discount supplier": "Yes" if r.is_hd else "", "Stores": r.stores,
                 "Lines": r.lines, "Purchase (paid)": round(r.purchase), "PTR value (paid qty)": round(r.base), "Discount": round(r.discount), "Discount %": round(r.disc_pct, 2),
                 "Share %": round(r.share_pct, 2), "Items also at high-discount suppliers": round(r.hd_value), "of purchase %": round(r.hd_pct, 1)}
                for i, r in enumerate(sp["all"].itertuples())]
        sh_ = sheet(wb, "Suppliers", recs, {"Supplier": 40})
        sh_.insert_rows(1, 1)
        sh_["A1"] = (f"Retail stores' purchases {pd.Timestamp(sp['start']):%d-%m-%Y} to {pd.Timestamp(sp['end']):%d-%m-%Y}. Purchase = amount paid; "
                     "Discount = PTR x paid qty - amount paid; Discount % = Discount / PTR value.")
        sh_.freeze_panes = "C3"
        sh_.auto_filter.ref = None
        if len(sp["hd_items"]):
            recs = [{"Supplier": r.supplier, "Product": r.name, "Stores": r.stores, "Qty": r.qty, "Value": round(r.value, 2)} for r in sp["hd_items"].itertuples()]
            sheet(wb, "Items at high-discount supp", recs, {"Supplier": 36, "Product": 34})
    if "lowmargin" in secs and res.get("lowmargin") and len(res["lowmargin"]["items"]):
        V = view(res, "lowmargin")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        lm = V["lowmargin"]
        bl = {k: l for k, l, *_r in lm["bands"]}
        recs = [{"Band": bl.get(r.band, r.band), "Store": r.st, "Code": r.pc, "Product": r.name, "Bills": int(r.bills), "Qty": r.qty,
                 "Sale (no GST)": round(r.amt, 2), "Cost of sales": round(r.cos, 2), "Margin": round(r.gp, 2), "Margin %": round(r.pct, 2),
                 "Discounts used": r.discounts, "Avg discount %": None if pd.isna(r.avg_disc_pct) else round(r.avg_disc_pct, 1),
                 "MRP billed": r.mrp_billed, "MRP now": r.mrp_now, "Cost now": r.cost_now, "Stock": r.stock,
                 "Purchase cost in the period": r.purchase_cost, "Purchase cost changes": int(r.cost_changes),
                 "Change log entries": int(getattr(r, "changes", 0) or 0), "Change log (last 3)": getattr(r, "change_log", ""),
                 "Lines cost keyed wrong": int(r.err_lines), "Lines below cost": int(r.loss_lines),
                 "First sale": r.first_sale, "Last sale": r.last_sale} for r in lm["items"].itertuples()]
        sh_ = sheet(wb, "Low margin", recs, {"Product": 32, "Purchase cost in the period": 44, "Change log (last 3)": 60, "Band": 16})
        sh_.insert_rows(1, 1)
        sh_["A1"] = (f"Low margin products {pd.Timestamp(lm['d_from']):%d-%m-%Y} to {pd.Timestamp(lm['d_to']):%d-%m-%Y}; bands: "
                     + ", ".join(bl.values()) + f"; items with sales of {lm['min_sale']:,.0f}+.")
        sh_.freeze_panes = "C3"
        sh_.auto_filter.ref = None
        ev = lm.get("events")
        if ev is not None and len(ev):
            names_ = lm["items"].set_index(["st", "pc"]).name
            recs = [{"Store": r.st, "Code": r.pc, "Product": names_.get((r.st, r.pc), ""), "When": r.et, "User": r.usr, "Event type": r.etype,
                     "Change": r.descr, "Bill / document": r.tno} for r in ev.sort_values(["st", "pc", "et"]).itertuples()]
            sheet(wb, "Low margin change log", recs, {"Product": 30, "Change": 70})

    if "rg" in secs and res.get("rg") and not res["rg"].get("error"):
        V = view(res, "rg")
        nil, ageing, rate, mg = V["nil"], V["ageing"], V["rate"], V["margin"]
        for key, title in (("summary", "RG Life summary"), ("products", "RG Life products")):
            r = V["rg"].get(key) or {}
            cols = r.get("columns") or []
            rows_ = list(r.get("rows") or []) + ([r["summary"]] if r.get("summary") else [])
            recs = [{c["label"]: x.get(c["key"]) for c in cols} for x in rows_]
            sheet(wb, title, recs, {c["label"]: 30 for c in cols if c.get("align") == "left"})
    if "ordercycle" in secs and res.get("ordercycle"):
        V = view(res, "ordercycle")
        L = V["ordercycle"]["lines"] if V.get("ordercycle") else None
        if L is not None:
            recs = [{"Store": r.st, "Order day": r.day, "Order": r.oid, "Code": r.pc, "Product": r["name"], "Result": r["cat"],
                     "Packs ordered": r.qty if r.ordered else None, "Ordered from": r.osup if r.ordered else "", "Stock when ordered": r.stock_o,
                     "Received packs (incl. free)": r.rec_packs, "Received from": r.rec_sup, "First received": r.rec_first,
                     "Received discount %": None if pd.isna(r.rec_disc) else round(r.rec_disc, 1), "Stock now": r.stock,
                     "At zero now": "Yes" if r.nil_now else "", "90d qty": r.q90, "90d bills": r.b90,
                     "Better offer": f"{r.better[0]} {r.better[1]:.1f}% (stock {r.better[2]:g}) vs {r.better[3]:.1f}%" if r.better else ""}
                    for _, r in L.iterrows()]
            sheet(wb, "Last order cycle", recs, {"Product": 32, "Result": 24, "Ordered from": 26, "Received from": 26, "Better offer": 34},
                  mark=lambda x: [("Result", REDF)] if x["Result"] == "Ordered, not received" else [])
    if "sisterbuy" in secs and res.get("sisterbuy"):
        V = view(res, "sisterbuy")
        sb = V["sisterbuy"]
        recs = [{"Store (bought)": r.st, "Product": r["name"], "Supplier bills": int(r.buys), "Bought value": round(r.buy_val, 2),
                 "Units": r.units, "First bill": r.first_buy, "Last bill": r.last_buy, "Supplier": r.sup,
                 "Sister stores holding it unsold (cost, days no sale)": r.others, "Sister unsold value": round(r.idle_val, 2),
                 "of it expiring soon": round(r.idle_near, 2), "Could have been transferred": round(r.transfer, 2)}
                for _, r in sb["items"].iterrows()]
        sheet(wb, "Bought, sister unsold", recs, {"Product": 32, "Supplier": 30, "Sister stores holding it unsold (cost, days no sale)": 46},
              mark=lambda x: [("Supplier bills", REDF)] if x["Supplier bills"] >= 3 else [])
        recs = [{"Store (expiring stock)": r.st, "Product": r["name"], "Expiring value": round(r.near_val, 2),
                 "Days no sale": None if pd.isna(r.idle_days) else int(r.idle_days),
                 "Sister stores that bought it from suppliers": r.buyers, "Their supplier bills": int(r.buys), "Their bought value": round(r.buy_val, 2)}
                for _, r in sb["expiry"].iterrows()]
        sheet(wb, "Expiring, sister bought", recs, {"Product": 32, "Sister stores that bought it from suppliers": 46})
    rm = wb.create_sheet("Read Me")
    for i, (k, v) in enumerate([("Item", "Meaning")] + list(meta.get("readme") or []), 1):
        rm.cell(i, 1, k).font = Font(bold=True)
        rm.cell(i, 2, v)
    rm.column_dimensions["A"].width = 26
    rm.column_dimensions["B"].width = 150
    wb.save(path)
    return path
