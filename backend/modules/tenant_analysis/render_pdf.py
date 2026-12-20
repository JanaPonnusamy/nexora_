"""Tenant Analysis PDF: the shared report template (A4 landscape, green / copper
palette, Segoe UI) plus the section layout of one run.

Template pieces (Template.*) are reusable by any later report: title block,
KPI tiles, summary tables, detail tables with highlighted cells, bullet
"points to act on", definition tables, header band and footer.
"""
from __future__ import annotations

import copy
import io
import json
import os
import re
import uuid
from xml.sax.saxutils import escape

import pandas as pd
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import (BaseDocTemplate, CondPageBreak, Flowable, Frame, KeepTogether, PageBreak, PageTemplate, Paragraph, Spacer,
                                Table, TableStyle)

from modules.tenant_analysis.engine import (OC_GOT, OC_NOT_IN, OC_NOT_ORDERED, OC_OUTSIDE)
from modules.tenant_analysis.engine import BANDS, BUY, BRANCH, CORE, DEFAULT_SECTIONS, MOVE, SECTIONS, WAREHOUSE, month_span, shown_in, sopt, view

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


# ---------------------------------------------------------------- index page numbers
_PAGES = {}            # run token -> {report key: page}, filled while the PDF is laid out


class Mark(Flowable):
    """Zero-size marker: notes the page a report starts on."""

    def __init__(self, tok, key):
        super().__init__()
        self.tok, self.key = tok, key

    def wrap(self, aw, ah):
        return 0, 0

    def draw(self):
        _PAGES.setdefault(self.tok, {}).setdefault(self.key, self.canv.getPageNumber())


