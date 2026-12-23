"""Nathan Medicals - all stores stock review (20-12): abnormal buying and the non-moving, dead / expiry and excess stock it makes,
pharma and non-pharma, plus nil stock, for every store. One topic per page; Excel with every line.
Idle stock (no sale 91+ days) is split by stock_classes.py (owner 21-12): non-moving (120+ days of life), dead / expiry (expired or under
120 days), seasonal / occasional sellers (normal stock, not a problem). Key figures go to allstores_figs.json for the review pack summary.
Excess page (owner 21-12): only items that sold in the last 90 days (no sale = non-moving page), with the money it locks: paid-up share of the
store (MediQ Compare Months, Month B) and interest at RATE % a year.
Dead / expiry (owner 21-12) = expired batches in stock + the part of batches expiring within 120 days that will not sell in time, from
expiry_report.py's batch data (EXPIRY.pkl, run the same day: python expiry_report.py - - EXPIRY.pkl); the expiry overview is on the non-moving page.
usage: python allstores.py DATA.pkl EXTRA.pkl MORE.pkl FOCUS.pkl OUT.pdf OUT.xlsx COMPARE.pkl EXPIRY.pkl"""
import os, sys, pickle
import numpy as np, pandas as pd
import _env
import kit
from kit import *
import calc
import stock_classes as sc
from calc import engine
import json

D, X, M, F = (pickle.load(open(a, "rb")) for a in sys.argv[1:5])
OUT_PDF, OUT_XLSX = sys.argv[5], sys.argv[6]
import mediq_compare
CV = mediq_compare.view(pickle.load(open(sys.argv[7], "rb"))["cmp"])
PAID = {r["StoreCode"]: r["PaidUpStockPercentB"] / 100 for r in CV["network"]}       # paid-up share of store stock, MediQ Compare Months
PAID_M = pd.Timestamp(CV["month_b"] + "-01").strftime("%b %y")
EXD = pickle.load(open(sys.argv[8], "rb"))
EE, NN = EXD["E"][EXD["E"].st.isin(D["ctx"]["retail"])], EXD["N"][EXD["N"].st.isin(D["ctx"]["retail"])]     # expired / expiring within 120 days, stores only
EXV = EE.groupby(["st", "pc"]).value.sum().rename("exp_val")
NRV = NN.groupby(["st", "pc"]).risk_v.sum().rename("exp4_val")                   # will not sell before expiry
DEAD = pd.concat([EXV, NRV], axis=1).fillna(0).sum(axis=1)
END = EXD["end"]
RATE = 12.0                                                                          # interest, % a year (owner's money / OD rate)
C = calc.compute(D, X, M)
ASOF = pd.Timestamp(D["asof"])
STORES = C["stores"]
FOCUS = list(STORES)
NAMES = D["meta"]["names"]
LW = 492
RW = W - LW - 10
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"
kit.FOOT = "Nathan Medicals · All stores: buying, non-moving, excess, expiry, nil stock · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "allstores_pages.json")

# ------------------------------------------------------------------ purchase lines with the cover at purchase
p = D["ctx"]["p"].copy()
p["cat"] = [engine.category(a, b) for a, b in zip(p.name, p.ptype)]
p["grp"] = np.where(p.cat == "Pharma", "Pharma", "Non-pharma")
pl, ms = F["pl"].copy(), F["ms"].copy()
for c in ("qty", "free", "su", "v", "mrp", "sap"):
    pl[c] = pd.to_numeric(pl[c], errors="coerce").fillna(0)
ms["sq"] = pd.to_numeric(ms.sq, errors="coerce").fillna(0)
pl = pl[pl.ser.isin(["IV", "TI"]) & pl.st.isin(STORES)].copy()
pl["units"] = (pl.qty + pl.free) * pl.su
pl["m"] = pl.d.values.astype("datetime64[M]")
ms["m"] = ms.m.values.astype("datetime64[M]")
piv = ms.pivot_table(index=["st", "pc"], columns="m", values="sq", aggfunc="sum", fill_value=0)
months = list(piv.columns)
mpos = {pd.Timestamp(m): i for i, m in enumerate(months)}
cs = np.cumsum(np.hstack([np.zeros((len(piv), 1)), piv.values]), axis=1)
ri = pd.Series(np.arange(len(piv)), index=piv.index).reindex(pd.MultiIndex.from_arrays([pl.st, pl.pc])).values
mi = np.array([mpos.get(pd.Timestamp(m), -1) for m in pl.m])
ok = ~np.isnan(ri) & (mi >= 0)
r_, m_ = np.where(ok, ri, 0).astype(int), np.where(ok, mi, 0)
pl["s3"] = np.where(ok, cs[r_, m_] - cs[r_, np.maximum(m_ - 3, 0)], 0) / 3          # sale per month, 3 months before the GRN month
pl["sold_since"] = np.where(ok, cs[r_, -1] - cs[r_, m_], 0)
n6 = np.minimum(m_, 6)
pl["s6"] = np.where(ok & (n6 >= 3), (cs[r_, m_] - cs[r_, np.maximum(m_ - n6, 0)]) / np.maximum(n6, 1), np.nan)   # sale a month, up to 6 months before
pl["cover"] = np.where(pl.s3 > 0, (pl.sap.clip(lower=0) + pl.units) / pl.s3.replace(0, np.nan), np.nan)
pl["unit_cost"] = pl.v / pl.units.replace(0, np.nan)
pl["over_units"] = np.minimum(pl.units, (pl.sap.clip(lower=0) + pl.units - 2 * pl.s3).clip(lower=0))
pl["over_v"] = (pl.over_units * pl.unit_cost).fillna(0)
pl["kind"] = np.select([pl.s3 <= 0, pl.cover > 3], ["No sale in the 3 months before", "Over 3 months of sale"], "Normal")
pl = pl.merge(p[["st", "pc", "name", "cat", "grp", "stock", "value", "last_sold"]], on=["st", "pc"], how="left")
pl["own"] = (pl.ser == "TI") | pl.sname.fillna("").str.upper().str.contains(r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)", regex=True)
pl["abn"] = (pl.kind != "Normal") & (pl.sold_since < pl.sap.clip(lower=0) + pl.units)    # and what it brought in has not all sold since
pl.loc[~pl.abn, "over_v"] = 0.0
P180 = pl[pl.d > ASOF - pd.Timedelta(days=180)]
AB = P180[P180.abn]
# per item (an item's bills share one stock): still on the shelf = today's stock up to the units bought too much
ABI = AB.groupby(["st", "pc"]).agg(over_units=("over_units", "sum"), bills=("v", "size"), over_v=("over_v", "sum"), last_d=("d", "max"),
                                   units=("units", "sum"), sold=("sold_since", "max"), cover=("cover", "max"),
                                   sname=("sname", lambda x: x.fillna("").value_counts().index[0])).reset_index()
ABI = ABI.merge(p[["st", "pc", "name", "grp", "stock", "value", "last_sold"]], on=["st", "pc"], how="left")
ABI["still_v"] = (np.minimum(ABI.stock.clip(lower=0), ABI.over_units) * ABI.value / ABI.stock.where(ABI.stock > 0)).fillna(0)

# ------------------------------------------------------------------ marked: bought again with stock on the shelf (owner 21-12, e.g. NMA Festive eye drops:
# 17-22 in stock, sells about 2 a month, still bought 3-7 every month or two). A supplier bill is "stock in hand" when the stock before it already
# covered 3+ months of the item's sale (average month of up to 6 months before the bill month, 3+ months of history). An item is marked when it had
# 2+ such bills in 180 days and today's stock still covers 2+ months of its 90-day sale (or it has not sold in 90 days).
pl["cover_b"] = pl.sap / pl.s6
pl["sih"] = (pl.ser == "IV") & (pl.s6 > 0) & (pl.cover_b >= 3)
SL = pl[pl.sih & (pl.d > ASOF - pd.Timedelta(days=180))]
SI = SL.groupby(["st", "pc"]).agg(bills=("v", "size"), bought=("v", "sum"), units=("units", "sum"), cov_b=("cover_b", "median"), s6=("s6", "mean"),
                                  sap=("sap", "last"), last_d=("d", "max"), sname=("sname", "last")).reset_index()
