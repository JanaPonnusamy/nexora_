"""NMW supply to the stores (owner 23-12): "NMW has stock but the store is low and NMW did not send", every store of the tenant.
(1) every order line a store placed on NMW (OrderNMC, from 23-10) against what came from NMW within 4 days (NMW bills to the store; at NMC
the TI transfers): sent, short (under 70% of the packs), not sent - and for the lines not sent, whether NMW had the item (it sent the same
item to another store within 7 days after the order, or holds it today); (2) today: selling items low (under 7 days of sale) or at zero
at a store while NMW holds them, with the store's last order and receipt. Read only, from the deep / order / purchase data.
usage: python nmw_supply.py DATA.pkl FIND.pkl FOCUS.pkl OUT.pdf OUT.xlsx"""
import os, sys, pickle, re
import numpy as np, pandas as pd
import _env
import kit
from kit import *
import params

D, FD, F = (pickle.load(open(a, "rb")) for a in sys.argv[1:4])
OUT_PDF, OUT_XLSX = sys.argv[4], sys.argv[5]
ASOF = pd.Timestamp(D["asof"])
R = list(D["ctx"]["retail"]); WH = list(D["ctx"]["wh"])
kit.FOOT = f"Nathan Medicals · NMW supply to the stores {params.DSTR} · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "nmw_supply_pages.json")
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"
LW = 492
RW = W - LW - 10
NMWRX = re.compile(r"^~?\s*NATHAN MEDICALS?\s*C\b", re.I)          # NMW as a supplier on the stores' bills / orders
SEND_DAYS, OTHER_DAYS, SHORT = 4, 7, 0.7

p = D["ctx"]["p"].copy()
for c in ("stock", "q90", "q30", "b90", "su", "cost", "unit_cost"):
    p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0)
key = p.set_index(["st", "pc"]).key
wk = p[p.st.isin(WH) & p.key.notna()].groupby("key").agg(w_stock=("stock", "sum"), w_su=("su", "max"))
wk["w_packs"] = wk.w_stock / wk.w_su.replace(0, 1)
pcost = p.set_index(["st", "pc"]).cost

# ------------------------------------------------------------------ (1) orders on NMW against what NMW sent
o = FD["ord"].copy(); o["d"] = pd.to_datetime(o.d); o["pc"] = o.pc.astype("int64")
o = o[o.st.isin(R) & o.osname.fillna("").str.match(NMWRX) & (o.d <= ASOF - pd.Timedelta(days=SEND_DAYS))].reset_index(drop=True)
# an item not received is ordered again every day: count it once (lines of the same item within 4 days of the previous one are repeats)
o = o.sort_values(["st", "pc", "d"])
o = o[~(o.groupby(["st", "pc"]).d.diff().dt.days.le(SEND_DAYS))].reset_index(drop=True)
o["key"] = [key.get((s, c)) for s, c in zip(o.st, o.pc)]
o["value"] = [float(pcost.get((s, c), 0)) * q for s, c, q in zip(o.st, o.pc, o.oq)]
pl = F["pl"].copy(); pl["d"] = pd.to_datetime(pl.d); pl["pc"] = pl.pc.astype("int64")
for c in ("qty", "free", "su", "v"):
    pl[c] = pd.to_numeric(pl[c], errors="coerce").fillna(0)
rec = pl[pl.st.isin(R) & (pl.sname.fillna("").str.match(NMWRX) | ((pl.st == "NMC") & (pl.ser == "TI")))].copy()   # NMC gets NMW stock as TI
rec["key"] = [key.get((s, c)) for s, c in zip(rec.st, rec.pc)]
m = o.reset_index().merge(rec[["st", "pc", "d", "qty", "free"]].rename(columns={"d": "rd"}), on=["st", "pc"])
m = m[(m.rd >= m.d) & (m.rd <= m.d + pd.Timedelta(days=SEND_DAYS))]
got = m.groupby("index").agg(rq=("qty", "sum"), rd=("rd", "min"))
o = o.join(got)
o["sent"] = o.rq.notna()
o["short"] = o.sent & (o.rq < o.oq * SHORT)
# NMW had it: it sent the same item (by name) to another store within 7 days after the order, or holds it today
by_key = rec.sort_values("d").groupby("key")[["st", "d"]].apply(lambda g: list(zip(g.st, g.d))).to_dict()


def sent_other(r):
    for st_, d_ in by_key.get(r.key, []):
        if st_ != r.st and r.d <= d_ <= r.d + pd.Timedelta(days=OTHER_DAYS):
            return f"{st_} {d_:%d-%m}"
    return ""


