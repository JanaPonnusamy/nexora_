"""NMA and NMV review (owner 23-12): the purchase manager's follow-up gaps ("laziness list") against the other stores, the product
examples behind each gap, what to focus on first, and the salesman performance of the two stores (3 months + this month).
Purchase-side figures come from the frames the all-stores, buying-findings and deep reports leave in the work folder (run them first);
order discipline from the store's order lines; bill entry from the GRN data; salesman figures from pm_focus_data.py.
PurchaseTrans user names are the GRN operator, not the buyer: no gap is put on a named person.
usage: python pm_focus.py FIND.pkl MD.pkl PMF.pkl OUT.pdf OUT.xlsx"""
import os, sys, pickle
import numpy as np, pandas as pd
import _env
import kit
from kit import *
import params
from calc import engine

FD, MD, PF = (pickle.load(open(a, "rb")) for a in sys.argv[1:4])
OUT_PDF, OUT_XLSX = sys.argv[4], sys.argv[5]
fr = lambda n_: pickle.load(open(os.path.join(_env.WORK, n_), "rb"))
AS, BF, DP = fr("allstores_frames.pkl"), fr("buy_frames.pkl"), fr("deep_frames.pkl")
FOCUS = PF["stores"]
ALL = sorted(AS["ov"])
OTHER = [s for s in ALL if s not in FOCUS]
TODAY = params.TODAY
kit.FOOT = f"Nathan Medicals · {' and '.join(FOCUS)} review {params.DSTR} · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "pm_focus_pages.json")
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"
LW = 492
RW = W - LW - 10
ov, tot = AS["ov"], AS["tot"]

# ------------------------------------------------------------------ purchase-side measures per store
G = BF["G"]; HOW = BF["HOW"]
dl, ol = DP["disc"], DP["offers"]
od = FD["ord"].copy(); od["d"] = pd.to_datetime(od.d)
D28 = TODAY - pd.Timedelta(days=27)
work_days = [d for d in pd.date_range(D28, TODAY) if d.dayofweek < 6]
g = MD["grn"].merge(MD["inv"], on=["st", "grn"], how="left")
g["grn_d"] = pd.to_datetime(g.grn_d); g["inv_d"] = pd.to_datetime(g.inv_d)
g["delay"] = (g.grn_d - g.inv_d).dt.days
g["ok"] = g.delay.between(0, 60); g["late"] = g.ok & (g.delay >= 2)
g30 = g[g.grn_d >= TODAY - pd.Timedelta(days=29)]
nil = AS["nil"]
CAN = {engine.MOVE, engine.WAREHOUSE}
erd = {}
for s in ALL:
    e_ = AS["EE"][AS["EE"].st == s]
    erd[s] = e_


def m(s):
    """One store's purchase-side measures (bigger = worse unless noted)."""
    o = ov[s]
    gs = G[G.st == s]; ods = od[od.st == s]; gg = g30[g30.st == s]
    n_ = nil[nil.st == s]
    order_days = len({d for d in ods[ods.d >= D28].d.dt.normalize() if d.dayofweek < 6})
    return {
        "nil": o["nil"], "refill": o["refill"], "lost": o["lost"],
        "nil_can": int(n_.source.isin(CAN).sum()),
        "direct": gs[gs.how == HOW[3]].v.sum() / max(gs.v.sum(), 1) * 100,
        "other_sup": gs[gs.how == HOW[2]].v.sum() / max(gs.v.sum(), 1) * 100,
        "twice": int(gs.twice.sum()),
        "direct_enough": gs[(gs.how.isin(HOW[2:])) & ~gs.need].v.sum(),
        "ab_pct": o["ab"] / max(o["pur"], 1) * 100, "still": o["still"],
        "si_n": o["si_n"], "si_v": o["si_v"],
        "nm_pct": o["nm"] / o["stock"] * 100, "can": o["can"],
        "er": o["er"], "expd": o["expd"], "er90": o["er90"],
        "ex_pct": o["ex"] / o["stock"] * 100, "int_m": o["int_m"],
        "disc": dl[dl.st == s].extra.sum(), "offers": ol[ol.store_code == s].loss.sum(),
        "entry_late": gg.late.sum() / max(gg.ok.sum(), 1) * 100,
        "order_days": order_days, "order_lines": len(ods[ods.d >= D28]) / max(order_days, 1),
        "stock": o["stock"], "pur": o["pur"], "g_lines": max(len(gs), 1),
    }


