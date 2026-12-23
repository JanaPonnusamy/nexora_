import _env
"""Nathan Medicals deep analysis - PDF, one topic per page (never carried over, never half empty).
Every page: what we found (issues), real sample products, how to improve.
usage: python deep_pdf.py DATA.pkl EXTRA.pkl OUT.pdf MORE.pkl"""
import sys, pickle
import numpy as np, pandas as pd
from kit import *

D = pickle.load(open(sys.argv[1], "rb"))
X = pickle.load(open(sys.argv[2], "rb"))
OUT = sys.argv[3]
MORE = pickle.load(open(sys.argv[4], "rb")) if len(sys.argv) > 4 else None
import calc
C = calc.compute(D, X, MORE)
ASOF = pd.Timestamp(D["asof"])
NAMES = D["meta"]["names"]
STORES = C["stores"]
LW = 492
RW = W - LW - 10
doc = Doc(OUT)


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve, foot=None, found_title="What we found", improve_title="How to improve"):
    items = [box(found_title, found, RW, "r"), box(improve_title, improve, RW, "g")]
    if foot:
        items.append(note(foot))
    return stack(items, RW)


def std_page(key, t, sub, k, head, rows, widths, right, found, improve, foot=None, top=None, top_h=0):
    """KPI row, a table filled to the page on the left (optionally a small table above it), issues + ideas on the right."""
    bh = body_h(t, sub, k)
    parts = []
    if top is not None:
        parts += [top, Spacer(1, 6)]
        bh -= height(top, LW) + 6
    tb, n = fill_table(head, rows, widths, bh, right=right)
    left = stack(parts + [tb], LW, gap=0) if parts else tb
    doc.page(t, sub, [k, Spacer(1, 8), two_col(left, side(found, improve, foot), LW, RW, 10)], key=key)
    return n


def store_rows(df, cols, total=True, fmt=None):
    rows = []
    for r in df.itertuples():
        rows.append([r.st] + [fmt[i](getattr(r, c)) for i, c in enumerate(cols)])
    if total:
        rows.append(["All stores"] + [fmt[i](df[c].sum()) if fmt[i] is not pct else pct(None) for i, c in enumerate(cols)])
    return rows


def pct(v, d=1):
    return "–" if v is None or v != v else f"{v:.{d}f}%"


L = lambda v: lakh(v, 2)
N = lambda v: num(v)
R0 = lambda v: rs(v)

# ============================================================== 1 summary
s = C["summary"]
t = "Nathan Medicals — deep stock, customer and purchase analysis"
sub = (f"Stores {', '.join(f'{c} ({NAMES.get(c, c)})' for c in STORES)} and the NMW warehouse. Stock today {ASOF:%d-%m-%Y}; sales, purchases, "
       "offers and nil days over the last 90 days; regular customers over 180 days; expiry returns over 12 months. Values at cost unless marked.")
k = kpis([(L(s["stock"]), f"stock at cost in {len(STORES)} stores", "g"),
          (L(s["idle"]), f"non-moving + dead stock ({s['idle_pct']:.0f}% of stock)", "r"),
          (L(s["excess"]), "stock above 30 days of need", "c"),
          (L(s["expiry_risk"]), "expired + expiring within 4 months", "r"),
          (L(s["loss90"]), "purchase loss in 90 days (offers + discount)", "p"),
          (num(s["short_customers"]), "regular customers we cannot serve in full today", "c")])
bh = body_h(t, sub, k)
st = C["store_table"]
fmt_row = lambda r, label: [label, L(r.stock), L(r.idle), L(r.excess), L(r.exp_risk), N(r.nil_today), N(r.store_days),
                            f"{r.refill:.1f}" if r.refill == r.refill else "–", N(r.short_customers), R0(r.offer_loss), R0(r.disc_loss)]
shop = st[st.st.isin(STORES)]
rows = [fmt_row(r, r.st) for r in shop.itertuples()]
tt = shop.sum(numeric_only=True)
rows.append(["5 stores", L(tt.stock), L(tt.idle), L(tt.excess), L(tt.exp_risk), N(tt.nil_today), N(tt.store_days), f"{s['refill']:.1f}",
             N(tt.short_customers), R0(tt.offer_loss), R0(tt.disc_loss)])
rows += [fmt_row(r, f"{r.st} warehouse") for r in st[~st.st.isin(STORES)].itertuples()]
LW1 = W * 0.64
tbl = table(["Store", "Stock", "Non-moving + dead", "Excess", "Expiry risk", "Nil today", "Nil store-days 90d", "Avg refill days",
             "Customers short", "Offer loss 90d", "Discount loss 90d"], rows,
            [60, 70, 80, 70, 70, 56, 70, 60, 66, 76, W - 678], right=tuple(range(1, 11)), bold_last=True)
