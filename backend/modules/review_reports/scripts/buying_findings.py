"""Nathan Medicals - buying findings (owner 20-12): (1) direct buys not aware of the store's own order (bought without an order line, or from
another supplier than the one ordered, or twice), mainly NMA; (2) slow movers bought in bulk; (3) offer lots that take 90+ days to sell, mainly NMS.
usage: python buying_findings.py DATA.pkl FOCUS.pkl FIND.pkl OUT.pdf OUT.xlsx"""
import os, sys, pickle
import numpy as np, pandas as pd
import kit
from kit import *

import _env  # noqa: E402
from modules.tenant_analysis.engine import supplier_key

D, F, FD = (pickle.load(open(a, "rb")) for a in sys.argv[1:4])
OUT_PDF, OUT_XLSX = sys.argv[4:6]
kit.FOOT = "Nathan Medicals · Buying findings: direct buys, slow movers in bulk, offer lots · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "buying_pages.json")
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"
ASOF = pd.Timestamp(D["asof"])
STORES = ["NMA", "NMC", "NMG", "NMS", "NMV"]
OWN = r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)"
LW = 492
RW = W - LW - 10

p = D["ctx"]["p"][["st", "pc", "name", "ptype", "stock", "value"]].copy()
p["grp"] = np.where(p.ptype == 0, "Non-pharma", "Pharma")
pl, ms = F["pl"].copy(), F["ms"].copy()
for c in ("qty", "free", "su", "v", "mrp", "sap"):
    pl[c] = pd.to_numeric(pl[c], errors="coerce").fillna(0)
ms["sq"] = pd.to_numeric(ms.sq, errors="coerce").fillna(0)
pl = pl[pl.st.isin(STORES)].copy()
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
pl["s3"] = np.where(ok, cs[r_, m_] - cs[r_, np.maximum(m_ - 3, 0)], 0) / 3          # sale a month, 3 months before the bill month
pl["sold_since"] = np.where(ok, cs[r_, -1] - cs[r_, m_], 0)
pl["cover"] = np.where(pl.s3 > 0, (pl.sap.clip(lower=0) + pl.units) / pl.s3.replace(0, np.nan), np.nan)
pl["before_cover"] = np.where(pl.s3 > 0, pl.sap.clip(lower=0) / pl.s3.replace(0, np.nan), np.nan)
pl["unit_cost"] = pl.v / pl.units.replace(0, np.nan)
pl["over_units"] = np.minimum(pl.units, (pl.sap.clip(lower=0) + pl.units - 2 * pl.s3).clip(lower=0))
pl["over_v"] = (pl.over_units * pl.unit_cost).fillna(0)
pl["unsold"] = (pl.sap.clip(lower=0) + pl.units - pl.sold_since).clip(lower=0)
pl = pl.merge(p, on=["st", "pc"], how="left")
pl["own"] = (pl.ser == "TI") | pl.sname.fillna("").str.upper().str.contains(OWN, regex=True)
pl["sk"] = pl.sname.fillna("").map(supplier_key)

# ============================================================== (1) bills against the store's own order
od = FD["ord"].copy()
od["d"] = pd.to_datetime(od.d); od["pc"] = od.pc.astype("int64")
od["ok_"] = od.osname.fillna("").map(supplier_key)
D0 = od.d.min() + pd.Timedelta(days=7)
G = pl[(pl.ser == "IV") & (pl.d >= D0) & (pl.d <= ASOF) & ~pl.own].copy()
G["pc"] = G.pc.astype("int64")
G["gid"] = np.arange(len(G))
mm = G[["gid", "st", "pc", "d", "sk"]].merge(od[["st", "pc", "d", "ok_"]].rename(columns={"d": "od"}), on=["st", "pc"], how="left")
mm = mm[(mm.od <= mm.d) & (mm.od >= mm.d - pd.Timedelta(days=7))]
ordered = set(mm.gid)
same_sup = set(mm[mm.ok_ == mm.sk].gid)
no_sup = set(mm[mm.ok_ == ""].gid) - same_sup
G["how"] = np.select([G.gid.isin(same_sup), G.gid.isin(no_sup), G.gid.isin(ordered)],
                     ["Ordered, from the supplier ordered", "Ordered, no supplier on the order", "Ordered, bought from another supplier"], "Not on any order (direct)")
