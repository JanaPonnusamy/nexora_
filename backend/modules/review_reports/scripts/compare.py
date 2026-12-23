"""Nathan Medicals - compare report Apr 2025 to Nov 2026 (owner 20-12): page 1 = MediQ Compare Months (Month A against Month B, the same
figures as MediQ's A4 report image) with better / worse; then month by month for the 5 stores: sale, margin, buying, closing stock and stock
days, non-moving, nil, pharma / non-pharma, bills, expiry returns. One topic per page.
usage: python compare.py COMPARE.pkl OUT.pdf OUT.xlsx"""
import os, sys, pickle
import numpy as np, pandas as pd
import _env
import kit
import mediq_compare
from kit import *

O = pickle.load(open(sys.argv[1], "rb"))
OUT_PDF, OUT_XLSX = sys.argv[2:4]
TNAME = O.get("tenant_name") or "Nathan Medicals"
kit.PG_FILE = os.path.join(_env.WORK, "compare_pages.json")
L = lambda v: lakh(v, 2)
pct = lambda a, b: a / b * 100 if b else np.nan
pf = lambda v: "–" if v != v else f"{v:.0f}%"
pf1 = lambda v: "–" if v != v else f"{v:.1f}%"
chg = lambda a, b: "–" if not b else f"{(a - b) / abs(b) * 100:+.0f}%"
LW = 492
RW = W - LW - 10

pt = O["pt"].copy()
for c in ("sq", "stock", "sv", "sale", "cos", "pur", "tin", "tout", "prv", "tx"):
    pt[c] = pd.to_numeric(pt[c], errors="coerce").fillna(0)
pt["grp"] = np.where(pt.ptype == 0, "Non-pharma", "Pharma")
STORES = sorted(pt.st.unique())
MONTHS = sorted(pt.m.unique())
ML = {m: pd.Timestamp(m).strftime("%b %y") for m in MONTHS}
FIRST, LAST = MONTHS[0], MONTHS[-1]
FY0 = pd.Timestamp(year=LAST.year if LAST.month >= 4 else LAST.year - 1, month=4, day=1)       # financial year to date: Apr .. last month
P26 = [m for m in MONTHS if FY0 <= m <= LAST]
P25 = [m for m in MONTHS if FY0 - pd.DateOffset(years=1) <= m <= LAST - pd.DateOffset(years=1)]
NOV25 = LAST - pd.DateOffset(years=1)                                                     # the same month a year before
PER = f"{P26[0]:%b}-{LAST:%b}" if P26[0] != LAST else f"{LAST:%b}"
PER26, PER25 = f"{PER} {LAST:%y}", f"{PER} {NOV25:%y}"
LB, LY = f"{LAST:%b %y}", f"{NOV25:%b %y}"
RANGE = f"{FIRST:%b %Y} - {LAST:%b %Y}"
kit.FOOT = f"{TNAME} · Compare {RANGE}, {len(STORES)} stores · Nexora engine, head-office copy (read only)"

# ------------------------------------------------------------------ item-month flags: non-moving (no sale this + 2 months before), nil (sold in 2 of 3 months before, zero at month end)
sq = pt.pivot_table(index=["st", "pc"], columns="m", values="sq", aggfunc="sum", fill_value=0).reindex(columns=MONTHS, fill_value=0)
stk = pt.pivot_table(index=["st", "pc"], columns="m", values="stock", aggfunc="sum", fill_value=0).reindex(columns=MONTHS, fill_value=0)
svp = pt.pivot_table(index=["st", "pc"], columns="m", values="sv", aggfunc="sum", fill_value=0).reindex(columns=MONTHS, fill_value=0)
sold = (sq > 0).astype(int)
no3 = (sq.T.rolling(3).sum().T == 0)                                  # no sale in this month and the 2 before
sold_before = sold.T.shift(1).rolling(3).sum().T                      # months with a sale among the 3 before
nmv = (svp.where(no3 & (stk > 0), 0)).groupby(level=0).sum()          # value per store x month
nilc = ((sold_before >= 2) & (stk <= 0)).groupby(level=0).sum()
nmv.loc[:, MONTHS[:2]] = np.nan                                       # needs 3 months of history
nilc = nilc.astype(float); nilc.loc[:, MONTHS[:3]] = np.nan

# ------------------------------------------------------------------ store x month frame
g = pt.groupby(["st", "m"]).agg(sale=("sale", "sum"), cos=("cos", "sum"), pur=("pur", "sum"), tin=("tin", "sum"), tout=("tout", "sum"),
                                prv=("prv", "sum"), stock=("sv", "sum"), items=("sq", lambda x: int((x > 0).sum()))).reset_index()