SI = SI.merge(p[["st", "pc", "name", "grp", "stock", "value", "q90"]], on=["st", "pc"], how="left")
SI["cov_now"] = SI.stock / (SI.q90 / 3).replace(0, np.nan)
SI = SI[(SI.bills >= 2) & (SI.stock > 0) & ((SI.cov_now >= 2) | (SI.q90 <= 0))].copy()
SI["mark"] = "Bought with stock in hand"

# ------------------------------------------------------------------ the stores' problem stock today and where it came from
A = sc.classify(D["res"]["ageing"][D["res"]["ageing"].st.isin(STORES)], F["ms"], ASOF, dead=DEAD)
A["sells_txt"] = [", ".join(f"{o[0]} sold {o[3]:g}" for o in x[:4]) if isinstance(x, list) and x else "–" for x in A.sells_at]
A["v_dead"] = A.v_dx + A.v_exp_sell                                    # dead / expiry: idle stock under 120 days + expired stock of selling items
ag = A[A.v_nm > 0][["st", "pc", "name", "v_nm", "last_sold", "sells_txt"]].rename(columns={"v_nm": "nm_v"}).assign(band_s=sc.NM)
xs = D["res"]["excess"]
XW = float(xs[xs.warehouse].excess_value.sum())                                     # NMW above 30 days of its issues
xs = xs[~xs.warehouse & xs.st.isin(STORES) & (xs.q90 > 0)][["st", "pc", "excess_value", "months_of_stock", "q90", "stock", "keep", "su", "excess_units",
                                                              "l_sname", "l_grndate", "last_sold", "b90"]]
xs["paid_v"] = xs.excess_value * xs.st.map(PAID).fillna(0).clip(lower=0)
xs["int_m"] = xs.paid_v * RATE / 1200                                                # interest a month on the paid-up part
# dead / expiry per item at batch value (not capped by the item's stock value, so it adds up to the expiry figures)
ex = pd.concat([EXV, NRV], axis=1).fillna(0).reset_index()
ex["risk"] = ex.exp_val + ex.exp4_val
ex = ex.merge(pd.concat([EE[["st", "pc", "exp"]], NN[NN.risk_v > 0][["st", "pc", "exp"]]]).groupby(["st", "pc"]).exp.min().rename("exp_min").reset_index(),
              on=["st", "pc"], how="left")
y12 = pl.groupby(["st", "pc"]).agg(ab_lines=("abn", "sum"), lines12=("kind", "size"),
                                   ab_over=("over_v", "sum"), last_in=("d", "max"))
big = pl[pl.abn].sort_values("over_v", ascending=False).drop_duplicates(["st", "pc"]).set_index(["st", "pc"])
y12 = y12.join(big[["d", "sname", "units", "sap", "s3", "cover"]].rename(columns=lambda c: "b_" + c))
SRC = ["Bought too much (12 months)", "Bought normally (12 months)", "Older stock (no purchase in 12 months)"]


def source(df):
    df = df.join(y12, on=["st", "pc"])
    df["source"] = np.select([df.ab_lines.fillna(0) > 0, df.lines12.fillna(0) > 0], SRC[:2], SRC[2])
    return df.merge(p[["st", "pc", "grp", "cat"]], on=["st", "pc"], how="left")


ag, xs, ex = source(ag), source(xs), source(ex)
ag = ag.merge(p[["st", "pc", "name"]].rename(columns={"name": "n2"}), on=["st", "pc"], how="left")
xs = xs.merge(p[["st", "pc", "name", "value"]], on=["st", "pc"], how="left")
ex = ex.merge(p[["st", "pc", "name", "stock", "last_sold"]], on=["st", "pc"], how="left")
summ = D["res"]["summary"].set_index("st")
# one value per problem item: its non-moving + dead / expiry batches, or its excess if bigger (excess is on items that sell, and overlaps their expiry)
PB = pd.concat([ag[["st", "pc", "nm_v"]], xs[["st", "pc", "excess_value"]], ex[["st", "pc", "risk"]]]).groupby(["st", "pc"]).max().fillna(0)
PB["prob_v"] = np.maximum(PB.nm_v + PB.risk, PB.excess_value)
PB = PB.reset_index().join(y12[["ab_lines", "lines12"]], on=["st", "pc"])
PB["source"] = np.select([PB.ab_lines.fillna(0) > 0, PB.lines12.fillna(0) > 0], SRC[:2], SRC[2])
nps = D["res"]["nil_period"]["summary"].set_index("st")
nil = C["nil"]["rows"].merge(p[["st", "pc", "grp"]], on=["st", "pc"], how="left")
pi = D["res"]["nil_period"]["items"].merge(p[["st", "pc", "grp"]], on=["st", "pc"], how="left")


# ------------------------------------------------------------------ PDF
doc = Doc(OUT_PDF)
doc.doc.title = "Nathan Medicals - all stores stock review"


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve, foot=None, ft="What we found", it="How to improve"):
    items = [box(ft, found, RW, "r"), box(it, improve, RW, "g")]
    if foot:
        items.append(note(foot))
    return stack(items, RW)


def std_page(key, t, sub, k, head, rows, widths, right, found, improve, foot=None, top=None):
    bh = body_h(t, sub, k)
    parts = []
    if top is not None:
        parts += [top, Spacer(1, 6)]
        bh -= height(top, LW) + 6
    tb, n = fill_table(head, rows, widths, bh, right=right)
    doc.page(t, sub, [k, Spacer(1, 8), two_col(stack(parts + [tb], LW, gap=0) if parts else tb, side(found, improve, foot), LW, RW, 10)], key=key)


# per store numbers used on every page
ov = {}
for s in STORES:
    stv = float(summ.loc[s].stock_value)
    a_s = A[A.st == s]
    ee_, nn_ = EE[EE.st == s], NN[NN.st == s]
    si_ = SI[SI.st == s]
    ov[s] = dict(si_n=len(si_), si_b=float(si_.bills.sum()), si_v=si_.bought.sum(), si_stock=si_.value.sum(), expd=ee_.value.sum(), exp_b=len(ee_), keep=(nn_.value - nn_.risk_v).sum(), er90=float(EXD["er"].set_index("st").er90.get(s, 0)), paid=xs[xs.st == s].paid_v.sum(), int_m=xs[xs.st == s].int_m.sum(), ex_items=int((xs.st == s).sum()), stock=stv, nm=ag[ag.st == s].nm_v.sum(), idle=a_s.v_idle.sum(), so=a_s.v_so.sum(), dx_idle=a_s.v_dx.sum(), exp_sell=a_s.v_exp_sell.sum(),
                 exp4_sell=a_s.v_exp4_sell.sum(), can=a_s[a_s.idle & (a_s.sell_q30 > 0)].eval("v_nm + v_dx").sum(), ex=xs[xs.st == s].excess_value.sum(), er=ex[ex.st == s].risk.sum(),
                 nil=int((nil.st == s).sum()), ab=AB[AB.st == s].over_v.sum(), pur=P180[P180.st == s].v.sum(),
                 prob=PB[PB.st == s].prob_v.sum(), src=PB[(PB.st == s) & (PB.source == SRC[0])].prob_v.sum(), still=ABI[ABI.st == s].still_v.sum(),
                 refill=float(nps.refill.get(s, np.nan)), lost=float(nps.lost.get(s, 0)),
                 old=ag[(ag.st == s) & (ag.source == SRC[2])].nm_v.sum())
tot = {k_: sum(ov[s][k_] for s in STORES) for k_ in ("stock", "nm", "ex", "er", "nil", "ab", "pur", "prob", "src", "still", "lost", "old", "idle", "so", "dx_idle",
                                                     "exp_sell", "exp4_sell", "can", "paid", "int_m", "ex_items", "expd",
                                                     "exp_b", "keep", "er90", "si_n", "si_b", "si_v", "si_stock")}