RW1 = W - LW1 - 10
toc = [("Nil stock today", "nil"), ("Nil days and refill period", "refill"), ("Non-moving and dead stock", "nonmoving"), ("Expiry", "expiry"),
       ("Excess stock", "excess"), ("NMW warehouse stock above 30 days", "nmw"), ("Pharma and non-pharma by store", "category"),
       ("Non-pharma: best sellers and idle stock", "npitems"),
       ("Non-pharma ordering and closing stock control", "nporder"), ("Customer requirement not met", "unmet"),
       ("Regular customers lost while the item was at zero", "lapsed"), ("Customer-specific items: watch list", "custitems"),
       ("Offers missed (incl. Saradha list)", "offers"),
       ("One store got the offer, another did not", "svs"), ("Lower discount than another supplier / store", "discount"),
       ("Discount loss: store-wise samples", "discsamp"), ("Generic rate check (250 items, NMW rate)", "generic"),
       ("Customer mobile numbers and follow-ups", "followup"), ("Improvement plan, topic by topic", "plan")]
LW2 = W * 0.55
RW2 = W - LW2 - 10
toc_t = Table([[P(a, S(size=8.2, lead=10.2)), P(f"§{b}", S(size=8.2, lead=10.2, alignment=TA_RIGHT, color=MUTED))] for a, b in toc],
              colWidths=[RW2 - 30, 30])
toc_t.setStyle(TableStyle([("LINEBELOW", (0, 0), (-1, -1), 0.4, RULE), ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
                           ("LEFTPADDING", (0, 0), (-1, -1), 2)]))
issues = stack([box("Biggest issues, in money", C["top_issues"], LW2, "r", numbered=True),
                box("Do first, this week", C["do_first"], LW2, "g", numbered=True)], LW2)
doc.page(t, sub, [k, Spacer(1, 8), P("Store by store", H3), tbl, Spacer(1, 10),
                  two_col(issues, stack([P("What this report covers", H3), toc_t], RW2, gap=2), LW2, RW2, 10)], key="summary")

# ============================================================== 2 nil today
n = C["nil"]
t = f"Nil stock today ({ASOF:%d-%m-%Y})"
sub = "Products at zero stock today that sold on 3+ bills in 90 days and in the last 30 days, regular sellers first. Days at zero rebuilt from opening stock + every bill and purchase."
k = kpis([(num(n["k"]["items"]), "selling items at zero today", "r"), (num(n["k"]["regular"]), "regular sellers (2+ bills a week)", "r"),
          (num(n["k"]["move"]), "another branch holds it and has not sold it in 90 days", "g"),
          (num(n["k"]["wh"]), "the NMW warehouse has stock", "g"), (num(n["k"]["d7"]), "at zero for 7 days or more", "c")])
rows = [[r.st, short(r.name, 30), num(r.b90), num(r.q90), num(r.nil_days) if r.nil_days == r.nil_days else "–", d8(r.last_sold),
         P(short(r.where, 46), CELL), short(r.portal_txt, 30)] for r in n["rows"].itertuples()]
std_page("nil", t, sub, k, ["Store", "Product", "Bills 90d", "Qty 90d", "Days at 0", "Last sold", "Stock elsewhere in the group", "Supplier lists with stock"],
         rows, [36, 120, 34, 36, 34, 40, 118, LW - 418], (2, 3, 4), n["found"], n["improve"],
         "Stock elsewhere = other branch / NMW stock now (no sale 90d = can move today). Supplier lists = the suppliers' stock lists in the order database.")

# ============================================================== 3 nil days + refill
r_ = C["refill"]
t = "Nil days and refill period (last 90 days)"
sub = (f"{r_['span']}. Items that sell on 6+ bills in 90 days: how many days each store was at zero, how often it ran out and how many days it took to "
       "come back. Lost sale = days at zero x average sale per in-stock day.")
k = kpis([(num(r_["k"]["store_days"]), "store-days at zero (selling items)", "r"), (f"{r_['k']['refill']:.1f} days", "average time to refill after zero", "c"),
          (num(r_["k"]["times"]), "times an item ran out", "c"), (rs(r_["k"]["lost"]), "sale lost while at zero (selling price)", "r"),
          (num(r_["k"]["frequent"]), "frequent sellers (2+ bills a week) that ran out", "p")])
top = table(["Store", "Items ran out", "Store-days at 0", "Frequent sellers", "Times ran out", "Avg refill days", "At zero now", "Sale lost"],
            r_["store_rows"], [70, 54, 58, 58, 54, 56, 54, LW - 404], right=tuple(range(1, 8)), bold_last=True)
rows = [[r.st, short(r.name, 30), num(r.b90), num(r.nil_days), num(r.times), f"{r.refill_days:.0f}" if r.refill_days == r.refill_days else "–",
         num(r.keep_min), rs(r.lost_value)] for r in r_["rows"].itertuples()]
std_page("refill", t, sub, k, ["Store", "Product", "Bills 90d", "Days at 0", "Times out", "Refill days", "Keep at least", "Sale lost"], rows,
         [36, 150, 40, 44, 44, 46, 50, LW - 410], (2, 3, 4, 5, 6, 7), r_["found"], r_["improve"],
         "Keep at least = sale per day x 1.5 x refill days (2 days minimum): the minimum that covers the usual refill time.", top=top)

# ============================================================== 4 non-moving
a = C["ageing"]
t = "Non-moving and dead stock"
sub = "Stock with no sale for 91-180 days (non-moving) and over 180 days or never (dead), at cost. Items received in the last 90 days are not counted as dead."
k = kpis([(L(a["k"]["nonmoving"]), "non-moving 91-180 days", "c"), (L(a["k"]["dead"]), "dead over 180 days / no sale", "r"),
          (L(a["k"]["movable"]), "of it sells at another branch (transfer)", "g"), (L(a["k"]["slow"]), "slow 31-90 days (next in line)", "c"),
          (num(a["k"]["items"]), "store-items non-moving or dead", "p")])