g["nm"] = [nmv.loc[s, m] for s, m in zip(g.st, g.m)]
g["nil"] = [nilc.loc[s, m] for s, m in zip(g.st, g.m)]
g = g.merge(O["er"].assign(er=pd.to_numeric(O["er"].er, errors="coerce")), on=["st", "m"], how="left").merge(O["bills"], on=["st", "m"], how="left")
g = g.fillna({"er": 0, "bills": 0})
g["buy"] = g.pur + g.tin - g.prv
# sale, closing stock and GP as MediQ's Monthly Sales Analysis shows them (compare_data.py reads them through the live report code);
# cost of sales = sale - GP (the Control Report rule: cost from the stock movement), used for margin and stock days
if "mon" in O:
    mo = O["mon"][~O["mon"].internal].rename(columns={"Sales": "sale_m", "ClosingStock": "stock_m"})
    mo["cos_m"] = mo.sale_m - mo.GP
    g = g.merge(mo[["st", "m", "sale_m", "cos_m", "stock_m"]], on=["st", "m"], how="left")
    g["sale"], g["cos"], g["stock"] = g.sale_m.fillna(g.sale), g.cos_m.fillna(g.cos), g.stock_m.fillna(g.stock)
    g = g.drop(columns=["sale_m", "cos_m", "stock_m"])
gp = pt.groupby(["st", "m", "grp"]).agg(sale=("sale", "sum"), cos=("cos", "sum"), stock=("sv", "sum")).reset_index()


def piv(col, agg="sum"):
    p = g.pivot_table(index="m", columns="st", values=col, aggfunc=agg).reindex(index=MONTHS, columns=STORES)
    p["Total"] = p[STORES].sum(axis=1, min_count=1)
    return p


sale, cos, stock, buy = piv("sale"), piv("cos"), piv("stock"), piv("buy")
nm, nil, er, bills, items = piv("nm"), piv("nil"), piv("er"), piv("bills"), piv("items")
days = pd.Series([pd.Timestamp(m).days_in_month for m in MONTHS], index=MONTHS)
marg = (sale - cos) / sale * 100
sdays = stock.div(cos.div(days, axis=0))
bratio = buy / cos
nm_pct = nm / stock * 100
abill = sale / bills.replace(0, np.nan)


def per(p, months, how="sum"):
    return p.loc[months].sum() if how == "sum" else p.loc[months].mean()


S25, S26 = per(sale, P25), per(sale, P26)
C25, C26 = per(cos, P25), per(cos, P26)
M25, M26 = (S25 - C25) / S25 * 100, (S26 - C26) / S26 * 100
B25, B26 = per(bills, P25), per(bills, P26)

# ------------------------------------------------------------------ PDF
doc = Doc(OUT_PDF)
doc.doc.title = f"{TNAME} - compare {RANGE}"


from reportlab.graphics.shapes import Drawing, String, Line
from reportlab.graphics.charts.linecharts import HorizontalLineChart


def fit_table(head, rows, widths, max_h, right=(), extra=None, bold_last=False):
    """The same table with the most row padding that still fits max_h (one page, not half empty)."""
    best = None
    for pad in (7, 6, 5, 4.4, 3.8, 3.2, 2.6, 2.2):
        tb = table(head, rows, widths, right, (extra or []) + [("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)], bold_last)
        best = tb
        if height(tb, sum(widths)) <= max_h:
            return tb
    return best


def chart(series, w, h, fmt=lambda v: f"{v:,.0f}", title=None):
    """Line chart over the months; series = [(label, values, colour)]."""
    d = Drawing(w, h)
    c = HorizontalLineChart()
    c.x, c.y, c.width, c.height = 34, 30, w - 44, h - 48
    c.data = [[(v if v == v else None) for v in vals] for _, vals, _ in series]
    c.categoryAxis.categoryNames = [ML[m] if i % 3 == 0 else "" for i, m in enumerate(MONTHS)]
    c.categoryAxis.labels.fontName, c.categoryAxis.labels.fontSize = "UI", 6.2
    c.categoryAxis.labels.angle, c.categoryAxis.labels.dy, c.categoryAxis.labels.dx = 0, -2, 0
    c.valueAxis.labels.fontName, c.valueAxis.labels.fontSize = "UI", 6.2
    c.valueAxis.labelTextFormat = fmt
    vals = [v for _, vv, _ in series for v in vv if v == v]
    lo, hi = min(vals), max(vals)
    c.valueAxis.valueMin, c.valueAxis.valueMax = max(0, lo - (hi - lo) * 0.15) if lo >= 0 else lo, hi + (hi - lo) * 0.1 + 1e-9
    c.valueAxis.gridStrokeColor, c.valueAxis.visibleGrid, c.valueAxis.gridStrokeWidth = RULE, 1, 0.4
    c.valueAxis.strokeColor = c.categoryAxis.strokeColor = RULE
    c.joinedLines = 1
    for i, (_, _, col) in enumerate(series):
        c.lines[i].strokeColor, c.lines[i].strokeWidth = col, 1.8
    d.add(c)
    x = 34
    for lab, _, col in series:
        d.add(Line(x, 8, x + 12, 8, strokeColor=col, strokeWidth=2)); d.add(String(x + 15, 5.5, lab, fontName="UI", fontSize=6.8, fillColor=INK))
        x += 22 + len(lab) * 3.6
    if title:
        d.add(String(0, h - 10, title, fontName="UIB", fontSize=8, fillColor=GREEN))
    return d


SCOL = [GREEN, COPPER, RED, PLUM, colors.HexColor("#3A6EA5")]


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def mpage(key, t, sub, k, p, fmt, found, improve, extra=None, foot=None, total=True, cfmt=None, cdiv=1.0):
    """Month rows x store columns (+ Total, + extra columns)."""
    cols = STORES + (["Total"] if total else [])
    head = ["Month"] + [("5 stores" if c == "Total" else c) for c in cols] + ([e[0] for e in extra] if extra else [])
    rows = []
    for m in MONTHS:
        r = [ML[m]] + [fmt(p.loc[m, c]) for c in cols]
        if extra:
            r += [e[1](m) for e in extra]
        rows.append(r)
    n_ex = len(extra) if extra else 0
    cw = (LW - 46) / (len(cols) + n_ex)
    bh = body_h(t, sub, k)
    tb = fit_table(head, rows, [46] + [cw] * (len(cols) + n_ex), bh, right=tuple(range(1, len(head))),
               extra=[("LINEABOVE", (0, MONTHS.index(P26[0]) + 1), (-1, MONTHS.index(P26[0]) + 1), 0.9, GREEN),
                      ("FONTNAME", (0, len(MONTHS)), (-1, len(MONTHS)), "UIB")])
    items_ = [box("What we found", found, RW, "r"), box("How to improve", improve, RW, "g")]
    if foot:
        items_.append(note(foot))
    used = height(stack(items_, RW), RW) + 6
    ch = min(bh - used, 230)
    if ch > 90:
        items_.append(chart([(st_, [p.loc[m, st_] / cdiv for m in MONTHS], SCOL[i]) for i, st_ in enumerate(STORES)], RW, ch, cfmt or (lambda v: f"{v:,.0f}"),
                            "By store, month by month"))
    doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, stack(items_, RW), LW, RW, 10)], key=key)


