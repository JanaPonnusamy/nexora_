"""Tenant Analysis PDF: the shared report template (A4 landscape, green / copper
palette, Segoe UI) plus the section layout of one run.

Template pieces (Template.*) are reusable by any later report: title block,
KPI tiles, summary tables, detail tables with highlighted cells, bullet
"points to act on", definition tables, header band and footer.
"""
from __future__ import annotations

import os
import re
from xml.sax.saxutils import escape

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, Frame, PageBreak, PageTemplate, Paragraph, Spacer, Table,
                                TableStyle)

from modules.tenant_analysis.engine import BANDS, BUY, BRANCH, CORE, MOVE, WAREHOUSE

PAGE = landscape(A4)
W = PAGE[0] - 24 * mm

INK = colors.HexColor("#1F2A24"); MUTED = colors.HexColor("#5E6B63")
GREEN = colors.HexColor("#1E5B45"); GREEN_L = colors.HexColor("#E3EFE8")
COPPER = colors.HexColor("#B4632A"); COPPER_L = colors.HexColor("#F8E9DC")
RED = colors.HexColor("#A83242"); RED_L = colors.HexColor("#F6DFE2")
SAND = colors.HexColor("#F5F2EA"); RULE = colors.HexColor("#D9D3C4")


def _fonts():
    fdir = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts")
    try:
        pdfmetrics.registerFont(TTFont("UI", os.path.join(fdir, "segoeui.ttf")))
        pdfmetrics.registerFont(TTFont("UIB", os.path.join(fdir, "segoeuib.ttf")))
        pdfmetrics.registerFontFamily("UI", normal="UI", bold="UIB", italic="UI", boldItalic="UIB")
        return "UI", "UIB"
    except Exception:          # no Segoe UI (non-Windows): built-in fonts, no rupee glyph
        return "Helvetica", "Helvetica-Bold"


F, FB = _fonts()
RUPEE = "\u20b9" if F == "UI" else "Rs "


def S(**k):
    return ParagraphStyle("x", fontName=k.pop("font", F), fontSize=k.pop("size", 8), leading=k.pop("lead", 10.2),
                          textColor=k.pop("color", INK), **k)


H1 = S(font=FB, size=17, lead=20, color=GREEN)
SUB = S(size=8.6, lead=11, color=MUTED)
H2 = S(font=FB, size=10.5, lead=13, color=GREEN, spaceBefore=7, spaceAfter=2)
H3 = S(font=FB, size=13, lead=16, color=GREEN, spaceAfter=2)
H4 = S(font=FB, size=9, lead=11, color=COPPER, spaceBefore=4, spaceAfter=2)
BODY = S(size=8, lead=10.4)
LEAD = S(size=8.6, lead=11.4)
SMALL = S(size=7, lead=9, color=MUTED)
CELL = S(size=6.7, lead=8.1)
CELLR = S(size=6.7, lead=8.1, alignment=TA_RIGHT)
HEAD = S(font=FB, size=6.7, lead=8.1, color=colors.white)
HEADR = S(font=FB, size=6.7, lead=8.1, color=colors.white, alignment=TA_RIGHT)
DASH = "\u2013"


# ---------------------------------------------------------------- formatting
def e(s):
    return escape(str(s))


def rs(v, d=0):
    if v is None or pd.isna(v):
        return DASH
    neg = v < 0
    whole, _, frac = f"{abs(v):,.{d}f}".partition(".")
    whole = whole.replace(",", "")
    if len(whole) > 3:
        whole = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", whole[:-3])) + "," + whole[-3:]
    return ("-" if neg else "") + RUPEE + whole + ("." + frac if frac else "")


def lakh(v):
    return DASH if v is None or pd.isna(v) else f"{RUPEE}{v / 1e5:,.2f} L"


def n0(v):
    return f"{v:,.0f}"


def q(v):
    if v is None or pd.isna(v):
        return ""
    v = float(v)
    return f"{int(v)}" if v.is_integer() else f"{v:,.1f}"


def dt(v, f="%d-%m-%y"):
    return "" if v is None or pd.isna(v) else pd.Timestamp(v).strftime(f)


