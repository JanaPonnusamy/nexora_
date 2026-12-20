"""Not-supplied watch list: matching a watched product to supplier stock, the
alert text, and the PM close rules (legacy_order/supply_watch.py)."""
import pytest

from modules.legacy_order import supply_watch as sw


def _row(sup, code, name, stock, spc_link=None):
    return {"supplier_code": sup, "supplier_product_code": code, "name": name, "stock": stock, "mrp": None,
            "rate": None, "as_of": "2026-12-20T20:00:00", "store_product_code": spc_link}


def _idx():
    return sw.stock_index([
        _row("23066", "A1", "CALCIPELLE C OINT 30GM", 1),
        _row("SPP", "S9", "CARNISURE PLUS TAB", 10),
        _row("292", "5523", "JUSTFEEL D", 120, spc_link="777"),
        _row("107", "9001", "CLONATE OINT (30GM)", 22),
        _row("OMKAR", "O5", "MOXIBLU LX EYE DROPS", 8),
    ])


def test_same_name_is_found():
    found, possible = sw.match_item({"product_code": 1, "product_name": "CARNISURE PLUS TAB", "mrp": None}, _idx())
    assert [f["supplier_code"] for f in found] == ["SPP"]
    assert found[0]["how"] == "same name" and found[0]["stock"] == 10
    assert possible == []


def test_close_spelling_is_found():
    found, _ = sw.match_item({"product_code": 2, "product_name": "CALCIPELLE C OINT 30G", "mrp": None}, _idx())
    assert [f["supplier_code"] for f in found] == ["23066"]
    assert found[0]["how"] == "close name"


def test_store_product_code_link_is_found():
    found, _ = sw.match_item({"product_code": 777, "product_name": "JUSTFEEL-D TAB", "mrp": None}, _idx())
    assert found and found[0]["how"] == "linked" and found[0]["supplier_code"] == "292"


def test_code_pair_to_an_unrelated_name_is_ignored():
    # srisaradha.in web ids are not bill codes: a pair can point at another product
    found, _ = sw.match_item({"product_code": 3, "product_name": "DERMADEW SHAMPOO 80ML", "mrp": None}, _idx(),
                             pairs=[("107", "9001")])
    assert found == []


def test_weaker_name_is_only_possible():
    found, possible = sw.match_item({"product_code": 4, "product_name": "MOXIBLU EYE DROPS", "mrp": None}, _idx())
    assert found == []
    assert [p["supplier_code"] for p in possible] == ["OMKAR"] and p_score_in_range(possible[0])


def p_score_in_range(p):
    return sw.SUGGEST_SCORE <= p["score"] < sw.AUTO_SCORE


def test_keep_watching_ignores_suppliers_already_shown():
    found, _ = sw.match_item({"product_code": 1, "product_name": "CARNISURE PLUS TAB", "mrp": None}, _idx())
    assert sw.new_keys(found, found[0]["key"]) == []
    assert sw.new_keys(found, "OTHER|1") == found


def test_alert_text_fits_one_whatsapp_row():
    items = [{"product_name": f"PRODUCT NUMBER {i} TAB 10S", "found": [
        {"supplier_code": "23066", "supplier_name": "SHREE AMMAN PHARMA INDIA (P) LTD", "stock": 1},
        {"supplier_code": "SPP", "supplier_name": "S P PHARMA DISTRIBUTORS", "stock": 12}]} for i in range(40)]
    text = sw.alert_text("SMG", items)
    assert len(text) <= 1000
    assert text.startswith("SMG - not-supplied items now in stock at suppliers (40):")
    assert "more" in text and text.endswith("remove it with a reason.")
    assert "Shree Amman Pharma avl, S P Pharma 12" in text


def test_supplier_short_names():
    assert sw.supplier_short("SHREE AMMAN PHARMA INDIA (P) LTD") == "Shree Amman Pharma"
    assert sw.supplier_short("WESTERN MEDICARE MARKETING") == "Western Medicare Ma…"


def test_close_needs_a_known_reason_and_a_note_for_other():
    with pytest.raises(ValueError):
        sw.close_item("SMG", 1, "WHATEVER")
    with pytest.raises(ValueError):
        sw.close_item("SMG", 1, "OTHER", note=" ")
