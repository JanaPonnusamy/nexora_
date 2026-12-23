"""Nathan deep analysis - Excel with the full lists behind every PDF page (each sheet ends with a Total row).
usage: python deep_xlsx.py DATA.pkl EXTRA.pkl OUT.xlsx MORE.pkl"""
import sys, pickle
import pandas as pd
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter
import calc

D = pickle.load(open(sys.argv[1], "rb"))
X = pickle.load(open(sys.argv[2], "rb"))
MORE = pickle.load(open(sys.argv[4], "rb")) if len(sys.argv) > 4 else None
C = calc.compute(D, X, MORE)
OUT = sys.argv[3]
lst = lambda x: "; ".join(f"{o[0]} {o[1]:g}" for o in x) if isinstance(x, list) else ""
sells = lambda x: "; ".join(f"{o[0]} sold {o[3]:g}" for o in x) if isinstance(x, list) else ""


def pick(df, cols):
    df = df.copy()
    for src in cols:
        if src not in df:
            df[src] = None
    return df[list(cols)].rename(columns=cols)


sheets = []
st = C["store_table"].rename(columns={"st": "Store", "stock": "Stock", "idle": "Non-moving + dead", "excess": "Excess", "exp_risk": "Expired + expiring 4 months",
                                       "nil_today": "Nil today", "store_days": "Nil store-days 90d", "refill": "Avg refill days",
                                       "short_customers": "Regular customers short", "offer_loss": "Offer loss 90d", "disc_loss": "Discount loss 90d"})
sheets.append(("Summary", st, "Store by store. NMW = warehouse (store-only measures blank)."))
n = C["nil"]["rows"].copy()
n["Elsewhere in group"] = n["where"]; n["Supplier lists"] = n.portal_txt
sheets.append(("Nil today", pick(n, {"st": "Store", "pc": "Code", "name": "Product", "regular": "Regular (2+/week)", "b90": "Bills 90d", "q90": "Qty 90d",
                                     "nil_days": "Days at zero", "nil_from": "At zero since", "last_sold": "Last sold", "l_grndate": "Last bought",
                                     "l_sname": "Last supplier", "Elsewhere in group": "Stock elsewhere in group", "source": "Best source",
                                     "Supplier lists": "Supplier lists with stock"}), "Selling items at zero today."))
sheets.append(("Nil days 90d", pick(C["refill"]["rows"], {"st": "Store", "pc": "Code", "name": "Product", "frequent": "Frequent (2+/week)", "b90": "Bills 90d",
                                                         "q90": "Qty 90d", "nil_days": "Days at zero", "times": "Times ran out", "refill_days": "Avg refill days",
                                                         "keep_min": "Keep at least", "lost_value": "Sale lost", "now_nil": "At zero now"}),
               f"Nil days {C['refill']['span']}, items with 6+ bills in 90 days."))
ag = C["ageing"]["rows"].copy(); ag["Sells at"] = ag.sells_at.map(sells)
sheets.append(("Non-moving", pick(ag, {"st": "Store", "pc": "Code", "name": "Product", "band_s": "Band", "value": "Stock value", "stock": "Units",
                                        "last_sold": "Last sold", "last_in": "Last received", "exp_min": "Nearest expiry", "Sells at": "Sells at (30 days)"}),
               "No sale 91-180 days (non-moving) and over 180 days / never (dead)."))
ex = C["expiry"]["rows"].copy(); ex["Sells at"] = ex.sells_at.map(sells)
sheets.append(("Expiry risk", pick(ex, {"st": "Store", "pc": "Code", "name": "Product", "exp_min": "Nearest expiry", "exp_val": "Expired value",
                                         "exp4_val": "Expires < 4 months", "q90": "Qty sold 90d", "Sells at": "Sells at (move before expiry)"}),
               "Expired in stock + expiring within 4 months."))