def short(s, n):
    s = re.sub(r"\s+", " ", str(s)).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


# ---------------------------------------------------------------- template
class Template:
    """Reusable building blocks for every Nexora analysis PDF."""

    @staticmethod
    def P(t, st=BODY):
        return Paragraph(t, st)

    @staticmethod
    def title(text, sub=None):
        out = [Paragraph(text, H1)]
        if sub:
            out.append(Paragraph(sub, SUB))
        return out + [Spacer(1, 4 * mm)]

    @staticmethod
    def kpis(items, width=W):
        """items = [(big, small, tone)]; tone g / c / r."""
        inner, styles = [], []
        for i, (big, small, tone) in enumerate(items):
            fg, bg = {"g": (GREEN, GREEN_L), "c": (COPPER, COPPER_L), "r": (RED, RED_L)}[tone]
            t = Table([[Paragraph(big, S(font=FB, size=13, lead=15, color=fg))], [Paragraph(small, S(size=6.8, lead=8.2))]],
                      colWidths=[width / len(items) - 6])
            t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                                   ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
            inner.append(t); styles.append(("BACKGROUND", (i, 0), (i, 0), bg))
        t = Table([inner], colWidths=[width / len(items)] * len(items))
        t.setStyle(TableStyle(styles + [("LEFTPADDING", (0, 0), (-1, -1), 5), ("TOPPADDING", (0, 0), (-1, -1), 5),
                                        ("BOTTOMPADDING", (0, 0), (-1, -1), 5), ("LINEAFTER", (0, 0), (-2, 0), 3, colors.white)]))
        return t

    @staticmethod
    def table(head, rows, fr, right=(), total=False, width=W, shade=(), pad=2):
        """Summary or detail table. fr = relative column widths; shade = [(row, col)] copper cells."""
        widths = [width * f / sum(fr) for f in fr]
        if total and rows:
            rows = rows[:-1] + [["<b>%s</b>" % c for c in rows[-1]]]
        data = [[Paragraph(h, HEADR if i in right else HEAD) for i, h in enumerate(head)]]
        data += [[c if isinstance(c, Paragraph) else Paragraph(str(c), CELLR if i in right else CELL) for i, c in enumerate(r)] for r in rows]
        t = Table(data, colWidths=widths, repeatRows=1)
        st = [("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
              ("TOPPADDING", (0, 0), (-1, -1), pad), ("BOTTOMPADDING", (0, 0), (-1, -1), pad),
              ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE)]
        st += [("BACKGROUND", (0, i), (-1, i), SAND) for i in range(2, len(data), 2)]
        st += [("BACKGROUND", (c, r + 1), (c, r + 1), COPPER_L) for r, c in shade]
        if total and rows:
            st.append(("BACKGROUND", (0, len(rows)), (-1, len(rows)), GREEN_L))
        t.setStyle(TableStyle(st))
        return t

    @staticmethod
    def bullets(items, st=LEAD):
        return [Paragraph("\u2022&nbsp;&nbsp;" + t, S(size=st.fontSize, lead=st.leading, leftIndent=9, firstLineIndent=-9, spaceAfter=2))
                for t in items]

    @staticmethod
    def side(a, b, fa=0.5):
        t = Table([[a, b]], colWidths=[W * fa, W * (1 - fa)])
        t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 6)]))
        return t

    @staticmethod
    def build(path, title, foot, story, author="Nexora"):
        def deco(canv, doc):
            w, h = PAGE
            canv.saveState()
            canv.setFillColor(GREEN); canv.rect(0, h - 6 * mm, w, 6 * mm, stroke=0, fill=1)
            canv.setFillColor(COPPER); canv.rect(0, h - 7 * mm, w * 0.28, 1 * mm, stroke=0, fill=1)
            canv.setFont(F, 6.8); canv.setFillColor(MUTED)
            canv.drawString(12 * mm, 7 * mm, foot)
            canv.drawRightString(w - 12 * mm, 7 * mm, f"Page {doc.page}")
            canv.restoreState()
        doc = BaseDocTemplate(path, pagesize=PAGE, leftMargin=12 * mm, rightMargin=12 * mm, topMargin=11 * mm,
                              bottomMargin=12 * mm, title=title, author=author)
        doc.addPageTemplates([PageTemplate(frames=[Frame(12 * mm, 12 * mm, W, PAGE[1] - 23 * mm, id="f", leftPadding=0,
                                                         rightPadding=0, topPadding=0, bottomPadding=0)], onPage=deco)])
        doc.build(story)