o["other"] = ""
nf = ~o.sent
o.loc[nf, "other"] = [sent_other(r) for r in o[nf].itertuples()]
o["w_now"] = o.key.map(wk.w_packs).fillna(0)
o["status"] = np.select([o.sent & ~o.short, o.short, nf & (o.other != ""), nf & (o.w_now > 0)],
                        ["Sent", "Sent short (under 70%)", "Not sent - NMW sent it to another store", "Not sent - NMW holds it today"],
                        "Not sent - NMW had none")
ST = ["Sent", "Sent short (under 70%)", "Not sent - NMW sent it to another store", "Not sent - NMW holds it today", "Not sent - NMW had none"]
o["week"] = o.d.dt.to_period("W-SUN")
names = p.set_index(["st", "pc"]).name
o["name"] = [names.get((s, c), str(c)) for s, c in zip(o.st, o.pc)]
BAD = o.status.isin(ST[2:4])

# ------------------------------------------------------------------ (2) today: low / zero at a store while NMW holds it
s = p[p.st.isin(R) & p.key.notna() & (p.b90 >= 3) & (p.q90 > 0)].copy()
s["day"] = s.q90 / 90
s["days_left"] = s.stock.clip(lower=0) / s.day
s = s[s.days_left < 7].join(wk, on="key", how="inner")
s = s[s.w_packs > 0]
oo = FD["ord"].copy(); oo["d"] = pd.to_datetime(oo.d); oo["pc"] = oo.pc.astype("int64")
oo["to_nmw"] = oo.osname.fillna("").str.match(NMWRX)
last_o = oo[oo.st.isin(R)].sort_values("d").groupby(["st", "pc"]).agg(last_ord=("d", "last"), last_sup=("osname", "last"),
                                                                       last_nmw=("to_nmw", "last"))
last_r = rec.sort_values("d").groupby(["st", "pc"]).d.last().rename("last_rec")
s = s.join(last_o, on=["st", "pc"]).join(last_r, on=["st", "pc"])
s["need30"] = (s.day * 30 - s.stock.clip(lower=0)).clip(lower=0) / s.su.replace(0, 1)
s["need_v"] = s.need30 * s.cost
s["state"] = np.select([s.last_ord.isna() | (s.last_ord < ASOF - pd.Timedelta(days=7)),
                        s.last_nmw.fillna(False).astype(bool) & (s.last_rec.isna() | (s.last_rec < s.last_ord)),
                        s.last_sup.fillna("").str.strip() == "",
                        ~s.last_nmw.fillna(False).astype(bool)],
                       ["Not ordered in 7 days", "Ordered on NMW, not received yet", "Ordered, no supplier on the order line", "Ordered from an outside supplier"],
                       "Received after the order")
s = s.sort_values(["state", "need_v"], ascending=[True, False])

# ------------------------------------------------------------------ PDF
doc = Doc(OUT_PDF)
doc.doc.title = "Nathan Medicals - NMW supply to the stores"


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve):
    return stack([box("What we found", found, RW, "r"), box("What to do", improve, RW, "g")], RW)


rows = []
for st_ in R + ["All"]:
    x = o if st_ == "All" else o[o.st == st_]
    bad = x[x.status.isin(ST[2:4])]
    rows.append([("5 stores" if st_ == "All" else st_), f"{len(x):,}", pctf((x.status == ST[0]).sum(), len(x)), pctf((x.status == ST[1]).sum(), len(x)),
                 f"{(x.status == ST[2]).sum():,}", f"{(x.status == ST[3]).sum():,}", f"{(x.status == ST[4]).sum():,}", L(bad.value.sum())])
top = table(["Store", "Lines on NMW", "Sent", "Sent short", "Not sent, NMW sent it elsewhere", "Not sent, NMW holds it", "Not sent, NMW had none",
             "Value not sent (NMW had it)"], rows, [40, 50, 36, 40, 74, 64, 64, LW - 368], right=tuple(range(1, 8)), bold_last=True)
wkr = []
for w_, x in o.groupby("week"):
    wkr.append([f"{w_.start_time:%d-%m}", f"{len(x):,}"] + [pctf((x[x.st == st_].status == ST[0]).sum(), (x.st == st_).sum()) for st_ in R]
               + [f"{x.status.isin(ST[2:4]).sum():,}"])
tw = table(["Week of", "Lines"] + R + ["Not sent, NMW had it"], wkr, [44, 40] + [44] * len(R) + [LW - 84 - 44 * len(R)], right=tuple(range(1, len(R) + 3)))
worst = max(R, key=lambda z: o[(o.st == z)].status.isin(ST[2:4]).mean())
t = "NMW supply: what the stores ordered on NMW and what NMW sent"
sub = (f"Every item a store ordered on NMW (an item ordered again within {SEND_DAYS} days counts once) from {o.d.min():%d-%m-%Y} to {o.d.max():%d-%m-%Y} against the NMW bills / transfers to that store within "
       f"{SEND_DAYS} days. Short = under {SHORT:.0%} of the packs. Not sent while NMW had it = NMW sent the same item to another store within "
       f"{OTHER_DAYS} days after the order, or holds it today. Value at the store's cost.")