# twice: the same item received again from another supplier within 7 days at the same store
G = G.sort_values(["st", "pc", "d"])
prev_d = G.groupby(["st", "pc"]).d.shift(1); prev_k = G.groupby(["st", "pc"]).sk.shift(1)
G["twice"] = (G.d - prev_d).dt.days.le(7) & (prev_k != G.sk)
G["need"] = G.before_cover.lt(1) | G.before_cover.isna()          # stock before the bill was under a month of sale
HOW = ["Ordered, from the supplier ordered", "Ordered, no supplier on the order", "Ordered, bought from another supplier", "Not on any order (direct)"]

# ============================================================== (2) slow movers bought in bulk (180 days)
P180 = pl[(pl.d > ASOF - pd.Timedelta(days=180)) & (pl.ser.isin(["IV", "TI"]))]
SL = P180[(P180.s3 > 0) & (P180.s3 <= 3) & (P180.cover > 3) & (P180.sold_since < P180.sap.clip(lower=0) + P180.units)].copy()

# ============================================================== (3) offer lots (free goods) and how long they take to sell (12 months)
OF = pl[(pl.free > 0) & (pl.ser == "IV") & (pl.d > ASOF - pd.Timedelta(days=365))].copy()
OF["paid_cost"] = OF.v / (OF.qty * OF.su).replace(0, np.nan)
OF["free_v"] = (OF.free * OF.su * OF.paid_cost).fillna(0)
OF["free_pct"] = OF.free / OF.qty.replace(0, np.nan) * 100
OF["slow"] = OF.cover.ge(3) | OF.s3.le(0)
OF["hold"] = OF.v * 0.01 * (OF.cover.fillna(12).clip(upper=12) - 1).clip(lower=0)      # 1% a month to hold the lot beyond its first month
OF["net"] = OF.free_v - OF.hold

doc = Doc(OUT_PDF)
doc.doc.title = "Nathan Medicals - buying findings"


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve, foot=None):
    items = [box("What we found", found, RW, "r"), box("How to improve", improve, RW, "g")]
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


# ---------------------------------------------------------------- page 1: direct buys
rows = []
for s in STORES + ["Total"]:
    g_ = G if s == "Total" else G[G.st == s]
    rows.append([("5 stores" if s == "Total" else s), f"{len(g_):,}", L(g_.v.sum())] + [pctf(g_[g_.how == h].v.sum(), g_.v.sum()) for h in HOW]
                + [f"{int(g_.twice.sum()):,}", L(g_[g_.twice].v.sum()), L(g_[(g_.how == HOW[3]) & ~g_.need].v.sum())])
top = table(["Store", "Bills lines", "Value", "From supplier ordered", "Ordered, no supplier", "Other supplier", "Not ordered (direct)", "Twice in 7 days",
             "Value twice", "Direct, stock was enough"], rows, [36, 42, 46, 48, 46, 46, 46, 44, 44, LW - 398], right=tuple(range(1, 10)), bold_last=True)
nd = G[(G.st == "NMA") & G.how.isin(HOW[2:]) & ~G.need].sort_values("v", ascending=False)
rws = [[short(r.name, 24), d8(r.d), short(r.sname, 16), "Other supplier" if r.how == HOW[2] else "Not ordered", num(r.units),
        f"{r.before_cover:.1f}" if r.before_cover == r.before_cover else "no sale", rs(r.v)] for r in nd.itertuples()]
a = G[G.st == "NMA"]
t = "Direct buying: not aware of the store's own order (NMA and every store)"
sub = (f"Supplier bills {D0:%d-%m-%Y} to {ASOF:%d-%m-%Y} (order history starts 23-10) against the store's order lines of the 7 days before the bill. "
       "Not ordered = no order line for the item; other supplier = ordered to one supplier, bought from another; twice = received again from another supplier "
       "within 7 days. Rows: NMA direct / other-supplier buys made while the stock before the bill already covered a month of sale.")