def yoy(p, m):
    prev = pd.Timestamp(m) - pd.DateOffset(years=1)
    return chg(p.loc[m, "Total"], p.loc[prev, "Total"]) if prev in p.index else "–"


def best_worst(d):
    d = d.dropna()
    return d.idxmax(), d.idxmin()


# ============================================================== 1 store comparison (MediQ Monthly Sales Analysis -> Compare Months, same numbers)
CV = mediq_compare.view(O["cmp"])
CT, CS = CV["total"], CV["summary"]
MA_, MB_ = pd.Timestamp(CV["month_a"] + "-01"), pd.Timestamp(CV["month_b"] + "-01")
la, lb = MA_.strftime("%b %y"), MB_.strftime("%b %y")
gpc = lambda v: "–" if v != v else f"{v:+.1f}%"
dlt = lambda v: ("+" if v >= 0 else "-") + num(abs(v))
mon_ = O["mon"][~O["mon"].internal]
mgn = {m: mon_[mon_.m == m].GP.sum() / mon_[mon_.m == m].GPSales.sum() * 100 for m in (MA_, MB_)}


def crow(r, label):
    return [label, num(r["SalesA"]), num(r["SalesB"]), gpc(r["SalesGrowthPercent"]), num(r["AvgDailySalesA"]), num(r["AvgDailySalesB"]),
            gpc(r["AvgDailySalesGrowthPercent"]), num(r["StockA"]), num(r["StockB"]), gpc(r["StockGrowthPercent"]), num(r["PendingA"]), num(r["PendingB"]),
            dlt(r["PendingDelta"]), f"{r['PaidUpStockPercentA']:.1f}%", f"{r['PaidUpStockPercentB']:.1f}%", f"{r['PaidUpDelta']:+.1f} pts"]


rows = [crow(r, r["StoreCode"]) for r in CV["network"]] + [crow(CT, "5 stores")]
rows += [crow(r, f"{r['StoreCode']} (warehouse)") for r in CV["internal"]]
n_net = len(CV["network"]) + 1
t = f"Store comparison: {MA_:%b %Y} against {MB_:%b %Y}"
sub = (f"Monthly Sales Analysis, Compare Months (Month A {MA_:%b %Y}, Month B {MB_:%b %Y}), the same figures MediQ shows. The warehouse sells to the stores "
       "at cost and is kept out of the 5-store total. Closing stock and supplier pending are month-end balances; paid-up stock = (stock - pending) / stock.")
k = kpis([(gpc(CT["SalesGrowthPercent"]), f"sales {la} to {lb}: {rs(CT['SalesA'])} to {rs(CT['SalesB'])}", "g"),
          (gpc(CT["AvgDailySalesGrowthPercent"]), f"avg sales a day: {rs(CT['AvgDailySalesA'])} to {rs(CT['AvgDailySalesB'])}", "g"),
          (gpc(CT["StockGrowthPercent"]), f"closing stock: {rs(CT['StockA'])} to {rs(CT['StockB'])}", "c"),
          (rs(CT["PendingB"]), f"supplier pending {lb} (was {rs(CT['PendingA'])}; to NMW {rs(CT['PendingNMWB'])})", "p"),
          (rs(CT["WorkingCapitalImpact"]), "working-capital impact (stock up + pending down)", "c"),
          (f"{CV['growers']} / {len(CV['network'])}", f"stores growing; best {CV['best']['StoreCode']}, lowest {CV['worst']['StoreCode']}", "g")])
