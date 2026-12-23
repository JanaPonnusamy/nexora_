"""Nathan Medicals - combined MD meeting pack (20-12): one summary page, salesman work in Nov 2026, NMA purchase entry delay (new pages),
plus the product-example pages of the compare, all-stores, deep, and expiry reports, merged into one PDF with one page numbering.
usage: python md_pack.py MD.pkl OUT.pdf OUT_SALESMAN.xlsx COMPARE.pkl [MONTH_A MONTH_B]
COMPARE.pkl = compare_data.py output: sale, closing stock and GP exactly as MediQ Monthly Sales Analysis -> Compare Months shows them.
Stock figures of the summary (problem, non-moving, dead / expiry) come from allstores_figs.json, written by allstores.py: build it first."""
import json
import os, sys, pickle
import numpy as np, pandas as pd
import _env
import kit
from kit import *

O = pickle.load(open(sys.argv[1], "rb"))
OUT_PDF, OUT_XLSX = sys.argv[2:4]
CMP = pickle.load(open(sys.argv[4], "rb"))
MA, MB = (pd.Timestamp(sys.argv[5] + "-01"), pd.Timestamp(sys.argv[6] + "-01")) if len(sys.argv) > 6 else (CMP["mon"].m.min(), CMP["mon"].m.max())
DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TMP = OUT_PDF.replace(".pdf", ".new.pdf")
import params
kit.FOOT = f"Nathan Medicals · Review {params.DSTR} · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "md_pages.json")
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"
TODAY = params.TODAY
MLAB = params.MLAB
STORES = ["NMA", "NMC", "NMG", "NMS", "NMV"]

# ------------------------------------------------------------------ final page order (source file, page in that file); "new:<key>" = built here
SRC = {k_: params.FILES[k_] for k_ in ("compare", "all", "deep", "exp", "sup", "buy")}
if os.environ.get("NX_SRC_DIR"):
    DIR = os.environ["NX_SRC_DIR"]
ORDER = [("new", "summary", "Key numbers and actions"),
         ("compare", 1, f"Store comparison {params.RANGE.replace(' - ', ' against ')}, better and worse"),
         ("new", "sales1", f"Salesman work, {params.MLAB}: NMC and NMA"),
         ("new", "sales2", f"Salesman work, {params.MLAB}: NMG, NMS and NMV"),
         ("new", "entry_all", "Purchase bill entry, every store: daily delay (30 days)"),
         ("new", "entry", "NMA purchase entry: daily delay"),
         ("all", 1, "All stores: non-moving, dead / expiry, excess, nil, over-buying"),
         ("all", 2, "Non-moving and expiry stock: KPIs and product examples"),
         ("all", 3, "Excess stock on items that sell, paid-up money and interest"),
         ("all", 4, "Bought too much: product examples"),
         ("all", 5, "Bought again with stock on the shelf (marked items)"),
         ("exp", 3, "Expired stock still in the stores: product examples"),
         ("exp", 5, "Expiring in 120 days that will not sell: what to do"),
         ("deep", 16, "Rate / discount loss by store and supplier"),
         ("deep", 17, "Rate / discount loss: product examples per store"),
         ("deep", 15, "Offer at one store, missed at another"),
         ("buy", 1, "Direct buying, not aware of the store's own order"),
         ("buy", 2, "Slow movers bought in bulk"),
         ("buy", 3, "Offer lots that take 90+ days to sell"),
         ("sup", 1, "Suppliers by contribution (GST number)"),
         ("sup", 2, "Suppliers whose stock is far above their sale"),
         ("sup", 3, "Each store's top suppliers"),
         ("all", 12, "What to do, who and the target")]
PAGE_OF = {(a, b): i + 1 for i, (a, b, _) in enumerate(ORDER)}