k = kpis([(pctf(a[a.how == HOW[3]].v.sum(), a.v.sum()), f"of NMA's purchases not on any order ({L(a[a.how == HOW[3]].v.sum())})", "r"),
          (pctf(a[a.how == HOW[2]].v.sum(), a.v.sum()), "NMA bought from another supplier than ordered", "c"),
          (f"{int(a.twice.sum()):,}", f"NMA items received twice in 7 days ({L(a[a.twice].v.sum())})", "r"),
          (L(nd.v.sum()), "NMA direct buys while stock covered a month", "r"),
          (pctf(G[G.how == HOW[3]].v.sum(), G.v.sum()), "5 stores: not on any order", "p")])
worst = max(STORES, key=lambda s: G[(G.st == s) & (G.how == HOW[3])].v.sum() / max(G[G.st == s].v.sum(), 1))
found = [f"NMA: {pctf(a[a.how == HOW[3]].v.sum(), a.v.sum())} of supplier purchases had no order line; {pctf(a[a.how == HOW[2]].v.sum(), a.v.sum())} "
         "went to a different supplier than the one on the order.",
         f"{L(nd.v.sum())} of NMA's direct / other-supplier buying came while the stock before the bill already covered a month of sale.",
         f"{int(a.twice.sum()):,} NMA items were received twice from different suppliers within 7 days: the order and a direct buy.",
         f"Highest share not on any order: {worst} ({pctf(G[(G.st == worst) & (G.how == HOW[3])].v.sum(), G[G.st == worst].v.sum())})."]
improve = ["Every purchase from the order screen: a direct bill must pick the open order line (or give a reason).",
           "Before a direct buy the counter sees the store's open order for the item (supplier, qty, date).",
           "Supplier reps' walk-in sales go to the PM; no counter purchase of items with stock for a month.",
           "Weekly list per store: direct / other-supplier / twice lines (Excel of this report)."]
std_page("direct", t, sub, k, ["Product", "Bill", "Supplier", "How", "Units", "Months before", "Value"], rws,
         [126, 40, 92, 70, 40, 52, LW - 420], (4, 5, 6), found, improve, top=top)

# ---------------------------------------------------------------- page 2: slow movers in bulk
rows = []
for s in STORES + ["Total"]:
    g_ = SL if s == "Total" else SL[SL.st == s]
    pv = P180 if s == "Total" else P180[P180.st == s]
    rows.append([("5 stores" if s == "Total" else s), f"{len(g_):,}", L(g_.v.sum()), L(g_.over_v.sum()), pctf(g_.over_v.sum(), pv.v.sum()),
                 f"{g_.cover.median():.1f}" if len(g_) else "–", L((g_[g_.grp != "Pharma"].over_v.sum()))])
top = table(["Store", "Lines", "Bill value", "Above 2 months", "% of purchases", "Median months", "Non-pharma"], rows, [44, 50, 64, 70, 66, 64, LW - 358],
            right=(1, 2, 3, 4, 5, 6), bold_last=True)
ex_ = SL.sort_values("over_v", ascending=False)
rws = [[r.st, short(r.name, 26), d8(r.d), short(r.sname, 16), f"{r.s3:.1f}", num(r.units), f"{r.cover:.0f}", rs(r.over_v)] for r in ex_.itertuples()]
t = "Slow movers bought in bulk (180 days)"
sub = ("Purchase lines of items that sold 3 units a month or less in the 3 months before the bill, where the bill took the stock above 3 months of sale and "
       "it has not all sold since. Above 2 months = the value of the units above 2 months of sale. Sale / month in sale units.")
k = kpis([(L(SL.over_v.sum()), "above 2 months of sale, slow movers (5 stores)", "r"), (f"{len(SL):,}", "purchase lines", "c"),
          (L(SL[SL.st == "NMA"].over_v.sum()), "NMA", "r"), (f"{SL.cover.median():.0f}", "median months of stock after the bill", "c"),
          (pctf(SL[SL.grp != "Pharma"].over_v.sum(), SL.over_v.sum()), "non-pharma share", "p")])