top = table(["Store", "Slow 31-90d", "Non-moving", "Dead / no sale", "% of stock", "Can transfer"], a["store_rows"],
            [70, 76, 76, 80, 60, LW - 362], right=(1, 2, 3, 4, 5), bold_last=True)
rows = [[r.st, short(r.name, 32), rs(r.value), d8(r.last_sold), r.band_s, P(short(r.sells_txt, 40), CELL), d8(r.exp_min)]
        for r in a["rows"].itertuples()]
std_page("nonmoving", t, sub, k, ["Store", "Product", "Stock value", "Last sold", "Band", "Sells at (30 days)", "Expiry"], rows,
         [36, 140, 54, 44, 58, 118, LW - 450], (2,), a["found"], a["improve"], top=top)

# ============================================================== 5 expiry
e = C["expiry"]
t = "Expiry: stock at risk and what was written off"
sub = ("Expired stock still on the shelf and stock that expires within 4 months (at cost), plus expiry returns (ER) of the last 12 months "
       "(only ER lines within 6 months of their expiry date count as expiry).")
k = kpis([(L(e["k"]["expired"]), "expired, still in stock", "r"), (L(e["k"]["exp4"]), "expires within 4 months", "c"),
          (L(e["k"]["er12"]), "expiry returns booked, 12 months", "r"), (L(e["k"]["er3"]), "expiry returns, last 3 months", "c"),
          (L(e["k"]["save"]), "expiring stock another branch sells", "g")])
top = table(["Store", "Expired in stock", "Expires < 4 months", "ER 12 months", "ER last 3 months", "ER % of sale"], e["store_rows"],
            [70, 78, 80, 76, 76, LW - 380], right=(1, 2, 3, 4, 5), bold_last=True)
rows = [[r.st, short(r.name, 32), d8(r.exp_min), rs(r.exp_val + r.exp4_val), num(r.q90), P(short(r.sells_txt, 44), CELL)] for r in e["rows"].itertuples()]
std_page("expiry", t, sub, k, ["Store", "Product", "Expiry", "Value at risk", "Qty sold 90d", "Sells at (move before expiry)"], rows,
         [36, 150, 44, 56, 46, LW - 332], (3, 4), e["found"], e["improve"], top=top)

# ============================================================== 6 excess
x = C["excess"]
t = "Excess stock (more than 30 days of need)"
sub = ("Need = the bigger of the 90-day average month and the last 30 days, or the biggest single bill line. Stock above it is excess; "
       "no sale in 90 days = all of it is excess. NMW warehouse shown on its own.")
k = kpis([(L(x["k"]["value"]), "excess in the 5 stores", "c"), (L(x["k"]["nosale"]), "of it has not sold in 90 days", "r"),
          (L(x["k"]["wh"]), "excess in the NMW warehouse", "c"), (num(x["k"]["items"]), "store-items with excess", "p"),
          (f"{x['k']['months']:.1f}", "median months of stock on excess items", "c")])
top = table(["Store", "Stock", "Excess", "Excess %", "No sale 90d", "Non-pharma excess"], x["store_rows"], [70, 76, 76, 60, 76, LW - 358],
            right=(1, 2, 3, 4, 5), bold_last=True)
rows = [[r.st, short(r.name, 32), num(r.stock), num(r.keep), num(r.excess_units), rs(r.excess_value), f"{r.months_of_stock:.1f}" if r.months_of_stock == r.months_of_stock else "no sale",
         short(r.cat.replace('Surgical/devices', 'Surgical'), 12)] for r in x["rows"].itertuples()]
std_page("excess", t, sub, k, ["Store", "Product", "Stock", "Need 30d", "Excess qty", "Excess value", "Months", "Type"], rows,
         [36, 150, 40, 42, 44, 54, 40, LW - 406], (2, 3, 4, 5, 6), x["found"], x["improve"], top=top)

# ============================================================== 6b NMW warehouse above 30 days
w = C["nmw"]
t = "NMW warehouse: stock above 30 days of its issues"
sub = ("Need = 30 days of NMW's issues to the stores (90-day average month or the last 30 days, whichever is bigger). Excess = stock above it, at cost. "
       "Cover = months of stock at the 90-day issue rate.")
k = kpis([(L(w["k"]["ex"]), "NMW stock above 30 days of issues", "c"), (L(w["k"]["stock"]), "NMW stock at cost today", "g"),
          (num(w["k"]["items"]), "items with more than 30 days", "p"), (L(w["k"]["over3"]), "excess on items with 3+ months of cover", "r"),
          (L(w["k"]["dead"]), "excess on items not issued in 90 days", "r")])
top = table(["Cover", "Items", "Stock value", "Above 30 days", "Share of excess"], w["band_rows"], [110, 60, 90, 90, LW - 350],
            right=(1, 2, 3, 4), bold_last=True)
rows = [[short(r.name, 34), num(r.stock), num(r.q90), num(r.keep), f"{r.months_of_stock:.1f}" if r.q90 > 0 else "no issue", rs(r.excess_value),
         short(r.l_sname, 16), d8(r.l_grndate)] for r in w["rows"].itertuples()]