share = lambda k_, b="stock": {s: (ov[s][k_] / ov[s][b] if ov[s][b] else 0) for s in STORES}
top_of = lambda d: max(d, key=d.get)
low_of = lambda d: min(d, key=d.get)
nmS, exS, abS, prS, erS = share("nm"), share("ex"), share("ab", "pur"), share("prob"), share("er")
slow = max(STORES, key=lambda s: ov[s]["refill"] if ov[s]["refill"] == ov[s]["refill"] else -1)
pp = lambda v: f"{v * 100:.0f}%"
stk = p[p.st.isin(STORES) & (p.stock > 0)]
np_share = stk[stk.grp != "Pharma"].value.sum() / stk.value.sum()

# ============================================================== 1 overview: every store
rows = []
for s in STORES:
    o = ov[s]
    rows.append([s, L(o["stock"]), L(o["idle"]), L(o["nm"]), pctf(o["nm"], o["stock"]), L(o["er"]), pctf(o["er"], o["stock"]), L(o["so"]), L(o["ex"]),
                 pctf(o["ex"], o["stock"]), L(o["prob"]), pctf(o["prob"], o["stock"]), num(o["nil"]), f"{o['refill']:.1f}", L(o["ab"]), pctf(o["ab"], o["pur"])])
rows.append(["5 stores", L(tot["stock"]), L(tot["idle"]), L(tot["nm"]), pctf(tot["nm"], tot["stock"]), L(tot["er"]), pctf(tot["er"], tot["stock"]), L(tot["so"]),
             L(tot["ex"]), pctf(tot["ex"], tot["stock"]), L(tot["prob"]), pctf(tot["prob"], tot["stock"]), num(tot["nil"]), f"{C['summary']['refill']:.1f}",
             L(tot["ab"]), pctf(tot["ab"], tot["pur"])])
cat_rows = []
for s in STORES + ["5 stores"]:
    ss = STORES if s == "5 stores" else [s]
    for gname in ("Pharma", "Non-pharma"):
        stv = p[p.st.isin(ss) & (p.grp == gname) & (p.stock > 0)].value.sum()
        a_ = ag[ag.st.isin(ss) & (ag.grp == gname)].nm_v.sum(); x_ = xs[xs.st.isin(ss) & (xs.grp == gname)].excess_value.sum()
        e_ = ex[ex.st.isin(ss) & (ex.grp == gname)].risk.sum(); n_ = int((nil.st.isin(ss) & (nil.grp == gname)).sum())
        b_ = AB[AB.st.isin(ss) & (AB.grp == gname)].over_v.sum()
        cat_rows.append([s if gname == "Pharma" else "", gname, L(stv), L(a_), pctf(a_, stv), L(x_), pctf(x_, stv), L(e_), num(n_), L(b_)])
t = "All stores: non-moving, dead / expiry, excess, nil and buying"
sub = (f"Stock today {ASOF:%d-%m-%Y}. No sale 91+ days = non-moving (120+ days of life) + dead / expiry (expired or under 120 days; with expired stock "
       "of items that still sell) + seasonal / occasional (sells now and then, normal stock). Excess = stock above 30 days of need on items that sell. "
       "Problem stock = non-moving + dead / expiry + excess, each item once. Bought too much = 180-day purchase lines above 3 months of the sale before "
       "the bill, not sold since; value = the part above 2 months of sale.")
k = kpis([(L(tot["prob"]), f"problem stock ({pctf(tot['prob'], tot['stock'])} of {L(tot['stock'])})", "r"),
          (L(tot["idle"]), f"no sale 91+ days, total ({pctf(tot['idle'], tot['stock'])})", "c"),
          (L(tot["nm"]), f"non-moving, 120+ days of life ({pctf(tot['nm'], tot['stock'])})", "r"),
          (L(tot["er"]), "dead / expiry: expired or under 120 days", "r"), (L(tot["ex"]), f"excess on items that sell ({pctf(tot['ex'], tot['stock'])})", "c")])
tb = table(["Store", "Stock", "No sale 91+ d", "Non-moving", "%", "Dead / expiry", "%", "Seasonal / occas.", "Excess", "%", "Problem stock", "%", "Nil today",
            "Refill days", "Bought too much 180d", "% of purch."], rows, [44, 52, 52, 52, 30, 52, 30, 54, 52, 30, 56, 30, 42, 40, 60, W - 676],
           right=tuple(range(1, 16)), bold_last=True)
LW2 = W * 0.6; RW2 = W - LW2 - 10
tc = table(["Store", "Type", "Stock", "Non-moving", "%", "Excess", "%", "Dead / expiry", "Nil today", "Bought too much"], cat_rows,
           [44, 54, 50, 54, 30, 50, 30, 54, 42, LW2 - 408], right=tuple(range(2, 10)),
           extra=[("FONTNAME", (0, 11), (-1, 12), "UIB"), ("BACKGROUND", (0, 11), (-1, 12), GREEN_L), ("LINEABOVE", (0, 11), (-1, 11), 0.8, GREEN)]
                 + [("LINEABOVE", (0, i), (-1, i), 0.6, RULE) for i in range(3, 11, 2)])
found = [f"{L(tot['prob'])} ({pctf(tot['prob'], tot['stock'])}) of the {L(tot['stock'])} store stock is non-moving, dead / expiry or excess; "
         f"highest share {top_of(prS)} {pp(prS[top_of(prS)])}, lowest {low_of(prS)} {pp(prS[low_of(prS)])}.",
         f"No sale 91+ days {L(tot['idle'])}: {L(tot['nm'])} non-moving, {L(tot['dx_idle'])} dead / expiry, {L(tot['so'])} seasonal / occasional (normal).",
         f"Non-moving is highest at {top_of(nmS)} ({pp(nmS[top_of(nmS)])} of stock); excess is highest at {top_of(exS)} ({pp(exS[top_of(exS)])}).",
         f"Over-buying in 180 days: {L(tot['ab'])} ({pctf(tot['ab'], tot['pur'])} of purchases); most at {top_of(abS)} ({pp(abS[top_of(abS)])}), "
         f"least at {low_of(abS)} ({pp(abS[low_of(abS)])}).",
         f"{num(tot['nil'])} selling items are at zero while the excess sits; {slow} refills slowest ({ov[slow]['refill']:.1f} days).",
         f"Non-pharma is {pp(np_share)} of stock but {pctf(AB[AB.grp != 'Pharma'].over_v.sum(), tot['ab'])} of the over-buying."]
improve = ["Order quantity = 30 days of sale minus stock; any line above 60 days needs the PM's OK (all stores, from tomorrow).",
           "No purchase of an item with non-moving or excess stock at the store until it sells or moves.",
           "Weekly store review: bought-too-much lines, non-moving, excess, 4-month expiry, nil list.",
           "Nil items first from the branch / NMW, then the order; the money for them comes from not over-buying."]
doc.page(t, sub, [k, Spacer(1, 8), P("Every store", H3), tb, Spacer(1, 8),
                  two_col(stack([P("Pharma and non-pharma by store", H3), tc], LW2, gap=0),
                          stack([box("What we found", found, RW2, "r"), box("What to do", improve, RW2, "g")], RW2), LW2, RW2, 10)], key="overview")

# ============================================================== 2 non-moving and expiry, one page (expiry overview included)
erd = EXD["er"].set_index("st")
nr_ = []
for s_ in STORES + ["5 stores"]:
    o = tot if s_ == "5 stores" else ov[s_]
    le = "" if s_ == "5 stores" else (d8(erd.last_er.get(s_)) if s_ in erd.index else "none")
    nr_.append([s_, L(o["stock"]), L(o["idle"]), pctf(o["idle"], o["stock"]), L(o["nm"]), L(o["so"]), L(o["er"]), L(o["expd"]), L(o["er"] - o["expd"]),
                L(o["keep"]), L(o["can"]), le, L(o["er90"])])
top = table(["Store", "Stock", "No sale 91+ d", "%", "Non-moving", "Seasonal / occas.", "Dead / expiry", "of it expired", f"Won't sell by {END:%d-%m}",
             f"Will sell by {END:%d-%m}", "Can transfer", "Last ER", "ER 90 days"], nr_, [44, 56, 60, 30, 60, 62, 62, 58, 66, 64, 62, 52, W - 676],
            right=tuple(range(1, 13)), bold_last=True)