ct = table(["Store", f"Sales {la}", f"Sales {lb}", "Growth", f"Avg/day {la}", f"Avg/day {lb}", "Growth", f"Stock {la}", f"Stock {lb}", "Growth",
            f"Pending {la}", f"Pending {lb}", "Difference", f"Paid-up {la}", f"Paid-up {lb}", "Change"], rows,
           [72] + [(W - 72) / 15] * 15, right=tuple(range(1, 16)),
           extra=[("FONTNAME", (0, n_net), (-1, n_net), "UIB"), ("BACKGROUND", (0, n_net), (-1, n_net), GREEN_L),
                  ("LINEABOVE", (0, n_net), (-1, n_net), 0.8, GREEN), ("LINEABOVE", (0, n_net + 1), (-1, n_net + 1), 0.8, GREEN)])
cell = lambda v, bold=False: P(esc(v), S(font="UIB" if bold else "UI", size=7.6, lead=9.4, alignment=2))
prow = []
for label, key, bold, bad in mediq_compare.SUMMARY_ROWS + [("Profit / growth in net position", "net", True, False)]:
    va, vb = CS["a"][key], CS["b"][key]
    prow.append([P(esc(label), S(font="UIB" if bold else "UI", size=7.6, lead=9.4)), cell(num(va), bold), cell(num(vb), bold), cell(dlt(vb - va), bold),
                 cell(gpc(mediq_compare.growth(va, vb)), bold)])
pw = W * 0.56
pt_ = table(["Position (stores + warehouse)", f"{la} (opening)", lb, "Change", "Growth"], prow, [pw - 4 * 62, 62, 62, 62, 62], right=(1, 2, 3, 4))
nmw_b = CV["internal"][0] if CV["internal"] else None
sd_a = CT["StockA"] / ((CT["SalesA"] * (1 - mgn[MA_] / 100)) / MA_.days_in_month)
sd_b = CT["StockB"] / ((CT["SalesB"] * (1 - mgn[MB_] / 100)) / MB_.days_in_month)
npst = gp[gp.grp == "Non-pharma"].groupby("m").stock.sum()
better, worse = [], []
(better if CT["SalesGrowthPercent"] > 0 else worse).append(f"Sales {gpc(CT['SalesGrowthPercent'])}: {L(CT['SalesA'])} to {L(CT['SalesB'])} a month.")
(better if mgn[MB_] >= mgn[MA_] else worse).append(f"Margin {mgn[MA_]:.1f}% to {mgn[MB_]:.1f}%.")
(better if CT["StockGrowthPercent"] < CT["SalesGrowthPercent"] else worse).append(
    f"Closing stock {gpc(CT['StockGrowthPercent'])}, slower than sales; stock days {sd_a:.0f} to {sd_b:.0f}." if CT["StockGrowthPercent"] < CT["SalesGrowthPercent"]
    else f"Closing stock {gpc(CT['StockGrowthPercent'])}, faster than sales; stock days {sd_a:.0f} to {sd_b:.0f}.")
(better if CS["b"]["net"] > CS["a"]["net"] else worse).append(f"Net position (stock - supplier pending, NMW in) {L(CS['a']['net'])} to {L(CS['b']['net'])}.")
(better if bills.loc[MB_, "Total"] > bills.loc[MA_, "Total"] else worse).append(
    f"Bills {bills.loc[MA_, 'Total']:,.0f} to {bills.loc[MB_, 'Total']:,.0f} a month; average bill {abill.loc[MA_, 'Total']:,.0f} to {abill.loc[MB_, 'Total']:,.0f} rupees.")
(worse if nm_pct.loc[LAST, "Total"] > nm_pct.loc[NOV25, "Total"] else better).append(
    f"No sale in 3 months at month end {pf(nm_pct.loc[NOV25, 'Total'])} to {pf(nm_pct.loc[LAST, 'Total'])} of stock ({LY} to {LB}).")
(worse if nil.loc[LAST, "Total"] > nil.loc[NOV25, "Total"] else better).append(f"Nil at month end {nil.loc[NOV25, 'Total']:.0f} to {nil.loc[LAST, 'Total']:.0f} items ({LY} to {LB}).")
np_g = mediq_compare.growth(npst.get(MA_, 0), npst.get(MB_, 0))
(worse if np_g > CT["SalesGrowthPercent"] else better).append(f"Non-pharma stock {gpc(np_g)} against sales {gpc(CT['SalesGrowthPercent'])}.")
if nmw_b:
    worse.append(f"NMW (from Dec 25) owes its suppliers {rs(nmw_b['PendingB'])} against {rs(nmw_b['StockB'])} stock: paid-up {nmw_b['PaidUpStockPercentB']:.1f}%.")
todo = [f"Closing-stock target per store each month in days of cost of sales (now {sd_b:.0f}, target 40), NMW included.",
        f"{CV['worst']['StoreCode']}: slowest growth ({gpc(CV['worst']['SalesGrowthPercent'])}); cut its stock first (non-moving transfers, no re-order of slow items).",
        "Store dues to NMW settled monthly so NMW pays its suppliers; this page from MediQ Compare Months on the 1st."]