std_page("nmw", t, sub, k, ["Product", "Stock", "Issued 90d", "Need 30d", "Months", "Above 30 days", "Last bought from", "Last bought"], rows,
         [150, 40, 44, 42, 40, 58, 78, LW - 452], (1, 2, 3, 4, 5), w["found"], w["improve"], top=top)

# ============================================================== 7 categories
c = C["cat"]
t = "Pharma and non-pharma, store by store"
sub = ("Product type from the billing software (non-pharma = type 0), with surgical items and baby food picked out by name. "
       "Stock today; sales and margin over 90 days at selling price; days of cover = stock / cost of sale per day.")
k = kpis([(L(c["k"]["np_stock"]), f"non-pharma stock ({c['k']['np_stock_pct']:.0f}% of stock)", "c"),
          (L(c["k"]["np_sales"]), f"non-pharma sales 90d ({c['k']['np_sales_pct']:.0f}% of sales)", "g"),
          (pct(c["k"]["np_gp"]), "non-pharma margin (pharma " + pct(c["k"]["ph_gp"]) + ")", "g"),
          (f"{c['k']['np_cover']:.0f} days", f"non-pharma days of cover (pharma {c['k']['ph_cover']:.0f})", "r"),
          (L(c["k"]["np_idle"]), "non-pharma non-moving + excess", "r")])
bh = body_h(t, sub, k)
rows = c["rows"]
tb = table(["Store", "Type", "Items", "Stock", "Sales 90d", "Margin %", "Days cover", "Non-moving", "Excess"], rows,
           [36, 80, 40, 56, 60, 44, 46, 56, LW - 418], right=(2, 3, 4, 5, 6, 7, 8),
           extra=[("BACKGROUND", (0, i), (-1, i), GREEN_L) for i, r in enumerate(rows, 1) if r[1] == "All types"])
tb2, _ = fill_table(["Biggest non-pharma stock (all stores)", "Stores", "Stock", "Sale 90d", "Days cover"], C["cat_big"],
                    [190, 112, 64, 64, LW - 430], bh - height(tb, LW) - 26, right=(2, 3, 4))
doc.page(t, sub, [k, Spacer(1, 8), two_col(stack([tb, Spacer(1, 8), tb2], LW, gap=0), side(c["found"], c["improve"]), LW, RW, 10)], key="category")

# ============================================================== 8 non-pharma items
ni = C["npitems"]
t = "Non-pharma: best sellers and idle stock"
sub = "Left: the non-pharma, surgical and baby food items that sell most (90 days, selling price). Right side of the table: stock that has not sold in 90 days."
k = kpis([(num(ni["k"]["sold"]), "non-pharma items that sold in 90 days", "g"), (num(ni["k"]["idle_items"]), "non-pharma items in stock, no sale 90 days", "r"),
          (L(ni["k"]["idle_value"]), "value of that idle stock", "r"), (pct(ni["k"]["top50"], 0), "of non-pharma sale comes from the top 50 items", "g"),
          (num(ni["k"]["stores_nil"]), "top sellers at zero in some store", "c")])
bh = body_h(t, sub, k)
hw = (LW - 8) / 2
t1, _ = fill_table(["Store", "Best seller", "Sale 90d", "Stock"], ni["top_rows"], [30, hw - 132, 54, 48], bh - 16, right=(2, 3))
t2, _ = fill_table(["Store", "Idle item", "Stock value", "Last sold"], ni["idle_rows"], [30, hw - 132, 54, 48], bh - 16, right=(2,))
left = two_col(stack([P("Sell most", H3), t1], hw, gap=0), stack([P("Not sold in 90 days", H3), t2], hw, gap=0), hw, hw, 8)
doc.page(t, sub, [k, Spacer(1, 8), two_col(left, side(ni["found"], ni["improve"]), LW, RW, 10)], key="npitems")

# ============================================================== 9 non-pharma order + closing stock
no = C["nporder"]
t = "Non-pharma ordering and closing stock control"
sub = ("Purchases incl. NMW transfers (90 days, at cost) against the cost of what was sold, and the month-end non-pharma stock of the last 12 months. "
       "Bought-not-sold = received in 90 days with no sale since.")
k = kpis([(L(no["k"]["bought"]), "non-pharma bought / received in 90 days", "c"), (L(no["k"]["sold_cost"]), "cost of non-pharma sold in 90 days", "g"),
          (f"{no['k']['ratio']:.2f}x", "bought for every rupee sold (1.00 = balanced)", "r" if no["k"]["ratio"] > 1.05 else "g"),
          (f"{no['k']['close_chg']:+.0f}%", f"month-end non-pharma stock, {no['k']['m0']} to {no['k']['m1']}", "r" if no["k"]["close_chg"] > 0 else "g"),
          (L(no["k"]["bns"]), "received in 90 days, not sold since", "r")])
bh = body_h(t, sub, k)
top = table(["Store", "Bought 90d", "Cost of sale 90d", "Bought / sold", "Stock now", "Days cover", "Bought, not sold"], no["store_rows"],
            [64, 64, 70, 58, 62, 54, LW - 372], right=(1, 2, 3, 4, 5, 6), bold_last=True)