EXP_ACT = {"Return to the supplier now": "Expired: return to the supplier now", "Send back to NMW / sister store": "Expired: send back to NMW",
           "Ask the supplier; else write-off (MD)": "Expired over 12 months: ask the supplier, else write-off"}
nn_ = NN[NN.risk_v > 0]
AC = pd.concat([EE.assign(act=EE.action.map(EXP_ACT).fillna("Expired: return to the supplier now"), v=EE.value)[["st", "act", "v"]],
                nn_.assign(act="Under 120 days: " + nn_.action.str.replace(r"^Transfer to .*", "transfer to the store that sells it", regex=True)
                           .replace({"Return to the supplier now": "return before expiry", "Sell first, return the rest": "sell first, return the rest",
                                     "Send back to NMW": "send back to NMW"}), v=nn_.risk_v)[["st", "act", "v"]]])
arows = []
for act, g_ in sorted(AC.groupby("act"), key=lambda x: (not x[0].startswith("Expired"), -x[1].v.sum())):
    arows.append([act, num(len(g_))] + [L(g_[g_.st == s_].v.sum()) for s_ in STORES] + [L(g_.v.sum())])
arows.append(["Dead / expiry", num(len(AC))] + [L(AC[AC.st == s_].v.sum()) for s_ in STORES] + [L(AC.v.sum())])
LW2 = W * 0.6; RW2 = W - LW2 - 10
ta = table(["What to do", "Batches"] + STORES + ["Value"], arows, [LW2 - 6 * 44 - 40, 40] + [44] * 6, right=tuple(range(1, 8)), bold_last=True)
A2 = A[A.idle | (A.v_exp_sell > 0)].merge(ex[["st", "pc", "risk"]], on=["st", "pc"], how="left").fillna({"risk": 0})
A2["pv"] = A2.v_nm + A2.risk
A2 = A2[A2.pv > 0].merge(p[["st", "pc", "grp"]], on=["st", "pc"], how="left").sort_values("pv", ascending=False)
A2["cls2"] = np.where(A2.risk >= A2.v_nm, sc.DX, sc.NM)
rows = [[r.st, short(r.name, 25), r.cls2, rs(r.pv), d8(r.last_sold) if pd.notna(r.last_sold) else "never", d8(r.exp_min), P(esc(short(r.sells_txt, 26)), CELL)]
        for r in A2.itertuples()]
t = "Non-moving and expiry stock, every store"
sub = (f"No sale 91+ days (items received in the last 90 days not included), split by batch: non-moving = 120+ days of life; seasonal / occasional = sells "
       f"now and then (normal); dead / expiry = expired + batches expiring by {END:%d-%m-%Y} that will not sell in time at the last 3 months' sale "
       "(any item). Values at cost.")
k = kpis([(L(tot["idle"]), f"no sale 91+ days, total ({pctf(tot['idle'], tot['stock'])} of stock)", "c"),
          (L(tot["nm"]), "non-moving, 120+ days of life", "r"), (L(tot["er"]), f"dead / expiry (expired + will not sell by {END:%d-%m})", "r"),
          (L(tot["expd"]), f"of it expired, not returned ({num(tot['exp_b'])} batches)", "r"), (L(tot["can"]), "sells at another branch: transfer", "g")])
bh = body_h(t, sub, k) - height(stack([P("Every store", H3), top], W, gap=0), W) - 8
h_ta = height(stack([P("Dead / expiry: what to do with it", H3), ta], LW2, gap=0), LW2)
tl, _ = fill_table(["Store", "Product", "Class", "Value", "Last sold", "Expiry", "Sells at (30 d)"], rows,
                   [30, 118, 62, 46, 42, 42, LW2 - 340], bh - h_ta - 8 - 16, right=(3,))
quiet = [s_ for s_ in STORES if s_ not in erd.index or erd.last_er[s_] < ASOF - pd.Timedelta(days=60)]
sp = EE.groupby("sname").value.sum().sort_values(ascending=False).head(3)
found = [f"{L(tot['idle'])} has not sold in 91+ days: {L(tot['nm'])} non-moving, {L(tot['so'])} seasonal / occasional; {L(tot['can'])} sells at another branch.",
         f"Dead / expiry {L(tot['er'])}: {L(tot['expd'])} expired still on the shelf, {L(tot['er'] - tot['expd'])} will not sell before expiry.",
         "Return first to: " + "; ".join(f"{short(n_, 32)} {L(v_)}" for n_, v_ in sp.items()) + ".",
         (f"No expiry return (ER) booked for 60+ days at {', '.join(quiet)}." if quiet else "Every store booked an ER in the last 60 days.")]
improve = ["Monday: transfer non-moving stock to the branch that sells it ('Sells at').",
           "Expired: pack per supplier and return this week; ER booked the same day; write-off list for what is refused.",
           f"Under 120 days: transfer or return before expiry; keep in front what will sell.",
           "No re-order while the store holds non-moving stock of the item."]
doc.page(t, sub, [k, Spacer(1, 8), P("Every store", H3), top, Spacer(1, 8),
                  two_col(stack([P("Dead / expiry: what to do with it", H3), ta, Spacer(1, 8), P("Biggest items (all in the Excel)", H3), tl], LW2, gap=0),
                          stack([box("What we found", found, RW2, "r"), box("What to do", improve, RW2, "g")], RW2), LW2, RW2, 10)], key="nonmoving")

# ============================================================== 3 excess on items that sell
xr = []
for s in STORES + ["5 stores"]:
    o = tot if s == "5 stores" else ov[s]
    d_ = xs if s == "5 stores" else xs[xs.st == s]
    xr.append([s, L(o["stock"]), num(o["ex_items"]), L(o["ex"]), pctf(o["ex"], o["stock"]), f"{d_.months_of_stock.median():.1f}",
               "" if s == "5 stores" else f"{PAID[s] * 100:.0f}%", L(o["paid"]), rs(o["int_m"]), rs(o["int_m"] * 12)])
top = table(["Store", "Stock", "Items", "Excess", "% stock", "Median months", f"Paid-up {PAID_M}", "Paid-up excess", "Interest / month", "A year"], xr,
            [38, 48, 36, 48, 38, 44, 48, 52, 52, LW - 404], right=tuple(range(1, 10)), bold_last=True)
def pk(u, su):                                       # packs; a fraction shown when under 10 packs
    v = u / su if su and su > 0 else u
    return f"{v:.1f}" if 0 < abs(v) < 10 and abs(v - round(v)) > 0.05 else num(v)
cl = xs[(xs.months_of_stock >= 2) & (xs.excess_units >= xs.su.clip(lower=1) * 2) & (xs.excess_value >= 1000)]
cl = cl.sort_values("excess_value", ascending=False)                              # xs already carries name and type
rows = [[r.st, short(r.name, 26), "NP" if r.grp != "Pharma" else "Ph", pk(r.stock, r.su), pk(r.q90, r.su), pk(r.keep, r.su), pk(r.excess_units, r.su),
         rs(r.excess_value), f"{r.months_of_stock:.1f}", rs(r.int_m)] for r in cl.itertuples()]
ex_eg = cl.drop_duplicates("st").head(3)                                             # worked examples: the biggest clean line of 3 stores
eg = []
for r in ex_eg.itertuples():
    sell_m = max(r.months_of_stock - 1, 0)
    eg.append(f"{r.st} {short(r.name, 24)}: {pk(r.stock, r.su)} packs in stock, sells {pk(r.keep, r.su)} a month, so {pk(r.excess_units, r.su)} packs "
              f"({rs(r.excess_value)}) are extra and take {sell_m:.0f} more months to sell. {PAID[r.st] * 100:.0f}% of {r.st}'s stock is paid for, so "
              f"{rs(r.paid_v)} of own money waits on the shelf: {rs(r.int_m)} interest a month, about {rs(r.int_m * sell_m / 2)} until it sells "
              f"(the extra goes down as it sells).")
t = "Excess stock on items that sell (more than 30 days of need)"
sub = (f"Only items with at least one sale in the last 90 days (items with no sale are on the non-moving page). Need = the bigger of the 90-day "
       f"average month, the last 30 days or the biggest single bill line; stock above it is excess, at cost. Paid-up = the share of the store's stock "
       f"already paid to suppliers ({PAID_M}, MediQ Compare Months); interest at {RATE:.0f}% a year on that part.")
