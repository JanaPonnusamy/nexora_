"""Nathan Medicals - supplier contribution, all stores, Nov 2026 (owner 20-12): each supplier identified by GST number, its Nov sale (the sale
of the batches it supplied), margin, contribution to sale and to stock, and Nov purchases. Batches with no supplier are NMW / sister-store transfers.
usage: python supplier_report.py FIND.pkl OUT.pdf OUT.xlsx"""
import os, sys, pickle, re
import numpy as np, pandas as pd
import kit
from kit import *

import _env  # noqa: E402
from modules.tenant_analysis.engine import supplier_key

O = pickle.load(open(sys.argv[1], "rb"))
OUT_PDF, OUT_XLSX = sys.argv[2:4]
from params import MLAB
kit.FOOT = f"Nathan Medicals · Supplier contribution, {MLAB}, 5 stores · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "supplier_pages.json")
L = lambda v: lakh(v, 2)
pf = lambda a, b: f"{a / b * 100:.1f}%" if b else "–"
STORES = ["NMA", "NMC", "NMG", "NMS", "NMV"]
OWN = r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)"
TRANSFER = "NMW / sister-store transfers (batch without a supplier)"

sup = O["sup"].copy()
sup["gst"] = sup.gst.fillna("").str.upper().str.replace(r"[^A-Z0-9]", "", regex=True)
sup["gst"] = np.where(sup.gst.str.len() == 15, sup.gst, "")
sup["nk"] = sup.sname.map(supplier_key)
# one key per firm: GST number; a supplier code without GST joins the GST of the same name elsewhere, else stays by name
gst_of_name = sup[sup.gst != ""].groupby("nk").gst.agg(lambda x: x.value_counts().index[0])
sup["key"] = np.where(sup.gst != "", sup.gst, sup.nk.map(gst_of_name).fillna("N:" + sup.nk))
sup["own"] = sup.sname.str.upper().str.contains(OWN, regex=True)

frames = []
for k_, col in (("sale", None), ("stock", None), ("pur", None)):
    d = O[k_].copy()
    for c in ("v", "c"):
        if c in d:
            d[c] = pd.to_numeric(d[c], errors="coerce").fillna(0)
    d = d[d.st.isin(STORES)]
    d = d.rename(columns={"v": f"{k_}_v", "c": f"{k_}_c"})[["st", "sup"] + [c for c in (f"{k_}_v", f"{k_}_c") if c in d.rename(columns={"v": f"{k_}_v", "c": f"{k_}_c"})]]
    frames.append(d.set_index(["st", "sup"]))
x = pd.concat(frames, axis=1).fillna(0).reset_index()
x = x.merge(sup[["st", "sup", "sname", "gst", "key", "own"]], on=["st", "sup"], how="left")
blank = x.sup.fillna("") == ""
x.loc[blank, "key"] = "T:transfer"; x.loc[blank, "sname"] = TRANSFER; x.loc[blank, "own"] = True
x["key"] = x.key.fillna("C:" + x.st + ":" + x.sup); x["sname"] = x.sname.fillna("Code " + x.sup); x["own"] = x.own.fillna(False).astype(bool)
x["gst"] = x.gst.fillna("")

g = x.groupby("key").agg(sname=("sname", lambda s: s.value_counts().index[0]), gst=("gst", "max"), own=("own", "max"),
                         stores=("st", lambda s: ", ".join(sorted(set(s)))), sale=("sale_v", "sum"), cost=("sale_c", "sum"),
                         stock=("stock_v", "sum"), pur=("pur_v", "sum")).reset_index()
g["stores"] = np.where(g.stores.str.count(",") >= 4, "All 5", g.stores)
g["margin"] = g.sale - g.cost
g["m_pct"] = g.margin / g.sale.replace(0, np.nan) * 100
TS, TM, TK, TP = g.sale.sum(), g.margin.sum(), g.stock.sum(), g.pur.sum()
g["s_pct"] = g.sale / TS * 100
g["k_pct"] = g.stock / TK * 100
g["days"] = g.stock / (g.cost / 30).replace(0, np.nan)
g = g.sort_values("sale", ascending=False).reset_index(drop=True)
g.insert(0, "sno", range(1, len(g) + 1))