mt = table(["Month-end"] + no["months"], no["month_rows"], [64] + [(LW - 64) / len(no["months"])] * len(no["months"]), right=tuple(range(1, len(no["months"]) + 1)))
bh2 = bh - height(top, LW) - height(mt, LW) - 40
t3, _ = fill_table(["Store", "Bought, not sold since", "Received", "Value", "Last sold"], no["bns_rows"], [36, LW - 200, 50, 60, 54], bh2, right=(3,))
left = stack([top, Spacer(1, 6), P("Month-end non-pharma stock at cost (₹ lakh)", H3), mt, Spacer(1, 6), t3], LW, gap=0)
doc.page(t, sub, [k, Spacer(1, 8), two_col(left, side(no["found"], no["improve"]), LW, RW, 10)], key="nporder")

# ============================================================== 10 unmet
u = C["unmet"]
t = "Customer requirement not met: regular buyers vs stock"
sub = ("Customers who bought the same item at the same store on 3+ bills in 180 days (customer code, or the name on the bill with the doctor). "
       "Usual = their average quantity per bill. Rows: the store holds less than one usual purchase today.")
k = kpis([(num(u["k"]["regulars"]), "regular customer-item pairs (active)", "g"), (num(u["k"]["short_customers"]), "customers we cannot serve in full today", "r"),
          (num(u["k"]["short_items"]), "store-items below one regular's usual quantity", "c"), (rs(u["k"]["risk"]), "sale at risk per month (selling price)", "r"),
          (num(u["k"]["due7"]), "of them are due within 7 days", "c")])
top = table(["Store", "Active regulars", "Customers short", "Items short", "Sale at risk / month", "Lost regulars", "Lost sale / month"], u["store_rows"],
            [56, 64, 64, 56, 72, 60, LW - 372], right=(1, 2, 3, 4, 5, 6), bold_last=True)
rows = [[r.st, short(r.name, 24), short(r.cname, 16), num(r.visits), num(r.usual), num(r.gap), num(max(r.stock, 0)), num(r.due_in), rs(r.risk_month)]
        for r in u["rows"].itertuples()]
std_page("unmet", t, sub, k, ["Store", "Product", "Customer", "Bills", "Usual qty", "Every (days)", "Stock", "Due in (days)", "At risk / month"], rows,
         [34, 118, 84, 30, 40, 42, 36, 42, LW - 426], (3, 4, 5, 6, 7, 8), u["found"], u["improve"],
         "Due in = average gap minus days since the last bill (negative = already due). Names are as typed on the bill.", top=top)

# ============================================================== 11 lapsed
lp = C["lapsed"]
t = "Regular customers lost while the item was at zero"
sub = ("Customers who bought an item 4+ times, have not come back for more than twice their usual gap + 15 days, and the item is at zero "
       "in that store today: very likely lost to the empty shelf.")
k = kpis([(num(lp["k"]["rows"]), "lost regular customer-items", "r"), (num(lp["k"]["customers"]), "different customers", "r"),
          (rs(lp["k"]["lost"]), "their usual monthly purchase (selling price)", "r"), (num(lp["k"]["items"]), "items involved", "c"),
          (num(lp["k"]["cant_one"]), "items now below one regular's usual quantity", "c")])
rows = [[r.st, short(r.name, 26), short(r.cname, 18), num(r.visits), num(r.usual), num(r.gap), d8(r.last_visit), d8(r.last_sold), rs(r.lost_month)]
        for r in lp["rows"].itertuples()]
std_page("lapsed", t, sub, k, ["Store", "Product", "Customer", "Bills", "Usual qty", "Every (days)", "Last bought", "Item last sold", "Lost / month"], rows,
         [34, 128, 92, 30, 40, 42, 44, 44, LW - 454], (3, 4, 5, 8), lp["found"], lp["improve"])

# ============================================================== 11b customer-specific items
ci = C["custitems"]
t = "Customer-specific items: watch list (new and special items)"
sub = ("Items in stock where one customer bought 60%+ of the sale in 12 months (3 buyers at most) and the item was brought in for them or they "
       "came back for it. Customer stopped = not back for twice their usual gap (60 days at least). Rows: stopped and watch items, biggest value first.")
k = kpis([(L(ci["k"]["value"]), f"stock kept for one customer ({num(ci['k']['items'])} items)", "c"),
          (L(ci["k"]["stopped_v"]), f"customer stopped coming ({num(ci['k']['stopped'])} items)", "r"),
          (num(ci["k"]["watch"]), "still buying, stock above 3 purchases", "c"), (L(ci["k"]["inuse_v"]), "in use: follow the customer up", "g"),
          (num(ci["k"]["new"]), "new items (first bought in 12 months)", "p")])
top = table(["Store", "Stopped", "Value", "Watch", "Value", "In use", "Value", "New items"], ci["store_rows"], [56, 52, 60, 48, 56, 52, 60, LW - 384],
            right=tuple(range(1, 8)), bold_last=True)
rows = [[r.st, short(r.name, 22), short(r.cname, 14), short(r.dname, 10), num(r.visits), num(r.usual), d8(r.last_visit), num(r.stock), rs(r.value),
         "Stopped" if r.status.startswith("Customer") else "Watch"] for r in ci["watch"].itertuples()]