# ------------------------------------------------------------------ salesman work, Nov 2026
b = O["bills"].copy()
b["items"] = pd.to_numeric(b["items"], errors="coerce").fillna(0)
b["amt"] = pd.to_numeric(b["amt"], errors="coerce").fillna(0)
reps = O["reps"].copy()
reps["rname"] = reps.rname.fillna("").str.lstrip("~`. ").str.strip()
sm = b.groupby(["st", "rep"]).agg(bills=("bn", "size"), items=("items", "sum"), amt=("amt", "sum"), days=("d", "nunique")).reset_index()
sm = sm.merge(reps, on=["st", "rep"], how="left")
sm["rname"] = sm.rname.replace("", np.nan).fillna("Code " + sm.rep)
MINB = 20
main = sm[sm.bills >= MINB].copy()
rest = sm[sm.bills < MINB].groupby("st").agg(n=("rep", "size"), bills=("bills", "sum"), items=("items", "sum"), amt=("amt", "sum")).reset_index()
stt = sm.groupby("st").agg(n=("rep", "size"), bills=("bills", "sum"), items=("items", "sum"), amt=("amt", "sum")).reindex(STORES)
stt["full"] = main[main.days >= 20].groupby("st").size().reindex(STORES).fillna(0)
for d_ in (main, ):
    d_["ipb"] = d_["items"] / d_.bills
    d_["avg"] = d_.amt / d_.bills
    d_["bpd"] = d_.bills / d_.days


def rep_rows(s):
    g = main[main.st == s].sort_values("items", ascending=False)
    sb_ = stt.loc[s].bills
    rows = [[short(r.rname, 16), r.rep, f"{r.bills:,.0f}", f"{r['items']:,.0f}", f"{r.ipb:.1f}", L(r.amt), f"{r.avg:,.0f}", f"{r.days:.0f}", f"{r.bpd:.0f}",
             pctf(r.bills, sb_)] for _, r in g.iterrows()]
    o = rest[rest.st == s]
    if len(o):
        o = o.iloc[0]
        rows.append([f"Others ({o.n} codes, < {MINB} bills)", "", f"{o.bills:,.0f}", f"{o['items']:,.0f}", "", L(o.amt), "", "", "", pctf(o.bills, sb_)])
    t_ = stt.loc[s]
    rows.append([f"{s} total ({t_.n:.0f} codes)", "", f"{t_.bills:,.0f}", f"{t_['items']:,.0f}", f"{t_['items'] / t_.bills:.1f}", L(t_.amt),
                 f"{t_.amt / t_.bills:,.0f}", "", "", "100%"])
    return rows


HALF = (W - 10) / 2
SW = [78, 24, 36, 40, 32, 46, 38, 26, 32, HALF - 352]
SH = ["Salesman", "Code", "Bills", "Products", "Per bill", "Sale", "Avg bill", "Days", "Bills / day", "% of bills"]