rw_ = W - pw - 10
right_ = stack([box("Better", better, rw_, "g"), box("Worse", worse, rw_, "r")], rw_)
left_ = stack([P("Position: stock less supplier pending, warehouse included (store dues to NMW count as paid)", H3), pt_, Spacer(1, 8),
               box("What to do", todo, pw, "p")], pw)
doc.page(t, sub, [k, Spacer(1, 8), P("Stores, ranked by sales growth (5-store total without the warehouse)", H3), ct, Spacer(1, 8),
                  two_col(left_, right_, pw, rw_, 10)], key="overview")

# ============================================================== 2 group month by month
rows = []
for m in MONTHS:
    rows.append([ML[m], L(sale.loc[m, "Total"]), yoy(sale, m), pf1(marg.loc[m, "Total"]), L(buy.loc[m, "Total"]), f"{bratio.loc[m, 'Total']:.2f}",
                 L(stock.loc[m, "Total"]), f"{sdays.loc[m, 'Total']:.0f}", L(nm.loc[m, "Total"]) if nm.loc[m, "Total"] == nm.loc[m, "Total"] else "–",
                 pf(nm_pct.loc[m, "Total"]), "–" if nil.loc[m, "Total"] != nil.loc[m, "Total"] else f"{nil.loc[m, 'Total']:,.0f}", L(er.loc[m, "Total"]),
                 f"{bills.loc[m, 'Total']:,.0f}", rs(abill.loc[m, "Total"]), f"{items.loc[m, 'Total']:,.0f}"])
rows.append([f"{PER25}", L(S25["Total"]), "", pf1(M25["Total"]), L(per(buy, P25)["Total"]), f"{per(buy, P25)['Total'] / C25['Total']:.2f}", "", "", "", "", "",
             L(per(er, P25)["Total"]), f"{B25['Total']:,.0f}", rs(S25['Total'] / B25['Total']), ""])
rows.append([f"{PER26}", L(S26["Total"]), chg(S26["Total"], S25["Total"]), pf1(M26["Total"]), L(per(buy, P26)["Total"]),
             f"{per(buy, P26)['Total'] / C26['Total']:.2f}", "", "", "", "", "", L(per(er, P26)["Total"]), f"{B26['Total']:,.0f}", rs(S26['Total'] / B26['Total']), ""])
t = "5 stores month by month: sale, margin, buying, stock, non-moving, nil, expiry, bills"
sub = ("Buy = purchases + transfers in - purchase returns, at cost; Buy / cost = buy against the cost of what was sold (above 1.00 = stock building up). "
       "YoY = against the same month a year before. Items sold = item lines with a sale in the month (all stores).")
k = kpis([(L(sale.loc[LAST, "Total"]), f"sale {LB} ({yoy(sale, LAST)} on {LY})", "g"), (pf1(marg.loc[LAST, "Total"]), f"margin {LB}", "g"),
          (L(stock.loc[LAST, "Total"]), f"closing stock {LB} ({sdays.loc[LAST, 'Total']:.0f} days)", "c"),
          (f"{per(buy, P26)['Total'] / C26['Total']:.2f}", f"buy / cost, {PER26}", "c"), (f"{abill.loc[LAST, 'Total']:,.0f}", f"average bill {LB} (rupees)", "p")])
tb = fit_table(["Month", "Sale", "YoY", "Margin", "Buy", "Buy / cost", "Stock", "Days", "Non-moving", "% stock", "Nil", "ER", "Bills", "Avg bill", "Items sold"], rows,
           [56, 54, 40, 42, 54, 44, 54, 34, 54, 40, 40, 48, 52, 48, W - 680], body_h(t, sub, k) - 4, right=tuple(range(1, 15)),
           extra=[("LINEABOVE", (0, P26 and MONTHS.index(P26[0]) + 1), (-1, MONTHS.index(P26[0]) + 1), 0.9, GREEN),
                  ("FONTNAME", (0, len(MONTHS) + 1), (-1, -1), "UIB"), ("BACKGROUND", (0, len(MONTHS) + 1), (-1, -1), GREEN_L),
                  ("LINEABOVE", (0, len(MONTHS) + 1), (-1, len(MONTHS) + 1), 0.8, GREEN)])
doc.page(t, sub, [k, Spacer(1, 8), tb], key="group")

# ============================================================== 3 sale by store
k = kpis([(L(sale.loc[LAST, s]), f"{s} sale {LB} ({chg(sale.loc[LAST, s], sale.loc[NOV25, s])})", "g") for s in STORES])
found = [f"{s}: {PER} {L(S25[s])} to {L(S26[s])} ({chg(S26[s], S25[s])})." for s in STORES]
lo_m = sale.loc[P26, "Total"].idxmin()
found.append(f"Lowest month of {PER26}: {ML[lo_m]} ({L(sale.loc[lo_m, 'Total'])}); highest {ML[sale.loc[P26, 'Total'].idxmax()]} ({L(sale.loc[P26, 'Total'].max())}).")
improve = ["Monthly sale target per store from the same month last year + growth; reviewed on the 1st.",
           "The weakest store's lost sale is mostly nil stock: nil list twice a day (all-stores review).",
           "Customer follow-up (regular customers who stopped) per store each week."]