doc = Doc(OUT_PDF)
doc.doc.title = f"Nathan Medicals - supplier contribution {MLAB}"


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def row(r):
    return [str(r.sno), r.gst or "–", short(r.sname, 34), r.stores, L(r.sale), L(r.margin), "–" if r.m_pct != r.m_pct else f"{r.m_pct:.1f}%",
            f"{r.s_pct:.1f}%", L(r.stock), f"{r.k_pct:.1f}%", "–" if r.days != r.days else f"{r.days:.0f}", L(r.pur)]


HEAD_ = ["S.No", "GST number", "Supplier", "Stores", "Sale Nov", "Margin", "Margin %", "% of sale", "Stock today", "% of stock", "Stock days", "Bought Nov"]
WID = [28, 92, 170, 62, 58, 54, 44, 44, 58, 44, 42, W - 696]


def tot_rows(shown):
    o = g.iloc[shown:]
    rows = []
    if len(o):
        rows.append(["", "", f"Other suppliers ({len(o)})", "", L(o.sale.sum()), L(o.margin.sum()), pf(o.margin.sum(), o.sale.sum()), pf(o.sale.sum(), TS),
                     L(o.stock.sum()), pf(o.stock.sum(), TK), "", L(o.pur.sum())])
    rows.append(["", "", f"Total ({len(g)} suppliers)", "", L(TS), L(TM), pf(TM, TS), "100%", L(TK), "100%", f"{TK / ((TS - TM) / 30):.0f}", L(TP)])
    return rows


# ============================================================== 1 all suppliers
t = f"Suppliers by contribution, all 5 stores: {MLAB} sale, margin and stock"
sub = ("Each supplier once, identified by its GST number (codes without GST joined by name). Sale Nov = the sale of the batches that supplier delivered "
       "(sale returns deducted); margin = sale - cost of sales. Stock today = batches of that supplier in stock, at cost. Stock days = stock / its cost of "
       "sales per day. Batches without a supplier are the stock sent from NMW / a sister store.")
top10 = g.head(10)
k = kpis([(L(TS), f"sale {MLAB} (5 stores)", "g"), (pf(TM, TS), f"margin ({L(TM)})", "g"), (L(TK), "stock today at cost", "c"),
          (pf(top10.sale.sum(), TS), "of sale from the top 10 suppliers", "p"), (f"{len(g)}", "suppliers with sale, stock or a bill", "c")])
bh = body_h(t, sub, k)
n = 60
while n > 5:
    rows = [row(r) for r in g.head(n).itertuples()] + tot_rows(n)
    tb = table(HEAD_, rows, WID, right=tuple(range(4, 12)), extra=[("FONTNAME", (0, len(rows)), (-1, len(rows)), "UIB"),
                                                                     ("BACKGROUND", (0, len(rows) - 1), (-1, len(rows)), GREEN_L),
                                                                     ("LINEABOVE", (0, len(rows) - 1), (-1, len(rows) - 1), 0.8, GREEN)])
    if height(tb, W) <= bh:
        break
    n -= 1
doc.page(t, sub, [k, Spacer(1, 8), tb], key="all")

# ============================================================== 2 stock against sale
ext = g[~g.key.str.startswith("T:")].copy()
ext["over"] = (ext.stock - 2 * ext.cost).clip(lower=0)          # stock above 2 months of that supplier's cost of sales
hi = ext.sort_values("over", ascending=False)
LW = 492; RW = W - LW - 10
rows = [[str(r.sno), short(r.sname, 30), f"{r.s_pct:.1f}%", f"{r.k_pct:.1f}%", "no sale" if r.days != r.days else f"{r.days:.0f}",
         "–" if r.m_pct != r.m_pct else f"{r.m_pct:.1f}%", L(r.over)] for r in hi.itertuples() if r.over > 0]