er = X["er"].copy()
er["Counted as expiry"] = er.exp.notna() & (er.exp <= er.d + pd.DateOffset(months=6))
names = D["ctx"]["p"].set_index(["st", "pc"]).name
er["Product"] = [names.get((a, b), "") for a, b in zip(er.st, er.pc)]
sheets.append(("Expiry returns 12m", pick(er.sort_values("cost", ascending=False), {"st": "Store", "pc": "Code", "Product": "Product", "d": "Returned",
                                                                                     "exp": "Expiry", "units": "Units", "cost": "Cost",
                                                                                     "Counted as expiry": "Counted as expiry"}),
               "ER lines of the last 12 months; counted as expiry when within 6 months of the expiry date."))
sheets.append(("Excess", pick(C["excess"]["rows"], {"st": "Store", "pc": "Code", "name": "Product", "cat": "Type", "stock": "Stock", "keep": "Need 30 days",
                                                     "excess_units": "Excess units", "excess_value": "Excess value", "months_of_stock": "Months of stock",
                                                     "q90": "Qty 90d", "status": "Status"}), "Store excess above 30 days of need (items that sold)."))
sheets.append(("NMW above 30 days", pick(C["nmw"]["rows"], {"pc": "Code", "name": "Product", "cat": "Type", "stock": "Stock", "q90": "Issued 90d",
                                                            "keep": "Need 30 days", "months_of_stock": "Months of stock", "value": "Stock value",
                                                            "excess_units": "Units above 30 days", "excess_value": "Value above 30 days",
                                                            "l_sname": "Last bought from", "l_grndate": "Last bought", "status": "Status"}),
               "NMW warehouse: stock above 30 days of its issues to the stores (cost)."))
cb = D["cats"]["by_store"].rename(columns={"st": "Store", "cat": "Type", "items": "Items in stock", "stock_value": "Stock", "sold_items": "Items sold 90d",
                                           "sales90": "Sales 90d", "gp90": "Margin 90d", "nonmoving": "Non-moving", "excess": "Excess", "gp_pct": "Margin %",
                                           "days_cover": "Days of cover"})
sheets.append(("Pharma vs non-pharma", cb, "Product type from billing (0 = non-pharma); surgical and baby food by name."))
top = D["cats"]["top"]
sheets.append(("Non-pharma sellers", pick(top[top.st.isin(C["stores"])], {"st": "Store", "pc": "Code", "name": "Product", "cat": "Type", "amt90": "Sale 90d",
                                                                          "q90": "Qty 90d", "stock": "Stock", "value": "Stock value"}), "Non-pharma items by 90-day sale."))
idle = D["cats"]["idle"]
sheets.append(("Non-pharma idle", pick(idle[idle.st.isin(C["stores"])], {"st": "Store", "pc": "Code", "name": "Product", "cat": "Type", "value": "Stock value",
                                                                         "stock": "Units", "last_sold": "Last sold", "l_any": "Last received"}),
               "Non-pharma in stock, no sale in 90 days."))
no = C["nporder"]
sheets.append(("Non-pharma orders", pd.DataFrame(no["store_rows"], columns=["Store", "Bought 90d", "Cost of sale 90d", "Bought / sold", "Stock now",
                                                                              "Days cover", "Received 30-90d, not sold"]), "Formatted values (₹ L)."))
sheets.append(("Non-pharma month-end", pd.DataFrame(no["month_rows"], columns=["Store"] + no["months"]), "Month-end non-pharma stock at cost, ₹ lakh."))
sheets.append(("Non-pharma not sold", pd.DataFrame(no["bns_rows"], columns=["Store", "Product", "Last received", "Stock value", "Last sold"]),
               "Received 30-90 days ago, no sale since."))
ucols = {"st": "Store", "pc": "Code", "name": "Product", "cname": "Customer", "dname": "Doctor", "visits": "Bills 180d", "usual": "Usual qty",
         "gap": "Every (days)", "first_visit": "First bill", "last_visit": "Last bill", "due_in": "Due in (days)", "stock": "Stock now",
         "short": "Short", "unit_price": "Price per unit", "risk_month": "Sale at risk / month"}