mpage("sale", f"Sale by store, month by month ({RANGE})", f"Sale value per store and month (lakh). The green line marks {P26[0]:%b %Y}. Last column: 5 stores against the same month a year before.",
      k, sale, L, found, improve, extra=[("YoY", lambda m: yoy(sale, m))], cdiv=1e5, cfmt=lambda v: f"{v:.0f} L")

# ============================================================== 4 margin by store
k = kpis([(pf1(M26[s]), f"{s} margin {PER26} ({M26[s] - M25[s]:+.1f} pts)", "g" if M26[s] >= M25[s] else "r") for s in STORES])
up, dn = best_worst((M26 - M25)[STORES])
found = [f"5 stores: margin {pf1(M25['Total'])} ({PER25}) to {pf1(M26['Total'])} ({PER26}).",
         f"Best gain {up} ({M26[up] - M25[up]:+.1f} pts); weakest {dn} ({M26[dn] - M25[dn]:+.1f} pts).",
         f"Highest margin store now: {M26[STORES].idxmax()} {pf1(M26[STORES].max())}; lowest {M26[STORES].idxmin()} {pf1(M26[STORES].min())}."]
improve = ["Buy from the supplier with the better discount (discount-gap page of the deep analysis).",
           "Missed offers cost margin: offer list checked at order time.",
           "Below-cost bills (DoNotCheckCostInBill) reviewed weekly per store."]
mpage("margin", "Margin % by store, month by month", "Margin = (sale value - cost of sales) / sale value, per store and month.", k, marg, pf1, found, improve, cfmt=lambda v: f"{v:.0f}%")

# ============================================================== 5 closing stock and stock days
k = kpis([(L(stock.loc[LAST, s]), f"{s} stock {LB} ({chg(stock.loc[LAST, s], stock.loc[NOV25, s])} on {LY})", "c") for s in STORES])
found = [f"{s}: {L(stock.loc[NOV25, s])} to {L(stock.loc[LAST, s])}; stock days {sdays.loc[NOV25, s]:.0f} to {sdays.loc[LAST, s]:.0f}." for s in STORES]
improve = ["Target: stock days back to the Apr 2025 level per store within 3 months.",
           "No order of items above 30 days of sale; bulk lots through NMW only.",
           "Non-moving transfers every Monday; dead stock returned."]
mpage("stock", "Closing stock by store, month by month, and stock days", "Month-end stock at cost per store (lakh). Days = 5 stores' stock / cost of sales per day of that month.",
      k, stock, L, found, improve, extra=[("Days", lambda m: f"{sdays.loc[m, 'Total']:.0f}")], cdiv=1e5, cfmt=lambda v: f"{v:.0f} L")

# ============================================================== 6 non-moving
k = kpis([(pf(nm_pct.loc[LAST, s]), f"{s} non-moving {LB} (was {pf(nm_pct.loc[NOV25, s])})", "r") for s in STORES])
found = [f"{s}: non-moving {L(nm.loc[NOV25, s])} ({pf(nm_pct.loc[NOV25, s])}) to {L(nm.loc[LAST, s])} ({pf(nm_pct.loc[LAST, s])})." for s in STORES]
improve = ["Monday transfer to the selling branch; return dead stock with the supplier.",
           "No re-order of an item with non-moving stock at the store.",
           "Target: non-moving under 10% of stock per store."]
mpage("nonmoving", "Non-moving stock by store, month by month", "Stock at month end on items with no sale in that month and the 2 before (lakh, at cost). From {MONTHS[2]:%b %Y} (3 months of history needed). "
      "Last column: share of the 5 stores' stock.", k, nm, lambda v: "–" if v != v else L(v), found, improve, extra=[("% stock", lambda m: pf(nm_pct.loc[m, "Total"]))], cdiv=1e5, cfmt=lambda v: f"{v:.1f} L")

# ============================================================== 7 nil
k = kpis([(f"{nil.loc[LAST, s]:.0f}", f"{s} nil end of {LB} (was {nil.loc[NOV25, s]:.0f})", "r") for s in STORES])
found = [f"{s}: {nil.loc[NOV25, s]:.0f} items at zero end of {LY}, {nil.loc[LAST, s]:.0f} end of {LB}." for s in STORES]
improve = ["Nil list at 10 am and 4 pm; branch / NMW first, order the same day.",
           "Minimum stock for regular sellers ('keep at least').",
           "Money for nil items comes from cutting the over-buying."]
mpage("nil", "Nil stock at month end by store", f"Items sold in at least 2 of the 3 months before, with zero stock at the end of the month. From {MONTHS[3]:%b %Y}.", k, nil,
      lambda v: "–" if v != v else f"{v:,.0f}", found, improve)

