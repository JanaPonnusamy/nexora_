"""SMS Offer Loss 3 Months: DRAFT PDF (A4 landscape, one topic per page) + Excel (one sheet per page).

Needs reportlab, openpyxl and pandas (run from any venv that has them; the backend venv does not ship reportlab).
usage: python report.py <work_dir> <out_dir>
"""
from __future__ import annotations

import math
import sys
from pathlib import Path

import pandas as pd
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from reportlab.lib.colors import HexColor, white
from reportlab.lib.enums import TA_LEFT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.pdfbase.pdfmetrics import stringWidth
from reportlab.pdfgen import canvas
from reportlab.platypus import Frame, KeepInFrame, Paragraph

W, H = landscape(A4)
M = 34                                   # page margin
RIGHT_W = 236                            # example / improve column
MAIN_W = W - 2 * M - RIGHT_W - 18
RX = M + MAIN_W + 18
TOP = H - 80                             # body starts under the header
BOTTOM = 46                              # body ends above the footer

INK = HexColor("#1d2733")
INK2 = HexColor("#5b6675")
RULE = HexColor("#d5dbe3")
BAND = HexColor("#1f3a5f")
ZEBRA = HexColor("#f4f6f9")
SERIES_A = HexColor("#257de0")           # Saradha offer vs our rate
SERIES_B = HexColor("#f47230")           # missed offers in our purchases
EX_BG = HexColor("#eef4fb")
IMP_BG = HexColor("#eef8f1")
IMP_EDGE = HexColor("#2e8b57")
NOTE_BG = HexColor("#fff6e5")
NOTE_EDGE = HexColor("#d68a00")

STORES = ["SMA Agraharam", "SMF Four Roads", "SMG Gugai", "SHP Central supply"]