std_page("custitems", t, sub, k, ["Store", "Product", "Customer", "Doctor", "Bills", "Usual", "Last bought", "Stock", "Value", "Status"], rows,
         [30, 104, 72, 62, 28, 30, 44, 30, 42, LW - 442], (4, 5, 7, 8), ci["found"], ci["improve"], top=top)

# ============================================================== 12 offers
o = C["offers"]
t = "Offers missed: bought without the offer that was available"
sub = ("Every purchase line of the last 90 days against the best offer known for the same item: free goods another store got, the schemes on "
       "the suppliers' stock lists, and Saradha's offer list (18-12-2026). NMW's own offers are no benchmark (an extra gain). Loss = net rate gap x packs received.")
k = kpis([(rs(o["k"]["loss"]), "offer loss in 90 days", "r"), (rs(o["k"]["missed"]), "no offer taken (missed)", "r"),
          (rs(o["k"]["smaller"]), "took a smaller offer", "c"), (rs(o["k"]["saradha"]), "of it: Saradha list had a better offer", "p"),
          (pct(o["k"]["share"], 0), "lines with the offer where one was known", "g")])
top = table(["Store", "Purchase lines", "With offer", "Missed", "Smaller", "Missed loss", "Smaller loss", "Total loss"], o["store_rows"],
            [50, 56, 52, 46, 46, 62, 62, LW - 374], right=tuple(range(1, 8)), bold_last=True)
rows = [[r.store_code, short(r.product_name, 22), d8(r.grn_date), short(r.supplier_name, 14), f"{num(r.qty)}+{num(r.free)}", f"{r.net_rate:.2f}",
         short(r.o_src, 14), f"{num(r.o_base)}+{num(r.o_free)}", f"{r.o_net:.2f}", rs(r.loss)] for r in o["rows"].itertuples()]
std_page("offers", t, sub, k, ["Store", "Product", "GRN", "Bought from", "Qty+free", "Our net", "Offer seen on", "Offer", "Offer net", "Loss"], rows,
         [32, 104, 38, 72, 38, 36, 58, 34, 38, LW - 450], (4, 5, 7, 8, 9), o["found"], o["improve"], top=top)

# ============================================================== 13 store vs store offers
v = C["svs"]
t = "One store got the offer, another store did not"
sub = ("Same item and MRP: a store bought it with free goods, other stores bought it in the same 90 days without (or with a smaller offer). "
       "Stores only: an offer NMW got is an extra gain, so a store buying elsewhere while NMW is out of stock is no loss.")
k = kpis([(rs(v["k"]["loss"]), "loss: offer was inside the group", "r"), (num(v["k"]["items"]), "items", "c"),
          (num(v["k"]["lines"]), "purchase lines without the offer", "c"), (v["k"]["top_store"], "store that missed most", "r"),
          (v["k"]["top_sup"], "supplier with most missed offers", "p")])
top = table(["Store with the offer", "Store without", "Items", "Loss"], v["pair_rows"], [120, 120, 60, LW - 300], right=(2, 3), bold_last=True)
rows = [[short(r.product_name, 22), r.o_store, short(r.o_supplier, 14), f"{num(r.o_base)}+{num(r.o_free)}", f"{r.o_net:.2f}", r.stores_without.replace(", ", " "),
         num(r.qty), f"{r.avg_net:.2f}", rs(r.loss)] for r in v["rows"].itertuples()]
std_page("svs", t, sub, k, ["Product", "Got offer", "From", "Offer", "Offer net", "Bought without", "Packs", "Their net", "Loss"], rows,
         [104, 36, 70, 36, 40, 92, 32, 38, LW - 448], (3, 4, 6, 7, 8), v["found"], v["improve"], top=top)

# ============================================================== 14 discount gap
g = C["disc"]
t = "Lower discount than another supplier or store gave (same item, same month)"
sub = ("Store purchase lines of 90 days where the same item and MRP was bought cheaper the same month: from another supplier (same store or another "
       "store), or from the same supplier on another bill. Stores only, NMW's rates are no benchmark; company price changes and lines in the offer pages are not part of it.")
k = kpis([(rs(g["k"]["loss"]), "paid above the best rate, 90 days", "r"), (rs(g["k"]["other_sup"]), "another supplier gave more", "r"),
          (rs(g["k"]["same_sup"]), "same supplier, better rate on another bill", "c"),
          (f"{g['k']['gap']:.1f} pts", "average discount gap on those lines", "c"), (g["k"]["worst"], "store paying the most above the best rate", "r")])
top = table(["Store", "Other supplier, same store", "Other supplier, other store", "Same supplier, other bill", "Items", "Loss"], g["store_rows"],
            [50, 96, 96, 96, 50, LW - 388], right=(1, 2, 3, 4, 5), bold_last=True)