k = kpis([(L(tot["ex"]), f"excess on items that sell ({pctf(tot['ex'], tot['stock'])} of stock)", "c"),
          (L(tot["paid"]), "of it already paid for (own money)", "r"), (rs(tot["int_m"]), f"interest a month at {RATE:.0f}% a year", "r"),
          (f"{xs.months_of_stock.median():.1f}", "median months of stock on excess items", "c"), (L(XW), "NMW above 30 days of its issues", "p")])
hi = top_of(exS)
found = [f"{L(tot['ex'])} sits above 30 days of need on {num(tot['ex_items'])} items that do sell; {hi} has the most ({pp(exS[hi])} of its stock).",
         f"{L(tot['paid'])} of it is already paid for: {rs(tot['int_m'])} interest a month, {L(tot['int_m'] * 12)} a year, for stock that is not needed yet.",
         f"Non-pharma carries {L(xs[xs.grp != 'Pharma'].excess_value.sum())} of it (bulk and scheme lots)."]
found += eg
improve = ["Order = 30 days of need minus stock; above 60 days only with the PM's OK (order screen shows months of cover).",
           "Excess first goes to the branch that sells the item, before that branch buys it.",
           "Scheme / bulk lots only when the lot sells in 45 days: the free goods do not pay for months of interest.",
           "Excess value and its interest per store on the monthly sheet."]
std_page("excess", t, sub, k, ["Store", "Product", "Type", "Stock", "Sold 90 d", "Need 30 d", "Excess", "Value", "Months", "Interest / m"], rows,
         [30, 112, 24, 38, 38, 38, 38, 46, 34, LW - 398], tuple(range(3, 10)), found, improve,
         "Quantities in packs. Rows: clear cases (2+ months of stock, 2+ packs extra), biggest value first; every item in the Excel.", top=top)

# ============================================================== 4 abnormal buying
sb = []
for s in STORES:
    g = P180[P180.st == s]; ab = g[g.abn]
    o3 = ab[ab.kind == "Over 3 months of sale"]; ns = ab[ab.kind != "Over 3 months of sale"]
    sb.append([s, num(len(g)), L(g.v.sum()), num(len(o3)), L(o3.over_v.sum()), num(len(ns)), L(ns.over_v.sum()),
               pctf(ab.over_v.sum(), g.v.sum()), L(ABI[ABI.st == s].still_v.sum())])
o3 = AB[AB.kind == "Over 3 months of sale"]; ns = AB[AB.kind != "Over 3 months of sale"]
sb.append(["5 stores", num(len(P180)), L(P180.v.sum()), num(len(o3)), L(o3.over_v.sum()), num(len(ns)), L(ns.over_v.sum()),
           pctf(AB.over_v.sum(), P180.v.sum()), L(ABI.still_v.sum())])
fa = AB.copy()
sup = fa.groupby(["st", "sname"]).agg(lines=("v", "size"), over=("over_v", "sum")).reset_index()
sup = sup.merge(ABI.groupby(["st", "sname"]).still_v.sum().rename("still").reset_index(), on=["st", "sname"], how="left").fillna({"still": 0})
sup = sup.sort_values("over", ascending=False)
t = "Bought too much: every store (180 days)"
sub = ("Each purchase line (supplier bills and transfers in) against the sale of the 3 months before the bill. Over 3 months = stock before + received "
       "covers more than 3 months of that sale, and it has not all sold since. Value = the part above 2 months of sale. Still on the shelf = today's "
       "stock of the item up to the units bought too much (at cost).")
k = kpis([(L(tot["ab"]), f"bought too much, 5 stores ({pctf(tot['ab'], tot['pur'])} of purchases)", "r"),
          (L(tot["still"]), "of it still on the shelf", "r"),
          (L(ov[top_of(abS)]["ab"]), f"{top_of(abS)}: most ({pp(abS[top_of(abS)])} of its purchases)", "r"),
          (pp(abS[low_of(abS)]), f"{low_of(abS)}: least over-buying", "g"),
          (L(2 * tot["ab"]), "a year at this rate", "p")])
top = table(["Store", "Lines", "Purchases", "Over 3 months", "Value", "No sale before", "Value", "% of purchases", "Still on shelf"], sb,
            [44, 44, 56, 50, 54, 54, 54, 56, LW - 412], right=tuple(range(1, 9)), bold_last=True)
fi = ABI[ABI.still_v > 0].sort_values("still_v", ascending=False)
rows = [[r.st, short(r.name, 26), "NP" if r.grp != "Pharma" else "Ph", d8(r.last_d), short(r.sname, 15), num(r.bills), num(r.units),
         f"{r.cover:.1f}" if r.cover == r.cover else "no sale", num(r.sold), num(max(r.stock, 0)), rs(r.still_v)] for r in fi.itertuples()]
found = [f"{s}: " + "; ".join(f"{short(r.sname, 26)} {rs(r.over)}" for r in sup[sup.st == s].head(2).itertuples()) + "." for s in STORES]
found += [f"Non-pharma is {pctf(fa[fa.grp == 'Non-pharma'].over_v.sum(), fa.over_v.sum())} of the over-buying (non-pharma is {pp(np_share)} of stock): "
          "bulk lots of diapers, sanitary, soaps and snacks."]
improve = ["Order screen shows stock in hand, 90-day sale and months of cover after the order; above 2 months turns red.",
           "Bulk / scheme lots only when the lot sells in 45 days, and NMW buys them for all stores (not one store).",
           "Supplier reps' 'take 10 boxes' offers go to the PM, not the counter.",
           "Monthly list of these lines per store and supplier (Excel); repeat lines are stopped."]
std_page("buying", t, sub, k, ["Store", "Product", "Type", "Last bill", "Main supplier", "Bills", "Units in", "Months after", "Sold since", "Stock now",
                               "Still on shelf"], rows, [30, 106, 26, 40, 76, 28, 36, 38, 38, 34, LW - 452], tuple(range(5, 11)), found, improve,
         "Rows: items, not bills, biggest first (every line in the Excel). Months after = the highest cover right after one of the item's bills. "
         "Top suppliers by value above 2 months of sale.", top=top)


# ============================================================== 5 marked: bought again with stock on the shelf
srow = []
for s_ in STORES + ["5 stores"]:
    o = tot if s_ == "5 stores" else ov[s_]
    d_ = SI if s_ == "5 stores" else SI[SI.st == s_]
    srow.append([s_, num(o["si_n"]), num(o["si_b"]), L(o["si_v"]), L(o["si_stock"]), f"{d_.cov_b.median():.0f}" if len(d_) else "–",
                 f"{d_.cov_now.median():.0f}" if d_.cov_now.notna().any() else "–"])
top = table(["Store", "Items marked", "Bills", "Bought 180 d", "Stock now", "Months of stock before a bill", "Months of stock now"], srow,
            [44, 56, 44, 62, 62, 110, LW - 378], right=tuple(range(1, 7)), bold_last=True)
eg = SI.sort_values("bought", ascending=False)
eg = pd.concat([eg[eg.st == s_].head(3) for s_ in STORES] + [eg]).drop_duplicates(["st", "pc"])
mo = lambda v: "no sale" if v != v or v == np.inf else f"{v:.0f}"
rows = [[r.st, short(r.name, 24), num(r.bills), num(r.units), num(r.sap), f"{r.s6:.1f}", mo(r.cov_b), num(r.stock), mo(r.cov_now),
         P(f"{esc(short(r.sname, 18))}<br/><font color='#5E6B63'>{d8(r.last_d)}</font>", CELL), rs(r.bought)] for r in eg.itertuples()]
hs = max(STORES, key=lambda x: ov[x]["si_n"])
_e = SI.sort_values(["bills", "bought"], ascending=False).iloc[0] if len(SI) else None       # the most repeated case, as the example
SI_EG = (f"e.g. {_e.st} {short(_e['name'], 24)}: {num(_e.sap)} on the shelf, sells {_e.s6:.1f} a month, bought {int(_e.bills)} times in 180 days"
         if _e is not None else "")