# ============================================================== 8 buying against selling
k = kpis([(f"{per(buy, P26)[s] / C26[s]:.2f}", f"{s} buy / cost {PER26} (was {per(buy, P25)[s] / C25[s]:.2f})", "c") for s in STORES])
found = [f"{s}: bought {L(per(buy, P26)[s])} against {L(C26[s])} cost of sales in {PER26} ({per(buy, P26)[s] / C26[s]:.2f})." for s in STORES]
improve = ["Monthly buy / cost target 1.00 per store (0.95 while stock days are above target).",
           "Order = 30 days of sale minus stock; above 60 days needs the PM's OK.",
           "Transfers from NMW count as buying: only against the store's order."]
mpage("buying", "Buying against selling by store (buy / cost of sales)", "Buy = purchases + transfers in - purchase returns (cost). Above 1.00 = the store bought more than it sold (at cost) and stock grew.",
      k, bratio, lambda v: "–" if v != v else f"{v:.2f}", found, improve, cfmt=lambda v: f"{v:.2f}")

# ============================================================== 9 pharma / non-pharma
gm = gp.groupby(["m", "grp"]).agg(sale=("sale", "sum"), cos=("cos", "sum"), stock=("stock", "sum")).reset_index()
ps = {gname: gm[gm.grp == gname].set_index("m").reindex(MONTHS) for gname in ("Pharma", "Non-pharma")}
cat = pd.DataFrame({"Pharma sale": ps["Pharma"].sale, "Non-pharma sale": ps["Non-pharma"].sale,
                    "NP share": ps["Non-pharma"].sale / (ps["Pharma"].sale + ps["Non-pharma"].sale) * 100,
                    "Pharma margin": (ps["Pharma"].sale - ps["Pharma"].cos) / ps["Pharma"].sale * 100,
                    "NP margin": (ps["Non-pharma"].sale - ps["Non-pharma"].cos) / ps["Non-pharma"].sale * 100,
                    "Pharma stock": ps["Pharma"].stock, "NP stock": ps["Non-pharma"].stock,
                    "NP stock days": ps["Non-pharma"].stock / (ps["Non-pharma"].cos / days)})
fm = {"Pharma sale": L, "Non-pharma sale": L, "NP share": pf, "Pharma margin": pf1, "NP margin": pf1, "Pharma stock": L, "NP stock": L,
      "NP stock days": lambda v: f"{v:.0f}"}
rows = [[ML[m]] + [fm[c](cat.loc[m, c]) for c in cat.columns] for m in MONTHS]
np25, np26 = ps["Non-pharma"].loc[P25].sale.sum(), ps["Non-pharma"].loc[P26].sale.sum()
t = "Pharma and non-pharma, month by month (5 stores)"
sub = "Sale, margin and month-end stock by product type (Products.ProductType: 0 = non-pharma). NP = non-pharma; NP stock days = non-pharma stock / its cost of sales per day."
k = kpis([(chg(np26, np25), f"non-pharma sale {PER26} on {PER25}", "g"),
          (chg(ps["Non-pharma"].loc[LAST].stock, ps["Non-pharma"].loc[NOV25].stock), f"non-pharma stock, {LB} on {LY}", "r"),
          (pf1(cat.loc[LAST, "NP margin"]), f"non-pharma margin {LB}", "g"), (pf1(cat.loc[LAST, "Pharma margin"]), f"pharma margin {LB}", "g"),
          (f"{cat.loc[LAST, 'NP stock days']:.0f}", f"non-pharma stock days {LB} (was {cat.loc[NOV25, 'NP stock days']:.0f})", "c")])
tb = fit_table(["Month"] + list(cat.columns), rows, [46] + [(LW - 46) / 8] * 8, body_h(t, sub, k), right=tuple(range(1, 9)),
           extra=[("LINEABOVE", (0, MONTHS.index(P26[0]) + 1), (-1, MONTHS.index(P26[0]) + 1), 0.9, GREEN)])
found = [f"Non-pharma sale {PER}: {L(np25)} to {L(np26)} ({chg(np26, np25)}); its stock {L(ps['Non-pharma'].loc[NOV25].stock)} to "
         f"{L(ps['Non-pharma'].loc[LAST].stock)} (Nov on Nov).",
         f"Non-pharma margin {pf1(cat.loc[LAST, 'NP margin'])} against pharma {pf1(cat.loc[LAST, 'Pharma margin'])} ({LB}).",
         f"Non-pharma holds {cat.loc[LAST, 'NP stock days']:.0f} days of stock against {(ps['Pharma'].loc[LAST].stock / (ps['Pharma'].loc[LAST].cos / days[LAST])):.0f} for pharma."]
improve = ["Non-pharma bought by NMW only, stores order weekly to 30 days of cover.",
           "Bulk / scheme lots only if they sell in 45 days.",
           "Monthly non-pharma closing stock per store against target."]
bx = [box("What we found", found, RW, "r"), box("How to improve", improve, RW, "g")]
ch_h = min(body_h(t, sub, k) - height(stack(bx, RW), RW) - 6, 230)
bx.append(chart([("Pharma", list(cat["Pharma stock"] / 1e5), GREEN), ("Non-pharma", list(cat["NP stock"] / 1e5), COPPER)], RW, ch_h,
                lambda v: f"{v:.0f} L", "Month-end stock by type"))
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, stack(bx, RW), LW, RW, 10)], key="category")