def rep_table(s, pad):
    rows = rep_rows(s)
    return table(SH, rows, SW, right=tuple(range(2, 10)),
                 extra=[("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad),
                        ("FONTNAME", (0, len(rows)), (-1, len(rows)), "UIB"), ("BACKGROUND", (0, len(rows)), (-1, len(rows)), GREEN_L),
                        ("LINEABOVE", (0, len(rows)), (-1, len(rows)), 0.8, GREEN)])


def col_of(stores, pad, extra=()):
    parts = []
    for s in stores:
        parts += [P(f"{s} - products and bills by salesman (most products first)", H3), rep_table(s, pad), Spacer(1, 6)]
    return stack(parts + list(extra), HALF, gap=0)


def best_top(s):
    g = main[(main.st == s) & (main.days >= 20)].sort_values("items", ascending=False)
    return f"{s} top {short(g.iloc[0].rname, 14)} {g.iloc[0]['items']:,.0f} products" if len(g) else f"{s} -"


def best_low(s):
    g = main[(main.st == s) & (main.days >= 20)].sort_values("items", ascending=False)
    if not len(g):
        return f"{s}: no full-month salesman."
    hi, lo = g.iloc[0], g.iloc[-1]
    return (f"{s}: most {short(hi.rname, 16)} ({hi['items']:,.0f} products, {hi.bills:,.0f} bills); least of the full-month staff "
            f"{short(lo.rname, 16)} ({lo['items']:,.0f}, {lo.bills:,.0f}).")


# ------------------------------------------------------------------ purchase entry delay (GRN date - invoice date)
g = O["grn"].merge(O["inv"], on=["st", "grn"], how="left").merge(O["sup"], on=["st", "sup"], how="left")
g["grn_d"] = pd.to_datetime(g.grn_d); g["inv_d"] = pd.to_datetime(g.inv_d); g["entry_t"] = pd.to_datetime(g.entry_t)
g["v"] = pd.to_numeric(g.v, errors="coerce").fillna(0)
g["delay"] = (g.grn_d - g.inv_d).dt.days
g["ok"] = g.delay.between(0, 60)                               # invoice date typed wrong (future / years back) -> not measured
g["late"] = g.ok & (g.delay >= 2)
g["hour"] = g.entry_t.dt.hour
D0 = TODAY - pd.Timedelta(days=29)
nma = g[(g.st == "NMA") & (g.grn_d >= D0)]
days_ = pd.date_range(D0, TODAY)
drows = []
tm = lambda v: v.strftime("%H:%M") if pd.notna(v) else "–"
for d in days_:
    x = nma[nma.grn_d == d]; xo = x[x.ok]
    drows.append([f"{d:%d-%m} {d:%a}", f"{len(x):,}", L(x.v.sum()) if len(x) else "–", f"{int((xo.delay <= 1).sum())}", f"{int(x.late.sum())}",
                  L(x[x.late].v.sum()) if x.late.any() else "–", f"{xo.delay.mean():.1f}" if len(xo) else "–", f"{xo.delay.max():.0f}" if len(xo) else "–",
                  tm(x.entry_t.min()), tm(x.entry_t.max())])
no = nma[nma.ok]
drows.append(["30 days", f"{len(nma):,}", L(nma.v.sum()), f"{int((no.delay <= 1).sum()):,}", f"{int(nma.late.sum()):,}", L(nma[nma.late].v.sum()),
              f"{no.delay.mean():.1f}", f"{no.delay.max():.0f}", "", ""])
nov = g[(g.grn_d >= params.M_FROM) & (g.grn_d < params.M_TO) & (g.st != "NMW")]
crow = []
for s in STORES + ["All"]:
    x = nov if s == "All" else nov[nov.st == s]; xo = x[x.ok]
    crow.append([("5 stores" if s == "All" else s), f"{len(x):,}", f"{xo.delay.mean():.1f}", pctf(x.late.sum(), len(xo)), pctf((xo.delay >= 4).sum(), len(xo)),
                 pctf((x.hour >= 18).sum(), len(x))])
lateL = nma[nma.late].sort_values(["delay", "v"], ascending=False)
a30 = g[(g.st != "NMW") & (g.grn_d >= D0)]
a30o = a30[a30.ok]
erow = []
for s in STORES + ["All"]:
    x = a30 if s == "All" else a30[a30.st == s]; xo = x[x.ok]
    erow.append([("5 stores" if s == "All" else s), f"{len(x):,}", f"{xo.delay.mean():.1f}" if len(xo) else "–", pctf(x.late.sum(), len(xo)),
                 pctf((xo.delay >= 4).sum(), len(xo)), pctf((x.hour >= 18).sum(), len(x)), L(x[x.late].v.sum())])
late_pct = {s: (a30[a30.st == s].late.sum() / max(len(a30o[a30o.st == s]), 1) * 100) for s in STORES}
SLOW_E = max(late_pct, key=late_pct.get)
edrows = []
for d in days_:
    x = a30[a30.grn_d == d]; xo = x[x.ok]
    edrows.append([f"{d:%d-%m} {d:%a}"] + [(f"{int(x[x.st == s].late.sum())} / {int((x.st == s).sum())}" if (x.st == s).any() else "–") for s in STORES]
                  + [f"{int(x.late.sum())} / {len(x)}", f"{xo.delay.mean():.1f}" if len(xo) else "–"])
edrows.append(["30 days"] + [f"{int(a30[a30.st == s].late.sum())} / {int((a30.st == s).sum())}" for s in STORES]
              + [f"{int(a30.late.sum())} / {len(a30)}", f"{a30o.delay.mean():.1f}"])

# ------------------------------------------------------------------ PDF (new pages)
doc = Doc(TMP)
doc.doc.title = f"Nathan Medicals - review {params.DSTR}"
LW = 492
RW = W - LW - 10


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


pg = lambda key: PAGE_OF.get(key, "?")

# ============================================================== summary
mon = CMP["mon"]


def month_side(m):
    x = mon[mon.m == m]
    st_, wh = x[~x.internal], x[x.internal]
    sale_, gp_, stock_ = st_.Sales.sum(), st_.GP.sum(), st_.ClosingStock.sum()
    return dict(sale=sale_, stock=stock_, wh=wh.ClosingStock.sum(), margin=gp_ / st_.GPSales.sum() * 100 if st_.GPSales.sum() else 0,
                days=stock_ / ((sale_ - gp_) / m.days_in_month) if sale_ - gp_ else 0)


A_, B_ = month_side(MA), month_side(MB)
gr = lambda a, b: f"{(b - a) / a * 100:+.1f}%" if a else "–"
la, lb = MA.strftime("%b %y"), MB.strftime("%b %y")
ss_tab = table([f"Sales {la}", f"Sales {lb}", "Growth", f"Closing stock {la}", f"Closing stock {lb}", "Growth", f"Margin {la}", f"Margin {lb}", "Change"],
               [[rs(A_["sale"]), rs(B_["sale"]), gr(A_["sale"], B_["sale"]), rs(A_["stock"]), rs(B_["stock"]), gr(A_["stock"], B_["stock"]),
                 f"{A_['margin']:.1f}%", f"{B_['margin']:.1f}%", f"{B_['margin'] - A_['margin']:+.1f} pts"]],
               [W / 9] * 9, right=tuple(range(9)), extra=[("FONTSIZE", (0, 1), (-1, 1), 10), ("TOPPADDING", (0, 1), (-1, 1), 5), ("BOTTOMPADDING", (0, 1), (-1, 1), 5)])
for c_ in ss_tab._cellvalues[1]:
    c_.style = S(font="UIB", size=10, lead=12.5, alignment=2)
ss_do = (f"Sale grew faster than store stock ({gr(A_['sale'], B_['sale'])} against {gr(A_['stock'], B_['stock'])}) and margin rose "
         f"{B_['margin'] - A_['margin']:+.1f} pts. Keep it: a closing-stock target per store every month (now {B_['days']:.0f} days of cost of sales, target 40), "
         f"with NMW's {L(B_['wh'])} counted in it, so total stock (stores + NMW {L(B_['stock'] + B_['wh'])}) does not grow faster than sale.")
_fig = lambda n_: json.load(open(os.path.join(_env.WORK, n_)))
FG, FD, FB, FS = (_fig(n_) for n_ in ("allstores_figs.json", "deep_figs.json", "buy_figs.json", "sup_figs.json"))
topics = [
    ("Salesman work", f"{params.MLAB}: {stt.bills.sum():,.0f} bills and {stt['items'].sum():,.0f} products by {len(main)} salesmen (20+ bills); "
                      f"{int(stt.full.sum())} worked 20+ days; " + "; ".join(best_top(s_) for s_ in ("NMC", "NMA")) + ".",
     "Monthly products and bills per salesman; bottom 3 per store reviewed.", pg(("new", "sales1"))),
    ("Bill entry", f"30 days, 5 stores: {len(a30):,} purchase bills; {int(a30.late.sum()):,} ({pctf(a30.late.sum(), len(a30o))}) entered 2+ days after the "
                   f"invoice date; most late at {SLOW_E} ({late_pct[SLOW_E]:.0f}%); {pctf((a30.hour >= 18).sum(), len(a30))} entered after 6 pm.",
     "Every invoice entered the day it arrives; 6 pm check per store.", pg(("new", "entry_all"))),
    ("Problem stock", f"{L(FG['prob'])} of {L(FG['stock'])} store stock ({FG['prob_pct']:.0f}%) is non-moving, dead / expiry or excess; "
                      f"{FG['worst']} highest at {FG['worst_pct']:.0f}%.", "Weekly store review; target under 20% of stock in 3 months.", pg(("all", 1))),
    ("Non-moving and expiry", f"No sale 91+ days {L(FG['idle'])}: non-moving {L(FG['nm'])} (120+ days of life), dead / expiry {L(FG['er'])} (expired or "
                              f"under 120 days), seasonal / occasional {L(FG['so'])} (normal); {L(FG['can'])} sells at another branch.",
     "Monday transfers; dead / expiry returned before the cut-off, expired as ER; no re-order.", pg(("all", 2))),
    ("Excess", f"{L(FG['ex'])} above 30 days of need on items that sell ({FG['ex_pct']:.0f}%); {L(FG['paid'])} of it already paid for, "
               f"₹{FG['int_m']:,.0f} interest a month at {FG['rate']:.0f}%; NMW holds {L(FG['xw'])} above 30 days of its issues.",
     "No order above 30 days; excess to the selling branch first; NMW takes back lots that do not sell.", pg(("all", 3))),
    ("Bought too much", f"{L(FG['ab'])} bought above 2 months of sale in 180 days ({FG['ab'] / FG['pur'] * 100:.0f}% of purchases); {L(FG['still'])} still "
                        f"on the shelf; {FG['ab_top']} {FG['ab_top_pct']:.0f}%.",
     "Order = 30 days of sale minus stock; above 60 days needs the PM's OK.", pg(("all", 4))),
    ("Stock in hand", f"{FG['si_n']:,.0f} items bought again 2+ times in 180 days with 3+ months already on the shelf: {L(FG['si_v'])}; "
                      f"most at {FG['si_hi']} ({FG['si_eg']}).",
     "Marked in the order screen; a line with 3+ months of stock needs the PM's OK.", pg(("all", 5))),
    ("Rate / discount loss", f"{rs(FD['disc'])} in 90 days paid above a better supplier / bill for the same item ({FD['disc_worst']}); offers missed "
                             f"{rs(FD['offers'])}; one store got an offer another missed {rs(FD['svs'])}.", "PM checks the top lines weekly; better supplier set in the rule book.", pg(("deep", 16))),
    ("Buying habits", f"NMA: {FB['nma_noorder_pct']:.0f}% of supplier purchases not on any order, {FB['nma_twice']:,.0f} items received twice in 7 days; "
                      f"slow movers bought in bulk {L(FB['slow_bulk'])} above 2 months of sale; {FB['offer_slow_pct']:.0f}% of offer buying "
                      f"({L(FB['offer_slow_v'])}) takes 90+ days to sell (NMS {FB['nms_offer_pct']:.0f}%, {L(FB['nms_offer_v'])}).",
     "Direct bills must pick the open order line; slow movers in loose; offers only if the lot sells in 45 days.", pg(("buy", 1))),
    ("Suppliers", f"{params.MLAB} sale {L(FS['sale'])} at {FS['margin'] / FS['sale'] * 100:.1f}% margin; top 10 suppliers = {FS['top10_pct']:.1f}% of sale; "
                  f"{L(FS['over'])} of stock is above 2 months of its supplier's sale.",
     "Monthly supplier sheet by GST number; no new orders for slow items from suppliers above 60 days.", pg(("sup", 1))),
    ("Nil stock", f"{FG['nil']:,.0f} selling items at zero today; {L(FG['lost'])} sale lost at zero in 90 days; {FG['slow']} refills slowest "
                  f"({FG['slow_refill']:.1f} days).",
     "Nil list at 10 am and 4 pm; branch / NMW first.", pg(("all", 1))),
]
t = f"Nathan Medicals: key numbers and actions ({params.DSTR})"
sub = (f"Sale and stock: {MA:%b %Y} against {MB:%b %Y}, 5 stores, from Monthly Sales Analysis (Compare Months). Topics: one line each with the page of "
       f"the product examples; stock today, purchase losses 90 days, salesman {params.MLAB}.")
k = kpis([(gr(A_["sale"], B_["sale"]), f"sales {la} to {lb}", "g"), (gr(A_["stock"], B_["stock"]), f"closing stock {la} to {lb}", "c"), (L(FG["prob"]), f"problem stock ({FG['prob_pct']:.0f}% of stock)", "r"),
          (L(FG["er"]), "dead / expiry: expired or under 120 days", "r"), (L(FD["disc"] + FD["offers"]), "purchase loss in 90 days (rate + offers)", "p")])
BIG = S(size=8.1, lead=10.4); BIGB = S(font="UIB", size=8.1, lead=10.4)
rows = [[P(a, BIGB), P(esc(b_), BIG), P(esc(c), BIG), P(str(d), BIGB)] for a, b_, c, d in topics]
tb = table(["Topic", "Today", "What to do", "Page"], rows, [96, 386, W - 522, 40], right=(3,),
           extra=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 2.6), ("BOTTOMPADDING", (0, 1), (-1, -1), 2.6)])