t = "Suppliers whose stock is far above their sale"
sub = ("Suppliers with more of the stock than of the sale: stock days = stock / cost of sales per day (Nov). Above 2 months = stock above 2 months of that "
       "supplier's cost of sales - money that could be freed by buying less from them. Biggest first.")
lowm = g[(g.sale > 0.5e5) & ~g.own].sort_values("m_pct").head(3)
grp = g[g.own]
k = kpis([(L(hi.over.sum()), "stock above 2 months of sale, all suppliers", "r"), (f"{TK / ((TS - TM) / 30):.0f}", "stock days, all suppliers", "c"),
          (L(grp.stock.sum()), f"stock from NMW / sister stores ({pf(grp.stock.sum(), TK)})", "p"), (pf(grp.sale.sum(), TS), "of sale from NMW / sister-store stock", "p"),
          (f"{len(rows)}", "suppliers above 2 months", "r")])
found = [f"Top 10 suppliers give {pf(top10.sale.sum(), TS)} of the sale and hold {pf(top10.stock.sum(), TK)} of the stock.",
         "Most stock above sale: " + "; ".join(f"{short(r.sname, 24)} {L(r.over)} (" + ("no sale in Nov" if r.days != r.days else f"{r.days:.0f} days") + ")" for r in hi.head(3).itertuples()) + ".",
         "Lowest margin of the bigger suppliers: " + "; ".join(f"{short(r.sname, 24)} {r.m_pct:.1f}%" for r in lowm.itertuples()) + ".",
         f"NMW / sister-store stock: {pf(grp.stock.sum(), TK)} of the stock for {pf(grp.sale.sum(), TS)} of the sale."]
improve = ["Monthly supplier sheet (this report): stock days per supplier; above 60 days no new order from that supplier for slow items.",
           "Return / exchange slow stock with the suppliers on top of this page.",
           "Move volume to suppliers with better margin on the same items (rate / discount pages).",
           "Every supplier code gets its GST number: one firm = one row across the stores."]
std_rows = rows


def side(found_, improve_):
    return stack([box("What we found", found_, RW, "r"), box("How to improve", improve_, RW, "g")], RW)


bh = body_h(t, sub, k)
tb, _ = fill_table(["S.No", "Supplier", "% of sale", "% of stock", "Stock days", "Margin %", "Stock above 2 months"], std_rows,
                   [30, 170, 50, 50, 50, 50, LW - 400], bh, right=(2, 3, 4, 5, 6))
doc.page(t, sub, [k, Spacer(1, 8), two_col(tb, side(found, improve), LW, RW, 10)], key="stock")

# ============================================================== 3 each store's top suppliers
xs = x.copy()
xs["margin"] = xs.sale_v - xs.sale_c
sg = xs.groupby(["st", "key"]).agg(sname=("sname", "first"), sale=("sale_v", "sum"), margin=("margin", "sum"), stock=("stock_v", "sum")).reset_index()
t = f"Each store's top suppliers, {MLAB}"
sub = "Top suppliers of each store by Nov sale (the batches they delivered), with the store's margin on them and the stock of theirs the store holds today."
st_tot = sg.groupby("st")[["sale", "margin", "stock"]].sum()
k = kpis([(L(st_tot.loc[s].sale), f"{s} sale Nov, margin {pf(st_tot.loc[s].margin, st_tot.loc[s].sale)}", "g") for s in STORES])
HALF = (W - 10) / 2
bh = body_h(t, sub, k)


def store_tab(s, n_):
    d = sg[sg.st == s].sort_values("sale", ascending=False)
    rows_ = [[short(r.sname, 30), L(r.sale), pf(r.margin, r.sale), pf(r.sale, st_tot.loc[s].sale), L(r.stock)] for r in d.head(n_).itertuples()]
    rows_.append([f"{s} total ({len(d)} suppliers)", L(st_tot.loc[s].sale), pf(st_tot.loc[s].margin, st_tot.loc[s].sale), "100%", L(st_tot.loc[s].stock)])
    return stack([P(s, H3), table(["Supplier", "Sale", "Margin %", "% of store sale", "Stock"], rows_, [HALF - 220, 56, 50, 56, 58], right=(1, 2, 3, 4),
                                  bold_last=True)], HALF, gap=0)