sheets.append(("Regulars short", pick(C["unmet"]["rows"], ucols), "Regular customers (3+ bills of the item in 180 days) the store cannot serve in full today."))
um = calc.engine.unmet_needs(dict(D["ctx"], own=calc.re.compile(r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)", calc.re.I), sister=None), D["rb"])
sheets.append(("Bulk buyers", pick(um["bulk"].sort_values("qty", ascending=False), {**ucols, "active": "Active"}), "100+ units per bill (trade / institution)."))
sheets.append(("Regulars lost", pick(C["lapsed"]["rows"], {**ucols, "lost_month": "Usual purchase / month"}),
               "4+ bill regulars who stopped while the item is at zero."))
sheets.append(("Customer items", pick(C["custitems"]["rows"], {"status": "Status", "st": "Store", "pc": "Code", "name": "Product", "cname": "Customer",
                                                               "dname": "Doctor", "visits": "Bills 12m", "qty": "Customer qty 12m", "tot_qty": "Item qty 12m",
                                                               "share": "Customer share", "buyers": "Named buyers", "usual": "Usual qty",
                                                               "gap": "Every (days)", "first_visit": "First bill", "last_visit": "Last bill",
                                                               "since": "Days since", "first_in": "First received", "new": "New item",
                                                               "brought_in": "Brought in for them", "stock": "Stock now", "value": "Stock value"}),
               "Items kept for one customer (60%+ of 12-month sale, 3 buyers at most). Customer stopped = not back for twice their gap (60 days at least)."))
ol = C["offers"]["lines"]
sheets.append(("Offers missed", pick(ol.sort_values("loss", ascending=False), {"status": "Status", "store_code": "Store", "product_name": "Product", "grn_date": "GRN date",
                                                                               "grn_no": "GRN", "supplier_name": "Bought from", "qty": "Qty", "free": "Free",
                                                                               "ptr": "PTR", "net_rate": "Our net", "mrp": "MRP", "o_src": "Offer seen on",
                                                                               "o_supplier": "Offer supplier", "o_base": "Offer buy", "o_free": "Offer free",
                                                                               "o_net": "Offer net", "o_date": "Offer date", "loss": "Loss"}),
               "Purchase lines of 90 days bought without the best known offer (incl. Saradha list 18-12-2026)."))
sheets.append(("Store vs store offer", pick(C["svs"]["rows"], {"product_name": "Product", "mrp": "MRP", "o_store": "Store with offer", "o_supplier": "Supplier",
                                                               "o_base": "Buy", "o_free": "Free", "o_net": "Offer net", "o_date": "Offer date",
                                                               "stores_without": "Stores without", "lines": "Lines", "qty": "Packs", "avg_net": "Their avg net",
                                                               "loss": "Loss"}), "One store got the offer, others did not."))
g = C["disc"]
dpv = g["lines"].pivot_table(index="st", columns="why", values="extra", aggfunc="sum", fill_value=0).reindex(C["stores"]).fillna(0)
dpv = dpv.reindex(columns=list(calc.engine.DISCOUNT_KINDS.values()), fill_value=0)
dpv["Items"] = g["lines"].groupby("st").key.nunique()
dpv["Loss"] = g["lines"].groupby("st").extra.sum()
sheets.append(("Discount by store", dpv.reset_index().rename(columns={"st": "Store"}),
               "Stores only (NMW's rates are no benchmark); lines already in the offer sheets are not part of it."))
sheets.append(("Supplier pairs", pick(g["sup"], {"sname": "Bought from", "b_sname": "Better rate from", "stores": "Stores", "disc": "Their discount %",
                                                 "b_disc": "Better discount %", "lines": "Lines", "items": "Items", "loss": "Loss"}),
               "Bought from one supplier while another gave a better rate on the same item + MRP the same month."))
dcols = {"st": "Store", "why": "Why", "grndate": "GRN date", "grn": "GRN", "pc": "Code", "name": "Product", "mrp": "MRP", "sname": "Bought from",
         "pp": "PTR", "qty": "Qty", "free": "Free", "cost": "Our net", "disc": "Their discount %", "b_sname": "Better rate from", "b_st": "Better at store",
         "b_grndate": "Better bill date", "b_cost": "Better net", "b_disc": "Better discount %", "units": "Units", "extra": "Loss"}
sheets.append(("Discount lines", pick(g["lines"].sort_values(["st", "extra"], ascending=[True, False]), dcols), "Every store line (all stores), biggest loss first per store."))
for s_ in C["stores"]:
    sheets.append((f"Discount {s_}", pick(g["samples"][s_], dcols), f"{s_}: every line bought at a lower discount than the group got the same month."))
sheets.append(("Discount items", pick(g["rows"], {"name": "Product", "mrpk": "MRP", "best_store": "Best rate at", "best_supplier": "Best supplier",
                                                  "best_rate": "Best net", "best_disc": "Best discount %", "stores": "Paid more at", "suppliers": "Their suppliers",
                                                  "paid_rate": "Their avg net", "disc": "Their discount %", "units": "Units", "lines": "Lines", "loss": "Loss"}),
               "The same lines by item."))
gn = C["generic"]
gcols = {"name": "Product", "mrp": "MRP", "places": "Stores + NMW buying", "value": "Bought 90d", "low_cost": "Lowest store rate",
         "low_st": "Lowest at", "low_sname": "Lowest from", "low_grndate": "Lowest bill date", "low_disc_pct": "Lowest: % below MRP", "wh_cost": "NMW rate",
         "wh_sname": "NMW bought from", **{f"rate_{s_}": f"{s_} avg rate" for s_ in C["stores"]}, "shop_units": "Store units", "loss": "Paid above lowest",
         "wh_save": "Saving via NMW"}
sheets.append(("Generic rates", pick(gn["rows"].sort_values("value", ascending=False), gcols),
               "250 generic items (pharma, net rate <= 40% of MRP, bought by 2+ stores / NMW in 90 days). NMW rate for reference, never a loss."))
sheets.append(("Generic lines", pick(gr_l := calc.engine.generic_rates(D["res"]["rate"], D["ctx"]["p"], C["stores"], D["ctx"]["wh"])["lines"].sort_values(["name", "cost"]),
                                     {"st": "Store", "name": "Product", "mrp": "MRP", "grndate": "GRN date", "sname": "Supplier", "qty": "Qty", "free": "Free",
                                      "cost": "Net rate", "low_cost": "Lowest store rate", "wh_cost": "NMW rate", "units": "Units", "extra": "Paid above lowest",
                                      "wh_save": "Saving via NMW"}), "Every store purchase line of the 250 generic items."))
sheets.append(("Improvement plan", pd.DataFrame(C["plan"], columns=["Topic", "Issue today", "What to do", "Who", "Target"]), "One line per topic."))

NOSUM = {"Code", "MRP", "PTR", "Our net", "Offer net", "Best net", "Their avg net", "Price per unit", "Usual qty", "Every (days)", "Due in (days)", "Days at zero",
         "Avg refill days", "Months of stock", "Margin %", "Days of cover", "Best discount %", "Their discount %", "GRN", "Bills 180d", "Offer buy",
         "Offer free", "Buy", "Free", "Net rate", "Lowest store rate", "NMW rate", "Better net", "PTR", "Customer share", "Better discount %",
         "Lowest: % below MRP", "Days since", "Usual qty", "Months of stock"} | {f"{s_} avg rate" for s_ in C["stores"]}
HEAD = PatternFill("solid", fgColor="1E5B45")
with pd.ExcelWriter(OUT, engine="openpyxl") as w:
    for name, df, note in sheets:
        df = df.reset_index(drop=True)
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]) and c not in NOSUM]
        if num_cols and len(df):
            tot = {c: df[c].sum() for c in num_cols}
            tot[df.columns[0]] = "Total"
            df = pd.concat([df, pd.DataFrame([tot])], ignore_index=True)
        df.to_excel(w, sheet_name=name[:31], index=False, startrow=1)
        ws = w.book[name[:31]]
        ws["A1"] = note
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = HEAD, Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        if num_cols and len(df) > 1:
            for c in ws[ws.max_row]:
                c.font = Font(bold=True, size=9)
        ws.freeze_panes = "B3"
        ws.auto_filter.ref = f"A2:{get_column_letter(ws.max_column)}{ws.max_row - (1 if num_cols else 0)}"
        for i, col in enumerate(df.columns, 1):
            width = max([len(str(col))] + [len(str(v)) for v in df[col].head(200)])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 44)
            if pd.api.types.is_float_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "#,##0.00" if col in NOSUM else "#,##0"
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "dd-mm-yyyy"
print(OUT)