class PageNo(Flowable):
    """The page a report starts on (known on the second layout pass)."""

    def __init__(self, tok, key, w=14 * mm, h=8):
        super().__init__()
        self.tok, self.key, self.w, self.h = tok, key, w, h

    def wrap(self, aw, ah):
        return self.w, self.h

    def draw(self):
        n = _PAGES.get(self.tok, {}).get(self.key)
        self.canv.setFont(FB, 8)
        self.canv.setFillColor(GREEN)
        self.canv.drawRightString(self.w, 1, str(n) if n else "")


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
        data += [[c if isinstance(c, Flowable) else Paragraph(str(c), CELLR if i in right else CELL) for i, c in enumerate(r)] for r in rows]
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

    @staticmethod
    def build_indexed(path, title, foot, story, author="Nexora"):
        """Two layouts: the first (to memory) records where each report starts, the second writes the file with the
        index page numbers filled in."""
        again = copy.deepcopy(story)
        Template.build(io.BytesIO(), title, foot, story, author)
        Template.build(path, title, foot, again, author)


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
        if cur_sel:
            sub = (sub or "") + f" <b>Stores in this report:</b> {e(', '.join(nm(x) for x in cur_sel))}."
        return T.title(title, sub)
    story = []
    cur_sel = None

    # -------- 1. overview
    tok = uuid.uuid4().hex
    story += T.title(f"{e(tenant)} \u2013 Tenant Analysis {date}",
                     f"Tenant summary: {len(ctx['retail'])} stores" + (f" and {len(ctx['wh'])} warehouse" if ctx["wh"] else "") +
                     f". Stock as on {date}; sales and purchases {p90} unless a report states its own period. Built by the Nexora engine "
                     "from the head office's copy of each store's billing data. Long lists show a sample; the Excel holds every row.")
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

    # -------- 2. index: every report with its period, its main figure and its page
    story += T.title("Index", "The reports in this PDF, in the chosen order, with the main figure of each.")
    index_at = len(story)            # the table goes here once every report's figure is known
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
        em = int(sopt(rset, "ageing", "expiry_months", 4) or 4)
        mind, minv = int(sopt(rset, "ageing", "min_days", 91) or 0), float(sopt(rset, "ageing", "min_value", 0) or 0)
        story += sec_title("ageing", f"Dead &amp; non-moving stock and expiry \u2013 as on {date}", when=f"as on {date}", sub="Stock on hand grouped by how long it has not sold at that store, "
                           f"and stock that has expired or expires within {em} months. Value = what the stock cost the store.")
        core = ageing[ageing.band.isin(CORE)]
        tr = core[core.sell_q30 > 0]
        story.append(T.kpis([(lakh(ageing.value.sum()), "stock at cost", "g"), (lakh(ageing[ageing.band == BANDS[1]].value.sum()), "non-moving 91\u2013180 days", "c"),
                             (lakh(ageing[ageing.band.isin(BANDS[2:4])].value.sum()), "dead: over 180 days or no sale on record", "r"),
                             (lakh(ageing.exp_val.sum()), "expired, still in stock", "r"), (lakh(ageing.exp4_val.sum()), f"expires within {em} months", "c"),
                             (lakh(tr.value.sum()), "non-moving / dead that sells at another store \u2013 transfer", "g")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s in stores + ["All"]:
            x = ageing if s == "All" else ageing[ageing.st == s]
            rows.append([e(nm(s)) if s != "All" else "All", lakh(x.value.sum())] + [lakh(x[x.band == b].value.sum()) for b in BANDS] +
                        [lakh(x.exp_val.sum()), lakh(x.exp4_val.sum())])
        story.append(T.table(["Store", "Stock at cost", "Slow 31\u201390 d", "Non-moving 91\u2013180 d", "Dead > 180 d", "No sale on record",
                              "Received in 90 d, not sold", "Expired in stock", f"Expires in {em} months"], rows, [22, 10, 9, 11, 9, 10, 11, 9, 10],
                             right=tuple(range(1, 9)), total=True))
        big = core[core.value >= 25000]
        story += [P("Points to act on", H2)] + T.bullets([
            f"<b>Transfer:</b> {len(tr)} non-moving / dead items ({lakh(tr.value.sum())}) sold at another store in the last 30 days.",
            f"<b>Return to supplier now:</b> {lakh(ageing.exp4_val.sum())} expires within {em} months.",
            f"<b>Expired stock on the shelf:</b> {lakh(ageing.exp_val.sum())} is past expiry and still counted as stock.",
            f"<b>Count the big ones:</b> {len(big)} non-moving / dead items are worth {RUPEE}25,000 or more each ({lakh(big.value.sum())}).",
        ])
        exl = ageing[(ageing.exp4_val + ageing.exp_val) > 0].assign(xv=lambda d: d.exp4_val + d.exp_val).sort_values("xv", ascending=False).head(tn("ageing", 25))
        if len(exl):
            story += [P(f"Expired or expiring within {em} months \u2013 largest first (all in the Excel)", H2),
                      T.table(["#", "Store", "Product", "Nearest expiry", "Expired", f"Expires < {em} m", "Last sold", "Sells at (30d qty)"],
                              [[str(i + 1), r.st, e(short(r["name"], 40)), dt(r.exp_min) or DASH, rs(r.exp_val) if r.exp_val else DASH,
                                rs(r.exp4_val) if r.exp4_val else DASH, dt(r.last_sold) or "none", ", ".join(f"{o[0]} {q(o[3])}" for o in r.sells_at) or DASH]
                               for i, (_, r) in enumerate(exl.iterrows())], [3, 5, 34, 8, 8, 8, 7, 14], right=(4, 5), pad=1.4)]
        story.append(PageBreak())
        head = ["#", "Product", "Stock", "Value at cost", "Last sold", "Last received", "Days no sale", "Nearest expiry", f"Expired / < {em} m", "Sells at (30d qty)", "Band"]
        lst_ = ageing[ageing.band.isin(CORE + [BANDS[0], BANDS[4]]) & ((ageing.ds >= mind) | ageing.ds.isna()) & (ageing.value >= minv)]
        for s in stores:
            x = lst_[lst_.st == s].sort_values("value", ascending=False)
            if x.empty:
                continue
            d = x.head(tn("ageing", 25))
            story += [P(f"Not selling for {mind}+ days \u2013 {e(nm(s))}", H3),
                      P(f"{len(x)} items, {lakh(x.value.sum())}" + (f", each worth {rs(minv)}+" if minv else "") + f"; the {len(d)} largest below (sample), all in the Excel", SUB),
                      Spacer(1, 2 * mm)]
            rows, shade = [], []
            for i, (_, r) in enumerate(d.iterrows()):
                ex = " / ".join(v for v in ((rs(r.exp_val) + " exp") if r.exp_val > 0 else "", (rs(r.exp4_val) + f" < {em} m") if r.exp4_val > 0 else "") if v) or DASH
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
        sup = sup.join(out_.groupby("sname").v.sum().rename("v")).sort_values("extra", ascending=False)
        top_s, rest_s = sup.head(12), sup.iloc[12:]
        rows = [[e(short(k.title(), 30)), lakh(x.v), rs(x.extra), f"{x.extra / x.v:.1%}" if x.v else DASH, n0(x.lines), e(short(x.stores, 30))] for k, x in top_s.iterrows()]
        for lab, d_ in ([(f"Other suppliers ({len(rest_s)})", rest_s)] if len(rest_s) else []) + [("Total", sup)]:
            rows.append([lab, lakh(d_.v.sum()), rs(d_.extra.sum()), f"{d_.extra.sum() / d_.v.sum():.1%}" if d_.v.sum() else DASH, n0(d_.lines.sum()), ""])
        right = T.table(["Supplier", "Bought", "Above best", "%", "Lines", "Stores"], rows, [30, 10, 10, 7, 7, 22], right=(1, 2, 3, 4), width=W * 0.49, total=True)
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

    def _sisterbuy():
        nonlocal story
        sb = res.get("sisterbuy")
        if not sb:
            return
        it, ex = sb["items"], sb["expiry"]
        span = f"{pd.Timestamp(sb['d_from']):%d-%m-%Y} to {pd.Timestamp(sb['d_to']):%d-%m-%Y}"
        story += sec_title("sisterbuy", f"Bought while a sister store holds it unsold – {span}", when=span,
                           sub=f"Supplier bills of a store for an item another store of the group held unsold for {sb['idle_days']}+ days (or never sold), "
                               f"worth {rs(sb['min_value'])}+ at cost. Could have been transferred = the smaller of the amount bought and the sister's "
                               f"unsold value. Own warehouse and sister-store supply are not counted. Example: NMC bought Rs 3,000 of an item from a "
                               f"supplier while NMS held Rs 1,800 of it unsold for 120 days → Rs 1,800 could have come from NMS.")
        story.append(T.kpis([(lakh(it.buy_val.sum()), f"bought from suppliers ({n0(len(it))} store-items)", "r"),
                             (lakh(it.transfer.sum()), "could have been transferred", "r"),
                             (lakh(sb["distinct_idle"]), "sister stock lying unsold meanwhile", "c"),
                             (lakh(ex.near_val.sum()), f"unsold stock expiring in {sb['exp_days']} days that a sister kept buying", "r")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s_ in ctx["retail"] + ["All"]:
            x = it if s_ == "All" else it[it.st == s_]
            y = ex if s_ == "All" else ex[ex.st == s_]
            rows.append([e(nm(s_)) if s_ != "All" else "All stores", n0(len(x)), lakh(x.buy_val.sum()), lakh(x.transfer.sum()),
                         n0((x.buys >= 3).sum()), lakh(y.near_val.sum())])
        story.append(T.table(["Store", "Items bought", "Bought value", "Could transfer", "Bought 3+ times", "Own unsold stock expiring, sister bought"],
                             rows, [24, 10, 12, 12, 11, 18], right=(1, 2, 3, 4, 5), total=True))
        rows = [[str(i + 1), r.st, e(short(r["name"], 34)), n0(r.buys), rs(r.buy_val), e(short(r.others, 44)), rs(r.transfer)]
                for i, (_, r) in enumerate(it.head(tn("sisterbuy", 12)).iterrows())]
        story += [P("Largest – all items in the Excel", H2),
                  T.table(["#", "Store", "Product", "Bills", "Bought", "Sister stock unsold (cost, days no sale)", "Could transfer"], rows,
                          [3, 5, 28, 5, 9, 36, 9], right=(3, 4, 6), pad=1.5)]
        if len(ex):
            rows = [[str(i + 1), r.st, e(short(r["name"], 34)), rs(r.near_val), DASH if pd.isna(r.idle_days) else n0(r.idle_days), e(short(r.buyers, 44))]
                    for i, (_, r) in enumerate(ex.head(8).iterrows())]
            story += [CondPageBreak(30 * mm), P(f"Stock that became expiry while a sister store kept buying it (last {sb['exp_lookback']} days)", H2),
                      T.table(["#", "Store", "Product", "Expiring value", "Days no sale", "Bought by (bills, value)"], rows,
                              [3, 5, 30, 10, 8, 44], right=(3, 4), pad=1.5)]
        story.append(PageBreak())

    def _month():
        nonlocal story
        mc = res.get("month")
        if mc is None or mc.empty:
            return
        months = sorted(mc.m.unique())
        mspan = f"{pd.Period(months[0]).strftime('%b %Y')} to {pd.Period(months[-1]).strftime('%b %Y')}"
        story += sec_title("month", f"Month comparison \u2013 {mspan}", when=mspan, sub=
                           "Sales of each store month by month, with the group's margin % and purchases. Sales and margin from the billing "
                           "software's monthly figures; purchases = amount paid.")
        cur_p = pd.Timestamp(meta["asof"]).to_period("M")
        sts_ = [s_ for s_ in ctx["retail"] if (mc.st == s_).any()]
        whs_ = [s_ for s_ in ctx["wh"] if (mc.st == s_).any()]
        mcw = mc[mc.st.isin(whs_)]
        mc = mc[mc.st.isin(sts_)]
        rows = []
        for mm_ in months:
            x = mc[mc.m == mm_]
            sale, gp, pur = x.sale.sum(), x.gp.sum(), x.purchase.sum()
            rows.append([pd.Period(mm_).strftime("%b %Y") + (" (to date)" if pd.Period(mm_) == cur_p else "")] +
                        [lakh(x[x.st == s_].sale.sum()) for s_ in sts_] + [lakh(sale), f"{gp / sale * 100:.1f}%" if sale else DASH, lakh(pur)] +
                        [lakh(mcw[(mcw.m == mm_) & (mcw.st == w_)].sale.sum()) for w_ in whs_])
        tot_ = mc
        rows.append(["Total"] + [lakh(tot_[tot_.st == s_].sale.sum()) for s_ in sts_] +
                    [lakh(tot_.sale.sum()), f"{tot_.gp.sum() / tot_.sale.sum() * 100:.1f}%" if tot_.sale.sum() else DASH, lakh(tot_.purchase.sum())] +
                    [lakh(mcw[mcw.st == w_].sale.sum()) for w_ in whs_])
        story.append(T.table(["Month"] + [e(s_) for s_ in sts_] + ["All stores", "Margin %", "Store purchases"] + [f"{e(w_)} (warehouse) sales" for w_ in whs_], rows,
                             [12] + [9] * len(sts_) + [10, 7, 10] + [11] * len(whs_), right=tuple(range(1, len(sts_) + 4 + len(whs_))), total=True, pad=1.2))
        full = [mm_ for mm_ in months if pd.Period(mm_) < cur_p]
        if len(full) >= 2:
            a_, b_ = mc[mc.m == full[-2]], mc[mc.m == full[-1]]
            if a_.sale.sum():
                story += [Spacer(1, 2 * mm), P(f"{pd.Period(full[-1]).strftime('%b %Y')} vs {pd.Period(full[-2]).strftime('%b %Y')}: sales {(b_.sale.sum() / a_.sale.sum() - 1) * 100:+.1f}% "
                                               + "(" + ", ".join(f"{s_} {(b_[b_.st == s_].sale.sum() / a_[a_.st == s_].sale.sum() - 1) * 100:+.0f}%"
                                                                 for s_ in sts_ if a_[a_.st == s_].sale.sum()) + ").", BODY)]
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
        sts_ = sp.get("stores") or ctx["retail"]
        story += sec_title("suppliers", f"Suppliers \u2013 {span}", when=span, sub=
                           f"What the stores ({e(', '.join(sts_))}) bought from each supplier, largest first; smaller suppliers are added up in "
                           f"\u2018Other suppliers\u2019. Own warehouse and sister stores are one row each. Purchase = amount paid; "
                           "Discount = PTR value of the billed quantity minus the amount paid (free goods not counted as discount)." +
                           (f" Last column: how much of this supplier's buying {e(hd_short)} could also supply." if hd else ""))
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
        fd = lambda v: pd.Timestamp(v).strftime("%d-%m-%Y") if v else ""
        first_rg = True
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
            lim = 12 if key == "products" else 40
            rows = [[cell(x.get(c["key"]), c) for c in cols] for x in r["rows"][:lim]]
            if r.get("summary"):
                rows.append([cell(r["summary"].get(c["key"]), c) for c in cols])
            meta_ = r.get("meta", {})
            span_ = f"{fd(meta_.get('from'))} to {fd(meta_.get('to'))}"
            if first_rg:
                story += sec_title("rg", f"RG Life Sciences \u2013 {span_}", when=span_, sub=
                                   "RG products sold by each store (the warehouse's RG list matched to each store's own codes), with the top products below.")
                first_rg = False
            else:
                story += [P(f"Top {min(lim, len(r['rows']))} RG products of {len(r['rows'])} (all in the Excel)", H2)]
            right = tuple(i for i, c in enumerate(cols) if c.get("align", "right") == "right")
            story += [T.table([e(c["label"]) for c in cols], rows, [24 if c.get("align") == "left" and i > 0 else 9 for i, c in enumerate(cols)], right=right,
                              total=bool(r.get("summary")), pad=1.2), Spacer(1, 3 * mm)]
        story.append(PageBreak())

    def _ratechange():
        nonlocal story
        rc = res.get("ratechange")
        if rc is None:
            return
        cp = (res.get("periods") or {}).get("ratechange")
        pch = f"{pd.Timestamp(cp[0]):%d-%m-%Y} to {pd.Timestamp(cp[1]):%d-%m-%Y}" if cp else prate
        story += sec_title("ratechange", f"Rate change \u2013 same supplier, bills {pch}", when=pch, sub=
                           "The same supplier billed the same item (same MRP, same store) at a different rate than on its previous bill. "
                           "Paid more = the extra per pack \u00d7 packs on the later bill.")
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
                                      stores=("st", lambda x: ", ".join(sorted(set(x))))).sort_values("imp", ascending=False)
        top_s, rest_s = sup.head(12), sup.iloc[12:]
        rows = [[e(short(k.title(), 30)), n0(x.n), n0(x.same), rs(x.imp), e(short(x.stores, 26))] for k, x in top_s.iterrows()]
        for lab, d_ in ([(f"Other suppliers ({len(rest_s)})", rest_s)] if len(rest_s) else []) + [("Total", sup)]:
            rows.append([lab, n0(d_.n.sum()), n0(d_.same.sum()), rs(d_.imp.sum()), ""])
        right = T.table(["Supplier (most paid more)", "Increases", "Same PTR", "Paid more", "Stores"], rows, [30, 8, 8, 10, 20],
                        right=(1, 2, 3), width=W * 0.46, total=True)
        story += [T.side(left, right, 0.53), P("Points to act on", H2)] + T.bullets([
            f"<b>Same PTR, higher rate:</b> {(up.kind == 'Rate up, same PTR').sum()} increases came without a change in the company price "
            f"({rs(up[up.kind == 'Rate up, same PTR'].impact.sum())}) – the supplier cut the discount; ask for the earlier rate.",
            f"<b>Company price went up:</b> {(up.kind != 'Rate up, same PTR').sum()} increases follow a higher PTR ({rs(up[up.kind != 'Rate up, same PTR'].impact.sum())}).",
            f"<b>Check:</b> {len(chk)} changes of more than 40% are usually a wrong entry or a different pack size – listed in the Excel.",
        ], BODY)
        story.append(PageBreak())
        top_ = up.head(tn("ratechange", 40))
        if len(top_):
            story += [P(f"Largest rate increases (top {len(top_)}, all changes in the Excel)", H3), Spacer(1, 2 * mm)]
            rows = [[str(i + 1), x.st, e(short(x["name"], 34)), f"{x.mrp:,.2f}", e(short(x.sname.title(), 26)),
                     f"{dt(x.prev_grndate)} · {x.prev_rate:,.2f}", f"{dt(x.grndate)} · {x.rate:,.2f}", f"{x.pct:+.1f}%", q(x.units),
                     rs(x.impact), "same" if x.kind == "Rate up, same PTR" else f"{x.prev_ptr:,.2f} → {x.ptr:,.2f}" if pd.notna(x.ptr) and pd.notna(x.prev_ptr) else DASH]
                    for i, (_, x) in enumerate(top_.iterrows())]
            story += [T.table(["#", "Store", "Product", "MRP", "Supplier", "Previous bill · rate", "This bill · rate", "Change", "Packs",
                               "Paid more", "PTR"], rows, [3, 5, 22, 6, 15, 11, 11, 6, 5, 7, 9], right=(3, 7, 8, 9), pad=1.6), PageBreak()]

    def _rulebook():
        nonlocal story
        rules, ex = res.get("rules"), res.get("rule_example")
        story += sec_title("rulebook", "Order rule book \u2013 how the order quantity is set", sub=
                           "Every order line of a rule-book store is worked out the same way from the item's own sales of the last 90 days. "
                           "The settings below are the ones in use today; they are changed in Order settings.")
        if rules is not None and len(rules):
            rows = [[e(nm(r.st)), "Rule book" if str(r.engine).upper() == "RULEBOOK" else "Old order process", f"{int(r.window or 90)} days",
                     f"{int(r.min_days)} days" if pd.notna(r.min_days) else DASH, f"{int(r.max_days)} days" if pd.notna(r.max_days) else DASH,
                     f"{int(r.recency)} days" if pd.notna(r.recency) else DASH] for r in rules.itertuples()]
            story.append(T.table(["Store", "Order engine", "Sales window", "Min cover", "Max cover (order up to)", "Must have sold within"], rows,
                                 [26, 16, 12, 12, 16, 16], right=(2, 3, 4, 5)))
        story += [P("The rules, in order", H2)] + T.bullets([
            "<b>1. Who gets ordered:</b> the item sold in the sales window, sold within the last <i>recency</i> days, and sold again since it was last received.",
            "<b>2. How much the store needs (the largest of):</b> sale per day \u00d7 max cover days; the biggest single bill; the biggest day's sale; "
            "the average bill. So a slow item that one customer buys 10 at a time still gets 10.",
            "<b>3. Order:</b> need \u2212 stock in hand \u2212 confirmed pending supply, rounded up to whole packs (\u00f7 sale unit).",
            "<b>4. Rare movers:</b> an item that sells only now and then, with no stock, gets 1 pack marked \u2018manual review\u2019.",
            "<b>5. Not ordered:</b> no sale in the window, no sale in the recency days, nothing sold since the last receipt, or no sale unit set.",
        ], BODY)
        if ex:
            story += [KeepTogether([P(f"Worked example \u2013 {e(ex['name'])} at {e(nm(ex['st']))}", H2)] + T.bullets([
                f"Sold {q(ex['q90'])} units on {ex['b90']} bills in {ex['window']} days \u2192 {ex['per_day']:.2f} units a day.",
                f"Cover: {ex['per_day']:.2f} \u00d7 {ex['max_days']} max days = {ex['cover']:.1f}; biggest bill line {q(ex['mx'])}; average bill {ex['avg_bill']:.1f}. "
                f"Need = the largest = <b>{q(ex['gross'])} units</b>.",
                f"Stock {q(ex['stock'])} \u2192 order {q(ex['need'])} units \u00f7 sale unit {q(ex['su'])} = <b>{ex['packs']} pack{'s' if ex['packs'] != 1 else ''}</b>.",
            ], BODY))]
        story.append(PageBreak())

    def _aiqty():
        nonlocal story
        ai = res.get("ai") or {}
        m, ords, ex = ai.get("model"), ai.get("orders"), ai.get("example")
        story += sec_title("aiqty", "AI order qty \u2013 how it works", sub=
                           "The AI qty shown next to the rule-book qty in Procurement. It is a suggestion; the purchase manager decides.")
        story += T.bullets([
            "<b>1. Forecast:</b> a model trained on this group's own sales history (every product, week by week) predicts how many units will sell "
            "over the order's cover days. It looks at the last 7 / 28 / 91 / 365 days, same time last year, bills, biggest bills, days the item "
            "was out of stock and regular monthly customers.",
            "<b>2. Order:</b> forecast \u2212 stock \u2212 orders already placed and not yet received, in packs.",
            "<b>3. Buying habits:</b> rounded to the way the item is usually bought \u2013 the supplier's case or scheme (e.g. 10 + 1), "
            "the usual box, the billing unit.",
            "<b>4. Safety rules:</b> stock lasting 7+ days gets only a small top-up; never more than the biggest recent purchase; "
            "an item at zero stock gets at least 1 pack; regular monthly customers' quantity is kept in stock.",
        ], BODY)
        if m:
            story.append(P(f"<b>Model in use:</b> {e(m['version'])}, trained {dt(m['created'], '%d-%m-%Y')}"
                           + (" on this tenant's data" if m.get("own") else " on the group's data") + ".", BODY))
        if ords is not None and len(ords):
            rows = [[e(nm(r.st)), str(r.oid), n0(r.lines), n0(r.ai_packs), dt(r.at, "%d-%m-%Y %H:%M")] for r in ords.itertuples()]
            story += [P("Latest order scored per store", H2),
                      T.table(["Store", "Order", "Lines", "AI packs", "Scored"], rows, [26, 20, 10, 12, 16], right=(2, 3), width=W * 0.6)]
        if ex:
            try:
                d = json.loads(ex.get("detail") or "{}")
            except ValueError:
                d = {}
            pname = ctx["p"].set_index(["st", "pc"]).name.get((ex["st"], int(ex["pc"])), f"code {ex['pc']}") if len(ctx["p"]) else ""
            story += [KeepTogether([P(f"Worked example \u2013 {e(pname)} at {e(nm(ex['st']))}", H2)] + T.bullets([
                f"Sold {q(ex['s28'])} units in the last 28 days" + (f", {q(d.get('s91'))} in 91 days" if d.get("s91") is not None else "") + ".",
                f"Forecast for {int(ex['cover'] or 0)} days: <b>{float(ex['demand'] or 0):.1f} units</b>; stock {q(ex['stock'])}, on order {q(ex['pending'])}.",
                f"After rounding to the usual case / box and the safety rules: <b>AI qty {q(ex['ai'])} pack{'s' if float(ex['ai'] or 0) != 1 else ''}</b>"
                + (f" (rule-book qty for the same line: {q(d.get('org_units'))} units)" if d.get("org_units") is not None else "") + ".",
            ], BODY))]
        story.append(PageBreak())

    def _ordercycle():
        nonlocal story
        oc = res.get("ordercycle")
        if not oc:
            story += T.title("Last order cycle", "No order lines found in the order database for this tenant.") + [PageBreak()]
            return
        L, days, end = oc["lines"], oc["days"], oc["end"]
        dd = sorted(set(days.dt.strftime("%d-%m-%Y")))
        span = f"order of {' / '.join(dd)}, received up to {end:%d-%m-%Y}"
        story += sec_title("ordercycle", f"Last order cycle \u2013 {span}", when=span, sub=
                           "The last finished round of ordering: what was on each store's order list that day, what the purchase manager "
                           "assigned to a supplier, what came in by yesterday, and what is at zero stock now.")
        o_ = L[L.ordered]
        story.append(T.kpis([(n0(len(L)), "lines on the order lists", "g"), (n0(len(o_)), "assigned to a supplier", "g"),
                             (n0(int((L.cat == OC_GOT).sum())), "ordered and received", "g"), (n0(int((L.cat == OC_NOT_IN).sum())), "ordered, not received", "r"),
                             (n0(int((L.nil_now & ~L.received).sum())), "on the list, nothing came, at zero now", "r")]))
        story.append(Spacer(1, 3 * mm))
        rows = []
        for s_ in [x for x in stores if (L.st == x).any()] + ["All"]:
            d = L if s_ == "All" else L[L.st == s_]
            ou = oc["outside"]
            out_n = int(ou.lines.sum()) if s_ == "All" else int(ou.lines.get(s_, 0))
            rows.append([e(nm(s_)) if s_ != "All" else "All stores", dt(days.get(s_), "%d-%m") if s_ != "All" else "", n0(len(d)), n0(int(d.ordered.sum())),
                         n0(int((d.cat == OC_GOT).sum())), n0(int((d.cat == OC_NOT_IN).sum())), n0(int((d.cat == OC_NOT_ORDERED).sum())),
                         n0(int((d.cat == OC_OUTSIDE).sum())), n0(out_n), n0(int(d.nil_at_order.sum())), n0(int((d.nil_now & ~d.received).sum())),
                         n0(int(d.better.notna().sum()))])
        story.append(T.table(["Store", "Order day", "Lines", "Assigned", "Received", "Assigned, not received", "Not ordered", "Not ordered, received",
                              "Bought, not on this list", "At zero when ordered", "At zero now, nothing came", "Better discount elsewhere"],
                             rows, [18, 7, 6, 7, 7, 9, 8, 8, 8, 8, 9, 9], right=tuple(range(2, 12)), total=True))
        topn = tn("ordercycle", 25)
        miss = L[(L.cat == OC_NOT_IN)].sort_values(["nil_now", "b90"], ascending=[False, False]).head(topn)
        if len(miss):
            story += [CondPageBreak(45 * mm), P(f"Ordered, not received \u2013 most-sold first ({int((L.cat == OC_NOT_IN).sum())} lines, all in the Excel)", H2),
                      T.table(["#", "Store", "Product", "Packs ordered", "Supplier", "Stock when ordered", "Stock now", "90d bills"],
                              [[str(i + 1), r.st, e(short(r["name"], 40)), q(r.qty), e(short(str(r.osup or "").title(), 30)), q(r.stock_o), q(r.stock), n0(r.b90 or 0)]
                               for i, (_, r) in enumerate(miss.iterrows())], [3, 5, 34, 8, 22, 8, 7, 7], right=(3, 5, 6, 7), pad=1.4)]
        nil_ = L[L.nil_now & ~L.received & ~L.ordered].sort_values("b90", ascending=False).head(topn)
        if len(nil_):
            story += [CondPageBreak(45 * mm), P(f"On the list, not ordered and at zero now ({int((L.nil_now & ~L.received & ~L.ordered).sum())} lines)", H2),
                      T.table(["#", "Store", "Product", "Stock when ordered", "Stock now", "90d qty / bills", "Supplier stock lists"],
                              [[str(i + 1), r.st, e(short(r["name"], 40)), q(r.stock_o), q(r.stock), f"{q(r.q90)} / {n0(r.b90 or 0)}", offers(r.portal)]
                               for i, (_, r) in enumerate(nil_.iterrows())], [3, 5, 38, 9, 8, 10, 20], right=(3, 4, 5), pad=1.4)]
        bt = L[L.better.notna()].head(topn)
        if len(bt):
            story += [CondPageBreak(45 * mm), P(f"Better discount on another supplier's stock list ({int(L.better.notna().sum())} lines)", H2),
                      T.table(["#", "Store", "Product", "Packs", "Ordered from", "Its discount", "Better offer (stock)", "Discount"],
                              [[str(i + 1), r.st, e(short(r["name"], 38)), q(r.qty), e(short(str(r.osup or "").title(), 26)), f"{r.better[3]:.1f}%",
                                f"{e(r.better[0])} ({q(r.better[2])})", f"<b>{r.better[1]:.1f}%</b>"] for i, (_, r) in enumerate(bt.iterrows())],
                              [3, 5, 32, 6, 20, 8, 16, 8], right=(3, 5, 7), pad=1.4)]
        story.append(PageBreak())

    def key_figure(k):
        """(main figure, period) of a report for the index page."""
        r_ = res
        if k == "nil":
            npd = r_.get("nil_period")
            f_ = f"{n0(len(r_['nil']))} selling items at zero stock today"
            if npd:
                f_ += f"; {n0(int(npd['items'].nil_days.sum()))} store-days at zero"
                return f_, f"today; {pd.Timestamp(npd['d_from']):%d-%m-%Y} to {pd.Timestamp(npd['d_to']):%d-%m-%Y}"
            return f_, f"as on {date}"
        if k == "ageing":
            a = r_["ageing"]
            return f"{lakh(a[a.band.isin(BANDS[1:4])].value.sum())} not sold for 90+ days; {lakh(a.exp_val.sum())} expired in stock", f"as on {date}"
        if k == "excess":
            x = r_.get("excess")
            return (f"{lakh(x[~x.warehouse].excess_value.sum())} store stock above 30 days of need" if x is not None else DASH), f"as on {date}"
        if k == "month":
            x = r_.get("month")
            if x is None or x.empty:
                return DASH, ""
            ms = sorted(x.m.unique())
            return f"sales {lakh(x[x.st.isin(ctx['retail'])].sale.sum())} over {len(ms)} months", f"{pd.Period(ms[0]).strftime('%b %Y')} to {pd.Period(ms[-1]).strftime('%b %Y')}"
        if k == "salesman":
            sm = r_.get("salesman")
            if not sm:
                return DASH, ""
            t = sm["table"]
            return f"bills {n0(t.bills_prev.sum())} \u2192 {n0(t.bills_now.sum())}", f"{sm['prev'].strftime('%b %Y')} vs {sm['cur'].strftime('%b %Y')}"
        if k == "suppliers":
            sp = r_.get("suppliers")
            if not sp:
                return DASH, ""
            g = sp["all"]
            return (f"{lakh(g.purchase.sum())} bought, {g.discount.sum() / g.base.sum() * 100:.1f}% discount" if g.base.sum() else lakh(g.purchase.sum())), \
                f"{pd.Timestamp(sp['start']):%d-%m-%Y} to {pd.Timestamp(sp['end']):%d-%m-%Y}"
        if k == "rate":
            return f"{rs(r_['rate'].extra.sum())} paid above the best rate", prate
        if k == "ratechange":
            x = r_.get("ratechange")
            cp = (r_.get("periods") or {}).get("ratechange")
            up = x[x.kind.str.startswith("Rate up")] if x is not None and len(x) else None
            return (f"{rs(up.impact.sum())} paid more on {len(up)} rate increases" if up is not None else DASH), \
                (f"{pd.Timestamp(cp[0]):%d-%m-%Y} to {pd.Timestamp(cp[1]):%d-%m-%Y}" if cp else prate)
        if k == "margin":
            it = r_["margin"]["items"]
            return (f"{(it.amt90.sum() - it.cost90.sum()) / it.amt90.sum() * 100:.1f}% gross margin; {len(r_['margin']['below'])} items sold below cost"
                    if it.amt90.sum() else DASH), p90
        if k == "lowmargin":
            lm = r_.get("lowmargin")
            if not lm:
                return DASH, ""
            return f"{n0(len(lm['items']))} items in the chosen margin bands", f"{pd.Timestamp(lm['d_from']):%d-%m-%Y} to {pd.Timestamp(lm['d_to']):%d-%m-%Y}"
        if k == "rg":
            rg = r_.get("rg") or {}
            sm_ = (rg.get("summary") or {}).get("summary") or {}
            v = next((sm_.get(c) for c in ("sale_value", "sales", "amount", "net_sales") if sm_.get(c) is not None), None)
            meta_ = (rg.get("summary") or {}).get("meta") or {}
            per = f"{pd.Timestamp(meta_['from']):%d-%m-%Y} to {pd.Timestamp(meta_['to']):%d-%m-%Y}" if meta_.get("from") else ""
            return (f"RG sales {rs(v)}" if v is not None else "RG Life Sciences sales by store"), per
        if k == "ordercycle":
            oc = r_.get("ordercycle")
            if not oc:
                return DASH, ""
            L = oc["lines"]
            return (f"{n0(int((L.cat == OC_GOT).sum()))} of {n0(int(L.ordered.sum()))} ordered lines received; "
                    f"{n0(int((L.nil_now & ~L.received).sum()))} at zero now, nothing came"), f"order {', '.join(sorted(set(oc['days'].dt.strftime('%d-%m'))))}"
        if k == "rulebook":
            rl = r_.get("rules")
            if rl is not None and len(rl):
                return ", ".join(f"{r.st} {int(r.min_days)}/{int(r.max_days)} d" for r in rl.itertuples() if pd.notna(r.min_days)) or "order settings", "today"
            return "how the order quantity is worked out", "today"
        if k == "sisterbuy":
            sb = r_.get("sisterbuy")
            if not sb:
                return DASH, ""
            return (f"{lakh(sb['items'].transfer.sum())} of supplier buys could have come from a sister store's unsold stock",
                    f"{pd.Timestamp(sb['d_from']):%d-%m-%Y} to {pd.Timestamp(sb['d_to']):%d-%m-%Y}")
        if k == "aiqty":
            m = (r_.get("ai") or {}).get("model")
            return (f"model {e(m['version'])}" if m else "how the AI qty is worked out"), "today"
        return "", ""

    render = {"nil": _nil, "ageing": _ageing, "excess": _excess, "month": _month, "salesman": _salesman,
              "suppliers": _suppliers, "rate": _rate, "ratechange": _ratechange, "margin": _margin, "lowmargin": _lowmargin, "rg": _rg,
              "rulebook": _rulebook, "aiqty": _aiqty, "ordercycle": _ordercycle, "sisterbuy": _sisterbuy}
    rows = []
    for i, k in enumerate(secs):
        fig, per = key_figure(k)
        rows.append([str(i + 1), f"<b>{e(labels[k])}</b>", e(per), fig, PageNo(tok, k)])
    rows.append(["", "<b>How to read this report</b>", "", "Terms used in the reports", PageNo(tok, "_read")])
    story.insert(index_at, T.table(["#", "Report", "Period", "Main figure", "Page"], rows, [4, 30, 22, 52, 8], right=(4,), pad=3))
    acts = []
    if "nil" in secs:
        mv_ = int((res["nil"].source == MOVE).sum())
        acts.append(f"<b>Move before buying:</b> {mv_} items at zero stock lie in a branch that has not sold them in 90 days.")
        npd = res.get("nil_period")
        if npd:
            fq = npd["items"][npd["items"].frequent]
            acts.append(f"<b>Keep in stock:</b> {len(fq)} items that sell 2+ times a week ran out in the period \u2013 raise their minimum.")
    if "ageing" in secs:
        acts.append(f"<b>Expiry:</b> return or sell {lakh(res['ageing'].exp4_val.sum())} expiring soon; {lakh(res['ageing'].exp_val.sum())} has already expired.")
    if "rate" in secs:
        acts.append(f"<b>Rates:</b> {rs(res['rate'].extra.sum())} was paid above the best rate the group got for the same item \u2013 ask suppliers to match.")
    if "sisterbuy" in secs and res.get("sisterbuy"):
        acts.append(f"<b>Transfer before buying:</b> {lakh(res['sisterbuy']['items'].transfer.sum())} of supplier buys could have come from a sister store's unsold stock.")
    if "excess" in secs and res.get("excess") is not None:
        acts.append(f"<b>Excess:</b> {lakh(res['excess'][~res['excess'].warehouse].excess_value.sum())} of store stock is above 30 days of need \u2013 slow down orders.")
    if acts:
        story.insert(index_at + 1, KeepTogether([Spacer(1, 6 * mm), P("First things to act on", H2)] + T.bullets(acts)))
    res0 = res
    for k in secs:
        res = view(res0, k)
        cur_sel = res["stores_sel"]
        ctx, nil, ageing, rate, mg = res["ctx"], res["nil"], res["ageing"], res["rate"], res["margin"]
        stores = ctx["retail"] + ctx["wh"]
        at = len(story)
        story += [CondPageBreak(75 * mm), Mark(tok, k)]
        render[k]()
        # no half-empty pages: a page break inside or after a report only when the next block would not fit
        for i in range(at, len(story)):
            if isinstance(story[i], PageBreak):
                story[i] = CondPageBreak(60 * mm)
        story.append(Spacer(1, 6 * mm))
    res, ctx = res0, res0["ctx"]
    cur_sel = None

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
    story += [CondPageBreak(80 * mm), Mark(tok, "_read"), P("How to read this report", H2), T.table(["Term", "Meaning"], [[a, b] for a, b in defs], [16, 84])]
    T.build_indexed(path, f"{tenant} Tenant Analysis {date}", f"{tenant} \u2013 Tenant Analysis {date} \u00b7 Nexora engine \u00b7 Confidential", story)
    _PAGES.pop(tok, None)
    return path
