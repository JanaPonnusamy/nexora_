"""Page kit (A4 landscape, one topic per page, never carried over, never half empty). Copied from the SMS review kit."""
import re
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.units import mm
from reportlab.lib import colors
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.enums import TA_RIGHT, TA_CENTER
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfbase.pdfmetrics import registerFontFamily
from reportlab.platypus import (BaseDocTemplate, Frame, PageTemplate, Paragraph, Table, TableStyle, Spacer, PageBreak,
                                KeepInFrame, Image, Flowable)

pdfmetrics.registerFont(TTFont("UI", r"C:\Windows\Fonts\segoeui.ttf"))
pdfmetrics.registerFont(TTFont("UIB", r"C:\Windows\Fonts\segoeuib.ttf"))
pdfmetrics.registerFont(TTFont("UIL", r"C:\Windows\Fonts\segoeuil.ttf"))
registerFontFamily("UI", normal="UI", bold="UIB", italic="UI", boldItalic="UIB")

PAGE = landscape(A4)
PW, PH = PAGE
MX, MT, MB = 13 * mm, 13 * mm, 12 * mm
W = PW - 2 * MX
H = PH - MT - MB

INK = colors.HexColor("#1F2A24"); MUTED = colors.HexColor("#5E6B63")
GREEN = colors.HexColor("#1E5B45"); GREEN_L = colors.HexColor("#E3EFE8"); GREEN_M = colors.HexColor("#9CC3AE")
COPPER = colors.HexColor("#B4632A"); COPPER_L = colors.HexColor("#F8E9DC")
RED = colors.HexColor("#A83242"); RED_L = colors.HexColor("#F6DFE2")
SAND = colors.HexColor("#F5F2EA"); RULE = colors.HexColor("#D9D3C4"); PLUM = colors.HexColor("#6B3F5E"); PLUM_L = colors.HexColor("#EFE4EC")

S = lambda **k: ParagraphStyle("x", fontName=k.pop("font", "UI"), fontSize=k.pop("size", 8.4), leading=k.pop("lead", 11), textColor=k.pop("color", INK), **k)
TITLE = S(font="UIB", size=17, lead=20, color=GREEN)
SUB = S(size=8.8, lead=11.5, color=MUTED)
H3 = S(font="UIB", size=9.6, lead=12, color=GREEN, spaceAfter=2)
BODY = S(size=8.4, lead=11.2)
SMALL = S(size=7.2, lead=9.2, color=MUTED)
CELL = S(size=7.3, lead=8.9); CELLR = S(size=7.3, lead=8.9, alignment=TA_RIGHT); CELLB = S(font="UIB", size=7.3, lead=8.9)
HEAD = S(font="UIB", size=7.3, lead=8.9, color=colors.white); HEADR = S(font="UIB", size=7.3, lead=8.9, color=colors.white, alignment=TA_RIGHT)
import json, os
import _env
PG_FILE = os.path.join(_env.WORK, "pages.json")
PG = json.load(open(PG_FILE)) if os.path.exists(PG_FILE) else {}


def fix(s):
    """'§key' -> that report's page number (from the previous build pass)."""
    return re.sub(r"§(\w+)", lambda m: str(PG.get(m.group(1), "?")), s) if isinstance(s, str) else s


HEADER = "NATHAN MEDICALS"
FOOT = "Nathan Medicals · Deep stock, customer and purchase analysis · Nexora engine, head-office copy of each store (read only)"


def rs(v, d=0):
    if v is None or v != v:
        return "–"
    neg = v < 0; v = abs(v)
    whole, _, frac = f"{v:,.{d}f}".partition(".")
    whole = whole.replace(",", "")
    if len(whole) > 3:
        whole = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", whole[:-3])) + "," + whole[-3:]
    return ("-" if neg else "") + "\u20b9" + whole + ("." + frac if frac else "")


def lakh(v, d=2):
    return f"\u20b9{v / 1e5:,.{d}f} L"


def num(v, d=0):
    if v is None or v != v:
        return "–"
    s = f"{abs(v):,.{d}f}"
    whole, _, frac = s.partition(".")
    whole = whole.replace(",", "")
    if len(whole) > 3:
        whole = ",".join(re.findall(r"\d{1,2}(?=(?:\d{2})*$)", whole[:-3])) + "," + whole[-3:]
    return ("-" if v < 0 else "") + whole + ("." + frac if frac else "")