M = {s: m(s) for s in ALL}
OAVG = {k_: np.mean([M[s][k_] for s in OTHER]) for k_ in M[ALL[0]]}
last_er = AS["EE"].groupby("st").size()            # (batches only; the ER date comes from the expiry data below)
# (label, key, format, worse when higher?); the comparison with the other stores is per ₹ of stock / purchases where the store size matters
SIZE = {"nil": "stock", "lost": "stock", "nil_can": "stock", "twice": "g_lines", "direct_enough": "pur", "si_n": "stock", "can": "stock", "er": "stock",
        "expd": "stock", "er90": "stock", "int_m": "stock", "disc": "pur", "offers": "pur", "order_lines": "stock"}
ROWS = [("Selling items at zero today (nil)", "nil", lambda v: f"{v:,.0f}", True),
        ("Days to refill after zero", "refill", lambda v: f"{v:.1f}", True),
        ("Sale lost at zero, 90 days", "lost", rs, True),
        ("Nil items another branch / NMW could fill today", "nil_can", lambda v: f"{v:,.0f}", True),
        ("Supplier buys not on any order (direct), % of value", "direct", lambda v: f"{v:.0f}%", True),
        ("Ordered to one supplier, bought from another, %", "other_sup", lambda v: f"{v:.0f}%", True),
        ("Items received twice in 7 days (two suppliers)", "twice", lambda v: f"{v:,.0f}", True),
        ("Direct / other-supplier buys while stock was enough", "direct_enough", L, True),
        ("Bought too much (180 days), % of purchases", "ab_pct", lambda v: f"{v:.1f}%", True),
        ("Bought again with 3+ months on the shelf (items)", "si_n", lambda v: f"{v:,.0f}", True),
        ("Non-moving, % of stock", "nm_pct", lambda v: f"{v:.0f}%", True),
        ("Non-moving / dead that sells at a branch (not moved)", "can", L, True),
        ("Dead / expiry (expired + will not sell in 120 days)", "er", L, True),
        ("Expired still on the shelf, not returned", "expd", L, True),
        ("Expiry returns booked, 90 days", "er90", L, False),
        ("Excess on items that sell, % of stock", "ex_pct", lambda v: f"{v:.0f}%", True),
        ("Interest a month on paid-up excess", "int_m", rs, True),
        ("Paid above a better supplier, 90 days", "disc", rs, True),
        ("Offers missed, 90 days", "offers", rs, True),
        ("Purchase bills entered 2+ days late, 30 days", "entry_late", lambda v: f"{v:.0f}%", True),
        ("Days with an order, last 4 weeks (Mon-Sat, of {})".format(len(work_days)), "order_days", lambda v: f"{v:.0f}", False),
        ("Order lines per order day", "order_lines", lambda v: f"{v:,.0f}", False)]


def rel(s, key):
    """The store's value against the other stores' average, per ₹ of stock / purchases where size matters (1.0 = same)."""
    z = SIZE.get(key)
    a = M[s][key] / M[s][z] if z else M[s][key]
    b = np.mean([M[o][key] / M[o][z] if z else M[o][key] for o in OTHER])
    return a / b if b else np.nan


def flag(s, key, worse_hi):
    r = rel(s, key)
    return r == r and ((r > 1.1) if worse_hi else (r < 0.9))


doc = Doc(OUT_PDF)
doc.doc.title = f"Nathan Medicals - {' and '.join(FOCUS)} review"


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve, ft="What we found", it="What to do"):
    return stack([box(ft, found, RW, "r"), box(it, improve, RW, "g")], RW)


# ============================================================== 1 scorecard
RED_C = S(font="UIB", size=7.3, lead=8.9, color=RED, alignment=2)
rows = []
for lab, key, fmt, hi in ROWS:
    rows.append([lab] + [P(esc(f"{fmt(M[s][key])}  ({rel(s, key):.1f}x)"), RED_C) if flag(s, key, hi) else f"{fmt(M[s][key])}  ({rel(s, key):.1f}x)" for s in FOCUS]
                + [fmt(OAVG[key])])
gaps = {s: [lab for lab, key, fmt, hi in ROWS if flag(s, key, hi)] for s in FOCUS}
t = f"{' and '.join(FOCUS)}: purchase manager follow-up gaps against the other stores"
sub = (f"Every purchase-side measure of {' and '.join(FOCUS)} against the average of the other stores ({', '.join(OTHER)}). (1.3x) = 1.3 times the other stores, per ₹ of "
       "stock or purchases where the store size matters; red = 10%+ worse. Stock today; purchases 180 days; rate and offers 90 days; bill entry and orders 30 days / 4 weeks. These are the jobs of the purchase "
       "manager and the store; the GRN operator name on a bill is not the buyer, so no line is put on a person.")
k = kpis([(f"{len(gaps[s])} / {len(ROWS)}", f"{s}: measures worse than the other stores", "r") for s in FOCUS]
         + [(L(sum(M[s]["can"] for s in FOCUS)), "idle stock that sells at a branch, not moved", "c"),
            (L(sum(M[s]["expd"] for s in FOCUS)), "expired stock not returned", "r"),
            (rs(sum(M[s]["disc"] + M[s]["offers"] for s in FOCUS)), "rate + offer loss, 90 days", "p")])