SPH, SPW = ["Bought from", "Better rate from", "Stores", "Their disc", "Better disc", "Items", "Loss"], [112, 112, 108, 38, 40, 30, LW - 440]
NSUP = 5
tsp = table(SPH, g["sup_rows"][:NSUP] + [["All supplier pairs (every pair in the Excel)"] + g["sup_rows"][-1][1:]], SPW, right=(3, 4, 5, 6), bold_last=True)
dl_ = g["lines"]
# pharma only (owner 21-12): non-pharma schemes change month on month, so a non-pharma gap is easy to explain away
cat_ = {(r.st, r.pc): calc.engine.category(r.name, r.ptype) for r in D["ctx"]["p"][["st", "pc", "name", "ptype"]].itertuples()}
dl_ = dl_.assign(cat=[cat_.get((a_, b_), "Pharma") for a_, b_ in zip(dl_.st, dl_.pc)])
eg = dl_[(dl_.cat == "Pharma") & ~dl_.why.str.startswith("Same") & (dl_.extra >= 100) & ((dl_.b_disc - dl_.disc) <= 30)]
eg = eg.sort_values("extra", ascending=False).drop_duplicates("key")
eg = pd.concat([eg[eg.st == s_].head(2) for s_ in STORES] + [eg]).drop_duplicates("key")      # every store first, then the biggest
two = lambda a_, b_: P(f"{esc(a_)}<br/><font color='#5E6B63'>{esc(b_)}</font>", CELL)
erows = [[r.st, short(r.name, 19), f"{float(r.pp):,.2f}", two(short(r.sname, 17), d8(r.grndate)), f"{num(r.qty)}+{num(r.free)}", f"{r.cost:,.2f}",
          two(short(r.b_sname, 20), f"{r.b_st} {d8(r.b_grndate)}"), f"{r.b_cost:,.2f}", rs(r.extra)] for r in eg.itertuples()]
EH, EW = ["Store", "Product", "PTR", "Bought from", "Qty+free", "Paid", "Lower rate: supplier, store, date", "Their rate", "Loss"], [28, 96, 38, 84, 38, 40, 92, 40, LW - 456]
bh = body_h(t, sub, k) - height(top, LW) - height(tsp, LW) - 12 - 32
te, _ = fill_table(EH, erows, EW, bh, right=(2, 4, 5, 7, 8), min_rows=4)
doc.page(t, sub, [k, Spacer(1, 8), two_col(stack([top, Spacer(1, 6), P("Top supplier pairs", H3), tsp, Spacer(1, 6),
                                                  P(f"Pharma examples from the bills (pharma {rs(dl_[dl_.cat == 'Pharma'].extra.sum())} of the {rs(dl_.extra.sum())})", H3), te], LW, gap=0),
                                           side(g["found"], g["improve"], "Disc = discount on the PTR after free goods. PTR, paid and their rate = net rate per pack "
                                                "after free goods (rupees). Every pair and line is in the Excel ('Supplier pairs', 'Discount lines', one sheet per store)."),
                                           LW, RW, 10)], key="discount")

# ============================================================== 14b discount store-wise samples
t = "Discount loss: store-wise samples"
sub = "The biggest lines of each store: what it paid, who gave more on the same item that month, and the loss. Every line is in the Excel (one sheet per store)."
k = kpis([(f"{s_} {rs(g['samples'][s_].extra.sum())}", f"{num(g['samples'][s_].key.nunique())} items", "r") for s_ in STORES])
bh = body_h(t, sub, k)
WH_ = lambda r: ("same supplier" if r.why.startswith("Same") else ("same store" if "same store" in r.why else f"at {r.b_st}"))
SW = [30, 112, 84, 36, 84, 50, 36, 28, LW - 460]
SH = ["Store", "Product", "Bought from", "Their disc", "Better rate from", "Where", "Better disc", "Units", "Loss"]
best_k, tb = 3, None
for kk in range(12, 2, -1):
    rows = []
    for s_ in STORES:
        rows += [[s_, short(r.name, 24), short(r.sname, 17), pct(r.disc), "same, other bill" if r.why.startswith("Same") else short(r.b_sname, 17),
                  WH_(r) if not r.why.startswith("Same") else (f"at {r.b_st}" if r.b_st != s_ else "same store"),
                  pct(r.b_disc), num(r.units), rs(r.extra)] for r in g["samples"][s_].head(kk).itertuples()]
    tb = table(SH, rows, SW, right=(3, 6, 7, 8))
    if height(tb, LW) <= bh:
        best_k = kk
        break
sfound = [f"{s_}: {rs(g['samples'][s_].extra.sum())} on {num(g['samples'][s_].key.nunique())} items; biggest "
          f"{short(g['samples'][s_].iloc[0]['name'], 22)} from {short(g['samples'][s_].iloc[0].sname, 18)}." for s_ in STORES if len(g["samples"][s_])]
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, side(sfound, ["PM checks the store's top 10 lines here every Monday with the supplier.",
                                                             "Better supplier known: move the item to that supplier in the order rule book.",
                                                             "Same supplier, lower rate on another bill: ask the supplier for the same rate on every bill."],
                                                    found_title="By store"), LW, RW, 10)], key="discsamp")

# ============================================================== 14c generic rate check
gn = C["generic"]
t = "Generic rate check: 250 generic items, every store and NMW"
sub = ("Generic = pharma item with a net rate of 40% of MRP or less, bought by 2+ stores / NMW in 90 days; the 250 with the biggest purchase value. "
       "Lowest = the lowest store rate on the same item and MRP. NMW rate shown for reference (a gain, never a loss).")