t = "Bought again with stock on the shelf (marked items)"
sub = ("Marked = 2+ supplier bills in 180 days where the stock before the bill already covered 3+ months of the item's sale (average month of the "
       "6 months before), and today's stock still covers 2+ months. The money was not needed: the item would not have run out. "
       f"Most repeated: {SI_EG[5:] if SI_EG else '–'}.")
k = kpis([(num(tot["si_n"]), "items marked, 5 stores", "r"), (L(tot["si_v"]), f"bought on {num(tot['si_b'])} bills in 180 days", "r"),
          (L(tot["si_stock"]), "their stock today", "c"), (f"{hs} {num(ov[hs]['si_n'])}", "store with the most marked items", "r"),
          (f"{SI.cov_b.median():.0f} months", "median stock in hand at each of these bills", "c")])
found = [f"{num(tot['si_n'])} items were bought again 2+ times while the shelf held 3+ months of their sale: {L(tot['si_v'])} in 180 days.",
         f"{hs} has the most ({num(ov[hs]['si_n'])} items, {L(ov[hs]['si_v'])}); " + ", ".join(f"{s_} {num(ov[s_]['si_n'])}" for s_ in STORES if s_ != hs) + ".",
         f"Most are small lines (median {rs(SI.bought.median()) if len(SI) else '–'} an item) re-ordered out of habit, not from the order list.",
         f"Non-pharma: {num(int((SI.grp != 'Pharma').sum()))} of the marked items, {L(SI[SI.grp != 'Pharma'].bought.sum())}."]
improve = ["Order screen: these items carry a 'stock in hand' mark; a bill line with 3+ months of stock needs the PM's OK.",
           "Purchase only from the order list: a supplier rep's 'take 5 more' is not an order.",
           "Marked items get a rule-book maximum (2 months of sale) so the auto order never adds to them.",
           "Monthly: the marked list per store and per GRN operator / buyer, repeat items stopped."]
std_page("stockinhand", t, sub, k, ["Store", "Product", "Bills", "Units", "Stock before", "Sale / month", "Months before", "Stock now", "Months now",
                                    "Last bill", "Bought"], rows, [28, 92, 24, 34, 38, 36, 38, 36, 36, 88, LW - 450], (2, 3, 4, 5, 6, 7, 8, 10),
         found, improve, "Rows: 3 per store first, then the biggest; every marked item and bill is in the Excel ('Marked stock in hand').", top=top)

# ============================================================== 6-10 one page per store: problem stock by source
def store_page(s):
    a_, x_, e_ = ag[ag.st == s], xs[xs.st == s], ex[ex.st == s]
    rows_ = []
    for gname in ("Pharma", "Non-pharma"):
        for lab, df, col in (("Non-moving", a_, "nm_v"), ("Excess", x_, "excess_value"), ("Dead / expiry", e_, "risk")):
            d_ = df[df.grp == gname]
            rows_.append([gname, lab, num(len(d_)), L(d_[col].sum())] + [L(d_[d_.source == sx][col].sum()) for sx in SRC])
    for lab, df, col in (("Non-moving", a_, "nm_v"), ("Excess", x_, "excess_value"), ("Dead / expiry", e_, "risk")):
        rows_.append(["All", lab, num(len(df)), L(df[col].sum())] + [L(df[df.source == sx][col].sum()) for sx in SRC])
    top_ = table(["Type", "Problem", "Items", "Value", "Bought too much", "Bought normally", "Older stock"], rows_, [64, 70, 46, 64, 82, 82, LW - 408],
                 right=(2, 3, 4, 5, 6), extra=[("FONTNAME", (0, 7), (-1, 9), "UIB"), ("LINEABOVE", (0, 7), (-1, 7), 0.8, GREEN)])
    cols_ = ["pc", "name", "grp", "problem", "source", "b_d", "b_sname", "b_units", "b_cover"]
    a2 = a_.assign(name=a_.n2)
    items = pd.concat([a2.assign(problem=a2.band_s)[cols_], x_.assign(problem="Excess")[cols_], e_.assign(problem="Dead / expiry " + e_.exp_min.map(d8))[cols_]])
    items = items[items.source == SRC[0]].groupby("pc").agg(name=("name", "first"), grp=("grp", "first"), problem=("problem", lambda x: ", ".join(dict.fromkeys(x))),
                                                            b_d=("b_d", "first"), b_sname=("b_sname", "first"), b_units=("b_units", "first"),
                                                            b_cover=("b_cover", "first")).reset_index()
    items = items.merge(PB[PB.st == s][["pc", "prob_v"]], on="pc").rename(columns={"prob_v": "val"}).sort_values("val", ascending=False)
    rws = [[short(r.name, 24), "NP" if r.grp != "Pharma" else "Ph", short(r.problem, 24), rs(r.val), d8(r.b_d), short(r.b_sname, 15), num(r.b_units),
            f"{r.b_cover:.1f}" if r.b_cover == r.b_cover else "no sale"] for r in items.itertuples()]
    o = ov[s]
    npv = a_[a_.grp != "Pharma"].nm_v.sum() + x_[x_.grp != "Pharma"].excess_value.sum()
    t_ = f"{s} ({NAMES.get(s, s)}): non-moving, dead / expiry and excess stock, and where it came from"
    sub_ = ("Each problem item today, split by how it was bought: a purchase in the last 12 months that took the stock above 3 months of sale "
            "(bought too much), normal purchases only, or no purchase in 12 months (older stock). Rows: bought-too-much items, biggest first "
            "(Ph = pharma, NP = non-pharma; cover = months of stock right after that bill).")
    k_ = kpis([(L(o["prob"]), f"problem stock ({pctf(o['prob'], o['stock'])} of {L(o['stock'])})", "r"), (L(o["nm"]), "non-moving (no sale 91+ days, 120+ days of life)", "r"),
               (L(o["ex"]), "excess above 30 days (items that sell)", "c"), (L(o["er"]), "dead / expiry: expired or under 120 days", "r"),
               (L(o["src"]), "of it bought too much in 12 months", "p")])
    rank = sorted(STORES, key=lambda x: -prS[x]).index(s) + 1
    f_ = [f"{L(o['prob'])} of {s}'s {L(o['stock'])} stock is non-moving, dead / expiry or excess ({pctf(o['prob'], o['stock'])}; "
          f"{['highest', '2nd highest', '3rd highest', '4th highest', 'lowest'][rank - 1]} of the 5 stores, group {pctf(tot['prob'], tot['stock'])}); {L(o['src'])} of it comes from purchases of the last 12 months far above the sale.",
          f"Non-pharma holds {L(npv)} of the non-moving + excess; pharma {L(o['nm'] + o['ex'] - npv)}.",
          f"{L(o['old'])} of the non-moving stock was not bought in 12 months: old stock that needs a return / transfer decision, not more orders.",
          f"{num(o['nil'])} selling items at zero today; {o['refill']:.1f} days to refill; over-buying {pctf(o['ab'], o['pur'])} of 180-day purchases."]
    if len(items):
        f_.append(f"Biggest: {short(items.iloc[0]['name'], 26)} ({items.iloc[0].problem}, {rs(items.iloc[0].val)}), bought {d8(items.iloc[0].b_d)} from "
                  f"{short(items.iloc[0].b_sname, 22)}.")
    i_ = ["Return / exchange the older non-moving stock with its supplier this month; transfer what sells at another branch.",
          "Items on this list are blocked in the order until the stock is below 30 days of sale.",
          "Dead / expiry (under 120 days): move to the branch that sells it, else return before the supplier's cut-off.",
          f"Target for {s}: non-moving + excess under 15% of stock in 3 months (today {pctf(o['nm'] + o['ex'], o['stock'])})."]
    std_page(f"store_{s}", t_, sub_, k_, ["Product", "Type", "Problem", "Value", "Bought", "From", "Units", "Cover"], rws,
             [112, 24, 104, 46, 40, 80, 30, LW - 436], (3, 6, 7), f_, i_,
             "Problem value counts each item once: its non-moving + dead / expiry value, or its excess if bigger.", top=top_)