bh = body_h(t, sub, k)
for pad in (5, 4.4, 3.8, 3.2, 2.6, 2.2):
    tb = table(["Measure"] + FOCUS + ["Other stores (avg)"], rows, [LW - 3 * 78, 78, 78, 78], right=(1, 2, 3),
               extra=[("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)])
    if height(tb, LW) <= bh:
        break
found = []
for s in FOCUS:
    worst = sorted([(rel(s, key), lab) for lab, key, fmt, hi in ROWS if hi and flag(s, key, hi)], reverse=True)[:5]
    found.append(f"{s}: " + "; ".join(f"{lab.split(',')[0].lower()} {x:.1f}x the other stores" for x, lab in worst) + "." if worst else f"{s}: no measure 10% worse.")
found.append("Nil items wait for the next order although a branch or NMW holds them; transfers are not raised the same day.")
found.append("Buying outside the order list (direct, second supplier in 7 days) while stock was enough is follow-up the PM skips.")
improve = ["PM daily checklist (10 am): nil list with branch / NMW stock, transfers raised before any order.",
           "Every supplier bill must match an open order line; direct bills need a reason in the bill remarks.",
           "Monday: marked stock-in-hand items, bought-too-much lines, non-moving transfer list; expiry return every 2 weeks.",
           "This scorecard every Monday for both stores; red lines get a date to fix."]
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, side(found, improve), LW, RW, 10)], key="scorecard")


# ============================================================== 2-3 one page per store: the product examples behind the gaps
def examples(s, n_each):
    out = []
    n_ = nil[(nil.st == s) & nil.source.isin(CAN)].sort_values(["regular", "b90"], ascending=False).head(n_each)
    out += [["Nil, branch / NMW has it", short(r.name, 26), short(f"{r.b90:.0f} bills in 90 d; {r.where}", 50), "–"] for r in n_.itertuples()]
    gs = G[(G.st == s) & G.how.isin(HOW[2:]) & ~G.need].sort_values("v", ascending=False).head(n_each)
    out += [["Direct buy, stock was enough", short(r.name, 26), short(f"{d8(r.d)} {r.sname}; stock covered {r.before_cover:.1f} months", 50), rs(r.v)]
            for r in gs.itertuples()]
    si = AS["SI"][AS["SI"].st == s].sort_values(["bills", "bought"], ascending=False).head(n_each)
    out += [["Bought again, stock on shelf", short(r.name, 26), short(f"{int(r.bills)} bills; {num(r.sap)} on shelf; sells {r.s6:.1f}/month", 50), rs(r.bought)]
            for r in si.itertuples()]
    ab = AS["ABI"][(AS["ABI"].st == s) & (AS["ABI"].still_v > 0)].sort_values("still_v", ascending=False).head(n_each)
    out += [["Bought too much", short(r.name, 26), short(f"{d8(r.last_d)} {r.sname}; {r.cover:.0f} months after the bill" if r.cover == r.cover
                                                         else f"{d8(r.last_d)} {r.sname}; no sale before", 50), rs(r.still_v)] for r in ab.itertuples()]
    a_ = AS["A"][(AS["A"].st == s) & AS["A"].idle & (AS["A"].sell_q30 > 0)].assign(pv=lambda d: d.v_nm + d.v_dx).sort_values("pv", ascending=False).head(n_each)
    out += [["Idle, sells at a branch", short(r.name, 26), short((f"no sale since {d8(r.last_sold)}" if pd.notna(r.last_sold) else "never sold here") + f"; {r.sells_txt}", 50), rs(r.pv)] for r in a_.itertuples()]
    e_ = erd[s].sort_values("value", ascending=False).head(n_each)
    out += [["Expired, not returned", short(r.name, 26), short(f"expired {d8(r.exp)}; {r.sname}", 50), rs(r.value)] for r in e_.itertuples()]
    d_ = dl[(dl.st == s) & ~dl.why.str.startswith("Same")].sort_values("extra", ascending=False).head(n_each)
    out += [["Paid more than another supplier", short(r.name, 26), short(f"{r.sname} {r.cost:,.2f} vs {r.b_sname} {r.b_cost:,.2f}", 50), rs(r.extra)]
            for r in d_.itertuples()]
    return out