for n_ in range(12, 2, -1):
    lc = stack([store_tab(s, n_) for s in STORES[:3]], HALF, gap=6)
    rc = stack([store_tab(s, n_) for s in STORES[3:]], HALF, gap=6)
    if max(height(lc, HALF), height(rc, HALF)) <= bh:
        break
doc.page(t, sub, [k, Spacer(1, 8), two_col(lc, rc, HALF, HALF, 10)], key="stores")
doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

cols = {"sno": "S.No", "gst": "GST number", "sname": "Supplier", "stores": "Stores", "sale": "Sale Nov", "cost": "Cost of sales", "margin": "Margin",
        "m_pct": "Margin %", "s_pct": "% of sale", "stock": "Stock today", "k_pct": "% of stock", "days": "Stock days", "pur": "Bought Nov"}
xa = g[list(cols)].rename(columns=cols)
sheets = [("All suppliers", xa, f"{MLAB}, 5 stores. One row per firm (GST number).")]
FIGS_OUT = dict(sale=TS, margin=TM, top10_pct=top10.sale.sum() / TS * 100 if TS else 0, over=hi.over.sum())
import json as _json
_json.dump({k_: (float(v_) if isinstance(v_, (int, float, np.integer, np.floating)) else v_) for k_, v_ in FIGS_OUT.items()},
           open(os.path.join(_env.WORK, "sup_figs.json"), "w"), indent=1)

for s in STORES:
    d = xs[xs.st == s].groupby("key").agg(sname=("sname", "first"), gst=("gst", "max"), sale=("sale_v", "sum"), cost=("sale_c", "sum"), stock=("stock_v", "sum"),
                                          pur=("pur_v", "sum")).reset_index().sort_values("sale", ascending=False)
    d["margin"] = d.sale - d.cost
    d["m_pct"] = d.margin / d.sale.replace(0, np.nan) * 100
    d["s_pct"] = d.sale / d.sale.sum() * 100
    d["k_pct"] = d.stock / d.stock.sum() * 100
    d.insert(0, "sno", range(1, len(d) + 1))
    sheets.append((s, d[["sno", "gst", "sname", "sale", "cost", "margin", "m_pct", "s_pct", "stock", "k_pct", "pur"]].rename(columns=cols), f"{s}, {MLAB}."))
RATIO = {"Margin %", "% of sale", "% of stock", "Stock days", "S.No"}
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in sheets:
        df = df.replace([np.inf, -np.inf], np.nan).reset_index(drop=True)
        tot = {c: df[c].sum() for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and c not in RATIO}
        tot["Supplier"] = "Total"
        if "Sale Nov" in tot and tot["Sale Nov"]:
            tot["Margin %"] = tot["Margin"] / tot["Sale Nov"] * 100
            tot["% of sale"] = 100.0
            tot["% of stock"] = 100.0
        df = pd.concat([df, pd.DataFrame([tot])], ignore_index=True)
        df.to_excel(w, sheet_name=name, index=False, startrow=1)
        ws = w.book[name]
        ws["A1"] = note_
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = PatternFill("solid", fgColor="1E5B45"), Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        for c in ws[ws.max_row]:
            c.font = Font(bold=True, size=9)
        ws.freeze_panes = "D3"
        for i, col in enumerate(df.columns, 1):
            ws.column_dimensions[get_column_letter(i)].width = 40 if col == "Supplier" else 18 if col == "GST number" else 13
            for r_ in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                r_[0].number_format = "0.0" if col in RATIO and col != "S.No" else "0" if col == "S.No" else "#,##0"
print(OUT_XLSX)