for s in STORES:
    store_page(s)

# ============================================================== 11 nil stock, every store
nr = []
for s in STORES:
    n_ = nil[nil.st == s]
    nr.append([s, num(len(n_)), num(int(n_.regular.sum())), num(int((n_.grp != "Pharma").sum())),
               num(nps.store_days.get(s, 0)), f"{nps.refill.get(s, np.nan):.1f}", rs(nps.lost.get(s, 0)), L(ov[s]["ex"])])
nr.append(["5 stores", num(len(nil)), num(int(nil.regular.sum())), num(int((nil.grp != "Pharma").sum())), num(nps.store_days.sum()),
           f"{C['summary']['refill']:.1f}", rs(nps.lost.sum()), L(tot["ex"])])
fn = nil.sort_values(["regular", "b90"], ascending=False)
rows = [[r.st, short(r.name, 28), "NP" if r.grp != "Pharma" else "Ph", num(r.b90), num(r.nil_days) if r.nil_days == r.nil_days else "–", d8(r.last_sold),
         P(short(r.where, 44), CELL)] for r in fn.itertuples()]
most = max(STORES, key=lambda s: ov[s]["nil"])
can = int(((nil.source == engine.MOVE) | (nil.source == engine.WAREHOUSE)).sum())
t = "Nil stock, every store: selling items at zero while other stock sits"
sub = ("Selling items (3+ bills in 90 days, sold in the last 30) at zero today, regular sellers first, and the nil days of 90 days. "
       "Last column of the table: the same store's excess - money that could have bought the missing items.")
k = kpis([(num(tot["nil"]), "selling items at zero today (5 stores)", "r"), (f"{C['summary']['refill']:.1f} d", "days to refill (group)", "c"),
          (f"{ov[slow]['refill']:.1f} d", f"{slow}: slowest refill", "r"), (num(can), "can be filled today from a branch / NMW", "g"),
          (L(tot["lost"]), "sale lost at zero in 90 days", "r")])
top = table(["Store", "At zero today", "Regular sellers", "Non-pharma", "Store-days at zero", "Refill days", "Sale lost 90d", "Excess at the store"], nr,
            [50, 56, 58, 52, 66, 50, 66, LW - 398], right=tuple(range(1, 8)), bold_last=True)
found = [f"{num(tot['nil'])} selling items are at zero while the stores hold {L(tot['ex'])} of excess: the money is in the wrong items.",
         f"Most at zero: {most} ({num(ov[most]['nil'])}); slowest refill: {slow} ({ov[slow]['refill']:.1f} days, group {C['summary']['refill']:.1f}).",
         f"{num(can)} of these can be filled today from a branch or NMW.",
         f"Sale lost at zero in 90 days: " + ", ".join(f"{s} {rs(ov[s]['lost'])}" for s in STORES) + "."]
improve = ["10 am and 4 pm nil list per store; branch / NMW first, order the same day.",
           "Minimum stock for regular sellers = 'keep at least' (sale per day x 1.5 x refill days).",
           "Order money follows the sale: cut the over-buying lines (page 4), keep the regular sellers in stock.",
           f"{slow}: second supplier for items that take 3+ days to come."]
std_page("nil", t, sub, k, ["Store", "Product", "Type", "Bills 90d", "Days at 0", "Last sold", "Stock elsewhere in the group"], rows,
         [32, 130, 28, 38, 38, 42, LW - 308], (3, 4), found, improve, "Rows: regular sellers first, then by bills; every item in the Excel.", top=top)

# ============================================================== 12 plan
st_ = lambda k_, b="stock": f"{top_of(share(k_, b))} {pp(share(k_, b)[top_of(share(k_, b))])}"
plan = [["Buying", f"{L(tot['ab'])} bought above 2 months of sale in 180 days ({pctf(tot['ab'], tot['pur'])}); most {st_('ab', 'pur')} of its purchases",
         "Order = 30 days of sale minus stock; above 60 days needs the PM's OK; bulk lots via NMW", "PM", "Bought too much under 3% of purchases"],
        ["Non-moving", f"{L(tot['nm'])} ({pctf(tot['nm'], tot['stock'])}) with 120+ days of life; highest {st_('nm')} of stock",
         "Monday transfer to the selling branch; block re-order", "Store mgr", "Halve in 3 months"],
        ["Excess", f"{L(tot['ex'])} ({pctf(tot['ex'], tot['stock'])}) on items that sell; highest {st_('ex')}", "No order of items above 30 days; NMW takes back lots that do not sell",
         "PM + NMW", "Under 10% of stock"],
        ["Dead / expiry", f"{L(tot['er'])} expired, or under 120 days and will not sell in time; most {top_of(erS)} {L(ov[top_of(erS)]['er'])}",
         "Return before the supplier's cut-off; expired booked as ER monthly; write-off list", "Store mgr", "ER under 0.5% of sale"],
        ["Non-pharma", f"{pctf(fa[fa.grp == 'Non-pharma'].over_v.sum(), fa.over_v.sum())} of the over-buying ({pp(np_share)} of stock); non-pharma excess "
                       f"{L(xs[xs.grp != 'Pharma'].excess_value.sum())}",
         "Non-pharma bought by NMW only; stores order from NMW weekly to a 30-day cover", "NMW buyer", "30 days of cover"],
        ["Stock sent in", f"{L(fa[fa.own].over_v.sum())} of the over-buying came as transfers from a sister store or NMW",
         "Transfers only against the store's own order or nil list, never to clear another store", "NMW + store mgr", "No transfer above 30 days of sale"],
        ["Older stock", f"{L(tot['old'])} non-moving not bought in 12 months; most {top_of({s: ov[s]['old'] for s in STORES})}",
         "Return / exchange with the supplier or transfer this month; write-off decision by the MD", "Store mgr + MD", "Cleared in 2 months"],
        ["Stock in hand", f"{num(tot['si_n'])} items bought again 2+ times with 3+ months on the shelf: {L(tot['si_v'])} in 180 days; most {hs}",
         "Marked items: no bill line above 3 months of stock without the PM's OK", "PM", "Marked items halved in 3 months"],
        ["Nil stock", f"{num(tot['nil'])} selling items at zero; slowest refill {slow} {ov[slow]['refill']:.1f} days",
         "Nil list twice a day; branch / NMW first; minimum = keep at least", "Store mgr + PM", "Under 50 per store"]]
t = "All stores: what to do, who and the target"
sub = "One line per topic for the five stores. Review every Monday with the store managers and the purchase manager; the MD sees the numbers on the 1st."
k = kpis([(L(tot["nm"] + tot["ex"]), "non-moving + excess today (5 stores)", "r"), (L(tot["nm"] / 2), "cash freed by halving non-moving", "g"),
          (L(sum(max(ov[s]["ex"] - 0.1 * ov[s]["stock"], 0) for s in STORES)), "cash freed at 10% excess", "g"),
          (L(tot["ab"] * 2), "over-buying stopped per year", "p"), (L(tot["lost"] * 4), "sale kept per year with no nil", "c")])
BIG = S(size=9.6, lead=12.9); BIGB = S(font="UIB", size=9.6, lead=12.9)
tb = table(["Topic", "Issue today", "What to do", "Who", "Target"], [[P(a_, BIGB), P(esc(b_), BIG), P(esc(c_), BIG), P(d_, BIG), P(e_, BIG)] for a_, b_, c_, d_, e_ in plan],
           [86, 234, 272, 90, W - 682], extra=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 5), ("BOTTOMPADDING", (0, 1), (-1, -1), 5)])
ctrl = [["Daily 10 am, 4 pm", "Nil list (regular sellers first) with branch / NMW stock; transfers before purchase.", "Store manager"],
        ["Daily (order time)", "Months of cover after the order on every line; red above 2 months; PM approves.", "Purchase manager"],
        ["Monday", "Bought-too-much lines of the week, non-moving transfer list, excess list per store.", "Store mgr + PM"],
        ["1st of the month", "120-day expiry list, ER booked, non-moving + excess % of stock against target, store by store.", "MD + store mgr"]]