for s in FOCUS:
    t = f"{s}: the gaps, product by product"
    sub = ("The biggest product examples behind each gap on the scorecard (every line is in the Excel). Value: purchase / stock value at cost, or the "
           "extra paid. Nil rows show where the item was in stock in the group.")
    o_ = M[s]
    k = kpis([(f"{o_['nil']:,.0f}", f"nil today; {o_['nil_can']:,.0f} a branch / NMW could fill", "r"), (f"{o_['direct']:.0f}%", "supplier buys not on any order", "r"),
              (f"{o_['si_n']:,.0f}", f"items bought again with stock ({L(o_['si_v'])})", "c"), (L(o_['expd']), "expired, not returned", "r"),
              (f"{o_['entry_late']:.0f}%", "bills entered 2+ days late", "p")])
    bh = body_h(t, sub, k)
    ex_ = examples(s, 10)
    order_ = list(dict.fromkeys(r[0] for r in ex_))
    rank_ = {}
    for r in ex_:
        rank_[id(r)] = sum(1 for q_ in ex_[:ex_.index(r)] if q_[0] == r[0])           # position inside its gap
    inter = sorted(ex_, key=lambda r: (rank_[id(r)], order_.index(r[0])))                 # one of each gap, then the next of each ...
    WX = [118, 122, LW - 290, 50]
    _, n_fit = fill_table(["Gap", "Product", "What happened", "Value"], inter, WX, bh, right=(3,))
    keep_ = sorted(inter[:n_fit], key=lambda r: (order_.index(r[0]), rank_[id(r)]))
    best = table(["Gap", "Product", "What happened", "Value"], keep_, WX, right=(3,))
    fs = [f"{lab}: {s} {fmt(M[s][key])}, {rel(s, key):.1f}x the other stores." for lab, key, fmt, hi in ROWS if flag(s, key, hi)][:8]
    doc.page(t, sub, [k, Spacer(1, 8), two_col(best, side(fs or ["No measure is 10% worse than the other stores."],
                                                              [f"Fix the red lines of {s} in this order: nil transfers, order-list buying, expiry returns, "
                                                               "stock-in-hand buying, bill entry.",
                                                               "PM signs this page every Monday with the date each line is cleared."]), LW, RW, 10)], key=f"gaps_{s}")

# ============================================================== 4 what we focus
t = f"{' and '.join(FOCUS)}: what we focus on first"
sub = ("One line per gap, biggest money first: what it costs today, the action, who and the target for the next 4 weeks. Cash = stock that can turn "
       "back into money (transfer / return); loss = money already lost or lost every month.")
plan_rows = []
for s in FOCUS:
    o_ = M[s]
    items = [("Expiry", o_["er"], f"{L(o_['er'])} dead / expiry ({L(o_['expd'])} expired)", "Return to suppliers every 2 weeks; ER booked the same day", "PM + store",
              "Expired under ₹5,000"),
             ("Transfers", o_["can"], f"{L(o_['can'])} idle stock sells at a branch", "Monday transfer list, moved by Wednesday", "PM", "Halved in 4 weeks"),
             ("Nil", o_["lost"] / 3, f"{o_['nil']:,.0f} nil, {o_['nil_can']:,.0f} fillable today; {rs(o_['lost'] / 3)} sale lost a month",
              "Nil list 10 am + 4 pm; branch / NMW first, order the same day", "PM", f"Refill under {min(o_['refill'], 2.0):.1f} days"),
             ("Order list", o_["direct_enough"], f"{o_['direct']:.0f}% bought off the order list; {L(o_['direct_enough'])} while stock was enough",
              "Every bill against an open order line", "PM", "Direct under 10%"),
             ("Stock in hand", o_["si_v"], f"{o_['si_n']:,.0f} items bought again with 3+ months on the shelf ({L(o_['si_v'])})",
              "No line above 3 months of stock without approval", "PM", "Marked items halved"),
             ("Supplier rate", o_["disc"] + o_["offers"], f"{rs(o_['disc'])} paid above a better supplier, {rs(o_['offers'])} offers missed (90 d)",
              "Order to the best-rate supplier; offers checked at order time", "PM", "Loss halved"),
             ("Bill entry", o_["entry_late"] * 1000, f"{o_['entry_late']:.0f}% of purchase bills entered 2+ days late",
              "Every invoice entered the day it arrives", "Store", "Under 5% late")]
    items.sort(key=lambda x: -x[1])
    for i, (topic, _, today, action, who, target) in enumerate(items, start=1):
        plan_rows.append([s if i == 1 else "", str(i), topic, today, action, who, target])