b1 = SL.groupby("st").over_v.sum().sort_values(ascending=False)
found = [f"{L(SL.over_v.sum())} was bought above 2 months of sale on items that sell 3 or fewer a month; most at {b1.index[0]} ({L(b1.iloc[0])}).",
         f"Half of these bills left {SL.cover.median():.0f}+ months of stock: a box of 10 / 30 for an item that sells 1-2 a month.",
         "Biggest: " + "; ".join(f"{r.st} {short(r.name, 20)} {rs(r.over_v)}" for r in ex_.head(3).itertuples()) + "."]
improve = ["Slow movers (3 or fewer a month): order in loose / strip, never a full box; NMW supplies loose.",
           "Order screen warns when the qty is above 3 months of sale; slow movers need the PM's OK.",
           "Slow movers with stock at a branch: transfer instead of buying."]
std_page("slow", t, sub, k, ["Store", "Product", "Bill", "Supplier", "Sale / month", "Units", "Months", "Above 2 months"], rws,
         [32, 120, 40, 86, 44, 38, 38, LW - 398], (4, 5, 6, 7), found, improve, top=top)

# ---------------------------------------------------------------- page 3: offer lots
rows = []
for s in STORES + ["Total"]:
    g_ = OF if s == "Total" else OF[OF.st == s]
    sl = g_[g_.slow]
    rows.append([("5 stores" if s == "Total" else s), f"{len(g_):,}", L(g_.v.sum()), L(g_.free_v.sum()), f"{len(sl):,}", L(sl.v.sum()),
                 pctf(sl.v.sum(), g_.v.sum()), L(sl.free_v.sum()), L(sl.hold.sum()), L(sl.unsold.mul(sl.unit_cost).sum())])
top = table(["Store", "Offer lines", "Value", "Free goods", "Lines 90+ days", "Value 90+ d", "% of offer value", "Free on them", "Holding cost", "Still unsold"],
            rows, [36, 44, 46, 46, 46, 50, 50, 48, 50, LW - 416], right=tuple(range(1, 10)), bold_last=True)
ns_ = OF[(OF.st == "NMS") & OF.slow].sort_values("v", ascending=False)
rws = [[short(r.name, 24), d8(r.d), short(r.sname, 15), f"{r.qty:.0f}+{r.free:.0f}", f"{r.s3:.1f}", f"{r.cover:.0f}" if r.cover == r.cover else "no sale",
        rs(r.v), rs(r.free_v), rs(r.hold)] for r in ns_.itertuples()]
s_ = OF[OF.st == "NMS"]; sl_ = s_[s_.slow]
t = "Offer lots that take 90+ days to sell (every store; rows: NMS)"
sub = ("Supplier bills with free goods in 12 months. 90+ days = stock before + the lot covers 3+ months of the sale before the bill (or the item had no sale). "
       "Free goods at the paid unit cost. Holding cost = 1% of the lot a month beyond its first month (cost of money, up to 12 months); expiry risk comes on top. "
       "Rows: NMS lots, biggest first.")
k = kpis([(pctf(sl_.v.sum(), s_.v.sum()), f"of NMS offer buying takes 90+ days to sell ({L(sl_.v.sum())})", "r"),
          (L(sl_.free_v.sum()), "NMS free goods on those lots", "g"), (L(sl_.hold.sum()), "NMS holding cost on them", "r"),
          (f"{sl_.cover.median():.0f}" if len(sl_) else "–", "NMS median months to sell a slow lot", "c"),
          (pctf(OF[OF.slow].v.sum(), OF.v.sum()), "5 stores: offer value taking 90+ days", "p")])
found = [f"NMS bought {L(s_.v.sum())} on offers in 12 months; {pctf(sl_.v.sum(), s_.v.sum())} of it was lots that cover 3+ months of sale.",
         f"The free goods on the slow lots ({L(sl_.free_v.sum())}) against the cost of holding them ({L(sl_.hold.sum())}), before any expiry.",
         f"Lots like 10+1 or 20+2 on items that sell 2-3 a month: the free strip is earned, the rest sits for months.",
         f"Every store: {pctf(OF[OF.slow].v.sum(), OF.v.sum())} of offer buying takes 90+ days ({L(OF[OF.slow].v.sum())}); highest share "
         + ", ".join(f"{s} {pctf(OF[(OF.st == s) & OF.slow].v.sum(), OF[OF.st == s].v.sum())}" for s in sorted(STORES, key=lambda s: -OF[(OF.st == s) & OF.slow].v.sum() / max(OF[OF.st == s].v.sum(), 1))[:3])
         + f"; most value NMC {L(OF[(OF.st == 'NMC') & OF.slow].v.sum())}."]