dec = ["Approve the order rule: 30 days of sale minus stock; above 60 days only with the PM's OK (all stores).",
       "Non-pharma bought by NMW only; stores order weekly from NMW.",
       "Expired stock returned this week; write-off list for what suppliers refuse.",
       "Monthly sheet on the 1st: sales, closing stock, margin, non-moving %, expiry, rate loss, salesman work per store."]
doc.page(t, sub, [k, Spacer(1, 8), P(f"Sale and stock, {MA:%b %Y} against {MB:%b %Y}", H3), ss_tab, Spacer(1, 3),
                  P(f"<b>What to do:</b> {esc(ss_do)} (page {pg(('compare', 1))})", S(size=8.4, lead=11)), Spacer(1, 8), tb, Spacer(1, 8),
                  box("Decisions needed today", dec, W, "p", numbered=True)], key="summary")

# ============================================================== salesman pages
for key, left, right in (("sales1", ["NMC"], ["NMA"]), ("sales2", ["NMG", "NMV"], ["NMS"])):
    t = f"Salesman work, {params.MLAB}: {', '.join(left + right)}"
    sub = (f"Bills per salesman picked on the bill (DeliverySalesRep), {params.MLAB}, returns and adjustments left out. Products = item lines on the bills. "
           f"Most products first; codes with under {MINB} bills in the month are one 'Others' line.")
    ss = left + right
    k = kpis([(f"{stt.loc[s].bills:,.0f}", f"{s}: bills, {stt.loc[s]['items']:,.0f} products, {int(stt.loc[s].full)} full-month staff", "p") for s in ss]
             + ([(f"{stt.bills.sum():,.0f}", f"5 stores: bills ({stt['items'].sum():,.0f} products)", "g")] if len(ss) < 5 else []))
    bh = body_h(t, sub, k)
    found = [best_low(s) for s in ss]
    gen = main[main.st.isin(ss) & main.rname.str.upper().isin(["COUNTER", "NEW"])]
    if len(gen):
        found.append(f"{gen.bills.sum():,.0f} bills went on shared codes (COUNTER / NEW): no person gets credit for them.")
    found.append(f"Per bill: {', '.join(f'{s} {stt.loc[s]['items'] / stt.loc[s].bills:.1f}' for s in ss)} products.")
    improve = ["Monthly sheet per salesman: bills, products, average bill (this page) to the store manager.",
               "Bottom 3 full-month staff per store: counter training and prescription completion.",
               "Bills with a wrong / blank salesman code are not counted for anyone: one code per person."]
    side = [box("What we found", found, HALF, "r"), box("How to improve", improve, HALF, "g")]
    for pad in (3.4, 3.0, 2.6, 2.2, 1.8, 1.4, 1.0, 0.6):
        lc = col_of(left, pad)
        rc = col_of(right, pad, [Spacer(1, 4)] + side)
        if max(height(lc, HALF), height(rc, HALF)) <= bh:
            break
    doc.page(t, sub, [k, Spacer(1, 8), two_col(lc, rc, HALF, HALF, 10)], key=key)