# ------------------------------------------------------------------ formatting
def inr(v, dec=0):
    """Indian digit grouping: 1,23,45,678."""
    if v is None or v != v:
        return ""
    neg = v < 0
    v = abs(v)
    s = f"{v:.{dec}f}"
    whole, _, frac = s.partition(".")
    if len(whole) > 3:
        head, tail = whole[:-3], whole[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        whole = ",".join(parts + [tail])
    return ("-" if neg else "") + whole + (("." + frac) if frac else "")


def rs(v, dec=0):
    return "Rs. " + inr(v, dec)


def d2(v):
    return "" if v is None or v != v else f"{v:,.2f}"


def qty(v):
    return "" if v is None or v != v else (f"{v:.0f}" if abs(v - round(v)) < 1e-9 else f"{v:.1f}")


def dmy(v):
    return "" if v is None or pd.isna(v) else pd.Timestamp(v).strftime("%d-%m-%Y")


def fit(text, width, font="Helvetica", size=7.6):
    text = "" if text is None or (isinstance(text, float) and text != text) else str(text)
    if stringWidth(text, font, size) <= width:
        return text
    while text and stringWidth(text + "...", font, size) > width:
        text = text[:-1]
    return text.rstrip() + "..."


# ------------------------------------------------------------------ drawing helpers
P_BODY = ParagraphStyle("b", fontName="Helvetica", fontSize=9.6, leading=13.4, textColor=INK, alignment=TA_LEFT, spaceAfter=5)
P_SMALL = ParagraphStyle("s", parent=P_BODY, fontSize=8.2, leading=11, spaceAfter=0)
P_BOXT = ParagraphStyle("t", parent=P_BODY, fontName="Helvetica-Bold", fontSize=10.6, leading=14, spaceAfter=6)


class Doc:
    def __init__(self, path, meta):
        self.c = canvas.Canvas(str(path), pagesize=(W, H))
        self.c.setTitle(meta["title"])
        self.c.setAuthor("SMS purchase analysis")
        self.meta = meta
        self.page = 0
        self.total = 9

    def header(self, n, title, sub):
        c = self.c
        self.page = n
        c.setFillColor(BAND)
        c.rect(0, H - 62, W, 62, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 17)
        c.drawString(M, H - 34, title)
        c.setFont("Helvetica", 9.2)
        c.drawString(M, H - 50, sub)
        c.setFont("Helvetica-Bold", 9)
        c.drawRightString(W - M, H - 30, "SMS  |  OFFER LOSS, 3 MONTHS")
        c.setFont("Helvetica", 8.4)
        c.drawRightString(W - M, H - 44, self.meta["period"])
        c.setFillColor(NOTE_EDGE)
        c.roundRect(W - M - 48, H - 59, 48, 12, 3, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", 7.4)
        c.drawCentredString(W - M - 24, H - 56, "DRAFT")

    def footer(self):
        c = self.c
        c.setStrokeColor(RULE)
        c.setLineWidth(0.6)
        c.line(M, 32, W - M, 32)
        c.setFillColor(INK2)
        c.setFont("Helvetica", 7.4)
        c.drawString(M, 21, f"SMS group  |  Prepared {self.meta['prepared']}  |  Purchases to {self.meta['last_data']}  |  "
                            f"Saradha offers read {self.meta['pulled']}  |  Draft for review, not final")
        c.drawRightString(W - M, 21, f"Page {self.page} of {self.total}")
        c.showPage()

    def kpis(self, items, y_top, x=M, width=None, h=52):
        c = self.c
        width = width or MAIN_W
        gap = 10
        w = (width - gap * (len(items) - 1)) / len(items)
        for i, (label, value, note, color) in enumerate(items):
            x0 = x + i * (w + gap)
            c.setFillColor(HexColor("#f7f9fc"))
            c.setStrokeColor(RULE)
            c.setLineWidth(0.6)
            c.roundRect(x0, y_top - h, w, h, 5, stroke=1, fill=1)
            c.setFillColor(color or BAND)
            c.rect(x0, y_top - h, 3.2, h, stroke=0, fill=1)
            c.setFillColor(INK2)
            c.setFont("Helvetica", 7.8)
            c.drawString(x0 + 11, y_top - 14, label)
            c.setFillColor(INK)
            c.setFont("Helvetica-Bold", 15)
            c.drawString(x0 + 11, y_top - 33, fit(value, w - 16, "Helvetica-Bold", 15))
            c.setFillColor(INK2)
            c.setFont("Helvetica", 7.2)
            c.drawString(x0 + 11, y_top - 45, fit(note, w - 16, "Helvetica", 7.2))
        return y_top - h

    def box(self, x, y_top, w, h, title, html, bg, edge, style=P_BODY):
        c = self.c
        c.setFillColor(bg)
        c.setStrokeColor(edge)
        c.setLineWidth(0.8)
        c.roundRect(x, y_top - h, w, h, 6, stroke=1, fill=1)
        c.setFillColor(edge)
        c.rect(x, y_top - h, 3.5, h, stroke=0, fill=1)
        flow = [Paragraph(title, P_BOXT)] + [Paragraph(p, style) for p in html]
        f = Frame(x + 9, y_top - h + 6, w - 16, h - 12, leftPadding=2, rightPadding=2, topPadding=4, bottomPadding=2, showBoundary=0)
        f.addFromList([KeepInFrame(w - 20, h - 18, flow, mode="shrink")], c)

    def right_column(self, example, improve, top=TOP, ex_h=None):
        """Worked example on top, how-to-improve below; together they fill the column to the bottom."""
        total = top - BOTTOM
        ex_h = ex_h or total * 0.54
        self.box(RX, top, RIGHT_W, ex_h, "Worked example", example, EX_BG, SERIES_A)
        self.box(RX, top - ex_h - 10, RIGHT_W, total - ex_h - 10, "How to improve", improve, IMP_BG, IMP_EDGE)

    def note(self, x, y_top, w, text, h=24):
        c = self.c
        c.setFillColor(NOTE_BG)
        c.setStrokeColor(NOTE_EDGE)
        c.setLineWidth(0.7)
        c.roundRect(x, y_top - h, w, h, 4, stroke=1, fill=1)
        f = Frame(x + 6, y_top - h, w - 12, h, leftPadding=0, rightPadding=0, topPadding=4, bottomPadding=2)
        f.addFromList([KeepInFrame(w - 12, h - 4, [Paragraph(text, P_SMALL)], mode="shrink")], c)
        return y_top - h

    def section(self, x, y, text):
        c = self.c
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 10)
        c.drawString(x, y - 10, text)
        return y - 16

    def table(self, x, y_top, cols, rows, widths, aligns, row_h=14.2, size=7.6, total=None, head_h=17, bars=None):
        """cols: header labels; rows: list of lists (already formatted); aligns: 'l'/'r'/'c'.
        bars: {col_index: (values, max, color)} draws a thin data bar behind that column."""
        c = self.c
        tw = sum(widths)
        c.setFillColor(BAND)
        c.rect(x, y_top - head_h, tw, head_h, stroke=0, fill=1)
        c.setFillColor(white)
        c.setFont("Helvetica-Bold", size)
        cx = x
        for lab, w, al in zip(cols, widths, aligns):
            parts = str(lab).split("\n")
            for k, part in enumerate(parts):
                yy = y_top - head_h / 2 - 2.6 + (len(parts) - 1) * 4.6 - k * 9.2
                self._cell(part, cx, yy, w, al, "Helvetica-Bold", size)
            cx += w
        y = y_top - head_h
        for i, r in enumerate(rows + ([total] if total else [])):
            is_total = total is not None and i == len(rows)
            if is_total:
                c.setFillColor(HexColor("#e3e9f1"))
                c.rect(x, y - row_h, tw, row_h, stroke=0, fill=1)
            elif i % 2:
                c.setFillColor(ZEBRA)
                c.rect(x, y - row_h, tw, row_h, stroke=0, fill=1)
            if bars and not is_total:
                cx = x
                for j, w in enumerate(widths):
                    if j in bars:
                        vals, vmax, col = bars[j]
                        v = vals[i] if i < len(vals) else 0
                        if vmax > 0 and v > 0:
                            c.setFillColor(col)
                            c.setFillAlpha(0.18)
                            c.rect(cx + w - 2 - (w - 6) * v / vmax, y - row_h + 2.5, (w - 6) * v / vmax, row_h - 5, stroke=0, fill=1)
                            c.setFillAlpha(1)
                    cx += w
            font = "Helvetica-Bold" if is_total else "Helvetica"
            c.setFillColor(INK)
            cx = x
            for v, w, al in zip(r, widths, aligns):
                self._cell(v, cx, y - row_h + 4.3, w, al, font, size)
                cx += w
            y -= row_h
        c.setStrokeColor(RULE)
        c.setLineWidth(0.6)
        c.line(x, y, x + tw, y)
        return y

    def _cell(self, v, x, y, w, al, font, size):
        c = self.c
        c.setFont(font, size)
        t = fit(v, w - 7, font, size)
        if al == "r":
            c.drawRightString(x + w - 4, y, t)
        elif al == "c":
            c.drawCentredString(x + w / 2, y, t)
        else:
            c.drawString(x + 4, y, t)

    def stacked_bars(self, x, y_top, w, h, cats, a_vals, b_vals, title):
        """Vertical bars, A (blue) under B (orange), value label on top, legend top-right."""
        c = self.c
        c.setFillColor(INK)
        c.setFont("Helvetica-Bold", 9.4)
        c.drawString(x, y_top - 10, title)
        lx = x + w - 230
        for lab, col in (("A: Saradha offer vs our rate", SERIES_A), ("B: missed offer in our purchases", SERIES_B)):
            c.setFillColor(col)
            c.roundRect(lx, y_top - 11, 8, 8, 1.5, stroke=0, fill=1)
            c.setFillColor(INK2)
            c.setFont("Helvetica", 7.6)
            c.drawString(lx + 11, y_top - 10, lab)
            lx += 112
        base = y_top - h + 16
        top_ = y_top - 30
        raw = max([a + b for a, b in zip(a_vals, b_vals)] + [1]) * 1.1 / 4
        exp = 10 ** math.floor(math.log10(raw))
        step = next(m * exp for m in (1, 2, 2.5, 5, 10) if m * exp >= raw)
        vmax = step * 4
        c.setStrokeColor(RULE)
        c.setLineWidth(0.5)
        for k in range(1, 4):
            yy = base + (top_ - base) * k / 4
            c.line(x, yy, x + w, yy)
            c.setFillColor(INK2)
            c.setFont("Helvetica", 6.8)
            c.drawString(x, yy + 2, inr(vmax * k / 4))
        c.setStrokeColor(INK2)
        c.line(x, base, x + w, base)
        n = len(cats)
        slot = w / max(n, 1)
        bw = min(54, slot * 0.46)
        for i, (cat, a, b) in enumerate(zip(cats, a_vals, b_vals)):
            cx = x + slot * i + (slot - bw) / 2
            ha = (top_ - base) * a / vmax
            hb = (top_ - base) * b / vmax
            if ha > 0:
                c.setFillColor(SERIES_A)
                c.rect(cx, base, bw, ha, stroke=0, fill=1)
            if hb > 0:
                c.setFillColor(SERIES_B)
                c.rect(cx, base + ha + (1.5 if ha > 0 else 0), bw, max(hb - (1.5 if ha > 0 else 0), 0.5), stroke=0, fill=1)
            c.setFillColor(INK)
            c.setFont("Helvetica-Bold", 7.8)
            c.drawCentredString(cx + bw / 2, base + ha + hb + 4, rs(a + b))
            c.setFillColor(INK2)
            c.setFont("Helvetica", 7.6)
            c.drawCentredString(cx + bw / 2, base - 11, cat)


def rows_fit(top, bottom, row_h=14.2, head_h=17, total=False):
    return int((top - bottom - head_h - (row_h if total else 0)) // row_h)


# ------------------------------------------------------------------ pages
def build_pdf(res, path, meta):
    t = res["totals"]
    a, b, comb = res["A"], res["B"], res["combined"]
    d = Doc(path, meta)
    c = d.c
    loss_a_basis = float(comb[comb.basis == "A"].loss.sum())
    loss_b_basis = float(comb[comb.basis == "B"].loss.sum())
    a_ok = a[a.match == "ok"]
    ex_a = (a_ok if not a_ok.empty else a).iloc[0] if not a.empty else None
    ex_b = b.iloc[0] if not b.empty else None

    def a_example(r):
        if r is None:
            return ["No purchase line was priced above a Saradha offer seen today."]
        base, free = int(r.portal_buy), int(r.portal_free)
        return [f"<b>{r.store_code}</b> bought <b>{r.product_name}</b> on {dmy(r.grn_date)} from {r.supplier_name}: "
                f"{qty(r.qty)} packs + {qty(r.free)} free, net <b>{rs(r.net_rate, 2)}</b> per pack (after free goods and discount).",
                f"Saradha portal today: {r.portal_name} {r.portal_packing}, PTR {d2(r.portal_ptr)}, offer <b>{base}+{free}</b>.",
                f"Offer net = PTR x {base} / ({base}+{free}) = {d2(r.portal_ptr)} x {base} / {base + free} = <b>{rs(r.portal_offer_net, 2)}</b>.",
                f"Loss = ({d2(r.net_rate)} - {d2(r.portal_offer_net)}) x {qty(r.qty + r.free)} packs = <b>{rs(r.loss_a, 2)}</b>.",
                f"Match: {r.method} ({r.match})."]

    def b_example(r):
        if r is None:
            return ["No missed offer found."]
        return [f"<b>{r.store_code}</b> bought <b>{r.product_name}</b> (MRP {d2(r.mrp)}) on {dmy(r.grn_date)} from {r.supplier_name}: "
                f"{qty(r.qty)} + {qty(r.free)} free at net <b>{rs(r.net_rate, 2)}</b>.",
                f"Same item, same MRP: <b>{r.o_store}</b> got <b>{int(r.o_base)}+{int(r.o_free)}</b> from {r.o_supplier} on {dmy(r.o_date)} "
                f"at net <b>{rs(r.o_net, 2)}</b>.",
                f"Guard: {d2(r.net_rate)} is {r.net_rate / r.o_net:.2f}x the offer net (kept: within 1.5x).",
                f"Loss = ({d2(r.net_rate)} - {d2(r.o_net)}) x {qty(r.qty + r.free)} packs = <b>{rs(r.loss_b, 2)}</b>."]

    # ---- 1 summary
    d.header(1, "Summary: offers available, bought without them",
             f"All 4 SMS stores, purchases {meta['period_short']}. Own-group suppliers excluded. Figures are a draft for review.")
    pct = t["loss"] / t["purchase_value"] * 100 if t["purchase_value"] else 0
    y = d.kpis([("Total 3-month loss", rs(t["loss"]), f"A + B, each line once: {inr(t['lines'])} lines", BAND),
                ("A: Saradha offer today vs our rate", rs(t["loss_a"]), f"{inr(t['lines_a'])} lines, {inr(t['products_a'])} products", SERIES_A),
                ("B: missed offers in our purchases", rs(t["loss_b"]), f"{inr(t['lines_b'])} lines, {inr(t['products_b'])} products", SERIES_B),
                ("45-day profit list (SHP buys on offer)", rs(t["gain45"]), f"{inr(t['items45'])} items, per 45 days of sales", IMP_EDGE)], TOP)
    y -= 12
    bm = res["by_month"]
    ma = comb.groupby(comb.month.astype(str)).apply(lambda g: g[g.basis == "A"].loss.sum(), include_groups=False)
    mb = comb.groupby(comb.month.astype(str)).apply(lambda g: g[g.basis == "B"].loss.sum(), include_groups=False)
    chart_h = y - BOTTOM - (17 + 5 * 18) - 16 - 46 - 24
    d.stacked_bars(M, y, MAIN_W, chart_h, list(bm.month), list(ma.values), list(mb.values), "Loss by month (each line counted once)")
    y -= chart_h + 10
    y = d.section(M, y, "By store")
    bs = res["by_store"]
    rows = [[r.store, inr(r.lines), rs(r.A), rs(r.B), rs(r.loss), f"{(r.loss / t['loss'] * 100) if t['loss'] else 0:.1f}%"] for r in bs.itertuples()]
    tot = ["All stores", inr(bs.lines.sum()), rs(bs.A.sum()), rs(bs.B.sum()), rs(bs.loss.sum()), "100%"]
    rh = 18
    y = d.table(M, y, ["Store", "Lines", "A (Saradha)", "B (missed)", "Counted loss", "Share"], rows,
                [150, 60, 85, 85, 85, MAIN_W - 465], "lrrrrr", row_h=rh, total=tot, size=8)
    d.note(M, y - 10, MAIN_W,
           f"A and B overlap on {inr(t['overlap_lines'])} lines; such a line is counted once, at the larger figure. "
           f"Base: {inr(t['purchase_lines'])} purchase lines worth {rs(t['purchase_value'])} from outside suppliers; the loss is "
           f"{pct:.2f}% of that. A uses <b>today's</b> Saradha offers; the offer that ran on each purchase date is not known.", h=y - 10 - BOTTOM)
    top_store = bs.sort_values("loss", ascending=False).iloc[0]
    d.right_column(a_example(ex_a)[:4] + [f"<i>Largest store: {top_store.store}, {rs(top_store.loss)}.</i>"],
                   ["Check today's Saradha portal offer and the free goods other stores got before placing an order for the items on page 6.",
                    "Fast movers whose offer lot sells within 45 days across the 3 stores can be bought once by SHP and supplied to the stores (page 8).",
                    "Read the Saradha offers every day, so the next report can use the offer that ran on each purchase date."])
    d.footer()

    # ---- 2 A
    d.header(2, "A. Saradha offer today vs what we paid",
             "Purchase lines of products Saradha has on offer today, bought without free goods or with a smaller free ratio.")
    chk = t["a_check_lines"]
    y = d.kpis([("Loss vs today's Saradha offer", rs(t["loss_a"]), f"{inr(t['lines_a'])} purchase lines", SERIES_A),
                ("Products affected", inr(t["products_a"]), f"of {inr(t['portal_offers'])} Saradha offers today", SERIES_A),
                ("Lines marked 'check'", inr(chk), f"{rs(t['a_check_loss'])} of the loss: verify the match", NOTE_EDGE)], TOP, h=48)
    y = d.note(M, y - 8, MAIN_W, "<b>Today's offer only.</b> The Saradha scheme is the one shown on the portal on "
               f"{meta['pulled']}. The offer that ran on each purchase date is not known, so this is an estimate of the gap, not a confirmed loss.", h=26)
    y -= 8
    n = rows_fit(y, BOTTOM, row_h=13.6)
    rows = [[r.store_code, r.grn_date.strftime("%d-%m"), r.product_name, r.supplier_name, f"{qty(r.qty)}+{qty(r.free)}", d2(r.net_rate),
             r.portal_scheme, d2(r.portal_ptr), d2(r.portal_offer_net), inr(r.loss_a), r.match] for r in a.head(n).itertuples()]
    d.table(M, y, ["Store", "Date", "Product", "Supplier", "Qty+Free", "Our net", "Offer", "PTR", "Offer net", "Loss", "Match"], rows,
            [30, 30, 112, 96, 42, 40, 30, 38, 40, 34, MAIN_W - 492], "llllrrcrrrc", row_h=13.6, size=7.3,
            bars={9: (list(a.head(n).loss_a), float(a.loss_a.max()) if not a.empty else 0, SERIES_A)})
    d.right_column(a_example(ex_a),
                   ["Before ordering one of these items from another supplier, look at the Saradha portal scheme for the same pack.",
                    "If one store's need is below the scheme lot, SHP can take the lot and supply the stores.",
                    "'Check' rows are name matches: confirm the pack before acting on them. The full list is in the Excel."])
    d.footer()

    # ---- 3 B
    d.header(3, "B. Missed offers inside our own purchases",
             "Same item and MRP: one purchase got free goods, another (any store, any supplier) did not. 1.5x pack guard applied.")
    y = d.kpis([("Loss vs an offer we already got", rs(t["loss_b"]), f"{inr(t['lines_b'])} purchase lines", SERIES_B),
                ("Products affected", inr(t["products_b"]), "umbrella and dummy items left out", SERIES_B),
                ("Offer was at another store", rs(float(b[b.other_store].loss_b.sum())), f"{inr(int(b.other_store.sum()))} lines", SERIES_B)], TOP, h=48)
    y -= 10
    n = rows_fit(y, BOTTOM, row_h=13.6)
    rows = [[r.store_code, r.grn_date.strftime("%d-%m"), r.product_name, r.supplier_name, f"{qty(r.qty)}+{qty(r.free)}", d2(r.net_rate),
             f"{int(r.o_base)}+{int(r.o_free)}", r.o_store, r.o_supplier, d2(r.o_net), inr(r.loss_b)] for r in b.head(n).itertuples()]
    d.table(M, y, ["Store", "Date", "Product", "Our supplier", "Qty+Free", "Our net", "Offer", "At", "Offer supplier", "Offer net", "Loss"], rows,
            [30, 30, 94, 76, 42, 40, 36, 26, 72, 40, MAIN_W - 486], "llllrrcclrr", row_h=13.6, size=7.3,
            bars={10: (list(b.head(n).loss_b), float(b.loss_b.max()) if not b.empty else 0, SERIES_B)})
    d.right_column(b_example(ex_b),
                   ["When a store gets free goods on an item, share the scheme with the other stores the same week.",
                    "For repeat orders of these items, use the supplier and scheme that gave free goods last time, where stock allows.",
                    "The offer can come from a later date than the purchase; the list shows what the group got within the 3 months."])
    d.footer()

    # ---- 4 store x month
    d.header(4, "Loss by store and month", "Counted loss (A and B, each purchase line once), split by store and by GRN month.")
    sm = res["store_month"]
    cols = ["Store"] + list(sm.columns)
    nmon = len(sm.columns)
    wst = 132
    wm = (MAIN_W - wst) / nmon
    body = [[idx] + [rs(v) for v in r] for idx, r in sm.iloc[:-1].iterrows()]
    tot = ["All stores"] + [rs(v) for v in sm.iloc[-1]]
    y = d.section(M, TOP, "Counted loss, Rs.")
    y = d.table(M, y, cols, body, [wst] + [wm] * nmon, "l" + "r" * nmon, row_h=19, size=8, total=tot, head_h=19)
    y -= 16
    lines_sm = comb.pivot_table(index="store", columns="month", values="loss", aggfunc="size", fill_value=0).reindex(STORES).fillna(0)
    y = d.section(M, y, "Purchase lines with a loss")
    body = [[s] + [inr(v) for v in lines_sm.loc[s]] + [inr(lines_sm.loc[s].sum())] for s in STORES]
    tot = ["All stores"] + [inr(v) for v in lines_sm.sum()] + [inr(lines_sm.values.sum())]
    y = d.table(M, y, cols, body, [wst] + [wm] * nmon, "l" + "r" * nmon, row_h=17, size=8, total=tot, head_h=18)
    y -= 14
    bs = res["by_store"]
    by_store_a = [float(comb[(comb.store == s) & (comb.basis == "A")].loss.sum()) for s in STORES]
    by_store_b = [float(comb[(comb.store == s) & (comb.basis == "B")].loss.sum()) for s in STORES]
    d.stacked_bars(M, y, MAIN_W, y - BOTTOM, [s.split(" ", 1)[0] + " " + s.split(" ", 1)[1] for s in STORES], by_store_a, by_store_b,
                   "Counted loss by store, 3 months")
    ov = comb[(comb.loss_a > 0) & (comb.loss_b > 0)].sort_values("loss", ascending=False)
    if not ov.empty:
        r = ov.iloc[0]
        ex = [f"<b>{r.store_code}</b>, {dmy(r.grn_date)}: {r.product_name} from {r.supplier_name}, {qty(r.qty)}+{qty(r.free)} at {rs(r.net_rate, 2)}.",
              f"This line is in both lists: A gives {rs(r.loss_a, 2)}, B gives {rs(r.loss_b, 2)}.",
              f"It is counted once, at the larger figure: <b>{rs(r.loss, 2)}</b> ({r.basis}), in {r.store_code} / {r.grn_date:%b %Y}.",
              f"{inr(t['overlap_lines'])} lines overlap like this; this is why the store-month total is less than A + B."]
    else:
        ex = ["No line is in both lists, so the store-month total is A + B."]
    top_cell = sm.iloc[:-1, :-1].stack().sort_values(ascending=False)
    tc = top_cell.index[0] if len(top_cell) else ("", "")
    d.right_column(ex, [f"The largest store-month is <b>{tc[0]}, {tc[1]}</b> ({rs(top_cell.iloc[0]) if len(top_cell) else ''}): start the review there.",
                        "Review this table each month; a store whose figure grows needs the offer list in front of it before ordering.",
                        "September and December are part months (see the column labels)."])
    d.footer()

    # ---- 5 supplier and company
    d.header(5, "Loss by supplier and by company",
             "Supplier = who we bought the line from. Company = the product's manufacturer code in the purchase entry.")
    half = (MAIN_W - 14) / 2
    y0 = d.section(M, TOP, "By supplier")
    d.section(M + half + 14, TOP, "By company (manufacturer code)")
    n = rows_fit(y0, BOTTOM, row_h=14.4, total=True)
    sup, com = res["by_supplier"], res["by_company"]
    rows = [[r.supplier_name, inr(r.lines), inr(r.A), inr(r.B), inr(r.loss)] for r in sup.head(n).itertuples()]
    rest = sup.iloc[n:]
    tot = [f"Other {len(rest)} suppliers", inr(rest.lines.sum()), inr(rest.A.sum()), inr(rest.B.sum()), inr(rest.loss.sum())]
    d.table(M, y0, ["Supplier", "Lines", "A", "B", "Counted"], rows, [half - 150, 30, 38, 38, 44], "lrrrr", row_h=14.4, size=7.4, total=tot,
            bars={4: (list(sup.head(n).loss), float(sup.loss.max()) if not sup.empty else 0, BAND)})
    rows = [[r.company, inr(r.products), inr(r.A), inr(r.B), inr(r.loss)] for r in com.head(n).itertuples()]
    rest = com.iloc[n:]
    tot = [f"Other {len(rest)} companies", inr(rest.products.sum()), inr(rest.A.sum()), inr(rest.B.sum()), inr(rest.loss.sum())]
    d.table(M + half + 14, y0, ["Company", "Products", "A", "B", "Counted"], rows, [half - 164, 44, 38, 38, 44], "lrrrr", row_h=14.4,
            size=7.4, total=tot, bars={4: (list(com.head(n).loss), float(com.loss.max()) if not com.empty else 0, BAND)})
    s1 = sup.iloc[0]
    sl = comb[comb.supplier_name == s1.supplier_name].sort_values("loss", ascending=False)
    ex = [f"<b>{s1.supplier_name}</b>: {inr(s1.lines)} lines on {inr(s1.products)} products, counted loss <b>{rs(s1.loss)}</b> "
          f"(A {rs(s1.A)}, B {rs(s1.B)}).",
          f"Largest line: {sl.iloc[0].store_code} {dmy(sl.iloc[0].grn_date)}, {sl.iloc[0].product_name}, {qty(sl.iloc[0].qty)}+{qty(sl.iloc[0].free)} "
          f"at {rs(sl.iloc[0].net_rate, 2)}: {rs(sl.iloc[0].loss, 2)}.",
          "A supplier's figure is the sum of its lines; a supplier can be high simply because the group buys a lot from it."]
    d.right_column(ex, ["For the top suppliers, keep a short list of the items where another source gave free goods, and check it when ordering.",
                        "For the top companies, note which distributor runs their schemes, so orders for those brands go where the scheme is.",
                        "Full supplier and company lists are in the Excel."])
    d.footer()

    # ---- 6 top 25
    d.header(6, "Top 25 products by loss", "Counted loss over 3 months per product (all stores), with the best offer seen for it.")
    top = res["top"].head(25)
    rows = [[str(i + 1), r.product, d2(r.mrp), r.stores, inr(r.lines), qty(r.packs), d2(r.avg_net), r.offer_ref, inr(r.A), inr(r.B), inr(r.loss)]
            for i, r in enumerate(top.itertuples())]
    tot = ["", "Top 25 total", "", "", inr(top.lines.sum()), qty(top.packs.sum()), "", f"{top.loss.sum() / t['loss'] * 100:.0f}% of all loss" if t["loss"] else "",
           inr(top.A.sum()), inr(top.B.sum()), inr(top.loss.sum())]
    rh = (TOP - BOTTOM - 17) / (len(rows) + 1)
    d.table(M, TOP, ["#", "Product", "MRP", "Stores", "Lines", "Packs", "Avg net", "Best offer seen", "A", "B", "Loss"], rows,
            [16, 106, 36, 56, 28, 34, 38, MAIN_W - 428, 34, 38, 42], "llrlrrrlrrr", row_h=min(rh, 19), size=7.6, total=tot,
            bars={10: (list(top.loss), float(top.loss.max()) if not top.empty else 0, BAND)})
    p1 = res["top"].iloc[0]
    pl = comb[comb.product_key == p1.product_key]
    ex = [f"<b>#1 {p1['product']}</b> (MRP {d2(p1.mrp)}): {inr(p1.lines)} lines, {qty(p1.packs)} packs, stores {p1.stores}.",
          f"Best offer seen: {p1.offer_ref}.",
          "By store: " + ", ".join(f"{s} {rs(v)}" for s, v in pl.groupby("store_code").loss.sum().sort_values(ascending=False).items()) + ".",
          f"Counted loss <b>{rs(p1.loss)}</b> = the sum of its lines (A {rs(p1.A)}, B {rs(p1.B)})."]
    d.right_column(ex, ["Treat these 25 items as a watch list: check the offer before every order.",
                        "Where the same item is bought by several stores, one lot through SHP usually beats several small orders.",
                        "Re-run the list monthly; items that drop off show the change is working."])
    d.footer()

    # ---- 7 Saradha offer use: offer products SMS sells, how they were bought
    u, us = res["util"], res["util_summary"].set_index("verdict")
    short = {"Offer used": "Offer used", "Saradha, without offer": "Saradha no offer", "Other supplier, with free": "Other + free",
             "Other supplier, no free": "Other no free", "Only via own group": "Own group only", "Not bought in 3 months": "Not bought"}

    def vs(k, col):
        return float(us.loc[k, col]) if k in us.index else 0.0
    d.header(7, "Saradha offer products we sell: was the offer used?",
             "Products on offer at Saradha today that the 3 retail stores sold in 3 months, and how the group bought them (packs incl. free).")
    y = d.kpis([("Offer products we sell", inr(len(u)), f"{inr(u.sold3m.sum())} packs in 3 months", BAND),
                ("Bought with the offer", inr(vs("Offer used", "products")), "mostly at the scheme", IMP_EDGE),
                ("Saradha, no offer", inr(vs("Saradha, without offer", "products")),
                 f"loss {rs(vs('Saradha, without offer', 'loss_a'))}", SERIES_A),
                ("Other supplier", inr(vs("Other supplier, no free", "products") + vs("Other supplier, with free", "products")),
                 f"loss {rs(vs('Other supplier, no free', 'loss_a') + vs('Other supplier, with free', 'loss_a'))}", SERIES_B),
                ("Own group / none", inr(vs("Only via own group", "products") + vs("Not bought in 3 months", "products")),
                 "via WM / SHP, or stock", INK2)], TOP, h=48)
    y = d.note(M, y - 8, MAIN_W, "Verdict = where most packs came from. 'Saradha no offer' = bought from Sri Saradha / Barathi / D.S.V with no "
               "or a smaller free ratio than <b>today's</b> scheme (the scheme may not have run then). Loss = page 2 figure for the product.", h=26)
    y -= 8
    n = rows_fit(y, BOTTOM, row_h=13.6, head_h=24)
    uu = u.head(n)
    rows = [[r.product, r.scheme, d2(r.offer_net), qty(r.sold3m), qty(r.sar_offer), qty(r.sar_plain), qty(r.other_free), qty(r.other_plain),
             qty(r.own_group), d2(r.avg_net_outside), inr(r.loss_a), short.get(r.verdict, r.verdict)] for r in uu.itertuples()]
    d.table(M, y, ["Product", "Offer", "Offer\nnet", "Sold\n3 mon", "Saradha\noffer", "Saradha\nno offer", "Other\n+ free",
                   "Other\nno free", "Own\ngroup", "Our\nnet", "Loss", "Verdict"], rows,
            [94, 28, 38, 34, 38, 38, 34, 36, 32, 38, 38, MAIN_W - 448], "lcrrrrrrrrrl", row_h=13.6, size=7.1, head_h=24,
            bars={10: (list(uu.loss_a), float(u.loss_a.max()) if not u.empty else 0, SERIES_A)})
    if not u.empty:
        r = u.iloc[0]
        ex = [f"<b>{r['product']}</b>: the 3 stores sold <b>{qty(r.sold3m)}</b> packs in 3 months ({r.sold_stores}).",
              f"Saradha today: {r.portal_product}, offer <b>{r.scheme}</b>, offer net {rs(r.offer_net, 2)} ({r.firm}).",
              f"Bought (packs): Saradha with offer {qty(r.sar_offer)}, Saradha without {qty(r.sar_plain)}, other with free {qty(r.other_free)}, "
              f"other no free {qty(r.other_plain)}, own group {qty(r.own_group)}.",
              f"Average net paid outside the group {rs(r.avg_net_outside, 2)}: loss vs the offer <b>{rs(r.loss_a, 2)}</b>. "
              f"Verdict: <b>{r.verdict}</b>."]
    else:
        ex = ["No Saradha offer product was sold."]
    d.right_column(ex, ["For 'Saradha no offer' items, order in the scheme lot when the scheme is on; SHP can take the lot if one store needs less.",
                        "For 'Other' items, compare the Saradha scheme for the same pack before the next order.",
                        "'Own group only' items come through Western Medicare / SHP: the gap, if any, sits in that purchase, not in the store's."])
    d.footer()

    # ---- 8 45-day list
    x = res["list45"]
    d.header(8, "45-day profit list: SHP buys on offer, supplies the stores",
             "Offers whose lot (base + free) the 3 retail stores together sell within 45 days. Profit = (avg net paid - offer net) x packs sold in 45 days.")
    y = d.kpis([("Profit per 45 days", rs(t["gain45"]), f"{inr(t['items45'])} items", IMP_EDGE),
                ("From Saradha offers (today)", rs(float(x[x.source.str.startswith('Saradha')].gain45.sum())),
                 f"{inr(int(x.source.str.startswith('Saradha').sum()))} items", SERIES_A),
                ("From offers in our purchases", rs(float(x[x.source == 'Own purchase'].gain45.sum())),
                 f"{inr(int((x.source == 'Own purchase').sum()))} items", SERIES_B)], TOP, h=48)
    y -= 10
    n = rows_fit(y, BOTTOM, row_h=13.6, head_h=24)
    rows = [[r.sold_name, r.supplier, "Saradha (today)" if r.source.startswith("Saradha") else "Our GRN", r.scheme, d2(r.offer_net), d2(r.avg_net),
             qty(r.packs45), f"{r.lots45:.1f}", r.store_list, r.shp_buys, inr(r.gain45)] for r in x.head(n).itertuples()]
    d.table(M, y, ["Product", "Offer from", "Source", "Offer", "Offer\nnet", "Avg\npaid", "Packs\n45 days", "Lots", "Stores", "SHP\nbuys", "Profit"], rows,
            [98, 74, 50, 30, 40, 40, 38, 26, MAIN_W - 470, 34, 40], "lllcrrrrlcr", row_h=13.6, size=7.3, head_h=24,
            bars={10: (list(x.head(n).gain45), float(x.gain45.max()) if not x.empty else 0, IMP_EDGE)})
    if not x.empty:
        r = x.iloc[0]
        ex = [f"<b>{r.sold_name}</b>: offer <b>{r.scheme}</b> from {r.supplier} ({'Saradha portal today' if r.source.startswith('Saradha') else r.offer_ref}), "
              f"offer net {rs(r.offer_net, 2)}.",
              f"Lot = {qty(r.base)} + {qty(r.free)} = {qty(r.lot)} packs. The 3 stores sold <b>{qty(r.packs45)}</b> packs in 45 days = {r.lots45:.1f} lots, "
              f"so a lot is used within 45 days.",
              f"Stores paid on average {rs(r.avg_net, 2)} on plain purchases.",
              f"Profit = ({d2(r.avg_net)} - {d2(r.offer_net)}) x {qty(r.packs45)} = <b>{rs(r.gain45, 2)}</b> per 45 days."]
    else:
        ex = ["No offer lot sells within 45 days."]
    d.right_column(ex, ["SHP buys the lot with the offer and transfers to the stores in their usual quantities.",
                        "Before buying, check SHP stock, expiry dates and the supplier's current stock.",
                        "Start with the top 20 rows; 'SHP buys = Yes' items already pass through SHP and are the easiest to switch."])
    d.footer()

    # ---- 9 method
    d.header(9, "Method and data notes", "How the figures were made, what was left out, and what to check.")
    mt = res["matches"]
    mcount = mt.groupby(mt.method.str.replace(r" \d\w+$", "", regex=True).str.replace(r"Supplier match .*", "Supplier match (firm code)", regex=True)).size()
    left = [
        "<b>Data.</b> Purchases: sync.PurchaseTrans of SMA, SMF, SMG and SHP, series IV, quantity above 0, GRN "
        f"{meta['period_short']}. itemcost = net rate per pack after free goods and discount, before tax; PTR = purchase price; "
        "supplier names from sync.Suppliers. Sales: valid retail bills (page 7: 3 months, page 8: last 45 days).",
        f"<b>Own group left out</b> ({inr(t['own_lines'])} lines): Western Medicare (292), Sharadha / Sharada Hospital Pharmacy, "
        "Success Healthcare. These are transfers inside the group, not real purchases.",
        f"<b>Saradha offers</b> (www.srisaradha.in, read {meta['pulled']}): {inr(t['portal_lines'])} lines, {inr(t['portal_in_stock'])} in stock, "
        f"{inr(t['portal_offers'])} with a 'Buy X Get Y Free' offer"
        + (f"; {inr(t['portal_errors'])} lines could not be read" if t["portal_errors"] else "") + ". "
        "Offer net = PTR x X / (X + Y). <b>These are today's offers</b>: the offer on each purchase date is not known.",
        "<b>Matching.</b> First by the Saradha group product codes in the supplier match (codes starting 1 = Sri Saradha 107, "
        "2 = Barathi 108, 3 = D.S.V &amp; Sons 109), then by name + pack, then by name + strength (marked <b>check</b>). "
        "A different pack or size is never matched: a pack or size that differs in name or sale unit is dropped, and our PTR must be within "
        "0.67x-1.5x of the portal PTR (outside 0.85x-1.18x the row is marked check). Matched offer products: "
        + ", ".join(f"{k} {inr(v)}" for k, v in mcount.items()) + f"; {inr(t['matched_offer_check'])} of {inr(t['matched_offer_products'])} marked check.",
        "<b>Loss rules.</b> A: our net above the offer net, and no free goods or a smaller free ratio than the offer. "
        "B (supplier offer rules): same item name and MRP; best offer in the 3 months (free ratio up to 1:1); our line had a smaller "
        "free ratio; skipped when our net is more than 1.5x the offer net (usually another pack). Umbrella / dummy items (ALL, ***, RS. 1) "
        "left out. Loss = (our net - offer net) x packs received (qty + free): our net is per received pack.",
        "<b>Not included:</b> tax (all rates are before tax), cash discounts the offer supplier might add, expiry or credit terms. "
        "A line in both A and B is counted once, at the larger figure.",
    ]
    text_h = 292
    f = Frame(M, TOP - text_h, MAIN_W, text_h, leftPadding=0, rightPadding=6, topPadding=0, bottomPadding=0)
    f.addFromList([KeepInFrame(MAIN_W - 6, text_h, [Paragraph(p, ParagraphStyle("m", parent=P_BODY, fontSize=9, leading=12.4,
                                                                                      spaceAfter=6)) for p in left], mode="shrink")], c)
    y = d.section(M, TOP - text_h - 6, "What was read and used")
    pu_all = t["purchase_lines"] + t["own_lines"]
    facts = [["Purchase lines checked (4 stores, IV)", inr(pu_all), "Saradha portal lines", inr(t["portal_lines"])],
             ["Own-group lines left out", inr(t["own_lines"]), "In stock / with an offer", f"{inr(t['portal_in_stock'])} / {inr(t['portal_offers'])}"],
             ["Outside-supplier lines used", inr(t["purchase_lines"]), "In-stock lines not readable", inr(t["portal_errors"])],
             ["Lines with a loss (A or B)", inr(t["lines"]), "Offer products matched to ours", inr(t["matched_offer_products"])],
             ["Lines in both A and B", inr(t["overlap_lines"]), "  of which marked check", inr(t["matched_offer_check"])]]
    rh = (y - BOTTOM - 17) / len(facts)
    d.table(M, y, ["Purchases", "Count", "Saradha offers", "Count"], facts, [200, 60, MAIN_W - 320, 60], "lrlr", row_h=min(rh, 20), size=8)
    ck = a[a.match == "check"].sort_values("loss_a", ascending=False)
    if not ck.empty:
        r = ck.iloc[0]
        ex = [f"A 'check' row: our <b>{r.product_name}</b> ({r.store_code}) was matched to portal <b>{r.portal_name} {r.portal_packing}</b> "
              f"by {r.method.lower()}.",
              f"Our PTR {d2(r.ptr)} vs portal PTR {d2(r.portal_ptr)} (x{(r.ptr / r.portal_ptr) if r.portal_ptr else 0:.2f}).",
              f"It adds {rs(r.loss_a, 2)} to A. All {inr(t['a_check_lines'])} check lines ({rs(t['a_check_loss'])}) are listed in the Excel, "
              "sheet 2, column 'match'."]
    else:
        ex = ["No 'check' rows in A."]
    d.right_column(ex, ["Read the Saradha offers daily and keep them; the next report can then use the offer that ran on the purchase date.",
                        "Keep the supplier product match for 107 / 108 / 109 up to date: code matches need no checking.",
                        "Confirm the 'check' rows once; confirmed matches can be added to the supplier match."])
    d.footer()
    c.save()


# ------------------------------------------------------------------ Excel
def build_xlsx(res, path, meta):
    t = res["totals"]
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="1F3A5F")

    def sheet(name, df, money=(), num2=(), dates=(), widths=None):
        ws = wb.create_sheet(name[:31])
        ws.append(list(df.columns))
        for row in df.itertuples(index=False):
            ws.append([None if (isinstance(v, float) and v != v) else (v.to_pydatetime() if isinstance(v, pd.Timestamp) else v) for v in row])
        for cell in ws[1]:
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = head_fill
            cell.alignment = Alignment(vertical="center", wrap_text=True)
        ws.row_dimensions[1].height = 30
        cols = list(df.columns)
        for j, col in enumerate(cols, 1):
            letter = get_column_letter(j)
            fmt = "#,##0" if col in money else "#,##0.00" if col in num2 else "dd-mm-yyyy" if col in dates else None
            if fmt:
                for cell in ws[letter][1:]:
                    cell.number_format = fmt
            w = (widths or {}).get(col) or min(max(len(str(col)), *(len(str(v)) for v in df[col].head(300).astype(str))) + 2, 44) if len(df) else len(str(col)) + 2
            ws.column_dimensions[letter].width = max(9, w)
        ws.freeze_panes = "A2"
        ws.auto_filter.ref = ws.dimensions
        return ws

    summary = pd.DataFrame([
        ("Period (GRN dates)", meta["period_short"]), ("Purchase data to", meta["last_data"]), ("Saradha offers read", meta["pulled"]),
        ("Total 3-month loss (A + B, each line once)", round(t["loss"], 2)), ("A: Saradha offer today vs our rate", round(t["loss_a"], 2)),
        ("B: missed offers in our purchases", round(t["loss_b"], 2)), ("Lines with a loss", t["lines"]), ("Products with a loss", t["products"]),
        ("Lines in both A and B (counted once)", t["overlap_lines"]), ("Outside-supplier purchase lines", t["purchase_lines"]),
        ("Outside-supplier purchase value", round(t["purchase_value"], 2)), ("Own-group lines left out", t["own_lines"]),
        ("45-day profit list: items", t["items45"]), ("45-day profit list: profit per 45 days", round(t["gain45"], 2)),
        ("Saradha portal lines / in stock / offers", f"{t['portal_lines']} / {t['portal_in_stock']} / {t['portal_offers']}"),
        ("Note", "A uses today's Saradha offers; the offer that ran on each purchase date is not known. DRAFT."),
    ], columns=["Item", "Value"])
    bs = res["by_store"].rename(columns={"store": "Store", "lines": "Lines", "A": "A Saradha", "B": "B missed", "loss": "Counted loss",
                                          "paid": "Value of these lines"})
    ws = sheet("1 Summary", summary, widths={"Item": 46, "Value": 60})
    ws.append([])
    ws.append(list(bs.columns))
    for cell in ws[ws.max_row]:
        cell.font = Font(bold=True)
    for r in bs.itertuples(index=False):
        ws.append([round(v, 2) if isinstance(v, float) else v for v in r])

    a = res["A"]
    sheet("2 A Saradha vs our rate", pd.DataFrame({
        "Store": a.store_code, "GRN date": a.grn_date, "GRN no": a.grn_no, "Product code": a.product_code, "Product": a.product_name,
        "Company": a.company, "Supplier": a.supplier_name, "Qty": a.qty, "Free": a.free, "Our net": a.net_rate, "Our PTR": a.ptr, "MRP": a.mrp,
        "Portal product": a.portal_name, "Portal pack": a.portal_packing, "Saradha firm": a.firm_name, "Offer": a.portal_scheme,
        "Portal PTR": a.portal_ptr, "Offer net": a.portal_offer_net, "Portal stock": a.portal_available, "Loss": a.loss_a,
        "Match method": a.method, "match": a.match}),
        money=("Loss",), num2=("Our net", "Our PTR", "MRP", "Portal PTR", "Offer net"), dates=("GRN date",))
    b = res["B"]
    sheet("3 B Missed offers", pd.DataFrame({
        "Store": b.store_code, "GRN date": b.grn_date, "GRN no": b.grn_no, "Product code": b.product_code, "Product": b.product_name,
        "Company": b.company, "Supplier": b.supplier_name, "Qty": b.qty, "Free": b.free, "Our net": b.net_rate, "MRP": b.mrp,
        "Offer base": b.o_base, "Offer free": b.o_free, "Offer store": b.o_store, "Offer supplier": b.o_supplier, "Offer GRN": b.o_grn,
        "Offer date": b.o_date, "Offer net": b.o_net, "Our net / offer net": (b.net_rate / b.o_net).round(2), "Loss": b.loss_b,
        "Offer at another store": b.other_store.map({True: "Yes", False: ""})}),
        money=("Loss",), num2=("Our net", "MRP", "Offer net"), dates=("GRN date", "Offer date"))
    comb = res["combined"]
    sm = comb.groupby(["store", "month"]).agg(Lines=("loss", "size"), A=("loss_a", "sum"), B=("loss_b", "sum"),
                                              Counted=("loss", "sum")).reset_index()
    sm["month"] = sm.month.astype(str)
    sheet("4 Store x Month", sm.rename(columns={"store": "Store", "month": "Month", "Counted": "Counted loss"}),
          money=("A", "B", "Counted loss"))
    sup = res["by_supplier"].rename(columns={"supplier_name": "Name"}).assign(Type="Supplier")
    com = res["by_company"].rename(columns={"company": "Name"}).assign(Type="Company")
    sc = pd.concat([sup, com])[["Type", "Name", "lines", "products", "A", "B", "loss"]].rename(
        columns={"lines": "Lines", "products": "Products", "loss": "Counted loss"})
    sheet("5 Supplier & Company", sc, money=("A", "B", "Counted loss"))
    top = res["top"]
    sheet("6 Top products", pd.DataFrame({"Rank": range(1, len(top) + 1), "Product": top["product"], "MRP": top.mrp, "Stores": top.stores,
                                          "Lines": top.lines, "Packs": top.packs, "Suppliers": top.suppliers, "Avg net": top.avg_net,
                                          "Best offer seen": top.offer_ref, "A": top.A, "B": top.B, "Counted loss": top.loss}),
          money=("A", "B", "Counted loss"), num2=("MRP", "Avg net"))
    u = res["util"]
    sheet("7 Saradha offer use", pd.DataFrame({
        "Product": u["product"], "Saradha product": u.portal_product, "Saradha firm": u.firm, "Offer": u.scheme, "Offer PTR": u.offer_ptr,
        "Offer net": u.offer_net, "Saradha stock": u.saradha_stock, "Sold 3 months (3 stores)": u.sold3m, "Stores selling": u.sold_stores,
        "Bought Saradha with offer": u.sar_offer, "Bought Saradha without offer": u.sar_plain, "Bought other, with free": u.other_free,
        "Bought other, no free": u.other_plain, "Via own group": u.own_group, "Offer use %": u.offer_use_pct,
        "Our avg net (outside group)": u.avg_net_outside, "Loss vs today's offer": u.loss_a, "Verdict": u.verdict, "Match": u.match}),
        money=("Loss vs today's offer",), num2=("Offer PTR", "Offer net", "Our avg net (outside group)"))
    x = res["list45"]
    sheet("8 45-day profit list", pd.DataFrame({
        "Product": x.sold_name, "Offer from": x.supplier, "Source": x.source, "Offer ref": x.offer_ref, "Offer": x.scheme,
        "Offer PTR": x.offer_ptr, "Offer net": x.offer_net, "Avg paid (plain)": x.avg_net, "Plain lines": x.plain_lines, "Lot": x.lot,
        "Packs sold 45d (3 stores)": x.packs45, "Lots in 45d": x.lots45, "Stores": x.store_list, "SHP buys": x.shp_buys,
        "Supplier stock": x.supplier_stock, "Profit per 45 days": x.gain45, "Match": x.match}),
        money=("Profit per 45 days",), num2=("Offer PTR", "Offer net", "Avg paid (plain)"))
    mt = res["matches"]
    sheet("9 Method & matches", pd.DataFrame({
        "Store": mt.store_code, "Product code": mt.product_code, "Our product": mt.product_name, "Sale unit": mt.sale_unit, "Our PTR": mt.our_ptr,
        "Portal product": mt.portal_name, "Portal pack": mt.portal_packing, "Saradha firm": mt.firm_name, "Offer": mt.portal_scheme,
        "Portal PTR": mt.portal_ptr, "Offer net": mt.portal_offer_net, "Match method": mt.method, "match": mt.match,
        "Used in report": mt.used_in_report}), num2=("Our PTR", "Portal PTR", "Offer net"))
    wb.save(path)


def main():
    work, out = Path(sys.argv[1]), Path(sys.argv[2])
    res = pd.read_pickle(work / "results.pkl")
    t = res["totals"]
    out.mkdir(parents=True, exist_ok=True)
    today = pd.Timestamp(t["today"])
    pulled = (t.get("portal") or {}).get("pulled_at") or ""
    meta = {"title": f"SMS Offer Loss 3 Months {today:%d-%m-%Y} DRAFT",
            "period": f"GRN {pd.Timestamp(t['since']):%d-%m-%Y} to {pd.Timestamp(t['last_data']):%d-%m-%Y}",
            "period_short": f"{pd.Timestamp(t['since']):%d-%m-%Y} to {pd.Timestamp(t['last_data']):%d-%m-%Y}",
            "last_data": f"{pd.Timestamp(t['last_data']):%d-%m-%Y}", "prepared": f"{today:%d-%m-%Y}",
            "pulled": pd.Timestamp(pulled).strftime("%d-%m-%Y %H:%M") if pulled else "n/a"}
    base = out / meta["title"]
    build_pdf(res, base.with_suffix(".pdf"), meta)
    build_xlsx(res, base.with_suffix(".xlsx"), meta)
    print(base.with_suffix(".pdf"))
    print(base.with_suffix(".xlsx"))


if __name__ == "__main__":
    main()