k = kpis([(f"{len(o):,}", "order lines placed on NMW", "g"), (pctf((o.status == ST[0]).sum(), len(o)), "sent in full within 4 days", "g"),
          (f"{BAD.sum():,}", "not sent although NMW had the item", "r"), (L(o[BAD].value.sum()), "value of those lines", "r"),
          (f"{worst} {o[o.st == worst].status.isin(ST[2:4]).mean() * 100:.0f}%", "store NMW serves worst", "r")])
found = [f"{pctf((o.status == ST[0]).sum(), len(o))} of the lines came in full within {SEND_DAYS} days; {pctf((o.status == ST[1]).sum(), len(o))} came short.",
         f"{(o.status == ST[2]).sum():,} lines were not sent while NMW sent the same item to another store that week; {(o.status == ST[3]).sum():,} more "
         "are in NMW's stock today.",
         "By store (not sent although NMW had it): " + ", ".join(f"{st_} {o[o.st == st_].status.isin(ST[2:4]).mean() * 100:.0f}%" for st_ in
                                                                 sorted(R, key=lambda z: -o[o.st == z].status.isin(ST[2:4]).mean())) + ".",
         f"Today {len(s):,} selling items are low or at zero at a store while NMW holds them (page 3)."]
improve = ["NMW picks every store's order the same day; a line NMW cannot fill is told to the store the same day (so it buys elsewhere).",
           "NMW shares its stock fairly: no store's order is skipped while the item goes to another store.",
           "Daily NMW fill report per store (this page): sent, short, not sent with the reason.",
           "Store PM orders low items on NMW first when NMW holds them (page 3)."]
bh = body_h(t, sub, k)
sk = o[BAD].groupby("name").agg(n=("st", "size"), stores=("st", lambda x: " ".join(sorted(set(x)))), v=("value", "sum"),
                                 w=("w_now", "max")).sort_values(["n", "v"], ascending=False)
srows = [[short(n_, 30), f"{int(r.n)}", r.stores, num(r.w), rs(r.v)] for n_, r in sk.iterrows()]
left0 = stack([top, Spacer(1, 8), P("Sent in full within 4 days, week by week", H3), tw, Spacer(1, 8), P("Items NMW skipped most (while it had them)", H3)], LW, gap=0)
tsk, _ = fill_table(["Product", "Times", "Stores", "NMW packs now", "Value"], srows, [170, 40, 120, 60, LW - 390], bh - height(left0, LW) - 4, right=(1, 3, 4))
left = stack([left0, tsk], LW, gap=0)
doc.page(t, sub, [k, Spacer(1, 8), two_col(left, side(found, improve), LW, RW, 10)], key="overview")

# ============================================================== 2 lines not sent while NMW had the item
ns = o[BAD].sort_values("value", ascending=False)
ns = pd.concat([ns[ns.st == st_].head(4) for st_ in R] + [ns]).drop_duplicates()
rows = [[r.st, short(r.name, 24), f"{r.d:%d-%m}", num(r.oq), short(r.other or "–", 16), num(r.w_now), rs(r.value), "elsewhere" if r.other else "holds it"]
        for r in ns.itertuples()]
t = "Ordered on NMW, not sent, while NMW had the item"
sub = (f"Order lines on NMW with nothing from NMW within {SEND_DAYS} days, although NMW sent the same item to another store within {OTHER_DAYS} days "
       "(store and date shown) or holds it today (NMW packs now). Biggest value first, 4 per store first; every line in the Excel.")
k = kpis([(f"{(o[o.st == st_].status.isin(ST[2:4])).sum():,}", f"{st_} lines not sent (NMW had it)", "r") for st_ in R])
bh = body_h(t, sub, k)
tb, _ = fill_table(["Store", "Product", "Ordered", "Packs", "NMW sent it to", "NMW packs now", "Value", "Why"], rows,
                   [30, 128, 40, 34, 76, 48, 50, LW - 406], bh, right=(3, 5, 6))
top_items = o[BAD].groupby("name").agg(n=("st", "size"), stores=("st", lambda x: ", ".join(sorted(set(x))))).sort_values("n", ascending=False).head(3)
found = [f"{(o.status == ST[2]).sum():,} lines: NMW sent the item to another store but not to the one that ordered it.",
         "Repeat items: " + "; ".join(f"{short(n_, 22)} {int(r.n)} times ({r.stores})" for n_, r in top_items.iterrows()) + ".",
         "When NMW skips a line the store either runs at zero or buys from an outside supplier at a worse rate."]
