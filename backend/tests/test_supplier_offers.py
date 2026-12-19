"""Supplier Offer List: file import parsing and the central / missed offer rules on small synthetic data."""
import datetime as dt

import pandas as pd

from modules.supplier_offers import file_import, repository as repo, service

TODAY = dt.date.today()


def test_txt_tab_file_with_combined_offer():
    raw = b"Item Name\tMRP\tPTR\tScheme\tStock\nDOLO 650 TAB\t30.91\t22.08\t10+1\t500\nOMEE CAP\t61\t23\t5+1\t40\nGrand Total\t\t\t\t\n"
    pre = file_import.preview(raw, "saradha.txt")
    assert pre["mapping"]["product_name"] == 0 and pre["mapping"]["scheme"] == 3
    rows, skipped = file_import.parse_offers(raw, "saradha.txt", pre["mapping"], "23039", "SRI SARADHA")
    assert [(r["product_key"], r["base_qty"], r["free_qty"]) for r in rows] == [("DOLO650TAB", 10, 1), ("OMEECAP", 5, 1)]
    assert round(rows[0]["net_rate"], 2) == round(22.08 * 10 / 11, 2)
    assert skipped == 1


def test_fixed_width_txt():
    raw = b"PRODUCT                 MRP     RATE   OFFER\nDOLO 650 TAB          30.91    22.08   10+1\n"
    pre = file_import.preview(raw, "list.txt")
    assert pre["headers"] == ["PRODUCT", "MRP", "RATE", "OFFER"]
    rows, _ = file_import.parse_offers(raw, "list.txt", pre["mapping"], "S1", "S1")
    assert rows[0]["base_qty"] == 10 and rows[0]["free_qty"] == 1


def _line(store, name, supplier, qty, free, net, mrp, days_ago, wh=0):
    return dict(line_id=f"{store}{name}{days_ago}{qty}", store_code=store, is_warehouse=wh, product_code="1", product_name=name,
                grn_date=TODAY - dt.timedelta(days=days_ago), grn_no=1, supplier_code=supplier, supplier_name=supplier,
                qty=qty, free=free, net_rate=net, ptr=net, mrp=mrp)


def _patch(monkeypatch, lines, sales, offers=None):
    monkeypatch.setattr(repo, "settings", lambda t: dict(repo.DEFAULTS))
    monkeypatch.setattr(repo, "purchase_lines", lambda t, d: lines)
    monkeypatch.setattr(repo, "sale_packs", lambda t, d: sales)
    monkeypatch.setattr(repo, "list_offers", lambda t, *a, **k: offers or [])


def test_missed_offer_other_store(monkeypatch):
    lines = [_line("SMG", "COFSILS GINGER", "RAMANA", 75, 24, 20.56, 35.62, 10),
             _line("SMA", "COFSILS GINGER", "RAMANA", 75, 0, 27.14, 35.62, 5)]
    _patch(monkeypatch, lines, [])
    out = service.missed("T")
    assert out["summary"]["lines"] == 1
    item = out["items"][0]
    assert item["store_code"] == "SMA" and item["o_store"] == "SMG" and round(item["extra"], 2) == round((27.14 - 20.56) * 75, 2)


def test_central_list_lot_sells_in_45_days_and_warehouse_items_left_out(monkeypatch):
    lines = [_line("SMA", "FOLBACT 1.5GM INJ", "GEETHA", 15, 0, 175.78, 240, 20),
             _line("SHP", "PAN 40", "X", 10, 0, 100, 150, 30, wh=1)]
    sales = [dict(store_code="SMA", is_warehouse=0, product_name="FOLBACT 1.5GM INJ", packs=60),
             dict(store_code="SMG", is_warehouse=0, product_name="FOLBACT 1.5GM INJ", packs=25),
             dict(store_code="SMG", is_warehouse=0, product_name="PAN 40", packs=500)]
    offers = [dict(source="PURCHASE", supplier_code="M", supplier_name="MANIMA", product_name="FOLBACT 1.5GM INJ",
                   product_key=repo.product_key("FOLBACT 1.5GM INJ"), mrp=240, ptr=187, net_rate=143.85, base_qty=10, free_qty=3),
              dict(source="PORTAL", supplier_code="X", supplier_name="X", product_name="PAN 40", product_key="PAN40",
                   mrp=150, ptr=100, net_rate=90, base_qty=10, free_qty=1)]
    _patch(monkeypatch, lines, sales, offers)
    out = service.central_list("T")
    names = [i["product_name"] for i in out["items"]]
    assert names == ["FOLBACT 1.5GM INJ"]          # PAN 40 is handled by the warehouse
    assert round(out["items"][0]["gain"], 2) == round((175.78 - 143.85) * 85, 2)


def test_purchase_report_missed_smaller_and_via_central(monkeypatch):
    from modules.supplier_offers import purchase_report
    lines = [_line("SMG", "COFSILS GINGER", "RAMANA", 75, 24, 20.56, 35.62, 10),        # offer
             _line("SMA", "COFSILS GINGER", "RAMANA", 75, 0, 27.14, 35.62, 5),          # missed, other store
             _line("SMF", "COFSILS GINGER", "RAMANA", 75, 5, 25.00, 35.62, 4),          # smaller offer
             _line("SHP", "ZINCOVIT TAB", "SP MEDITECH", 50, 10, 67.45, 105, 30, wh=1),  # warehouse offer
             _line("SMG", "ZINCOVIT TAB", "SHARADHA HOSPITAL PHARMACY", 20, 0, 70.0, 105, 3)]
    _patch(monkeypatch, lines, [])
    monkeypatch.setattr(repo, "settings", lambda t: {**repo.DEFAULTS, "own_supplier_pattern": "SHARADHA HOSPITAL"})
    monkeypatch.setattr(purchase_report, "_list_offers", lambda t: pd.DataFrame())
    rep = purchase_report.build("T", 90)
    got = {(r["store_code"], r["status"]): r for r in rep["lines"]}
    assert set(got) == {("SMA", "Missed offer"), ("SMF", "Smaller offer")}
    assert round(got[("SMA", "Missed offer")]["loss"], 2) == round((27.14 - 20.56) * 75, 2)
    assert rep["summary"]["central_offer"] == 1 and rep["central"][0]["store_code"] == "SMG"
    assert rep["store_vs_store"][0]["stores_without"] == "SMA, SMF"
    assert purchase_report.to_excel(rep, "T")[:2] == b"PK"


def test_two_batches_on_one_grn_are_one_offer(monkeypatch):
    from modules.supplier_offers import purchase_report
    lines = [_line("SHP", "KETAFUNG Z PLUS 90ML", "MUTHU MEENA", 8, 0, 180.082, 248.79, 12, wh=1),
             _line("SHP", "KETAFUNG Z PLUS 90ML", "MUTHU MEENA", 2, 1, 120.0547, 248.79, 12, wh=1),
             _line("SHP", "KETAFUNG Z PLUS 90ML", "MUTHU MEENA", 10, 1, 163.7109, 248.79, 40, wh=1)]
    lines[1]["line_id"] += "b"
    _patch(monkeypatch, lines, [])
    monkeypatch.setattr(purchase_report, "_list_offers", lambda t: pd.DataFrame())
    rep = purchase_report.build("T", 90)
    assert rep["lines"] == [] and rep["summary"]["with_offer"] == 2 and rep["summary"]["outside_lines"] == 2
