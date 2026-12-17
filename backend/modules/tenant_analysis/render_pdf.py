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

from modules.tenant_analysis.engine import BANDS, BUY, BRANCH, CORE, DEFAULT_SECTIONS, MOVE, SECTIONS, WAREHOUSE, month_span, shown_in, sopt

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
    rset = res.get("settings") or {}
    secs = [k for k in (res.get("sections") or list(DEFAULT_SECTIONS)) if shown_in(rset, k, "pdf")]
    labels = dict(SECTIONS)
    p90 = f"{(asof - pd.Timedelta(days=89)):%d-%m-%Y} to {date}"
    rp = (res.get("periods") or {}).get("rate")
    prate = (f"{pd.Timestamp(rp[0]):%d-%m-%Y} to {pd.Timestamp(rp[1]):%d-%m-%Y}" if rp else
             f"{(asof - pd.Timedelta(days=meta.get('rate_days', 90) - 1)):%d-%m-%Y} to {date}")
    tn = lambda key, default, name="top_n": max(1, int(sopt(rset, key, name, default)))

    def sec_title(key, title, sub=None, when=None):
        """A report's first-page title and intro; the saved wording (report settings) replaces the default, the period stays."""
        o = (rset.get("section_opts") or {}).get(key) or {}
        if o.get("title"):
            title = e(o["title"]) + (f" \u2013 {when}" if when else "")
        if o.get("intro"):
            sub = e(o["intro"]).replace("\n", "<br/>")
        return T.title(title, sub)
    story = []

    # -------- 1. overview
    story += T.title(f"{e(tenant)} \u2013 Tenant Analysis {date}",
                     "In this report: store summary, " + e(", ".join(labels[k] for k in secs)).replace("&amp;", "&amp;") +
                     ". Built by the Nexora engine from the head office's copy of each store's billing data (read only). "
                     f"Stock as on {date}; sales, purchases and rates {p90} unless a report states its own period. "
                     "Long lists show a sample (the first rows, set per report in Report settings); the Excel holds every row.")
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

    # -------- report sections (only the ones picked for this run)
    def offers(lst, n=3):
        lst = lst if isinstance(lst, list) else []
        return "<br/>".join(f"{e(o[0])} {q(o[1])}" for o in lst[:n]) + (f"<br/>+{len(lst) - n} more" if len(lst) > n else "") or DASH

    def _nil():
        nonlocal story
        today = sopt(rset, "nil", "today", True) not in (False, 0, "0", "false")
        npd = res.get("nil_period")
        has_days = "nil_days" in nil
        first = True
        if today:
            story += sec_title("nil", f"Nil stock today \u2013 as on {date}", when=f"as on {date}", sub=f"Items that sell (3+ bills in 90 days, sold in the last 30 days; sales {p90}) and are at zero stock now: "
                               "how long they have been at zero, where the group already holds the item and which suppliers list it in stock. "
                               "Each item is counted once, under its best source.")
            first = False
            cnt = nil.source.value_counts()
            withp = nil.portal.map(bool) if "portal" in nil else pd.Series(False, index=nil.index)
            story.append(T.kpis([(n0(len(nil)), "selling items at zero stock", "r"),
                                 (f"{nil.nil_days.median():.0f} days" if has_days and len(nil) else DASH, "typical time at zero so far (median)", "c"),
                                 (n0(cnt.get(MOVE, 0)), "move from a branch with no sale in 90 days", "g"),
                                 (n0(cnt.get(WAREHOUSE, 0)), "a warehouse holds it", "g"),
                                 (n0(withp.sum()), "a supplier's stock list shows it in stock", "g"),
                                 (n0(cnt.get(BUY, 0)), "nowhere in the group \u2013 buy", "c")]))
            story.append(Spacer(1, 3 * mm))
            rows = []
            for s_ in ctx["retail"] + ["All"]:
                d = nil if s_ == "All" else nil[nil.st == s_]
                c = d.source.value_counts()
                rows.append([e(nm(s_)) if s_ != "All" else "All stores", n0(len(d)), n0(d.regular.sum()),
                             (f"{d.nil_days.mean():.0f}" if has_days and len(d) else DASH), n0((d.nil_days > 7).sum()) if has_days else DASH]
                            + [n0(c.get(x, 0)) for x in (MOVE, WAREHOUSE, BRANCH, BUY)] + [n0(withp[d.index].sum())])
            story.append(T.table(["Store", "Nil items", "Regular (2+ bills/week)", "Avg days at zero", "Zero for 8+ days", MOVE, WAREHOUSE, BRANCH, BUY,
                                  "In a supplier's stock"], rows, [22, 7, 9, 8, 8, 10, 10, 10, 10, 9], right=tuple(range(1, 10)), total=True))
            reg = nil[nil.regular]
            story += [P("Points to act on", H2)] + T.bullets([
                f"<b>Move before buying:</b> {cnt.get(MOVE, 0)} nil items lie in a branch that has not sold them in 90 days.",
                f"<b>Order from the warehouse first:</b> {cnt.get(WAREHOUSE, 0)} items are in a group warehouse.",
                f"<b>Regular sellers at zero:</b> {len(reg)} items sell on 2+ bills a week" + (": " + ", ".join(
                    f"{e(short(r['name'], 22))} ({r.st}" + (f", {int(r.nil_days)} d" if has_days else "") + ")" for _, r in reg.head(15).iterrows()) if len(reg) else "") + ".",
                f"<b>Supplier stock lists:</b> {int(withp.sum())} nil items are in stock at a supplier (latest portal / mail stock list).",
                f"<b>Stopped selling:</b> {len(res['stopped'])} items had 3+ bills in 90 days but no sale in the last 30 days and no stock "
                "(listed in the Excel; check for re-coded items).",
            ])
            story.append(PageBreak())
            head = ["#", "Product", "MRP", "At zero since", "90d qty / bills", "Last sold", "Last bought (date, supplier, cost)", "Warehouse",
                    "Other branches (stock, 90d sold)", "Supplier stock lists", "Best source"]
            for s_ in ctx["retail"]:
                d = nil[nil.st == s_].head(tn("nil", top_n))
                if d.empty:
                    continue
                story += [P(f"Nil stock today \u2013 {e(nm(s_))}", H3), P(f"{(nil.st == s_).sum()} nil items; first {len(d)} shown (sample), all in the Excel", SUB), Spacer(1, 2 * mm)]
                rows, shade = [], []
                for i, (_, r) in enumerate(d.iterrows()):
                    lb = f"{dt(r.l_grndate)} \u00b7 {e(short(str(r.l_sname).title(), 24))}<br/>{rs(r.l_cost, 2)}" if pd.notna(r.l_grndate) else DASH
                    oth = "<br/>".join((f"<b>{o[0]} {q(o[1])}</b> (no sale)" if o[2] == 0 else f"{o[0]} {q(o[1])} (sold {q(o[2])})") for o in r.branches) or DASH
                    whs = "<br/>".join(f"{o[0]} {q(o[1])}" for o in r.wh_stock) or DASH
                    nd = int(r.nil_days) if has_days else 0
                    since_ = (f"{dt(r.nil_from)}<br/>" + ("today" if nd == 0 else f"{'over ' if r.nil_more else ''}{nd} day{'s' if nd != 1 else ''}")) if has_days else DASH
                    if r.move:
                        shade.append((i, 8))
                    if has_days and r.nil_days > 7:
                        shade.append((i, 3))
                    rows.append([str(i + 1), e(r["name"]) + (" <font color='#B4632A'><b>2+/wk</b></font>" if r.regular else ""),
                                 f"{r.mrp:,.2f}" if pd.notna(r.mrp) else "", since_, f"{q(r.q90)} / {int(r.b90)}", dt(r.last_sold), lb, whs, oth,
                                 offers(r.get("portal")), r.source])
                story += [T.table(head, rows, [3, 19, 5, 7, 7, 6, 16, 6, 14, 10, 9], right=(2, 4), shade=shade, pad=1.6), PageBreak()]
        if npd is not None and sopt(rset, "nil", "by_period", True) not in (False, 0, "0", "false"):
            it, sm = npd["items"], npd["summary"]
            span = f"{pd.Timestamp(npd['d_from']):%d-%m-%Y} to {pd.Timestamp(npd['d_to']):%d-%m-%Y}"
            days = (pd.Timestamp(npd["d_to"]) - pd.Timestamp(npd["d_from"])).days + 1
            fb = int(sopt(rset, "nil", "freq_bills", 6))
            intro = (f"Items that sell (at least {fb} bills in the 90 days to {date}) but were at zero stock on some days of the period "
                     f"({days} days), most frequent first. A day counts when the stock at the end of the day was 0 or below; the day stock is "
                     "rebuilt from the billing software's month opening stock and every purchase, sale, transfer and adjustment line, and a month "
                     "is used when its lines give the billing software's month-end stock. Bills missed = days at zero \u00d7 its bills per in-stock day. "
                     "Days to refill = from the day it ran out to the day stock came in. Sale lost = days at zero \u00d7 its sale per day "
                     "when in stock (estimate). Suggested minimum = sale per day \u00d7 (usual days to refill + 50%) \u2013 for the order rule book.")
            unc = npd.get("unchecked")
            if unc is not None and len(unc):
                intro += (f" {len(unc)} items whose bill and purchase lines do not match the month-end stock need a stock check first; "
                          "they are listed in the Excel (sheet \u2018Nil days \u2013 check stock\u2019).")
            if first:
                story += sec_title("nil", f"Nil stock days \u2013 {span}", when=span, sub=intro)
            else:
                story += T.title(f"Nil stock days \u2013 {span}", intro)
            avg_ref = (sm.refill * sm.refills).sum() / sm.refills.sum() if sm.refills.sum() else float("nan")
            story.append(T.kpis([(n0(int(it.nil_days.sum())), f"store-days at zero stock ({len(it)} items)", "r"),
                                 (n0(int(it.frequent.sum())), "of them sell on 2+ bills a week", "r"),
                                 (n0(int(it.times.sum())), "times an item ran out in the period", "c"),
                                 (f"{avg_ref:.1f} days" if pd.notna(avg_ref) else DASH, "average days to refill", "c"),
                                 (rs(it.lost_value.sum()), "sale lost while at zero (estimate)", "r")]))
            story.append(Spacer(1, 3 * mm))
            rows = [[e(nm(r.st)), n0(r["items"]), n0(r.store_days), n0(r.frequent), n0(r.frequent_days), n0(r.times), n0(r.refills),
                     f"{r.refill:.1f}" if pd.notna(r.refill) else DASH, n0(r.now_nil), rs(r.lost)] for _, r in sm.iterrows()]
            rows.append(["All stores", n0(sm["items"].sum()), n0(sm.store_days.sum()), n0(sm.frequent.sum()), n0(sm.frequent_days.sum()),
                         n0(sm.times.sum()), n0(sm.refills.sum()), f"{avg_ref:.1f}" if pd.notna(avg_ref) else DASH, n0(sm.now_nil.sum()), rs(sm.lost.sum())])
            story.append(T.table(["Store", "Items at zero some days", "Store-days at zero", "Frequent sellers (2+/wk)", "Their days at zero",
                                  "Times ran out", "Refills", "Avg days to refill", "At zero now", "Sale lost (est.)"],
                                 rows, [22, 9, 9, 9, 9, 8, 7, 8, 8, 10], right=tuple(range(1, 10)), total=True))
            fr_ = it[it.frequent].sort_values("lost_value", ascending=False)
            story += [P("Points to act on", H2)] + T.bullets([
                f"<b>Keep these in stock:</b> {len(fr_)} items sell on 2+ bills a week yet were at zero for {n0(fr_.nil_days.sum())} store-days" +
                (": " + ", ".join(f"{e(short(r['name'], 22))} ({r.st}, {int(r.nil_days)} d)" for _, r in fr_.head(12).iterrows()) if len(fr_) else "") + ".",
                f"<b>Raise the minimum:</b> the suggested minimum stock covers the usual refill time plus half; for the {len(fr_)} frequent "
                "sellers it is the number to load into the order rule book so they are ordered before they run out (all items in the Excel).",
                f"<b>Slow refills:</b> {int((it.refill_days > 7).sum())} items took over a week to come back after running out.",
                f"<b>Still at zero:</b> {int(it.now_nil.sum())} of these items are at zero stock today.",
            ])
            story.append(PageBreak())
            head = ["#", "Product", "90d qty / bills", f"Days at zero (of {days})", "Bills missed (est.)", "Times ran out", "Avg days to refill",
                    "At zero now since", "Sale / day in stock", "Sale lost (est.)", "Suggested min", "Supplier stock lists"]
            for s_ in ctx["retail"]:
                d = it[it.st == s_].head(tn("nil", 30, "top_n2"))
                if d.empty:
                    continue
                story += [P(f"Nil stock days \u2013 {e(nm(s_))}, {span}", H3),
                          P(f"{(it.st == s_).sum()} items; first {len(d)} by bills missed shown (sample), all in the Excel", SUB), Spacer(1, 2 * mm)]
                rows, shade = [], []
                for i, (_, r) in enumerate(d.iterrows()):
                    if r.nil_pct >= 30:
                        shade.append((i, 3))
                    rows.append([str(i + 1), e(r["name"]) + (" <font color='#B4632A'><b>2+/wk</b></font>" if r.frequent else ""),
                                 f"{q(r.q90)} / {int(r.b90)}", f"{int(r.nil_days)} ({r.nil_pct:.0f}%)", f"{r.bills_missed:,.1f}", n0(r.times),
                                 f"{r.refill_days:.1f}" if pd.notna(r.refill_days) else DASH, dt(r.nil_from) if r.now_nil else DASH,
                                 f"{r.per_day:,.2f}", rs(r.lost_value), q(r.keep_min), offers(r.get("portal"))])
                story += [T.table(head, rows, [3, 24, 8, 8, 6, 6, 7, 8, 7, 8, 6, 12], right=(2, 3, 4, 5, 6, 8, 9, 10), shade=shade, pad=1.6), PageBreak()]


    def _ageing():
        nonlocal story
        story += sec_title("ageing", f"Dead &amp; non-moving stock \u2013 as on {date}", when=f"as on {date}", sub="Stock on hand grouped by days since the last sale at that store. "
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
            d = x.head(tn("ageing", 25))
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


    def _rate():
        nonlocal story
        out_ = rate[~rate.own]
        dear = rate[rate.extra > 0]
        whc = rate[rate.wh_cheaper]
        story += sec_title("rate", f"Rate difference \u2013 supplier bills {prate}", when=prate, sub=
                         "Each outside bill line compared with the lowest net rate (after discount and free goods) any group store paid an outside supplier "
                         "for the same item at the same MRP in the same month. Warehouses buy on wholesale terms and are compared with their own bills. "
                         "Supply from the own warehouse and sister stores has its own column.")
        story.append(T.kpis([(lakh(out_.v.sum()), f"bought from outside suppliers ({n0(len(out_))} lines)", "g"),
                             (rs(dear.extra.sum()), f"paid above the best rate ({dear.extra.sum() / max(1, out_.v.sum()):.2%})", "r"),
                             (n0(len(dear)), "bill lines above the best rate", "c"), (lakh(rate[rate.own].v.sum()), "bought from own warehouse / sister stores", "g"),
                             (rs(((whc.cost - whc.w_cost) * whc.qty).sum()), f"paid outside above our own warehouse's rate ({len(whc)} lines)", "c")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s in stores + ["All"]:
            x = rate if s == "All" else rate[rate.st == s]
            xo = x[~x.own]
            rows.append([e(nm(s)) if s != "All" else "All", lakh(xo.v.sum()), rs(x.extra.sum()), f"{x.extra.sum() / max(1, xo.v.sum()):.2%}",
                         n0((x.extra > 0).sum()), lakh(x[x.own].v.sum())])
        left = T.table(["Store", "Outside purchases", "Above best", "%", "Lines", "Own warehouse / sister"], rows, [26, 13, 13, 8, 8, 13],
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
        top = agg.sort_values("extra", ascending=False).head(tn("rate", 50))
        story += [P(f"Largest amounts above the best rate (top {len(top)}, all lines in the Excel)", H3), Spacer(1, 2 * mm)]
        rows = [[str(i + 1), x.st, e(x["name"]), f"{x.mrp:,.2f}", e(short(x.sname.title(), 26)), f"{q(x.qty)} ({x.n})", f"{x.rate:,.2f}", f"{x.b_cost:,.2f}",
                 f"{x.b_st} \u00b7 {e(short(str(x.b_sname).title(), 24))}", rs(x.extra), x.kind] for i, (_, x) in enumerate(top.iterrows())]
        story += [T.table(["#", "Store", "Product", "MRP", "Bought from", "Packs (bills)", "Avg net rate", "Best rate", "Best: store, supplier", "Above best", "Type"],
                          rows, [3, 5, 20, 6, 15, 6, 7, 7, 17, 7, 13], right=(3, 5, 6, 7, 9), pad=1.6), PageBreak()]


    def _margin():
        nonlocal story
        m = mg["months"]
        mf_, mt_ = month_span(rset, "margin", asof)
        allm = [pd.Timestamp(v) for v in sorted(m.m.dropna().unique())]
        if mf_ is not None or mt_ is not None:
            allm = [v for v in allm if (mf_ is None or v.to_period("M") >= mf_) and (mt_ is None or v.to_period("M") <= mt_)]
        ms_ = allm if (mf_ is not None or mt_ is not None) else allm[-6:]
        story += sec_title("margin", f"Margin \u2013 {ms_[0]:%b %Y} to {ms_[-1]:%b %Y} by month; items {p90}" if ms_ else f"Margin \u2013 items {p90}", "Monthly sales and gross margin of the retail stores from the billing software's monthly statistics, and item margin on "
                         "sales of the last 90 days (sale amount net of discount and tax, against cost of sales). The warehouse supplies the stores at cost "
                         "and is shown on the summary page.")
        if len(m):
            months = ms_
            rows = []
            m = m[m.st.isin(ctx["retail"])]
            for s in ctx["retail"]:
                x = m[m.st == s].set_index("m")
                if x.empty:
                    continue
                rows.append([e(nm(s))] + [(f"{lakh(x.loc[mm, 'sale'])}<br/><font color='#5E6B63'>{x.loc[mm, 'pct']:.1f}%</font>" if mm in x.index else DASH) for mm in months])
            tm = m[m.m.isin(months)].groupby("m")[["sale", "gp"]].sum()
            rows.append(["All stores"] + [f"{lakh(tm.loc[mm, 'sale'])}<br/>{tm.loc[mm, 'gp'] / tm.loc[mm, 'sale'] * 100:.1f}%" if mm in tm.index else DASH for mm in months])
            story.append(T.table(["Store"] + [pd.Timestamp(mm).strftime("%b %Y") for mm in months], rows, [22] + [12] * len(months),
                                 right=tuple(range(1, len(months) + 1)), total=True))
        if mg["no_amount"]:
            story.append(P("No sale amounts in the synced data for: " + ", ".join(e(nm(s)) for s in mg["no_amount"]) + "; their margin shows once the amounts sync.", SMALL))
        below = mg["below"]
        story += [P("Points to act on", H2)] + T.bullets([
            f"<b>Sold below cost:</b> {len(below)} store-items sold for less than their cost in the last 90 days ({rs(-below.gp.sum())}).",
            f"<b>Low margin:</b> {len(mg['low'])} store-items earned under 5% on {RUPEE}1,000+ of sales.",
        ])
        bc = res.get("below_cost") or {}
        it_ = bc.get("items")
        if it_ is not None and len(it_):
            cnt = it_.assign(net=-it_.gp).groupby("cause").agg(n=("pc", "size"), loss=("net", "sum")).sort_values("loss", ascending=False)
            story += T.bullets([f"<b>{e(k)}:</b> {int(x.n)} items, {rs(x.loss)}" for k, x in cnt.iterrows()], BODY)
            story.append(PageBreak())
            story += T.title(f"Sold below cost \u2013 bills and causes, {p90}",
                             "The largest losses, with the bills, who billed them, the discount given against what the item's margin allows, the last change of "
                             "its purchase cost and the store's own change log (price / MRP / cost edits). Every bill line is in the Excel.")
            rows = []
            for i, r in enumerate(it_.head(tn("margin", 30)).itertuples()):
                log_ = e(short(r.change_log, 120)) if r.change_log else (DASH if bc.get("has_log") else "log syncing")
                cc = e(r.cost_check) if r.cost_check else ("on" if bc.get("has_log") else "log syncing")
                rows.append([str(i + 1), r.st, e(short(r.name, 30)), f"{int(r.bills)}<br/>{e(r.last_bill)} {dt(r.last)}", e(short(r.users, 22)),
                             e(r.disc), rs(-r.gp), f"<b>{e(r.cause)}</b><br/>{e(r.why)}", cc, e(r.cost_change) or DASH, log_])
            story.append(T.table(["#", "Store", "Product", "Bills / last bill", "Billed by", "Disc %", "Net loss 90 d", "Cause", "Below-cost block",
                                  "Purchase cost change", "Change log (store)"],
                                 rows, [3, 5, 14, 10, 8, 5, 6, 15, 12, 11, 11], right=(6,), pad=1.4))
            pr_ = ctx["p"]
            if "nocost" in pr_:
                nc = pr_[pr_.st.isin(ctx["retail"]) & (pd.to_numeric(pr_.nocost, errors="coerce").fillna(0) > 0)]
                story += [P("Items the billing software lets staff sell below cost", H2), P(
                    "The 'do not check cost in bill' switch on the product turns off the block on below-cost sales. " +
                    ", ".join(f"{e(nm(s))} {int((nc.st == s).sum())} ({int(((nc.st == s) & (nc.stock > 0)).sum())} in stock)" for s in ctx["retail"]) + ".", BODY)]
        elif len(below):
            rows = [[str(i + 1), r.st, e(r["name"]), q(r.q90), rs(r.amt90), rs(r.cost90), rs(r.gp), f"{r.pct:.1f}%"]
                    for i, (_, r) in enumerate(below.head(tn("margin", 30)).iterrows())]
            story += [P("Sold below cost \u2013 largest 30", H4),
                      T.table(["#", "Store", "Product", "Qty 90 d", "Sales", "Cost", "Margin", "%"], rows, [3, 6, 30, 7, 9, 9, 9, 6], right=(3, 4, 5, 6, 7), pad=1.6)]
        story.append(PageBreak())


    def _excess():
        nonlocal story
        ex = res.get("excess")
        if ex is None:
            return
        st_ = ex[~ex.warehouse]
        story += sec_title("excess", f"Excess stock \u2013 as on {date}", when=f"as on {date}", sub=f"Stock above 30 days of need. Keep = the largest of the average month, the last 30 days' sale "
                         f"and the biggest single bill line (sales {p90}). Example: monthly sale 200, biggest bill 30, stock 350 \u2192 keep 200, excess 150. "
                         "Items with no sale in 90 days are all excess. Value at the store's cost. Warehouses have their own table.")
        story.append(T.kpis([(lakh(st_.excess_value.sum()), "store stock above 30 days of need", "r"),
                             (lakh(st_[st_.q90 <= 0].excess_value.sum()), "of it with no sale in 90 days", "r"),
                             (lakh(ageing[~ageing.st.isin(ctx["wh"])].value.sum()), "store stock at cost", "g"),
                             (lakh(ex[ex.warehouse].excess_value.sum()), "warehouse stock above 30 days of its despatch", "c")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s_ in ctx["retail"] + ["All"]:
            x = st_ if s_ == "All" else st_[st_.st == s_]
            stock_v = ageing[ageing.st.isin(ctx["retail"] if s_ == "All" else [s_])].value.sum()
            rows.append([e(nm(s_)) if s_ != "All" else "All stores", lakh(stock_v), lakh(x.excess_value.sum()),
                         f"{x.excess_value.sum() / stock_v * 100:.0f}%" if stock_v else DASH, lakh(x[x.q90 <= 0].excess_value.sum()),
                         lakh(x[x.q90 > 0].excess_value.sum()), n0(len(x))])
        story.append(T.table(["Store", "Stock at cost", "Excess over 30 days", "% of stock", "No sale in 90 days", "Selling, over 30 days", "Items"],
                             rows, [24, 12, 12, 8, 12, 12, 8], right=tuple(range(1, 7)), total=True))
        w = ex[ex.warehouse]
        if len(w):
            rows = [[e(nm(s_)), lakh(ageing[ageing.st == s_].value.sum()), lakh(w[w.st == s_].excess_value.sum()), lakh(w[(w.st == s_) & (w.q90 <= 0)].excess_value.sum()),
                     n0((w.st == s_).sum())] for s_ in ctx["wh"]]
            story += [P("Warehouses \u2013 own table", H2),
                      T.table(["Warehouse", "Stock at cost", "Excess over 30 days", "No sale / despatch in 90 days", "Items"], rows, [24, 12, 12, 14, 8], right=(1, 2, 3, 4))]
        top = st_.head(tn("excess", 30))
        rows = [[str(i + 1), r.st, e(short(r["name"], 40)), q(r.monthly_avg), q(r.keep), q(r.stock), q(r.excess_units), rs(r.excess_value), r.status]
                for i, (_, r) in enumerate(top.iterrows())]
        story += [P("Largest excess items (stores) \u2013 all items in the Excel", H2),
                  T.table(["#", "Store", "Product", "Sale / month", "Keep", "Stock", "Excess", "Excess value", "Status"], rows,
                          [3, 5, 32, 8, 6, 6, 7, 9, 20], right=(3, 4, 5, 6, 7), pad=1.6), PageBreak()]

    def _month():
        nonlocal story
        mc = res.get("month")
        if mc is None or mc.empty:
            return
        months = sorted(mc.m.unique())
        mspan = f"{pd.Period(months[0]).strftime('%b %Y')} to {pd.Period(months[-1]).strftime('%b %Y')}"
        story += sec_title("month", f"Month comparison \u2013 {mspan} (to {date})", when=mspan, sub=
                         "Sales and margin from the billing software's monthly statistics; purchases = amount paid on the bill lines, "
                         "supply from the own warehouse and transfers included (the Excel gives that part in its own column).")
        for label, col in (("Sales", "sale"), ("Purchases", "purchase")):
            rows = []
            for s_ in stores + ["All"]:
                x = mc if s_ == "All" else mc[mc.st == s_]
                if x.empty:
                    continue
                g = x.groupby("m")[list(dict.fromkeys([col, "gp", "sale"]))].sum()
                cells = []
                for mm_ in months:
                    if mm_ not in g.index:
                        cells.append(DASH)
                        continue
                    v = g.loc[mm_, col]
                    extra_ = f"<br/><font color='#5E6B63'>{g.loc[mm_, 'gp'] / g.loc[mm_, 'sale'] * 100:.1f}%</font>" if col == "sale" and g.loc[mm_, "sale"] else ""
                    cells.append(lakh(v) + extra_)
                ch = DASH
                full = [mm_ for mm_ in months if mm_ < pd.Timestamp(meta["asof"]).to_period("M")]
                if len(full) >= 2 and full[-2] in g.index and full[-1] in g.index and g.loc[full[-2], col]:
                    ch = f"{(g.loc[full[-1], col] / g.loc[full[-2], col] - 1) * 100:+.1f}%"
                rows.append([e(nm(s_)) if s_ != "All" else "All"] + cells + [ch])
            heads = ["Store"] + [pd.Period(mm_).strftime("%b %Y") + (" (to date)" if pd.Period(mm_) == pd.Timestamp(meta["asof"]).to_period("M") else "") for mm_ in months] + ["Last full month vs before"]
            story += [P(label + (" and margin %" if col == "sale" else ""), H2),
                      T.table(heads, rows, [20] + [11] * len(months) + [11], right=tuple(range(1, len(months) + 2)), total=True)]
        story.append(PageBreak())

    def _salesman():
        nonlocal story
        sm = res.get("salesman")
        if not sm:
            story += T.title("Salesman bills & products", "No salesman data in the synced bills.") + [PageBreak()]
            return
        t, cur, prev, mb = sm["table"], sm["cur"], sm["prev"], sm["min_bills"]
        cl, pl = cur.strftime("%b %Y"), prev.strftime("%b %Y")
        story += sec_title("salesman", f"Salesman bills &amp; products \u2013 {pl} vs {cl}", when=f"{pl} vs {cl}", sub=
                         f"Counted in bills and products, not value. Salesman = the salesman picked on the bill. The tables list salesmen with {mb}+ bills in either month; "
                         "the store total covers every bill.")
        sp = sm.get("store_products")
        rows = []
        for s_ in stores:
            x = t[t.st == s_]
            if x.empty:
                continue
            pp_ = lambda per: (n0(sp[(sp.st == s_) & (sp.m == per.strftime("%Y-%m"))].products.sum()) if sp is not None else DASH)
            rows.append([e(nm(s_)), f"{int((x.bills_prev >= mb).sum())} / {int((x.bills_now >= mb).sum())}", n0(x.bills_prev.sum()), n0(x.bills_now.sum()),
                         f"{(x.bills_now.sum() / x.bills_prev.sum() - 1) * 100:+.0f}%" if x.bills_prev.sum() else DASH,
                         n0(x.lines_prev.sum()), n0(x.lines_now.sum()), pp_(prev), pp_(cur)])
        story.append(T.table(["Store", f"Salesmen {mb}+ bills {pl} / {cl}", f"Bills {pl}", f"Bills {cl}", "Change", f"Lines {pl}", f"Lines {cl}",
                              f"Products {pl}", f"Products {cl}"], rows, [20, 12, 9, 9, 7, 9, 9, 9, 9], right=tuple(range(1, 9))))
        story.append(PageBreak())
        for s_ in stores:
            x = t[t.st == s_]
            if x.empty:
                continue
            lst, small = x[x.listed], x[~x.listed]
            rows = [[e(r.salesman), n0(r.bills_prev), n0(r.bills_now), f"{r.change:+,.0f}", f"{r.change_pct:+.0f}%" if pd.notna(r.change_pct) else "new",
                     n0(r.lines_prev), n0(r.lines_now), n0(r.products_prev), n0(r.products_now), f"{r.share_pct:.0f}%" if pd.notna(r.share_pct) else DASH]
                    for r in lst.itertuples()]
            rows.append(["Total", n0(x.bills_prev.sum()), n0(x.bills_now.sum()), f"{x.change.sum():+,.0f}",
                         f"{(x.bills_now.sum() / x.bills_prev.sum() - 1) * 100:+.0f}%" if x.bills_prev.sum() else DASH,
                         n0(x.lines_prev.sum()), n0(x.lines_now.sum()), "", "", "100%"])
            story += [P(e(nm(s_)), H2), T.table(["Salesman (code)", f"Bills {pl}", f"Bills {cl}", "Change", "%", f"Lines {pl}", f"Lines {cl}",
                                                 f"Products {pl}", f"Products {cl}", f"Share {cl}"], rows, [26, 8, 8, 7, 6, 8, 8, 8, 8, 7],
                                                right=tuple(range(1, 10)), total=True, pad=1.6)]
            if len(small):
                story.append(P("Under %d bills in both months (in the total): " % mb + e(", ".join(f"{a} {int(b)}/{int(c)}" for a, b, c in
                                                                                              zip(small.salesman, small.bills_prev, small.bills_now))), SMALL))
        story.append(PageBreak())

    def _suppliers():
        nonlocal story
        sp = res.get("suppliers")
        if not sp or sp["all"].empty:
            return
        g, top_n_, tot_ = sp["all"], sp["top"], sp["total"]
        hd = bool(sp["high_pattern"])
        hd_short = " / ".join(dict.fromkeys(n.split()[0] for n in sp.get("hd_names") or [])) or "high-discount suppliers"
        span = f"{pd.Timestamp(sp['start']):%d-%m-%Y} to {pd.Timestamp(sp['end']):%d-%m-%Y}"
        story += sec_title("suppliers", f"Suppliers \u2013 all stores together, {span}", when=span, sub=
                         f"Purchases of the {len(ctx['retail'])} retail stores ({e(', '.join(ctx['retail']))}) supplier-wise, largest first; the smaller suppliers are "
                         f"added together in 'Other suppliers'. Supply from {e(sp.get('own_label', 'the own warehouse'))} (incl. transfers in) and from the sister stores is one row each. "
                         "<b>Purchase</b> = amount paid. <b>PTR value</b> = PTR \u00d7 billed (paid) quantity. <b>Discount</b> = PTR value \u2212 amount paid, the bill discount; "
                         "<b>Disc %</b> = discount \u00f7 PTR value. <b>Share</b> = the supplier's part of all store purchases." +
                         (f" The last column is the value of this supplier's items that {e(hd_short)} (the high-discount suppliers) also supply to our stores." if hd else ""))
        top_, rest = g.head(top_n_), g.iloc[top_n_:]
        rows = []
        for i, r in enumerate(top_.itertuples()):
            hdv = DASH if (r.own or r.is_hd) else (f"{lakh(r.hd_value)} ({r.hd_pct:.0f}%)" if r.hd_value > 0 else "")
            rows.append([str(i + 1), e(short(r.supplier, 46)), str(int(r.stores)), lakh(r.purchase), lakh(r.base),
                         lakh(r.discount), f"{r.disc_pct:.1f}%", f"{r.share_pct:.1f}%"] + ([hdv] if hd else []))

        def agg_row(label, d):
            base = d.base.sum()
            return [label[0], label[1], "", lakh(d.purchase.sum()), lakh(base), lakh(d.discount.sum()), f"{d.discount.sum() / base * 100:.1f}%" if base else DASH,
                    f"{d.purchase.sum() / tot_ * 100:.1f}%" if tot_ else DASH] + ([f"{lakh(d.hd_value.sum())} ({d.hd_value.sum() / d.purchase.sum() * 100:.0f}%)" if d.purchase.sum() else DASH] if hd else [])
        if len(rest):
            rows.append(agg_row(("", f"Other suppliers ({len(rest)})"), rest))
        rows.append(agg_row(("", "Total"), g))
        story.append(T.table(["#", "Supplier", "Stores", "Purchase (paid)", "PTR value", "Discount", "Disc %", "Share"] + ([f"Also at {e(hd_short)}"] if hd else []),
                             rows, [3, 36, 5, 10, 10, 9, 6, 6] + ([15] if hd else []), right=tuple(range(2, 9 if hd else 8)), total=True, pad=1.4))
        out_ = g[~g.own]
        pts = []
        if g.base.sum():
            pts.append(f"<b>Overall:</b> {g.discount.sum() / g.base.sum() * 100:.1f}% bill discount on {lakh(g.purchase.sum())} paid; "
                       f"outside suppliers {out_.discount.sum() / out_.base.sum() * 100:.1f}%" + "".join(
                           f", {e(r.supplier)} {r.disc_pct:.1f}%" for r in g[g.supplier == sp.get("own_label")].itertuples()) + "." if out_.base.sum() else "")
        if hd and len(g[g.is_hd]):
            pts.append(f"<b>{e(hd_short)}:</b> " + ", ".join(f"{e(short(r.supplier, 44))} {r.disc_pct:.1f}% on {lakh(r.purchase)}" for r in g[g.is_hd].itertuples()) + ".")
            big = out_[~out_.is_hd & (out_.purchase >= 100000) & (out_.hd_value > 0)].sort_values("hd_pct", ascending=False).head(6)
            pts.append(f"<b>Could move to {e(hd_short)}:</b> {lakh(out_.hd_value.sum())} of other suppliers' purchases are items they also supply"
                       + (": " + ", ".join(f"{e(short(r.supplier, 44))} {r.hd_pct:.0f}%" for r in big.itertuples()) if len(big) else "") + ".")
        if pts:
            story += [P("Points to act on", H2)] + T.bullets([x for x in pts if x], BODY)
        story.append(PageBreak())

    def _lowmargin():
        nonlocal story
        lm = res.get("lowmargin")
        if not lm:
            return
        it, bands = lm["items"], lm["bands"]
        span = f"{pd.Timestamp(lm['d_from']):%d-%m-%Y} to {pd.Timestamp(lm['d_to']):%d-%m-%Y}"
        blabel = dict((k, l) for k, l, *_r in bands)
        story += sec_title("lowmargin", f"Low margin products \u2013 {span}", when=span, sub=
                         "Store items whose gross margin in the period falls in the chosen bands: " + e(", ".join(blabel.values())) +
                         f". Retail stores, items with sales of {RUPEE}{lm['min_sale']:,.0f}+ in the period. Margin = sale without GST minus cost of sales, "
                         "on the sale. With each item: the discounts used, the MRPs billed, its purchase-cost changes in the period and the store's own "
                         "change log (price / MRP / cost / discount edits).")
        if it is None or it.empty:
            story += [P("No item in these bands for the period.", BODY), PageBreak()]
            return
        kp = []
        for k, l, *_r in bands:
            x = it[it.band == k]
            kp.append((n0(len(x)), f"{l}: sale {lakh(x.amt.sum())}, margin {rs(x.gp.sum())}", "r" if k == "neg" else "c"))
        story.append(T.kpis(kp[:5]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s_ in ctx["retail"] + ["All"]:
            x = it if s_ == "All" else it[it.st == s_]
            cells = []
            for k, *_r in bands:
                y = x[x.band == k]
                cells += [n0(len(y)), lakh(y.amt.sum())]
            gp, amt = x.gp.sum(), x.amt.sum()
            rows.append([e(nm(s_)) if s_ != "All" else "All stores"] + cells +
                        [n0(len(x)), lakh(amt), rs(gp), f"{gp / amt * 100:.1f}%" if amt else DASH, n0(int((x.cost_changes > 0).sum())),
                         n0(int((x.get("changes", 0) > 0).sum())) if "changes" in x else DASH, n0(int((x.err_lines > 0).sum()))])
        head = ["Store"]
        for k, l, *_r in bands:
            head += [f"{e(l)} items", "sale"]
        head += ["Items", "Sale", "Margin", "Margin %", "Cost changed", "Change log", "Cost keyed wrong"]
        story.append(T.table(head, rows, [18] + [6, 7] * len(bands) + [6, 7, 7, 6, 6, 6, 6], right=tuple(range(1, len(head))), total=True))
        story += [P("Points to act on", H2)] + T.bullets([
            f"<b>Cost keyed wrong:</b> {int((it.err_lines > 0).sum())} items had bill lines from a batch whose cost was above its PTR or equal to the MRP "
            "\u2013 their margin is understated; correct the batch cost first.",
            f"<b>Discount:</b> {int((it.dn > 1).sum())} items were billed at more than one discount rate in the period; "
            f"{int((it.dmax >= 15).sum())} reached 15% or more.",
            f"<b>Purchase cost moved:</b> {int((it.cost_changes > 0).sum())} items changed purchase cost in the period"
            + (f"; {int((it.get('changes', pd.Series(dtype=int)) > 0).sum())} have price / MRP / cost entries in the store's change log." if "changes" in it else "."),
        ], BODY)
        story.append(PageBreak())
        for k, l, *_r in bands:
            x = it[it.band == k].head(tn("lowmargin", 40))
            if x.empty:
                continue
            story += [P(f"{e(l)} \u2013 {n0(int((it.band == k).sum()))} items, largest sales first (all in the Excel)", H3), Spacer(1, 2 * mm)]
            rows = []
            for i, r in enumerate(x.itertuples()):
                log_ = e(short(getattr(r, "change_log", "") or "", 110)) or DASH
                rows.append([str(i + 1), r.st, e(short(r.name, 28)), n0(r.bills), rs(r.amt), rs(r.cos), rs(r.gp), f"{r.pct:.1f}%", e(r.discounts),
                             e(r.mrp_billed), e(short(r.purchase_cost, 70)), log_, n0(r.err_lines) if r.err_lines else ""])
            rows.append(["", "Total", "", n0(x.bills.sum()), rs(x.amt.sum()), rs(x.cos.sum()), rs(x.gp.sum()),
                         f"{x.gp.sum() / x.amt.sum() * 100:.1f}%" if x.amt.sum() else DASH, "", "", "", "", ""])
            story += [T.table(["#", "Store", "Product", "Bills", "Sale", "Cost", "Margin", "%", "Discounts used", "MRP billed", "Purchase cost in the period",
                               "Change log (store)", "Lines cost keyed wrong"],
                              rows, [3, 5, 15, 4, 6, 6, 6, 4, 8, 7, 17, 17, 5], right=(3, 4, 5, 6, 7, 12), total=True, pad=1.3),
                      PageBreak() if len(x) > 12 else Spacer(1, 5 * mm)]
        if not isinstance(story[-1], PageBreak):
            story.append(PageBreak())

    def _rg():
        nonlocal story
        rg = res.get("rg")
        if not rg:
            return
        if rg.get("error"):
            story += T.title("RG Life Sciences sales", "Not available for this tenant: " + e(rg["error"])) + [PageBreak()]
            return
        for key, title_ in (("summary", "store summary"), ("products", "products")):
            r = rg.get(key)
            if not r or not r.get("rows"):
                continue
            cols = r["columns"]
            def cell(v, c):
                if v is None or (isinstance(v, float) and pd.isna(v)):
                    return DASH
                f_ = c.get("format")
                if f_ == "money":
                    return rs(v)
                if f_ == "int":
                    return n0(v)
                if isinstance(v, float):
                    return f"{v:,.2f}"
                return e(v)
            rows = [[cell(x.get(c["key"]), c) for c in cols] for x in r["rows"][:40]]
            if r.get("summary"):
                rows.append([cell(r["summary"].get(c["key"]), c) for c in cols])
            meta_ = r.get("meta", {})
            fd = lambda v: pd.Timestamp(v).strftime("%d-%m-%Y") if v else ""
            story += sec_title("rg", f"RG Life Sciences \u2013 {title_}, {fd(meta_.get('from'))} to {fd(meta_.get('to'))}",
                          when=f"{title_}, {fd(meta_.get('from'))} to {fd(meta_.get('to'))}", sub=
                             "All retail stores, the warehouse's RG product list matched to each store's own codes." +
                             (f" First 40 of {len(r['rows'])} products shown, all in the Excel." if key == "products" and len(r["rows"]) > 40 else ""))
            right = tuple(i for i, c in enumerate(cols) if c.get("align", "right") == "right")
            story += [T.table([e(c["label"]) for c in cols], rows, [24 if c.get("align") == "left" and i > 0 else 9 for i, c in enumerate(cols)], right=right,
                              total=bool(r.get("summary")), pad=1.6), PageBreak()]

    def _ratechange():
        nonlocal story
        rc = res.get("ratechange")
        if rc is None:
            return
        story += T.title(f"Rate change – same supplier, bills {prate}",
                         "The net rate per pack of an item changed between two bills of the same supplier at the same store (same MRP). "
                         "Impact = change × packs on the later bill (+ = paid more than at the previous rate). Outside suppliers only.")
        up = rc[rc.kind.str.startswith("Rate up")]
        down = rc[rc.kind == "Rate down"]
        sch = rc[rc.kind.str.startswith("Scheme")]
        chk = rc[rc.kind.str.startswith("Check")]
        story.append(T.kpis([(n0(len(rc)), "bill lines with a changed rate", "c"),
                             (rs(up.impact.sum()), f"paid more: {len(up)} rate increases", "r"),
                             (rs(-down.impact.sum()), f"saved: {len(down)} rate decreases", "g"),
                             (n0(len(sch)), "scheme (free goods) changes", "c"),
                             (n0(len(chk)), "changes over 40% – check entry / pack size", "r")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s_ in ctx["retail"] + ctx["wh"] + ["All"]:
            d = rc if s_ == "All" else rc[rc.st == s_]
            if s_ != "All" and d.empty:
                continue
            u, dn = d[d.kind.str.startswith("Rate up")], d[d.kind == "Rate down"]
            rows.append([e(nm(s_)) if s_ != "All" else "All", n0(len(u)), rs(u.impact.sum()), n0((d.kind == "Rate up, same PTR").sum()),
                         n0(len(dn)), rs(-dn.impact.sum()), n0(d.kind.str.startswith("Scheme").sum()), n0(d.kind.str.startswith("Check").sum())])
        left = T.table(["Store", "Increases", "Paid more", "of it same PTR", "Decreases", "Saved", "Scheme", "Check"], rows,
                       [24, 9, 10, 9, 9, 10, 8, 7], right=tuple(range(1, 8)), total=True, width=W * 0.52)
        sup = up.groupby("sname").agg(n=("impact", "size"), imp=("impact", "sum"), same=("kind", lambda v: (v == "Rate up, same PTR").sum()),
                                      stores=("st", lambda x: ", ".join(sorted(set(x))))).sort_values("imp", ascending=False).head(12)
        rows = [[e(short(k.title(), 30)), n0(x.n), n0(x.same), rs(x.imp), e(short(x.stores, 26))] for k, x in sup.iterrows()]
        right = T.table(["Supplier (most paid more)", "Increases", "Same PTR", "Paid more", "Stores"], rows, [30, 8, 8, 10, 20],
                        right=(1, 2, 3), width=W * 0.46)
        story += [T.side(left, right, 0.53), P("Points to act on", H2)] + T.bullets([
            f"<b>Same PTR, higher rate:</b> {(up.kind == 'Rate up, same PTR').sum()} increases came without a change in the company price "
            f"({rs(up[up.kind == 'Rate up, same PTR'].impact.sum())}) – the supplier cut the discount; ask for the earlier rate.",
            f"<b>Company price went up:</b> {(up.kind != 'Rate up, same PTR').sum()} increases follow a higher PTR ({rs(up[up.kind != 'Rate up, same PTR'].impact.sum())}).",
            f"<b>Check:</b> {len(chk)} changes of more than 40% are usually a wrong entry or a different pack size – listed in the Excel.",
        ], BODY)
        story.append(PageBreak())
        top_ = up.head(43)
        if len(top_):
            story += [P(f"Largest rate increases (top {len(top_)}, all changes in the Excel)", H3), Spacer(1, 2 * mm)]
            rows = [[str(i + 1), x.st, e(short(x["name"], 34)), f"{x.mrp:,.2f}", e(short(x.sname.title(), 26)),
                     f"{dt(x.prev_grndate)} · {x.prev_rate:,.2f}", f"{dt(x.grndate)} · {x.rate:,.2f}", f"{x.pct:+.1f}%", q(x.units),
                     rs(x.impact), "same" if x.kind == "Rate up, same PTR" else f"{x.prev_ptr:,.2f} → {x.ptr:,.2f}" if pd.notna(x.ptr) and pd.notna(x.prev_ptr) else DASH]
                    for i, (_, x) in enumerate(top_.iterrows())]
            story += [T.table(["#", "Store", "Product", "MRP", "Supplier", "Previous bill · rate", "This bill · rate", "Change", "Packs",
                               "Paid more", "PTR"], rows, [3, 5, 22, 6, 15, 11, 11, 6, 5, 7, 9], right=(3, 7, 8, 9), pad=1.6), PageBreak()]

    render = {"nil": _nil, "ageing": _ageing, "excess": _excess, "month": _month, "salesman": _salesman,
              "suppliers": _suppliers, "rate": _rate, "ratechange": _ratechange, "margin": _margin, "lowmargin": _lowmargin, "rg": _rg}
    for k in secs:
        render[k]()

    # -------- 6. how to read
    defs = [["Nil item", "Stock 0 or below; 3+ bills in 90 days; sold at least once in the last 30 days. Stock under another code in the same store counts."],
            ["Days at zero", "Day stock rebuilt from today's stock and every purchase, sale, transfer and adjustment line; a day counts when the "
                             "stock at its end was 0 or below. Days to refill = from running out to the next stock in."],
            ["Supplier stock lists", "The supplier's own stock list as last read (portal harvest or mail import), matched to the item by name."],
            ["Move from branch", "Another branch holds the item and has not sold it in 90 days \u2013 the only case where stock is moved."],
            ["Stock bands", "Days since the last sale at that store: slow 31\u201390, non-moving 91\u2013180, dead over 180, no sale on record. "
                            "Items received in the last 90 days have their own band, 'received, not sold'."],
            ["Best rate", "Lowest net rate (cost per pack after discount and free goods) paid to an outside supplier for the same item at the same MRP "
                          "(within 0.50) in the same month. Rates under 60% / over 160% of the usual rate are treated as entry errors."],
            ["Own warehouse / sister stores", "Supply from the tenant's own warehouse (incl. transfers in) and from the other group stores. "
                                              "Shown in its own rows and columns; rates are compared among outside suppliers."],
            ["Purchase value", "Amount paid = net cost per received unit \u00d7 (paid + free units)."],
            ["Supplier discount", "PTR \u00d7 billed (paid) quantity minus the amount paid. Disc % = discount \u00f7 PTR value."],
            ["Low margin", "Gross margin of a store item over the chosen period: sale without GST minus cost of sales, divided by the sale. "
                           "Bands: negative, 0\u20132%, 2\u20135%, 5\u201310%."],
            ["Excess", "Stock above 30 days of need; keep = largest of the average month, the last 30 days and the biggest single bill line."],
            ["Margin", "Store months: sale value and cost of sales from monthly statistics. Items: sale amount (net of discount and tax) minus cost of sales, last 90 days."],
            ["Matching", "Product codes differ between stores, so the same item elsewhere is matched by name."]]
    story += [P("How to read this report", H2), T.table(["Term", "Meaning"], [[a, b] for a, b in defs], [16, 84])]
    T.build(path, f"{tenant} Tenant Analysis {date}", f"{tenant} \u2013 Tenant Analysis {date} \u00b7 Nexora engine \u00b7 Confidential", story)
    return path