def short(s, n):
    s = re.sub(r"\s+", " ", str(s if s is not None else "")).strip()
    return s if len(s) <= n else s[: n - 1].rstrip() + "\u2026"


def d8(x):
    try:
        return x.strftime("%d-%m-%y")
    except Exception:
        return "–"


def P(t, st=BODY):
    return Paragraph(fix(t), st)


def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def table(head, rows, widths, right=(), extra=None, bold_last=False):
    assert min(widths) > 12, f"column too narrow in table {head}: {[round(w) for w in widths]}"
    data = [[Paragraph(h, HEADR if i in right else HEAD) for i, h in enumerate(head)]]
    for r in rows:
        data.append([c if isinstance(c, Flowable) else Paragraph(fix(esc(str(c))), CELLR if i in right else CELL) for i, c in enumerate(r)])
    t = Table(data, colWidths=widths, repeatRows=1)
    st = [("BACKGROUND", (0, 0), (-1, 0), GREEN), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
          ("TOPPADDING", (0, 0), (-1, -1), 2.2), ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
          ("LEFTPADDING", (0, 0), (-1, -1), 3), ("RIGHTPADDING", (0, 0), (-1, -1), 3), ("LINEBELOW", (0, 1), (-1, -1), 0.4, RULE)]
    st += [("BACKGROUND", (0, i), (-1, i), SAND) for i in range(2, len(data), 2)]
    if bold_last:
        st += [("BACKGROUND", (0, len(data) - 1), (-1, len(data) - 1), GREEN_L), ("LINEABOVE", (0, len(data) - 1), (-1, len(data) - 1), 0.8, GREEN)]
    t.setStyle(TableStyle(st + (extra or [])))
    return t


def fill_table(head, rows, widths, max_h, right=(), extra=None, min_rows=3):
    """As many rows as fit in max_h (rows are already in priority order)."""
    rows = list(rows)[:60]
    fits = lambda n: table(head, rows[:n], widths, right, extra).wrap(sum(widths), 10000)[1] <= max_h
    lo, hi = min(min_rows, len(rows)), len(rows)
    if fits(hi):
        lo = hi
    else:
        while hi - lo > 1:          # lo fits (or is the minimum), hi does not
            mid = (lo + hi) // 2
            if fits(mid):
                lo = mid
            else:
                hi = mid
    return table(head, rows[:lo], widths, right, extra), lo


def kpis(items, width=W):
    inner, styles = [], []
    for i, (big, small, tone) in enumerate(items):
        fg, bg = {"g": (GREEN, GREEN_L), "c": (COPPER, COPPER_L), "r": (RED, RED_L), "p": (PLUM, PLUM_L)}[tone]
        t = Table([[Paragraph(fix(big), S(font="UIB", size=14, lead=16.5, color=fg))], [Paragraph(fix(small), S(size=7.3, lead=9))]],
                  colWidths=[width / len(items) - 12])
        t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                               ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
        inner.append(t); styles.append(("BACKGROUND", (i, 0), (i, 0), bg))
    t = Table([inner], colWidths=[width / len(items)] * len(items))
    t.setStyle(TableStyle(styles + [("LEFTPADDING", (0, 0), (-1, -1), 6), ("TOPPADDING", (0, 0), (-1, -1), 6), ("BOTTOMPADDING", (0, 0), (-1, -1), 6),
                                    ("VALIGN", (0, 0), (-1, -1), "TOP"), ("LINEAFTER", (0, 0), (-2, 0), 3, colors.white)]))
    return t