# ============================================================== NMA purchase entry
t = "NMA purchase entry: daily delay from invoice date to entry (last 30 days)"
sub = (f"Every supplier purchase bill entered at NMA from {D0:%d-%m-%Y} to {TODAY:%d-%m-%Y}. Delay = GRN (entry) date - invoice date on the bill's batches. "
       "Same / next day = normal (evening invoices are entered next morning); late = 2+ days. Entry times from the GRN lines. Stores table: " + params.MLAB + ".")
k = kpis([(f"{len(nma):,}", "purchase bills entered in 30 days", "g"), (f"{no.delay.mean():.1f} d", "average delay", "c"),
          (f"{int(nma.late.sum()):,}", f"entered 2+ days late ({pctf(nma.late.sum(), len(no))})", "r"), (L(nma[nma.late].v.sum()), "value entered late", "r"),
          (f"{no.delay.max():.0f} d", "longest delay", "r")])
bh = body_h(t, sub, k)


def fit_rows(head, rows, widths, max_h, right=(), bold_last=False):
    """The table with the most row padding that still fits max_h."""
    for pad in (6, 5, 4.4, 3.8, 3.2, 2.6, 2.2, 1.6):
        tb_ = table(head, rows, widths, right, [("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)], bold_last)
        if height(tb_, sum(widths)) <= max_h:
            break
    return tb_


tl = fit_rows(["Date", "Bills", "Value", "Same / next day", "2+ days late", "Late value", "Avg delay", "Max", "First entry", "Last entry"], drows,
              [56, 34, 50, 44, 42, 50, 40, 30, 46, LW - 392], bh, right=tuple(range(1, 10)), bold_last=True)
tc = table(["Store", "Bills Nov", "Avg delay", "2+ days late", "4+ days late", "Entered after 6 pm"], crow, [46, 46, 46, 48, 48, RW - 234], right=(1, 2, 3, 4, 5),
           bold_last=True)
worst = nma[nma.ok].groupby("sname").agg(n=("late", "sum"), all_=("late", "size")).query("n > 0").sort_values("n", ascending=False).head(3)
found = [f"{pctf(nma.late.sum(), len(no))} of NMA's purchase bills were entered 2+ days after the invoice date; average {no.delay.mean():.1f} days.",
         "Suppliers with most late entries: " + "; ".join(f"{short(n_, 22)} {int(r.n)}" for n_, r in worst.iterrows()) + "." if len(worst) else "",
         f"NMA is not the slowest store: in Nov " + ", ".join(f"{r_[0]} {r_[3]}" for r_ in crow[:-1]) + " of bills were entered 2+ days late.",
         "Late entry hides stock that is in the shop: the order and the nil list see zero and order again."]
improve = ["Every invoice entered the day it arrives; bills of the evening by 11 am next day.",
           "Daily 6 pm check: invoices received today vs entered (this page, every day).",
           "Supplier bills left for 2+ days go to the PM with the reason."]
right_ = stack([P(f"Stores, {params.MLAB}", H3), tc, Spacer(1, 6), box("What we found", [f_ for f_ in found if f_], RW, "r"), box("How to improve", improve, RW, "g")], RW)
doc.page(t, sub, [k, Spacer(1, 8), two_col(tl, right_, LW, RW, 10)], key="entry")

# ============================================================== every store: bill entry
t = "Purchase bill entry, every store: entered late after the invoice date (last 30 days)"
sub = (f"Supplier purchase bills entered {D0:%d-%m-%Y} to {TODAY:%d-%m-%Y}. Each cell = bills entered 2+ days after the invoice date / bills entered that day. "
       "Delay = GRN (entry) date - invoice date on the bill's batches; same or next day is normal. Invoice dates typed wrong (future or 60+ days back) are "
       "shown in the bills but not in the delay.")
k = kpis([(f"{len(a30):,}", "purchase bills entered, 5 stores", "g"), (f"{a30o.delay.mean():.1f} d", "average delay", "c"),
          (pctf(a30.late.sum(), len(a30o)), f"entered 2+ days late ({int(a30.late.sum()):,} bills)", "r"), (L(a30[a30.late].v.sum()), "value entered late", "r"),
          (f"{SLOW_E} {late_pct[SLOW_E]:.0f}%", "store entering most bills late", "r")])
bh = body_h(t, sub, k)
te = fit_rows(["Date"] + STORES + ["5 stores", "Avg delay"], edrows, [62] + [(LW - 62 - 56 - 44) / len(STORES)] * len(STORES) + [56, 44], bh,
              right=tuple(range(1, len(STORES) + 3)), bold_last=True)
ts = table(["Store", "Bills", "Avg delay", "2+ days", "4+ days", "After 6 pm", "Late value"], erow, [34, 36, 38, 34, 34, 40, RW - 216],
           right=tuple(range(1, 7)), bold_last=True)
wk = a30.assign(dow=a30.grn_d.dt.day_name().str[:3]).groupby("dow").late.sum().sort_values(ascending=False)
found = [f"{pctf(a30.late.sum(), len(a30o))} of the 5 stores' purchase bills were entered 2+ days after the invoice date; average {a30o.delay.mean():.1f} days.",
         "By store (2+ days late): " + ", ".join(f"{s} {late_pct[s]:.0f}%" for s in sorted(STORES, key=lambda x: -late_pct[x])) + ".",
         f"{pctf((a30.hour >= 18).sum(), len(a30))} of bills were entered after 6 pm; most late entries on {wk.index[0] if len(wk) else '–'}.",
         "Until a bill is entered its stock is invisible: the order and the nil list see zero and order the item again."]
improve = ["Every invoice entered the day it arrives; the evening's bills by 11 am next day, at every store.",
           "6 pm check per store: invoices received today against bills entered (this page, every day).",
           "A bill left 2+ days goes to the PM with the reason; repeat stores and operators reviewed monthly."]
right_ = stack([P("Every store, 30 days", H3), ts, Spacer(1, 6), box("What we found", found, RW, "r"), box("How to improve", improve, RW, "g")], RW)
doc.page(t, sub, [k, Spacer(1, 8), two_col(te, right_, LW, RW, 10)], key="entry_all")
doc.build()

# ------------------------------------------------------------------ merge with the other reports, one page numbering
import pymupdf

new = pymupdf.open(TMP)
NEW_IDX = {"summary": 0, "sales1": 1, "sales2": 2, "entry": 3, "entry_all": 4}
srcs = {k_: pymupdf.open(os.path.join(DIR, v)) for k_, v in SRC.items()}
out = pymupdf.open()
for a, b_, _ in ORDER:
    if a == "new":
        out.insert_pdf(new, from_page=NEW_IDX[b_], to_page=NEW_IDX[b_])
    else:
        out.insert_pdf(srcs[a], from_page=b_ - 1, to_page=b_ - 1)
N = len(out)
for i, page in enumerate(out):
    r = page.rect
    y = r.height - 6 * mm
    page.draw_rect(pymupdf.Rect(r.width - MX - 90, y - 8, r.width - MX + 2, y + 3), color=None, fill=(1, 1, 1))
    txt = f"Page {i + 1} of {N}"
    page.insert_text((r.width - MX - pymupdf.get_text_length(txt, fontname="helv", fontsize=6.8), y + 2.2), txt, fontsize=6.8, fontname="helv",
                     color=(0.37, 0.42, 0.39))
out.set_metadata({"title": f"Nathan Medicals - review {params.DSTR}", "author": "Nexora"})
out.save(OUT_PDF, garbage=3, deflate=True)
out.close()
# salesman and bill entry pages also as their own PDF (next to the salesman Excel)
sp = pymupdf.open()
for key_ in ("sales1", "sales2", "entry_all", "entry"):
    sp.insert_pdf(new, from_page=NEW_IDX[key_], to_page=NEW_IDX[key_])
sp.set_metadata({"title": f"Nathan Medicals - salesman work and bill entry {params.MLAB}", "author": "Nexora"})
sp.save(os.path.join(os.path.dirname(os.path.abspath(OUT_XLSX)), params.FILES["salesman_pdf"]), garbage=3, deflate=True)
sp.close(); new.close()
os.remove(TMP)
print(OUT_PDF, N, "pages")

# ------------------------------------------------------------------ Excel: salesman Nov + NMA entry lines
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    xs = sm.copy()
    xs["Products per bill"] = xs["items"] / xs.bills
    xs["Avg bill"] = xs.amt / xs.bills
    xs = xs.sort_values(["st", "items"], ascending=[True, False])[["st", "rep", "rname", "bills", "items", "Products per bill", "amt", "Avg bill", "days"]]
    xs.columns = ["Store", "Code", "Salesman", "Bills", "Products", "Products per bill", "Sale", "Avg bill", "Days"]
    tot = {"Store": "Total", "Bills": xs.Bills.sum(), "Products": xs.Products.sum(), "Sale": xs.Sale.sum()}
    pd.concat([xs, pd.DataFrame([tot])]).to_excel(w, sheet_name=f"Salesman {params.MLAB}", index=False)
    xe = g[(g.st != "NMW") & (g.grn_d >= params.M_FROM)].sort_values(["st", "grn_d"])[
        ["st", "grn", "grn_d", "entry_t", "sname", "inv", "inv_d", "delay", "lines", "v", "usr"]]
    xe.columns = ["Store", "GRN", "GRN date", "Entry time", "Supplier", "Invoice", "Invoice date", "Delay days", "Lines", "Value", "Entered by"]
    pd.concat([xe, pd.DataFrame([{"Store": "Total", "Lines": xe.Lines.sum(), "Value": xe.Value.sum()}])]).to_excel(w, sheet_name="Purchase entry delay", index=False)
print(OUT_XLSX)