BIG = S(size=8.2, lead=10.4); BIGB = S(font="UIB", size=8.2, lead=10.4)
tp = table(["Store", "#", "Focus", "Today", "Action", "Who", "Target (4 weeks)"],
           [[P(a, BIGB), P(b_, BIG), P(c, BIGB), P(esc(d), BIG), P(esc(e), BIG), P(f, BIG), P(esc(g_), BIG)] for a, b_, c, d, e, f, g_ in plan_rows],
           [40, 18, 70, 250, 220, 46, W - 644], extra=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEABOVE", (0, 8), (-1, 8), 1.0, GREEN)])
chk = [["Daily 10 am", "Nil list of the store with branch / NMW stock; transfers raised before any order; orders sent by 11 am.", "Transfer slips + order time"],
       ["Daily 6 pm", "Invoices received today against bills entered; anything left gets a reason.", "Bill entry 2+ days late under 5%"],
       ["Order time", "Every line against the order list; months of cover after the order; marked stock-in-hand items need approval.", "Direct under 10%"],
       ["Monday", "Marked stock-in-hand items, bought-too-much lines, non-moving transfer list moved by Wednesday.", "This report's gap pages"],
       ["Every 2 weeks", "Expiry: expired packed per supplier and returned; ER booked the same day; 120-day list moved or returned.", "Expired under ₹5,000"],
       ["1st of the month", "This scorecard for both stores to the MD; red lines with a date.", "Red lines falling"]]
tc = table(["When", "PM job", "Proof"], [[P(a, BIGB), P(esc(b_), BIG), P(esc(c), BIG)] for a, b_, c in chk], [90, W - 290, 200],
           extra=[("VALIGN", (0, 0), (-1, -1), "TOP")])
k = kpis([(L(sum(M[s]["can"] + M[s]["expd"] for s in FOCUS)), "cash to free: transfers + expired returns", "g"),
          (rs(sum(M[s]["lost"] / 3 for s in FOCUS)), "sale lost to nil a month", "r"),
          (rs(sum(M[s]["disc"] + M[s]["offers"] for s in FOCUS) / 3), "rate + offer loss a month", "p"),
          (rs(sum(M[s]["int_m"] for s in FOCUS)), "interest a month on paid-up excess", "c")])
doc.page(t, sub, [k, Spacer(1, 8), tp, Spacer(1, 10), P("The purchase manager's routine for both stores", H3), tc], key="focus")

# ============================================================== salesman performance
b = PF["bills"].copy(); ln = PF["lines"].copy(); reps = PF["reps"]
for c_ in ("items", "amt"):
    b[c_] = pd.to_numeric(b[c_], errors="coerce").fillna(0)
for c_ in ("net", "cos"):
    ln[c_] = pd.to_numeric(ln[c_], errors="coerce").fillna(0)
b = b.merge(ln[["st", "ser", "bn", "d", "net", "cos"]], on=["st", "ser", "bn", "d"], how="left")
b["m"] = b.d.dt.to_period("M")
b["h"] = b.t.dt.hour
b = b.merge(reps, on=["st", "rep"], how="left")
b["rname"] = b.rname.fillna("").str.lstrip("~`. ").str.strip().replace("", np.nan).fillna("Code " + b.rep.astype(str))
v = b[b.cancelled == 0].copy()
v["below"] = (v.net < v.cos) & (v.net > 0)
v["loss"] = np.where(v.below, v.cos - v.net, 0)
MONTHS = sorted(b.m.unique())
MB = params.MONTH
MINB = 100


def rep_table(s):
    x = v[v.st == s]; xm = x[x.m == MB]
    gm = x.groupby("rname").agg(bills=("bn", "size"), days=("d", "nunique"), items=("items", "sum"), amt=("amt", "sum"), net=("net", "sum"),
                                cos=("cos", "sum"), cust=("cust", "mean"), below=("below", "sum"), loss=("loss", "sum"))
    nm_ = xm.groupby("rname").agg(b_m=("bn", "size"), d_m=("d", "nunique"), i_m=("items", "sum"), a_m=("amt", "sum"))
    canc = b[(b.st == s) & (b.cancelled == 1)].groupby("rname").size().rename("canc")
    trend = x.groupby(["rname", "m"]).agg(n=("bn", "size"), dd=("d", "nunique"))
    bpd = (trend.n / trend.dd).unstack("m")
    gm = gm.join(nm_).join(canc).fillna({"canc": 0})
    gm["bpd_first"] = bpd[MONTHS[0]] if MONTHS[0] in bpd else np.nan
    gm["bpd_last"] = bpd[MB] if MB in bpd else np.nan
    gm["mg"] = (gm.net - gm.cos) / gm.net.replace(0, np.nan) * 100
    gm = gm[gm.bills >= MINB].sort_values("i_m", ascending=False)
    store_bills_m = len(xm)
    rows_ = []
    for n_, r in gm[gm.b_m.fillna(0) > 0].iterrows():
        rows_.append([short(n_, 15), f"{r.b_m:,.0f}" if r.b_m == r.b_m else "–", f"{r.i_m:,.0f}" if r.i_m == r.i_m else "–",
                      f"{r.i_m / r.b_m:.1f}" if r.b_m else "–", f"{r.a_m / r.b_m:,.0f}" if r.b_m else "–", f"{r.d_m:.0f}" if r.d_m == r.d_m else "–",
                      f"{r.b_m / r.d_m:.0f}" if r.d_m else "–", pctf(r.b_m, store_bills_m) if r.b_m == r.b_m else "–",
                      f"{r.mg:.1f}%", f"{r.cust * 100:.0f}%", f"{r.canc / (r.bills + r.canc) * 100:.1f}%", f"{r.below:,.0f}",
                      f"{r.bpd_first:.0f} > {r.bpd_last:.0f}" if r.bpd_first == r.bpd_first and r.bpd_last == r.bpd_last else "–"])
    return gm, rows_


SH = ["Salesman", "Bills", "Products", "Per bill", "Avg bill", "Days", "Bills / day", "% store", "Margin", "Cust. code", "Cancelled", "Below cost",
      f"Bills/day {pd.Period(MONTHS[0]).strftime('%b')} > {MB.strftime('%b')}"]
for s in FOCUS:
    gm, rows_ = rep_table(s)
    x = v[v.st == s]; xm = x[x.m == MB]
    full = gm[gm.d_m >= 20]
    t = f"{s} salesman performance: {MB.strftime('%b %Y')}, with the trend since {pd.Period(MONTHS[0]).strftime('%b %Y')}"
    sub = (f"Bills per salesman picked on the bill (DeliverySalesRep). {MB.strftime('%b %Y')}: bills, products, products per bill, average bill, days "
           "with a bill, bills a working day, share of the store's bills. 3 months + this month: margin on the bills' lines, customer code on the bill, "
           f"cancelled bills, bills sold below cost. Salesmen with {MINB}+ bills in the period; most products first.")
    top_ = full.iloc[0] if len(full) else None
    low_ = full.iloc[-1] if len(full) else None
    k = kpis([(f"{len(xm):,}", f"bills in {MB.strftime('%b')} ({xm['items'].sum():,.0f} products)", "g"),
              (f"{xm['items'].sum() / max(len(xm), 1):.2f}", "products per bill (store)", "c"),
              (f"{len(full)}", "salesmen with 20+ days in the month", "p"),
              (f"{(x.net.sum() - x.cos.sum()) / x.net.sum() * 100:.1f}%", "margin on the bills, 3 months", "g"),
              (f"{b[(b.st == s)].cancelled.mean() * 100:.1f}%", "bills cancelled", "r")])
    bh = body_h(t, sub, k)
    tb_ = table(SH, rows_, [70, 34, 40, 34, 38, 28, 36, 34, 38, 40, 42, 38, 58], right=tuple(range(1, 13)))
    shared = gm[gm.index.str.upper().isin(["COUNTER", "NEW", "ADMIN"]) | gm.index.str.startswith("Code ")]
    cu = b[(b.st == s) & (b.cancelled == 1)].ucancel.value_counts()
    fs = []
    if top_ is not None:
        fs.append(f"Most products: {short(top_.name, 18)} ({top_.i_m:,.0f} in {top_.b_m:,.0f} bills, {top_.i_m / top_.b_m:.1f} a bill); least of the full-month staff "
                  f"{short(low_.name, 18)} ({low_.i_m:,.0f} in {low_.b_m:,.0f} bills).")
    hi_m = gm.sort_values("mg").iloc[0] if len(gm) else None
    if hi_m is not None:
        fs.append(f"Lowest margin: {short(hi_m.name, 18)} {hi_m.mg:.1f}% (store {(x.net.sum() - x.cos.sum()) / x.net.sum() * 100:.1f}%); "
                  f"bills below cost {int(gm.below.sum()):,} (₹{gm.loss.sum():,.0f} under cost).")
    if len(shared):
        fs.append(f"{shared.b_m.sum():,.0f} bills in {MB.strftime('%b')} on shared codes ({', '.join(shared.index[:3])}): no salesman gets credit for them.")
    if len(cu):
        fs.append(f"Cancelled bills ({int(b[(b.st == s)].cancelled.sum()):,} in the period) were cancelled most by user " + ", ".join(f"{n_} {c}" for n_, c in cu.head(3).items()) + ".")
    fall = gm[(gm.bpd_first > 0) & (gm.bpd_last < gm.bpd_first * 0.8)]
    if len(fall):
        fs.append("Bills a day fell 20%+ since " + pd.Period(MONTHS[0]).strftime("%b") + ": " + ", ".join(f"{short(n_, 14)} {r.bpd_first:.0f} > {r.bpd_last:.0f}" for n_, r in fall.head(4).iterrows()) + ".")
    fs.append(f"Customer code on {x.cust.mean() * 100:.0f}% of bills only: regular customers cannot be followed up.")
    imp = ["Monthly sheet per salesman: bills, products per bill, margin, cancelled, below cost (this page) to the store manager.",
           "Target products per bill: the store's best salesman's level; prescription completed and the 2nd item offered.",
           "Bills below cost and cancellations need the manager's OK; a cancelled bill is reviewed the same day.",
           "One code per person: COUNTER / shared codes stopped; customer code entered for every regular customer."]
    lw_ = 556
    rw_ = W - lw_ - 10
    # products a working day, month by month (the trend)
    names_ = [n_ for n_ in gm[gm.b_m.fillna(0) > 0].index]
    tr = x[x.rname.isin(names_)].groupby(["rname", "m"]).agg(it=("items", "sum"), dd=("d", "nunique"), n=("bn", "size"))
    trows = []
    for n_ in names_:
        r_ = [short(n_, 15)]
        for m_ in MONTHS:
            q_ = tr.loc[(n_, m_)] if (n_, m_) in tr.index else None
            r_ += [f"{q_.it / q_.dd:.0f}" if q_ is not None and q_.dd else "–", f"{q_.it / q_.n:.2f}" if q_ is not None and q_.n else "–"]
        trows.append(r_)
    mh = [f"{pd.Period(m_).strftime('%b')}{' (to date)' if m_ > MB else ''} {c}" for m_ in MONTHS for c in ("a day", "a bill")]
    ttr = table(["Salesman"] + mh, trows, [70] + [(lw_ - 70) / len(mh)] * len(mh), right=tuple(range(1, len(mh) + 1)))
    th = height(stack([P("Products a working day and products a bill, month by month", H3), ttr], lw_, gap=0), lw_) + 8
    for pad in (6, 5, 4.4, 3.8, 3.2, 2.6, 2.2, 1.8):
        tb_ = table(SH, rows_, [70, 34, 40, 34, 38, 28, 36, 34, 38, 40, 42, 38, lw_ - 474], right=tuple(range(1, 13)),
                    extra=[("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)])
        if height(tb_, lw_) <= bh - th:
            break
    if th <= bh - height(tb_, lw_) + 4:
        left_ = stack([tb_, Spacer(1, 8), P("Products a working day and products a bill, month by month", H3), ttr], lw_, gap=0)
    else:                                                    # the trend does not fit: the main table takes the page (trend in the Excel)
        for pad in (6, 5, 4.4, 3.8, 3.2, 2.6, 2.2, 1.8):
            tb_ = table(SH, rows_, [70, 34, 40, 34, 38, 28, 36, 34, 38, 40, 42, 38, lw_ - 474], right=tuple(range(1, 13)),
                        extra=[("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)])
            if height(tb_, lw_) <= bh:
                break
        left_ = tb_
    doc.page(t, sub, [k, Spacer(1, 8), two_col(left_, stack([box("What we found", fs, rw_, "r"), box("What to do", imp, rw_, "g")], rw_), lw_, rw_, 10)],
             key=f"sales_{s}")

# ============================================================== hours: bills and salesmen on duty by hour
hr = v.groupby(["st", "h"]).agg(bills=("bn", "size"), reps=("rname", "nunique"), days=("d", "nunique")).reset_index()
hr["bpd"] = hr.bills / hr.days
HOURS = list(range(int(v.h.min()), int(v.h.max()) + 1))
rows = []
for h in HOURS:
    r = [f"{h:02d}:00-{h + 1:02d}:00"]
    for s in FOCUS:
        x = v[(v.st == s) & (v.h == h)]
        days_ = x.d.nunique()
        per_day = len(x) / days_ if days_ else 0
        on_duty = x.groupby("d").rname.nunique().mean() if days_ else 0
        r += [f"{per_day:.0f}", f"{on_duty:.1f}", f"{per_day / on_duty:.1f}" if on_duty else "–"]
    rows.append(r)
peak = {s: v[v.st == s].groupby("h").size().idxmax() for s in FOCUS}
t = f"{' and '.join(FOCUS)}: bills by hour against salesmen on duty"
sub = (f"Average per day over the period ({pd.Period(MONTHS[0]).strftime('%b %Y')} to today): bills in the hour, salesmen who made a bill in that hour, "
       "and bills per salesman. Few salesmen in a busy hour = customers wait; many in a quiet hour = staff to move to the peak.")
k = kpis([(f"{peak[s]:02d}:00", f"{s} busiest hour", "c") for s in FOCUS]
         + [(f"{v[(v.st == s) & (v.h >= 18)].shape[0] / max(len(v[v.st == s]), 1) * 100:.0f}%", f"{s} bills after 6 pm", "p") for s in FOCUS])
cols = ["Hour"] + [f"{s} {c}" for s in FOCUS for c in ("bills", "on duty", "per man")]
bh = body_h(t, sub, k)
for pad in (6, 5, 4.4, 3.8, 3.2, 2.6, 2.2):
    tb_ = table(cols, rows, [70] + [(LW - 70) / (3 * len(FOCUS))] * (3 * len(FOCUS)), right=tuple(range(1, len(cols))),
                extra=[("TOPPADDING", (0, 1), (-1, -1), pad), ("BOTTOMPADDING", (0, 1), (-1, -1), pad)])
    if height(tb_, LW) <= bh:
        break
fs, imp = [], []
for s in FOCUS:
    i0 = 1 + 3 * FOCUS.index(s)
    x = pd.DataFrame([{"h": h, "bills": float(r[i0]), "duty": float(r[i0 + 1]), "pm": float(r[i0 + 2]) if r[i0 + 2] != "–" else 0} for h, r in zip(HOURS, rows)])
    busy = x[x.bills >= x.bills.median()]
    under = busy.sort_values("pm", ascending=False).head(3)
    spare = busy.sort_values("pm").head(2)
    fs.append(f"{s}: busiest per salesman at " + ", ".join(f"{int(r.h):02d}:00 ({r.pm:.1f} bills a man, {r.duty:.1f} on duty)" for r in under.itertuples())
              + "; most hands for the bills at " + ", ".join(f"{int(r.h):02d}:00 ({r.pm:.1f})" for r in spare.itertuples()) + ".")
wd = v.assign(wd=v.d.dt.dayofweek).groupby(["st", "wd"]).agg(bills=("bn", "size"), days=("d", "nunique"), men=("rname", "nunique")).reset_index()
duty = v.assign(wd=v.d.dt.dayofweek).groupby(["st", "wd", "d"]).rname.nunique().groupby(["st", "wd"]).mean()
wrows = []
for i_, nm_ in enumerate(["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]):
    r = [nm_]
    for s in FOCUS:
        x = wd[(wd.st == s) & (wd.wd == i_)]
        r += [f"{(x.bills / x.days).iloc[0]:.0f}" if len(x) else "–", f"{duty.get((s, i_), np.nan):.1f}"]
    wrows.append(r)
tw = table(["Day"] + [f"{s} {c}" for s in FOCUS for c in ("bills", "men")], wrows, [40] + [(RW - 40) / (2 * len(FOCUS))] * (2 * len(FOCUS)),
           right=tuple(range(1, 1 + 2 * len(FOCUS))))
per_man = {}
for s in FOCUS:
    dd_ = v[v.st == s].groupby("d").agg(n=("bn", "size"), men=("rname", "nunique"))
    per_man[s] = (dd_.n.mean(), dd_.men.mean(), dd_.n.mean() / dd_.men.mean())
fs.append("A day: " + "; ".join(f"{s} {a_:.0f} bills by {b_:.1f} salesmen = {c_:.0f} bills a salesman" for s, (a_, b_, c_) in per_man.items())
          + (f". {max(per_man, key=lambda z: per_man[z][1])} has more hands for about the same bills." if len(per_man) > 1 else "."))
fs.append("Bills by weekday (right): the roster should follow the same pattern; Sunday and the evenings need the most hands.")
imp = ["Roster by hour: put the most salesmen where bills a man are highest (the hours named above); lunch breaks staggered.",
       "Quiet hours: nil list, expiry check, shelf filling and bill entry, not idle counters.",
       "Bills per salesman per hour as a monthly measure next to products per bill."]
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb_, stack([P("Average day by weekday", H3), tw, Spacer(1, 4), box("What we found", fs, RW, "r"), box("What to do", imp, RW, "g")], RW), LW, RW, 10)], key="hours")
doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill, Alignment
HEAD = PatternFill("solid", fgColor="1E5B45")
sheets = [("Scorecard", pd.DataFrame([{"Measure": lab, **{s: M[s][key] for s in FOCUS}, "Other stores avg": OAVG[key]} for lab, key, fmt, hi in ROWS]),
           "Purchase-side measures; other stores = average of " + ", ".join(OTHER))]
for s in FOCUS:
    sheets.append((f"{s} gaps", pd.DataFrame(examples(s, 1000), columns=["Gap", "Product", "What happened", "Value"]), f"{s}: every product behind the gaps."))
    gm, _ = rep_table(s)
    sheets.append((f"{s} salesmen", gm.reset_index().rename(columns={"rname": "Salesman"}), f"{s}: salesman measures, {MONTHS[0]} to today."))
sheets.append(("Bills by hour", hr, "Bills, salesmen and days by store and hour."))
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in sheets:
        df.to_excel(w, sheet_name=name[:31], index=False, startrow=1)
        ws = w.book[name[:31]]
        ws["A1"] = note_
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = HEAD, Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 16
print(OUT_XLSX)
