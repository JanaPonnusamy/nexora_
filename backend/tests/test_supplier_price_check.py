"""Supplier price check (Purchase Manager, By Supplier): picked supplier's
last purchase cost vs the cheapest other supplier's."""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from modules.procurement import suggestion_service as svc  # noqa: E402


def _row(product, supplier, cost, rate=None, name=None, mrp=None):
    return {"product_code": product, "supplier_code": supplier, "supplier_name": name or f"SUP {supplier}",
            "last_item_cost": cost, "last_purchase_rate": rate, "last_mrp": mrp, "last_grn_date": "2026-11-20"}


def test_loss_when_another_supplier_was_cheaper():
    # ACEMIZ MR from the screenshot: picked SREE SASTHA 24.75, SHRI AMBIGAI 24.50.
    out = svc.price_verdicts([_row("323", "S1", 24.75), _row("323", "S2", 26.50), _row("323", "S3", 24.50, name="SHRI AMBIGAI")], ["S1"])
    v = out["323"]
    assert v["verdict"] == "loss"
    assert v["best_supplier_code"] == "S3" and v["best_supplier_name"] == "SHRI AMBIGAI"
    assert v["current_cost"] == 24.75 and v["best_cost"] == 24.50
    assert v["diff_pct"] == pytest.approx(1.02)


def test_best_when_picked_supplier_is_cheapest():
    out = svc.price_verdicts([_row("1", "S1", 24.50), _row("1", "S2", 26.50)], ["S1"])
    assert out["1"]["verdict"] == "best"
    assert out["1"]["diff_pct"] < 0


def test_rounding_noise_within_tolerance_is_best_not_loss():
    out = svc.price_verdicts([_row("1", "S1", 100.40), _row("1", "S2", 100.00)], ["S1"])  # +0.4%
    assert out["1"]["verdict"] == "best"


def test_only_and_none():
    out = svc.price_verdicts([_row("1", "S1", 10), _row("2", "S2", 10)], ["S1"])
    assert out["1"]["verdict"] == "only"
    assert out["2"]["verdict"] == "none"


def test_unified_supplier_codes_and_padding_and_rate_fallback():
    # A unified supplier has several member codes; codes may arrive padded;
    # missing item cost falls back to the purchase rate.
    rows = [_row("7", "94  ", None, rate=50.0), _row("7", "95", 48.0), _row("7", "200", 49.0)]
    out = svc.price_verdicts(rows, [" 94", "95"])
    assert out["7"]["current_cost"] == 48.0
    assert out["7"]["verdict"] == "best"


def test_rows_without_a_cost_are_ignored():
    out = svc.price_verdicts([_row("1", "S1", None), _row("1", "S2", 0)], ["S1"])
    assert out == {}


def test_price_check_validates_and_short_circuits(monkeypatch):
    with pytest.raises(Exception):
        svc.price_check("T", "", ["S1"], ["1"])
    called = []
    monkeypatch.setattr(svc.repo, "supplier_last_costs", lambda *a: called.append(a) or [])
    assert svc.price_check("T", "ST", [], ["1"])["products"] == {}
    assert called == []
    with pytest.raises(Exception):
        svc.price_check("T", "ST", ["S1"], [str(i) for i in range(svc.PRICE_CHECK_MAX_PRODUCTS + 1)])


def test_dexolac_higher_mrp_batch_is_compared_at_the_same_mrp():
    # DEXOLAC-1 400G: picked NATHAN C 398.79 @ MRP 490 (margin 18.6%);
    # NATHAN AGENCIES 411.51 @ 490. Both within 90 days -> picked is best.
    rows = [_row("9785", "NC", 398.79, rate=424.24, mrp=490), _row("9785", "NA", 411.51, rate=424.24, mrp=490)]
    v = svc.price_verdicts(rows, ["NC"])["9785"]
    assert v["verdict"] == "best"
    assert v["current_ptr"] == 424.24 and v["current_mrp"] == 490
    assert v["current_margin_pct"] == pytest.approx(18.61, abs=0.01)


def test_different_mrp_is_scaled_before_comparing():
    # Other supplier 400 @ MRP 500 is 392 at MRP 490: picked 398.79 @ 490 is
    # 1.73% dearer -> loss. Raw costs alone (398.79 vs 400) would say best.
    rows = [_row("1", "A", 398.79, mrp=490), _row("1", "B", 400.0, mrp=500)]
    v = svc.price_verdicts(rows, ["A"])["1"]
    assert v["verdict"] == "loss"
    assert v["best_cost_at_mrp"] == pytest.approx(392.0)
    assert v["diff_pct"] == pytest.approx(1.73, abs=0.01)
    # ...and a lower other-MRP batch can make a cheaper raw cost the worse deal.
    rows = [_row("2", "A", 398.79, mrp=490), _row("2", "B", 380.0, mrp=440)]
    assert svc.price_verdicts(rows, ["A"])["2"]["verdict"] == "best"


def test_price_check_asks_the_repo_for_the_90_day_window(monkeypatch):
    seen = []
    monkeypatch.setattr(svc.repo, "supplier_last_costs", lambda *a: seen.append(a) or [])
    out = svc.price_check("T", "ST", ["S1"], ["1"])
    assert seen[0][3] == 90 == svc.PRICE_WINDOW_DAYS
    assert out["window_days"] == 90


def test_lines_list_every_supplier_bill_cheapest_first():
    rows = [_row("1", "A", 398.79, rate=424.24, mrp=490), _row("1", "B", 400.0, mrp=500), _row("1", "C", 420.0, mrp=490)]
    rows[0].update(last_grn_number="G-77", last_discount=6, last_free_qty=0, last_qty=2)
    lines = svc.price_verdicts(rows, ["A"])["1"]["lines"]
    assert [l["supplier_code"] for l in lines] == ["B", "A", "C"]
    a = lines[1]
    assert a["picked"] is True and a["grn_number"] == "G-77" and a["discount_pct"] == 6 and a["qty"] == 2
    assert lines[0]["cost_at_mrp"] == pytest.approx(392.0)