# ============================================================== 10 bills and average bill
k = kpis([(f"{bills.loc[LAST, s]:,.0f}", f"{s} bills {LB} ({chg(bills.loc[LAST, s], bills.loc[NOV25, s])} on {LY})", "p") for s in STORES])
found = [f"{s}: bills {PER} {B25[s]:,.0f} to {B26[s]:,.0f} ({chg(B26[s], B25[s])}); average bill {S25[s] / B25[s]:,.0f} to {S26[s] / B26[s]:,.0f} rupees."
         for s in STORES]
improve = ["More bills = more customers: follow up regular customers who stopped (customer list per store).",
           "Average bill grows with complete prescriptions: no nil on regular items.",
           "Customer enquiries checked across stores (one order per customer, not one per store)."]
mpage("bills", "Bills by store, month by month", "Sale bills per store and month (returns and adjustments left out). Last column: 5 stores' average bill in rupees.",
      k, bills, lambda v: f"{v:,.0f}", found, improve, extra=[("Avg bill", lambda m: f"{abill.loc[m, 'Total']:,.0f}")])

# ============================================================== 11 expiry returns
k = kpis([(L(per(er, P26)[s]), f"{s} ER {PER26} (was {L(per(er, P25)[s])})", "c") for s in STORES])
found = [f"5 stores: ER {L(per(er, P25)['Total'])} ({PER25}) and {L(per(er, P26)['Total'])} ({PER26}); "
         f"{pf1(per(er, P26)['Total'] / S26['Total'] * 100)} of sale in 2026.",
         "Months with no ER at a store mean expired stock is waiting on the shelf (see the expiry report).",
         f"Biggest month: {ML[er['Total'].idxmax()]} ({L(er['Total'].max())})."]
improve = ["ER booked every month by the 10th at every store.",
           "3-month expiry list on the 1st: transfer or return before expiry.",
           "Refuse stock with under 6 months of life at GRN."]
mpage("er", "Expiry returns (ER) by store, month by month", "Stock booked out as expiry return (series ER), at cost (lakh).", k, er, L, found, improve,
      extra=[("% of sale", lambda m: pf1(er.loc[m, 'Total'] / sale.loc[m, 'Total'] * 100))], cdiv=1e3, cfmt=lambda v: f"{v:.0f}k")

doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

xl = g.copy()
xl["margin_pct"] = (xl.sale - xl.cos) / xl.sale * 100
xl["stock_days"] = xl.stock / (xl.cos / xl.m.dt.days_in_month)
xl["buy_cost"] = xl.buy / xl.cos
xl = xl.rename(columns={"st": "Store", "m": "Month", "sale": "Sale", "cos": "Cost of sales", "pur": "Purchases", "tin": "Transfers in", "tout": "Transfers out",
                        "prv": "Purchase returns", "buy": "Buy (net)", "stock": "Closing stock", "items": "Items sold", "nm": "Non-moving", "nil": "Nil items",
                        "er": "ER", "bills": "Bills", "margin_pct": "Margin %", "stock_days": "Stock days", "buy_cost": "Buy / cost"})
sheets = [("Store month", xl.sort_values(["Store", "Month"]), f"Every store and month, {RANGE} (values in rupees at cost; sale at sale value).")]
for name, p in (("Sale", sale), ("Margin %", marg), ("Closing stock", stock), ("Stock days", sdays), ("Non-moving", nm), ("Nil", nil), ("Buy vs cost", bratio),
                ("Bills", bills), ("ER", er)):
    sheets.append((name, p.reset_index().rename(columns={"m": "Month", "Total": "5 stores"}), f"{name} by store and month."))
sheets.append(("Pharma non-pharma", cat.reset_index().rename(columns={"index": "Month", "m": "Month"}), "5 stores by product type."))
RATIO = {"Margin %", "Stock days", "Buy vs cost"}
HEAD_ = PatternFill("solid", fgColor="1E5B45")
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in sheets:
        df = df.reset_index(drop=True).replace([np.inf, -np.inf], np.nan)
        if name not in RATIO and name not in ("Store month", "Pharma non-pharma"):
            tot_ = {c: df[c].sum() for c in df.columns if c != "Month"}
            tot_["Month"] = "Total"
            df = pd.concat([df, pd.DataFrame([tot_])], ignore_index=True)
        df.to_excel(w, sheet_name=name[:31], index=False, startrow=1)
        ws = w.book[name[:31]]
        ws["A1"] = note_
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = HEAD_, Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        ws.freeze_panes = "C3" if name == "Store month" else "B3"
        for i, col in enumerate(df.columns, 1):
            ws.column_dimensions[get_column_letter(i)].width = 14
            fmt = "mmm yy" if pd.api.types.is_datetime64_any_dtype(df[col]) else ("0.0" if name in RATIO or "%" in str(col) or "margin" in str(col).lower()
                                                                                  or "share" in str(col).lower() or "days" in str(col).lower() or "/" in str(col) else "#,##0")
            for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                row[0].number_format = fmt
print(OUT_XLSX)