improve = ["NMW fills orders in the order they arrive; short stock is split across the stores by their sale, not first come.",
           "Every skipped line gets a reason on the NMW pick list (no stock / reserved / damaged).",
           "PM of the store follows up skipped lines the next morning before ordering outside."]
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, side(found, improve), LW, RW, 10)], key="notsent")

# ============================================================== 3 today: low at a store, NMW holds it
rows = [[r.st, short(r.name, 24), num(max(r.stock, 0) / max(r.su, 1)), f"{r.days_left:.1f}", num(r.w_packs), num(r.need30), rs(r.need_v),
         P(esc(f"{r.state}" + (f" ({r.last_ord:%d-%m}, {short(r.last_sup or 'no supplier', 16)})" if pd.notna(r.last_ord) else "")), CELL)]
        for r in s.itertuples()]
t = "Today: selling items low or at zero at a store while NMW holds them"
sub = (f"Selling items (3+ bills in 90 days) with under 7 days of sale left at the store on {ASOF:%d-%m-%Y} while NMW has stock. Need 30 d = packs to "
       "bring the store to 30 days of sale. State = the store's last order of the item and whether NMW has sent it since.")
k = kpis([(f"{len(s):,}", "items low / at zero with NMW stock", "r"), (f"{int((s.stock <= 0).sum()):,}", "of them at zero", "r"),
          (f"{int((s.state == 'Not ordered in 7 days').sum()):,}", "not ordered in 7 days (store PM)", "c"),
          (f"{int((s.state == 'Ordered on NMW, not received yet').sum()):,}", "ordered on NMW, not received yet", "p"),
          (rs(s.need_v.sum()), "to send for 30 days of sale", "g")])
bh = body_h(t, sub, k)
tb, _ = fill_table(["Store", "Product", "Stock (packs)", "Days left", "NMW packs", "Need 30 d", "Value", "State"], rows,
                   [30, 118, 44, 38, 42, 42, 46, LW - 360], bh, right=(2, 3, 4, 5, 6))
found = ["By store: " + ", ".join(f"{st_} {int((s.st == st_).sum())}" for st_ in R) + ".",
         f"{int((s.state == 'Not ordered in 7 days').sum()):,} of them were not ordered at all in the last 7 days: the store did not ask NMW.",
         f"{int((s.state == 'Ordered from an outside supplier').sum()):,} were ordered from an outside supplier although NMW holds them; "
         f"{int((s.state == 'Ordered, no supplier on the order line').sum()):,} were ordered with no supplier on the line (nobody sends them)."]
improve = ["Order screen: items NMW holds go to NMW by default; outside supplier only with a reason.",
           "NMW sends low items without waiting for the order (replenish to 30 days of the store's sale).",
           "This list every morning for NMW and each store PM."]
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, side(found, improve), LW, RW, 10)], key="today")
doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill, Alignment
HEAD = PatternFill("solid", fgColor="1E5B45")
xo = o[["st", "d", "pc", "name", "osname", "oq", "rq", "rd", "status", "other", "w_now", "value"]].rename(columns={
    "st": "Store", "d": "Ordered", "pc": "Code", "name": "Product", "osname": "Ordered on", "oq": "Packs ordered", "rq": "Packs received", "rd": "Received",
    "status": "Status", "other": "NMW sent it to", "w_now": "NMW packs now", "value": "Value (store cost)"})
xs = s[["st", "pc", "name", "stock", "su", "days_left", "w_packs", "need30", "need_v", "state", "last_ord", "last_sup", "last_rec"]].rename(columns={
    "st": "Store", "pc": "Code", "name": "Product", "stock": "Stock units", "su": "Units per pack", "days_left": "Days left", "w_packs": "NMW packs",
    "need30": "Need 30 days (packs)", "need_v": "Value", "state": "State", "last_ord": "Last order", "last_sup": "Ordered on", "last_rec": "Last from NMW"})
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in (("Orders on NMW", xo.sort_values(["Store", "Ordered"]), "Every order line on NMW and what NMW sent within 4 days."),
                            ("Low today, NMW has", xs, f"Selling items under 7 days of sale at a store on {ASOF:%d-%m-%Y} while NMW holds them.")):
        df.to_excel(w, sheet_name=name, index=False, startrow=1)
        ws = w.book[name]
        ws["A1"] = note_
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = HEAD, Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for col in ws.columns:
            ws.column_dimensions[col[0].column_letter].width = 16
print(OUT_XLSX)