tw = table(["When", "Control", "Who"], [[P(a_, BIGB), P(b_, BIG), P(c_, BIG)] for a_, b_, c_ in ctrl], [110, W - 290, 180])
doc.page(t, sub, [k, Spacer(1, 8), tb, Spacer(1, 10), P("Daily and weekly controls", H3), tw], key="plan")
doc.build()

# ------------------------------------------------------------------ Excel
summary_df = pd.DataFrame([dict(Store=s, Stock=ov[s]["stock"], **{"No sale 91+ days": ov[s]["idle"], "Non-moving": ov[s]["nm"], "Dead / expiry": ov[s]["er"],
                                                                  "Seasonal / occasional": ov[s]["so"], "Can transfer": ov[s]["can"], "Excess": ov[s]["ex"],
                                                                  "Problem stock": ov[s]["prob"], "Purchases 180d": ov[s]["pur"],
                                                                  "Bought too much 180d": ov[s]["ab"], "Still on shelf": ov[s]["still"],
                                                                  "Older non-moving": ov[s]["old"], "Nil today": ov[s]["nil"],
                                                                  "Sale lost at zero 90d": ov[s]["lost"]}) for s in STORES])
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter


def pick(df, cols):
    df = df.copy()
    for c in cols:
        if c not in df:
            df[c] = None
    return df[list(cols)].rename(columns=cols)


lc = {"st": "Store", "kind": "Check", "d": "GRN date", "ser": "Series", "grn": "GRN", "sname": "Supplier", "pc": "Code", "name": "Product", "grp": "Type",
      "qty": "Qty", "free": "Free", "su": "Units per pack", "units": "Units in", "sap": "Stock before", "s3": "Sale / month before", "cover": "Months after",
      "v": "Bill value", "over_v": "Value above 2 months", "sold_since": "Sold since", "stock": "Stock now", "still_v": "Still on shelf"}
pc_ = {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "source": "Source", "b_d": "Bought too much on", "b_sname": "From",
       "b_units": "Units in", "b_cover": "Months after", "ab_lines": "Bought-too-much bills 12m", "lines12": "Bills 12m", "last_in": "Last received"}
sheets = [("Store summary", summary_df, "Every store: stock, problem stock, buying and nil (values in rupees)."),
          ("Marked stock in hand", pick(SI.sort_values(["st", "bought"], ascending=[True, False]),
                                         {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "mark": "Mark", "bills": "Bills 180d", "units": "Units bought",
                                          "bought": "Bought value", "sap": "Stock before last bill", "s6": "Sale / month before", "cov_b": "Months of stock before",
                                          "stock": "Stock now", "cov_now": "Months of stock now", "value": "Stock value now", "sname": "Last supplier",
                                          "last_d": "Last bill"}), "Items bought 2+ times in 180 days with 3+ months of stock already on the shelf."),
          ("Stock in hand bills", pick(SL.sort_values(["st", "pc", "d"]), {"st": "Store", "d": "GRN date", "grn": "GRN", "sname": "Supplier", "pc": "Code",
                                                                           "qty": "Qty", "free": "Free", "units": "Units in", "sap": "Stock before",
                                                                           "s6": "Sale / month before", "cover_b": "Months of stock before", "v": "Bill value"}),
           "Every supplier bill line of 180 days bought with 3+ months of stock in hand."),
          ("Bought too much 180d", pick(AB.sort_values(["st", "over_v"], ascending=[True, False]), lc), "Lines of 180 days above 3 months of sale (or no sale before)."),
          ("Supplier lines", pick(sup, {"st": "Store", "sname": "Supplier", "lines": "Lines", "over": "Value above 2 months", "still": "Still on shelf"}),
           "Every store: bought-too-much value by supplier."),
          ("Non-moving + source", pick(ag.sort_values(["st", "nm_v"], ascending=[True, False]), {**pc_, "band_s": "Band", "nm_v": "Value", "last_sold": "Last sold",
                                                                                                  "sells_txt": "Sells at"}), "All stores."),
          ("Excess + source", pick(xs.sort_values(["st", "excess_value"], ascending=[True, False]), {**pc_, "stock": "Stock units", "su": "Units per pack",
                                                                                                    "q90": "Sold 90 days", "keep": "Need 30 days",
                                                                                                    "excess_units": "Excess units", "excess_value": "Excess value",
                                                                                                    "months_of_stock": "Months of stock", "paid_v": "Paid-up excess",
                                                                                                    "int_m": "Interest a month"}),
           f"Items that sold in 90 days, stock above 30 days of need. Paid-up = store's paid-up share {PAID_M}; interest {RATE:.0f}% a year."),
          ("Idle stock classes", pick(A[A.idle].sort_values(["st", "v_idle"], ascending=[True, False]),
                                       {"st": "Store", "pc": "Code", "name": "Product", "cls": "Class", "why_so": "Seasonal / occasional because", "value": "Value",
                                        "v_nm": "Non-moving", "v_dx": "Dead / expiry", "v_so": "Seasonal / occasional", "last_sold": "Last sold",
                                        "exp_min": "Nearest expiry", "months12": "Months sold of 12", "q12": "Units sold 12m", "q_season": "Units sold last season",
                                        "stock": "Stock units", "sells_txt": "Sells at"}), "Every item with no sale 91+ days, split by batch expiry."),
          ("Dead-expiry + source", pick(ex.sort_values(["st", "risk"], ascending=[True, False]), {**pc_, "exp_min": "Nearest expiry", "exp_val": "Expired value",
                                                                                            "exp4_val": "Will not sell in 120 days", "risk": "Dead / expiry"}),
           "Expired batches + the part of batches expiring within 120 days that will not sell in time, every store."),
          ("Nil stock", pick(fn, {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "b90": "Bills 90d", "q90": "Qty 90d", "nil_days": "Days at zero",
                                    "last_sold": "Last sold", "where": "Stock elsewhere", "source": "Best source"}), "Selling items at zero today, every store.")]
NOSUM = {"Code", "GRN", "Units per pack", "Sale / month before", "Months after", "Months of stock before", "Months of stock now", "Stock before last bill", "Months of stock", "Need 30 days", "Days at zero"}
HEAD = PatternFill("solid", fgColor="1E5B45")
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in sheets:
        df = df.reset_index(drop=True)
        df = df.replace([np.inf, -np.inf], np.nan)
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]) and c not in NOSUM]
        if num_cols and len(df):
            tot_ = {c: df[c].sum() for c in num_cols}
            tot_[df.columns[0]] = "Total"
            df = pd.concat([df, pd.DataFrame([tot_])], ignore_index=True)
        df.to_excel(w, sheet_name=name[:31], index=False, startrow=1)
        ws = w.book[name[:31]]
        ws["A1"] = note_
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
            width = max([len(str(col))] + [len(str(v_)) for v_ in df[col].head(200)])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 44)
            if pd.api.types.is_float_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "#,##0.00" if col in NOSUM else "#,##0"
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "dd-mm-yyyy"
FIGS = {k_: float(v_) for k_, v_ in tot.items()}
FIGS.update(si_eg=SI_EG, ab_top=top_of(abS), ab_top_pct=abS[top_of(abS)] * 100, slow=slow, slow_refill=ov[slow]["refill"], refill=C["summary"]["refill"],
            si_hi=hs, si_cov=float(SI.cov_b.median()), xw=XW, rate=RATE, ex_pct=tot["ex"] / tot["stock"] * 100, ex_top=top_of(exS), prob_pct=tot["prob"] / tot["stock"] * 100, worst=top_of(prS), worst_pct=prS[top_of(prS)] * 100, nm_top=top_of(nmS), er_top=top_of(erS))
json.dump(FIGS, open(os.path.join(_env.WORK, "allstores_figs.json"), "w"), indent=1)
# frames for the store focus report (pm_focus.py)
pickle.dump({"ov": ov, "tot": tot, "SI": SI, "SL": SL, "A": A[A.idle | (A.v_exp_sell > 0)], "xs": xs, "nil": nil, "nps": nps, "ABI": ABI, "AB": AB,
             "EE": EE, "NN": NN, "PAID": PAID}, open(os.path.join(_env.WORK, "allstores_frames.pkl"), "wb"))
print(OUT_XLSX)