def box(title, items, width, tone="g", numbered=False):
    fg, bg = {"g": (GREEN, GREEN_L), "c": (COPPER, COPPER_L), "r": (RED, RED_L), "s": (INK, SAND), "p": (PLUM, PLUM_L)}[tone]
    rows = [[Paragraph(title, S(font="UIB", size=9.2, lead=11.5, color=fg))]]
    for i, it in enumerate(items):
        if isinstance(it, Flowable):
            rows.append([it])
        else:
            mark = f"{i + 1}." if numbered else "\u2022"
            rows.append([Paragraph(f"<font color='#{fg.hexval()[2:]}'><b>{mark}</b></font>&nbsp; {fix(it)}", S(size=8, lead=10.6, leftIndent=10, firstLineIndent=-10))])
    t = Table(rows, colWidths=[width])
    t.setStyle(TableStyle([("BACKGROUND", (0, 0), (-1, -1), bg), ("LEFTPADDING", (0, 0), (-1, -1), 7), ("RIGHTPADDING", (0, 0), (-1, -1), 7),
                           ("TOPPADDING", (0, 0), (-1, -1), 1.6), ("BOTTOMPADDING", (0, 0), (-1, -1), 1.6),
                           ("TOPPADDING", (0, 0), (0, 0), 6), ("BOTTOMPADDING", (0, -1), (-1, -1), 6), ("LINEBEFORE", (0, 0), (0, -1), 2.5, fg)]))
    return t


def note(text):
    return Paragraph(text, SMALL)


def two_col(left, right, lw, rw, gap=8):
    t = Table([[left, "", right]], colWidths=[lw, gap, rw])
    t.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def stack(items, width, gap=6):
    rows = []
    for i, it in enumerate(items):
        rows.append([it])
        if i < len(items) - 1:
            rows.append([Spacer(1, gap)])
    t = Table(rows, colWidths=[width])
    t.setStyle(TableStyle([("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                           ("TOPPADDING", (0, 0), (-1, -1), 0), ("BOTTOMPADDING", (0, 0), (-1, -1), 0)]))
    return t


def height(f, width):
    return f.wrap(width, 100000)[1]


class Doc:
    def __init__(self, path):
        self.doc = BaseDocTemplate(path, pagesize=PAGE, leftMargin=MX, rightMargin=MX, topMargin=MT, bottomMargin=MB,
                                   title="Nathan Medicals - Deep stock, customer and purchase analysis", author="Nexora")
        self.doc.addPageTemplates([PageTemplate("p", [Frame(MX, MB, W, H, 0, 0, 0, 0, id="f")], onPage=self.deco)])
        self.story = []
        self.pages = []
        self.keys = []
        self.fill = []

    def deco(self, canv, doc):
        canv.saveState()
        canv.setFillColor(GREEN); canv.rect(0, PH - 5.5 * mm, PW, 5.5 * mm, stroke=0, fill=1)
        canv.setFillColor(COPPER); canv.rect(0, PH - 6.5 * mm, PW * 0.3, 1 * mm, stroke=0, fill=1)
        canv.setFont("UIB", 6.8); canv.setFillColor(colors.white)
        canv.drawRightString(PW - MX, PH - 3.9 * mm, HEADER)
        canv.setFont("UI", 6.8); canv.setFillColor(MUTED)
        canv.drawString(MX, 6 * mm, FOOT)
        canv.drawRightString(PW - MX, 6 * mm, f"Page {doc.page}")
        canv.restoreState()

    def page(self, title, sub, body, key=None):
        head = [P(title, TITLE), Spacer(1, 2), P(sub, SUB), Spacer(1, 7)]
        content = head + body
        self.pages.append(title)
        self.keys.append(key or f"p{len(self.pages)}")
        # how full the page is before any shrink: one report = one page, never half empty, never carried over
        self.fill.append(sum(height(f, W) for f in content) / H)
        if self.story:
            self.story.append(PageBreak())
        self.story.append(KeepInFrame(W, H, content, mode="shrink"))

    def head_h(self, title, sub, extra=()):
        return sum(height(f, W) for f in [P(title, TITLE), Spacer(1, 2), P(sub, SUB), Spacer(1, 7), *extra])

    def build(self):
        json.dump({k_: i + 1 for i, k_ in enumerate(self.keys)}, open(PG_FILE, "w"))
        for i, (t_, f_) in enumerate(zip(self.pages, self.fill)):
            flag = "  <-- shrunk" if f_ > 1.0 else ("  <-- under 88% full" if f_ < 0.88 else "")
            print(f"{i + 1:>2} {f_ * 100:5.0f}%  {t_[:70]}{flag}")
        self.doc.build(self.story)