improve = ["Take an offer only when the lot sells in 45 days at the store's sale (order screen shows the months).",
           "Big offer lots: NMW buys once for all stores and splits by sale.",
           "Offer value counted net of holding and expiry: free % must beat the months x 1%.",
           "Monthly NMS check: offer lots with more than 2 months left."]
std_page("offers", t, sub, k, ["Product", "Bill", "Supplier", "Qty + free", "Sale / mo", "Months", "Value", "Free", "Holding"], rws,
         [108, 40, 76, 44, 38, 38, 48, 46, LW - 438], (4, 5, 6, 7, 8), found, improve, top=top)
_a = G[G.st == "NMA"]; _s = OF[OF.st == "NMS"]
import pickle as _pk
_pk.dump({"G": G, "HOW": HOW, "SL": SL, "OF": OF}, open(os.path.join(_env.WORK, "buy_frames.pkl"), "wb"))
FIGS_OUT = dict(nma_noorder_pct=_a[_a.how == HOW[3]].v.sum() / max(_a.v.sum(), 1) * 100, nma_twice=int(_a.twice.sum()), slow_bulk=SL.over_v.sum(),
                offer_slow_pct=OF[OF.slow].v.sum() / max(OF.v.sum(), 1) * 100, offer_slow_v=OF[OF.slow].v.sum(),
                nms_offer_pct=_s[_s.slow].v.sum() / max(_s.v.sum(), 1) * 100, nms_offer_v=_s[_s.slow].v.sum())
import json as _json
_json.dump({k_: (float(v_) if isinstance(v_, (int, float, np.integer, np.floating)) else v_) for k_, v_ in FIGS_OUT.items()},
           open(os.path.join(_env.WORK, "buy_figs.json"), "w"), indent=1)
doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill

cg = {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "d": "Bill date", "grn": "GRN", "sname": "Supplier", "how": "Against the order",
      "twice": "Received twice in 7 days", "qty": "Qty", "free": "Free", "units": "Units in", "sap": "Stock before", "s3": "Sale / month before",
      "before_cover": "Months of stock before", "cover": "Months after", "v": "Value"}
cs_ = {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "d": "Bill date", "sname": "Supplier", "s3": "Sale / month before", "units": "Units in",
       "cover": "Months after", "sold_since": "Sold since", "v": "Value", "over_v": "Above 2 months"}
co = {"st": "Store", "pc": "Code", "name": "Product", "d": "Bill date", "sname": "Supplier", "qty": "Qty", "free": "Free", "free_pct": "Free %", "s3": "Sale / month before",
      "cover": "Months to sell", "slow": "90+ days", "v": "Value", "free_v": "Free goods value", "hold": "Holding cost", "net": "Free - holding"}
sheets = [("Bills vs order", G.sort_values(["st", "how", "v"], ascending=[True, True, False])[list(cg)].rename(columns=cg)),
          ("Slow movers in bulk", SL.sort_values(["st", "over_v"], ascending=[True, False])[list(cs_)].rename(columns=cs_)),
          ("Offer lots", OF.sort_values(["st", "slow", "v"], ascending=[True, False, False])[list(co)].rename(columns=co))]
NOSUM = {"Code", "Sale / month before", "Months of stock before", "Months after", "Months to sell", "Free %", "GRN"}
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df in sheets:
        df = df.replace([np.inf, -np.inf], np.nan).reset_index(drop=True)
        tot = {c: df[c].sum() for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]) and c not in NOSUM}
        tot["Store"] = "Total"
        df = pd.concat([df, pd.DataFrame([tot])], ignore_index=True)
        df.to_excel(w, sheet_name=name, index=False)
        ws = w.book[name]
        for c in ws[1]:
            c.fill, c.font = PatternFill("solid", fgColor="1E5B45"), Font(bold=True, color="FFFFFF", size=9)
        for c in ws[ws.max_row]:
            c.font = Font(bold=True, size=9)
        ws.freeze_panes = "C2"
print(OUT_XLSX)