T = Template
P = T.P


# ---------------------------------------------------------------- the run's PDF
def build(res, meta, path, top_n=25):
    """res = engine.run_all output; meta = {tenant_name, tenant_code, asof, names, notes, sync}."""
    ctx, names = res["ctx"], meta.get("names") or {}
    nm = lambda s: names.get(s) or s
    asof = pd.Timestamp(meta["asof"])
    date = asof.strftime("%d-%m-%Y")
    tenant = meta.get("tenant_name") or meta.get("tenant_code")
    stores = ctx["retail"] + ctx["wh"]
    nil, ageing, rate, mg, summ = res["nil"], res["ageing"], res["rate"], res["margin"], res["summary"]
    story = []

    # -------- 1. overview
    story += T.title(f"{e(tenant)} \u2013 Tenant Analysis {date}",
                     "Every report for the group in one run: store summary, nil stock, dead &amp; non-moving stock, rate difference and "
                     "margin. Built by the Nexora engine from the head office's copy of each store's billing data (read only).")
    tot = summ.sum(numeric_only=True)
    story.append(T.kpis([(lakh(tot.stock_value), "stock at cost, all stores and warehouses", "g"),
                         (n0(len(nil)), f"selling items at zero stock ({(nil.source == MOVE).sum()} can be moved from a branch)", "r"),
                         (lakh(tot.nonmoving + tot.dead), "non-moving + dead stock (no sale 90+ days)", "c"),
                         (rs(tot.above_best), f"paid above the best rate, last {meta.get('rate_days', 90)} days", "r"),
                         (f"{tot.gp90 / tot.sales90 * 100:.1f}%" if tot.sales90 else DASH, "gross margin on sales, last 90 days", "g")]))
    story.append(Spacer(1, 4 * mm))
    rows = [[e(nm(r.st)), r.kind, lakh(r.stock_value), lakh(r.nonmoving), lakh(r.dead), lakh(r.expired), n0(r.nil_items),
             lakh(r.purchases), rs(r.above_best), lakh(r.sales90) if r.sales90 else DASH,
             f"{r.gp_pct:.1f}%" if pd.notna(r.gp_pct) else DASH] for r in summ.itertuples()]
    rows.append(["All", "", lakh(tot.stock_value), lakh(tot.nonmoving), lakh(tot.dead), lakh(tot.expired), n0(tot.nil_items),
                 lakh(tot.purchases), rs(tot.above_best), lakh(tot.sales90), f"{tot.gp90 / tot.sales90 * 100:.1f}%" if tot.sales90 else DASH])
    story.append(T.table(["Store", "Type", "Stock at cost", "Non-moving 91\u2013180 d", "Dead > 180 d / no sale", "Expired in stock",
                          "Nil items", "Outside purchases 90 d", "Above best rate", "Sales 90 d", "Margin"],
                         rows, [22, 8, 10, 10, 11, 9, 7, 11, 10, 10, 7], right=tuple(range(2, 11)), total=True))
    sync = meta.get("sync")
    if sync is not None and len(sync):
        story += [Spacer(1, 2 * mm), P("Data as synced: " + " \u00b7 ".join(
            f"{e(nm(r.st))} {dt(r.last_completed, '%d-%m %H:%M') or 'never'}" for r in sync.itertuples()), SMALL)]
    notes = list(meta.get("notes") or [])
    if notes:
        story += [P("Data notes", H2)] + T.bullets(notes, BODY)
    story.append(PageBreak())

    # -------- 2. nil stock
    story += T.title(f"Nil stock \u2013 {date}", "Items that sell (3+ bills in 90 days, sold in the last 30 days) and are at zero stock now, "
                     "with where the group already holds the item. Each item is counted once, under its best source.")
    cnt = nil.source.value_counts()
    story.append(T.kpis([(n0(len(nil)), "selling items at zero stock", "r"), (n0(cnt.get(MOVE, 0)), "move from a branch with no sale in 90 days", "g"),
                         (n0(cnt.get(WAREHOUSE, 0)), "a warehouse holds it", "g"), (n0(cnt.get(BRANCH, 0)), "a branch holds it but also sells it", "c"),
                         (n0(cnt.get(BUY, 0)), "nowhere in the group \u2013 buy", "c")]))
    story.append(Spacer(1, 3 * mm))
    rows = []
    for s in ctx["retail"] + ["All"]:
        d = nil if s == "All" else nil[nil.st == s]
        c = d.source.value_counts()
        rows.append([e(nm(s)) if s != "All" else "All stores", n0(len(d)), n0(d.regular.sum())] + [n0(c.get(x, 0)) for x in (MOVE, WAREHOUSE, BRANCH, BUY)])
    story.append(T.table(["Store", "Nil items", "Regular (2+ bills/week)", MOVE, WAREHOUSE, BRANCH, BUY], rows, [26, 9, 12, 12, 12, 12, 12],
                         right=tuple(range(1, 7)), total=True))
    reg = nil[nil.regular]
    story += [P("Points to act on", H2)] + T.bullets([
        f"<b>Move before buying:</b> {cnt.get(MOVE, 0)} nil items lie in a branch that has not sold them in 90 days.",
        f"<b>Order from the warehouse first:</b> {cnt.get(WAREHOUSE, 0)} items are in a group warehouse.",
        f"<b>Regular sellers at zero:</b> {len(reg)} items sell on 2+ bills a week" + (": " + ", ".join(
            f"{e(short(r['name'], 22))} ({r.st})" for _, r in reg.head(15).iterrows()) if len(reg) else "") + ".",
        f"<b>Stopped selling:</b> {len(res['stopped'])} items had 3+ bills in 90 days but no sale in the last 30 days and no stock "
        "(listed in the Excel; check for re-coded items).",
    ])
    story.append(PageBreak())
    head = ["#", "Product", "MRP", "90d qty / bills", "30d qty", "Last sold", "Last bought (date, supplier, cost)", "Warehouse",
            "Other branches (stock, 90d sold)", "Best source"]
    for s in ctx["retail"]:
        d = nil[nil.st == s].head(top_n)
        if d.empty:
            continue
        story += [P(f"Nil stock \u2013 {e(nm(s))}", H3), P(f"{(nil.st == s).sum()} nil items; first {len(d)} shown, all in the Excel", SUB), Spacer(1, 2 * mm)]
        rows, shade = [], []
        for i, (_, r) in enumerate(d.iterrows()):
            lb = f"{dt(r.l_grndate)} \u00b7 {e(short(str(r.l_sname).title(), 26))}<br/>{rs(r.l_cost, 2)}" if pd.notna(r.l_grndate) else DASH
            oth = "<br/>".join((f"<b>{o[0]} {q(o[1])}</b> (no sale)" if o[2] == 0 else f"{o[0]} {q(o[1])} (sold {q(o[2])})") for o in r.branches) or DASH
            whs = "<br/>".join(f"{o[0]} {q(o[1])}" for o in r.wh_stock) or DASH
            if r.move:
                shade.append((i, 8))
            rows.append([str(i + 1), e(r["name"]) + (" <font color='#B4632A'><b>2+/wk</b></font>" if r.regular else ""),
                         f"{r.mrp:,.2f}" if pd.notna(r.mrp) else "", f"{q(r.q90)} / {int(r.b90)}", q(r.q30), dt(r.last_sold), lb, whs, oth, r.source])
        story += [T.table(head, rows, [3, 22, 6, 8, 5, 6, 21, 7, 19, 12], right=(2, 3, 4), shade=shade, pad=1.6), PageBreak()]

    # -------- 3. stock ageing
    story += T.title(f"Dead &amp; non-moving stock \u2013 {date}", "Stock on hand grouped by days since the last sale at that store. "
                     "Value at the store's own cost (stock \u00f7 sale unit \u00d7 cost), as the billing software values it.")
    core = ageing[ageing.band.isin(CORE)]
    tr = core[core.sell_q30 > 0]
    story.append(T.kpis([(lakh(ageing.value.sum()), "stock at cost", "g"), (lakh(ageing[ageing.band == BANDS[1]].value.sum()), "non-moving 91\u2013180 days", "c"),
                         (lakh(ageing[ageing.band.isin(BANDS[2:4])].value.sum()), "dead: over 180 days or no sale on record", "r"),
                         (lakh(ageing.exp_val.sum()), "expired, still in stock", "r"), (lakh(tr.value.sum()), "non-moving / dead that sells at another store \u2013 transfer", "g")]))
    story.append(Spacer(1, 3 * mm))
    rows = []
    for s in stores + ["All"]:
        x = ageing if s == "All" else ageing[ageing.st == s]
        rows.append([e(nm(s)) if s != "All" else "All", lakh(x.value.sum())] + [lakh(x[x.band == b].value.sum()) for b in BANDS] +
                    [lakh(x.exp_val.sum()), lakh(x.exp4_val.sum())])
    story.append(T.table(["Store", "Stock at cost", "Slow 31\u201390 d", "Non-moving 91\u2013180 d", "Dead > 180 d", "No sale on record",
                          "Received in 90 d, not sold", "Expired in stock", "Expires in 4 months"], rows, [22, 10, 9, 11, 9, 10, 11, 9, 10],
                         right=tuple(range(1, 9)), total=True))
    big = core[core.value >= 25000]
    story += [P("Points to act on", H2)] + T.bullets([
        f"<b>Transfer:</b> {len(tr)} non-moving / dead items ({lakh(tr.value.sum())}) sold at another store in the last 30 days.",
        f"<b>Return to supplier now:</b> {lakh(ageing.exp4_val.sum())} expires within 4 months.",
        f"<b>Expired stock on the shelf:</b> {lakh(ageing.exp_val.sum())} is past expiry and still counted as stock.",
        f"<b>Count the big ones:</b> {len(big)} non-moving / dead items are worth {RUPEE}25,000 or more each ({lakh(big.value.sum())}).",
    ])
    story.append(PageBreak())
    head = ["#", "Product", "Stock", "Value at cost", "Last sold", "Last received", "Days no sale", "Nearest expiry", "Expired / < 4 m", "Sells at (30d qty)", "Band"]
    for s in stores:
        x = core[core.st == s].sort_values("value", ascending=False)
        if x.empty:
            continue
        d = x.head(25)
        story += [P(f"Dead &amp; non-moving \u2013 {e(nm(s))}", H3), P(f"{len(x)} items, {lakh(x.value.sum())}; the 25 largest below, all in the Excel", SUB), Spacer(1, 2 * mm)]
        rows, shade = [], []
        for i, (_, r) in enumerate(d.iterrows()):
            ex = " / ".join(v for v in ((rs(r.exp_val) + " exp") if r.exp_val > 0 else "", (rs(r.exp4_val) + " < 4 m") if r.exp4_val > 0 else "") if v) or DASH
            if r.sells_at:
                shade.append((i, 9))
            rows.append([str(i + 1), e(r["name"]), q(r.stock / r.su), rs(r.value), dt(r.last_sold) or "none", dt(r.last_in) or DASH,
                         q(r.ds) if pd.notna(r.ds) else DASH, dt(r.exp_min) or DASH, ex, ", ".join(f"{o[0]} {q(o[3])}" for o in r.sells_at) or DASH,
                         r.band.split(" (")[0]])
        story += [T.table(head, rows, [3, 24, 6, 8, 6.5, 6.5, 6, 7, 10, 13, 10], right=(2, 3, 6), shade=shade, pad=1.6), PageBreak()]

    # -------- 4. rate difference
    out_ = rate[~rate.own]
    dear = rate[rate.extra > 0]
    whc = rate[rate.wh_cheaper]
    story += T.title(f"Rate difference \u2013 supplier bills, last {meta.get('rate_days', 90)} days",
                     "Each bill line compared with the lowest net rate any group store paid an outside supplier for the same item at the same MRP. "
                     "Warehouses buy on wholesale terms, so they are compared only with their own bills. Own warehouses are never counted.")
    story.append(T.kpis([(lakh(out_.v.sum()), f"bought from outside suppliers ({n0(len(out_))} lines)", "g"),
                         (rs(dear.extra.sum()), f"paid above the best rate ({dear.extra.sum() / max(1, out_.v.sum()):.2%})", "r"),
                         (n0(len(dear)), "bill lines above the best rate", "c"), (lakh(rate[rate.own].v.sum()), "bought from own warehouses", "g"),
                         (rs(((whc.cost - whc.w_cost) * whc.qty).sum()), f"paid outside above our own warehouse's rate ({len(whc)} lines)", "c")]))
    story.append(Spacer(1, 3 * mm))
    rows = []
    for s in stores + ["All"]:
        x = rate if s == "All" else rate[rate.st == s]
        xo = x[~x.own]
        rows.append([e(nm(s)) if s != "All" else "All", lakh(xo.v.sum()), rs(x.extra.sum()), f"{x.extra.sum() / max(1, xo.v.sum()):.2%}",
                     n0((x.extra > 0).sum()), lakh(x[x.own].v.sum())])
    left = T.table(["Store", "Outside purchases", "Above best", "%", "Lines", "Own warehouses"], rows, [26, 13, 13, 8, 8, 13],
                   right=(1, 2, 3, 4, 5), total=True, width=W * 0.49)
    sup = dear.groupby("sname").agg(extra=("extra", "sum"), lines=("extra", "size"), stores=("st", lambda x: ", ".join(sorted(set(x)))))
    sup = sup.join(out_.groupby("sname").v.sum().rename("v")).sort_values("extra", ascending=False).head(14)
    rows = [[e(short(k.title(), 30)), lakh(x.v), rs(x.extra), f"{x.extra / x.v:.1%}" if x.v else DASH, n0(x.lines), e(short(x.stores, 30))] for k, x in sup.iterrows()]
    right = T.table(["Supplier (top 14)", "Bought", "Above best", "%", "Lines", "Stores"], rows, [30, 10, 10, 7, 7, 22], right=(1, 2, 3, 4), width=W * 0.49)
    story += [T.side(left, right), P("Where the better rate was", H2)]
    story += T.bullets([f"<b>{k}:</b> {rs(x['sum'])} on {n0(x['size'])} lines"
                        for k, x in dear.groupby("kind").extra.agg(["sum", "size"]).sort_values("sum", ascending=False).iterrows()] +
                       ["The best rate may come with free goods or a large order; treat the figure as the most that could have been saved."], BODY)
    story.append(PageBreak())
    agg = dear.groupby(["st", "name", "mrp", "sname"]).agg(qty=("qty", "sum"), v=("v", "sum"), extra=("extra", "sum"), b_cost=("b_cost", "min"),
                                                           b_st=("b_st", "first"), b_sname=("b_sname", "first"), kind=("kind", "first"), n=("qty", "size")).reset_index()
    agg["rate"] = agg.v / agg.qty
    top = agg.sort_values("extra", ascending=False).head(50)
    story += [P(f"Largest amounts above the best rate (top {len(top)}, all lines in the Excel)", H3), Spacer(1, 2 * mm)]
    rows = [[str(i + 1), x.st, e(x["name"]), f"{x.mrp:,.2f}", e(short(x.sname.title(), 26)), f"{q(x.qty)} ({x.n})", f"{x.rate:,.2f}", f"{x.b_cost:,.2f}",
             f"{x.b_st} \u00b7 {e(short(str(x.b_sname).title(), 24))}", rs(x.extra), x.kind] for i, (_, x) in enumerate(top.iterrows())]
    story += [T.table(["#", "Store", "Product", "MRP", "Bought from", "Packs (bills)", "Avg net rate", "Best rate", "Best: store, supplier", "Above best", "Type"],
                      rows, [3, 5, 20, 6, 15, 6, 7, 7, 17, 7, 13], right=(3, 5, 6, 7, 9), pad=1.6), PageBreak()]

    # -------- 5. margin
    m = mg["months"]
    story += T.title("Margin", "Monthly sales and gross margin per store from the billing software's monthly statistics, and item margin on "
                     "sales of the last 90 days (sale amount net of discount and tax, against cost of sales).")
    if len(m):
        months = [pd.Timestamp(v) for v in sorted(m.m.dropna().unique())[-6:]]
        rows = []
        for s in stores:
            x = m[m.st == s].set_index("m")
            if x.empty:
                continue
            rows.append([e(nm(s))] + [(f"{lakh(x.loc[mm, 'sale'])}<br/><font color='#5E6B63'>{x.loc[mm, 'pct']:.1f}%</font>" if mm in x.index else DASH) for mm in months])
        tm = m[m.m.isin(months)].groupby("m")[["sale", "gp"]].sum()
        rows.append(["All"] + [f"{lakh(tm.loc[mm, 'sale'])}<br/>{tm.loc[mm, 'gp'] / tm.loc[mm, 'sale'] * 100:.1f}%" if mm in tm.index else DASH for mm in months])
        story.append(T.table(["Store"] + [pd.Timestamp(mm).strftime("%b %Y") for mm in months], rows, [22] + [12] * len(months),
                             right=tuple(range(1, len(months) + 1)), total=True))
    if mg["no_amount"]:
        story.append(P("No sale amounts in the synced data for: " + ", ".join(e(nm(s)) for s in mg["no_amount"]) + " (left out of margin).", SMALL))
    below = mg["below"]
    story += [P("Points to act on", H2)] + T.bullets([
        f"<b>Sold below cost:</b> {len(below)} store-items sold for less than their cost in the last 90 days ({rs(-below.gp.sum())}).",
        f"<b>Low margin:</b> {len(mg['low'])} store-items earned under 5% on {RUPEE}1,000+ of sales.",
    ])
    if len(below):
        rows = [[str(i + 1), r.st, e(r["name"]), q(r.q90), rs(r.amt90), rs(r.cost90), rs(r.gp), f"{r.pct:.1f}%"]
                for i, (_, r) in enumerate(below.head(30).iterrows())]
        story += [P("Sold below cost \u2013 largest 30", H4),
                  T.table(["#", "Store", "Product", "Qty 90 d", "Sales", "Cost", "Margin", "%"], rows, [3, 6, 30, 7, 9, 9, 9, 6], right=(3, 4, 5, 6, 7), pad=1.6)]
    story.append(PageBreak())

    # -------- 6. how to read
    defs = [["Nil item", "Stock 0 or below; 3+ bills in 90 days; sold at least once in the last 30 days. Stock under another code in the same store counts."],
            ["Move from branch", "Another branch holds the item and has not sold it in 90 days \u2013 the only case where stock is moved."],
            ["Stock bands", "Days since the last sale at that store: slow 31\u201390, non-moving 91\u2013180, dead over 180, no sale on record. "
                            "Items received in the last 90 days are shown apart as 'received, not sold'."],
            ["Best rate", "Lowest net rate (cost per pack after discount and free goods) paid to an outside supplier for the same item at the same MRP "
                          "(within 0.50) in the period. Rates under 60% / over 160% of the usual rate are treated as entry errors."],
            ["Own warehouses", "Suppliers matching the tenant's own-supplier setting. Shown, never counted as a loss."],
            ["Margin", "Store months: sale value and cost of sales from monthly statistics. Items: sale amount (net of discount and tax) minus cost of sales, last 90 days."],
            ["Matching", "Product codes differ between stores, so the same item elsewhere is matched by name."]]
    story += [P("How to read this report", H2), T.table(["Term", "Meaning"], [[a, b] for a, b in defs], [16, 84])]
    T.build(path, f"{tenant} Tenant Analysis {date}", f"{tenant} \u2013 Tenant Analysis {date} \u00b7 Nexora engine \u00b7 Confidential", story)
    return path