k = kpis([(num(gn["k"]["items"]), f"generic items, {L(gn['k']['value'])} bought by the stores", "g"),
          (rs(gn["k"]["loss"]), "paid above the lowest store rate", "r"), (num(gn["k"]["wh_items"]), "of them NMW also bought", "c"),
          (num(gn["k"]["wh_cheaper"]), "NMW rate below every store", "g"), (rs(gn["k"]["wh_save"]), "more saving if bought via NMW", "p")])
top = table(["Store", "Items", "Lines", "Bought", "At lowest rate", "Above lowest", "Saving via NMW"], gn["store_rows"],
            [56, 50, 50, 64, 70, 80, LW - 370], right=tuple(range(1, 7)), bold_last=True)
f2 = lambda v: "–" if v != v else f"{v:.2f}"
rows = [[short(r.name, 22), f"{r.mrp:.0f}", f2(r.low_cost), r.low_st, short(r.low_sname, 14), f2(r.wh_cost)]
        + [f2(getattr(r, f"rate_{s_}", np.nan)) for s_ in STORES] + [rs(r.loss)] for r in gn["rows"].itertuples()]
std_page("generic", t, sub, k, ["Product", "MRP", "Lowest", "At", "Lowest from", "NMW"] + STORES + ["Loss"], rows,
         [92, 28, 32, 26, 66, 32] + [32] * len(STORES) + [LW - 276 - 32 * len(STORES)], tuple(range(1, 3)) + tuple(range(5, 7 + len(STORES))),
         gn["found"], gn["improve"], top=top)

# ============================================================== 15 customer follow-up (future)
f = C["follow"]
t = "Customer mobile numbers and follow-ups (next step)"
sub = "What the bills hold today, and the plan to capture mobile numbers and follow up regular customers before they run out."
k = kpis([(num(f["k"]["bills"]), "bills in 90 days (5 stores)", "g"), (pct(f["k"]["code_pct"], 0), "carry a customer code", "c"),
          (pct(f["k"]["name_pct"], 0), "carry a typed name", "g"), (num(f["k"]["regulars"]), "regular customers found (3+ bills of an item)", "g"),
          ("0%", "carry a mobile number in the synced data", "r")])
bh = body_h(t, sub, k)
tb = table(["Store", "Bills 90d", "With customer code", "Code %", "Different codes", "Different names"], f["store_rows"], [70, 70, 80, 60, 80, LW - 360],
           right=(1, 2, 3, 4, 5), bold_last=True)
steps = box("Plan", f["plan"], LW, "s", numbered=True)
due_rows = [[r.st, short(r.cname, 18), short(r.name, 28), num(r.usual), num(max(r.stock, 0)), num(r.due_in)] for r in C["due_rows"].itertuples()]
td, _ = fill_table(["Store", "Customer", "Item", "Usual qty", "Stock", "Due in (days)"], due_rows, [36, 100, 170, 50, 50, LW - 406],
                   bh - height(tb, LW) - height(steps, LW) - 34, right=(3, 4, 5))
doc.page(t, sub, [k, Spacer(1, 8), two_col(stack([tb, Spacer(1, 8), steps, Spacer(1, 6), P("Sample follow-up list: regulars due soon whose item is short", H3), td], LW, gap=0), side(f["found"], f["improve"], found_title="What we have today",
                                                                                             improve_title="What it gives us"), LW, RW, 10)], key="followup")

# ============================================================== 16 plan
pl = C["plan"]
t = "Improvement plan, topic by topic"
sub = ("One line per topic: the issue in numbers, what to do, who does it and the target. Review every Monday with the store and purchase managers. "
       "Top row: what the targets are worth.")
k = kpis(C["recover"])
bh = body_h(t, sub, k)
BIG = S(size=7.8, lead=9.8); BIGB = S(font="UIB", size=7.8, lead=9.8)
pl2 = [[P(a, BIGB), P(esc(b), BIG), P(esc(c_), BIG), P(d, BIG), P(e_, BIG)] for a, b, c_, d, e_ in pl]
tb = table(["Topic", "Issue today", "What to do", "Who", "Target"], pl2, [96, 196, 290, 76, W - 658],
           extra=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 3.2), ("BOTTOMPADDING", (0, 1), (-1, -1), 3.2)])
wk = [[P(a, BIGB), P(b, BIG), P(c_, BIG)] for a, b, c_ in C["controls"]]
tw = table(["When", "Control", "Who"], wk, [96, W - 268, 172])
doc.page(t, sub, [k, Spacer(1, 8), tb, Spacer(1, 10), P("Daily and weekly controls", H3), tw], key="plan")
import os
pickle.dump({"disc": C["disc"]["lines"], "offers": C["offers"]["lines"], "svs": C["svs"]["rows"]}, open(os.path.join(_env.WORK, "deep_frames.pkl"), "wb"))
FIGS_OUT = dict(disc=C["disc"]["k"]["loss"], disc_worst=C["disc"]["k"]["worst"], offers=C["offers"]["k"]["loss"], svs=C["svs"]["k"]["loss"])
import json as _json
_json.dump({k_: (float(v_) if isinstance(v_, (int, float, np.integer, np.floating)) else v_) for k_, v_ in FIGS_OUT.items()},
           open(os.path.join(_env.WORK, "deep_figs.json"), "w"), indent=1)
doc.build()
