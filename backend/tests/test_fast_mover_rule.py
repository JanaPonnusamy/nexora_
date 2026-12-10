"""Fast-mover cover rule (legacy_order.fast_mover) and the deep non-moving
classes (procurement.nonmoving_network) -- pure logic, no database."""
import contextlib
import decimal

import pytest

from modules.legacy_order import fast_mover
from modules.procurement import nonmoving_network as net

S = {"enabled": True, "auto_enabled": False, "min_days": 8, "max_days": 10, "top_n": 2}


def test_fast_line_dolo_like_product():
    # 900 sold in 90 days = 10/day; normal 13/18 -> min 130, max 180; stock 40; strip of 15.
    fmin, fmax, qty = fast_mover.fast_line(900, 40, 15, 130, 180, 10, 6, S)
    assert (fmin, fmax) == (80, 100)
    assert qty == 4  # ceil((100 - 40) / 15)


def test_fast_line_stock_already_covers_fast_min():
    assert fast_mover.fast_line(900, 85, 15, 130, 180, 7, 6, S)[2] == 0


def test_fast_line_never_above_normal_and_keeps_big_bill():
    # Largest single bill (150) beats 10-day cover (100) but is capped at normal max (120).
    fmin, fmax, qty = fast_mover.fast_line(900, 0, 10, 130, 120, 12, 150, S)
    assert fmax == 120 and qty == 12


def test_fast_line_skips_unusable_lines():
    assert fast_mover.fast_line(0, 0, 10, 1, 1, 1, 0, S) is None
    assert fast_mover.fast_line(90, 0, 0, 13, 18, 2, 0, S) is None
    assert fast_mover.fast_line(90, 0, 10, 13, 18, 0, 0, S) is None


def test_is_active_manual_auto_and_override():
    st = dict(S, enabled=True, auto_enabled=False)
    assert fast_mover.is_active(st, "manual") is True
    assert fast_mover.is_active(st, "evening") is False
    assert fast_mover.is_active(st, "auto", override=True) is True
    assert fast_mover.is_active(st, "manual", override=False) is False


COLUMNS = ["productcode", "productname", "TotalStock", "SaleUnit", "slsqty", "MinQty", "MaxQty",
           "WantedType", "OrderQty", "OrderId"]


def _rows():
    return [
        # top seller, Decimal values like the legacy SQL
        (1, "DOLO 650", decimal.Decimal(40), decimal.Decimal(15), decimal.Decimal(900), decimal.Decimal(130),
         decimal.Decimal(180), "Regular Order Based Min & Max", decimal.Decimal(10), 20261129120000),
        (2, "SECOND", 0.0, 10.0, 450.0, 65.0, 90.0, "Regular Order Based Min & Max", 9.0, 20261129120000),
        (3, "SLOW", 0.0, 1.0, 9.0, 2.0, 2.0, "Regular Order Based Min & Max", 2.0, 20261129120000),
        (4, "PINNED", 0.0, 1.0, 90.0, 13.0, 18.0, "Regular Order Based Min & Max", 18.0, 20261129120000),
        (5, "EXTRA", 0.0, 1.0, 2.0, 1.0, 1.0, "Additional Row", 1.0, 20261129120000),
    ]


@contextlib.contextmanager
def _fake_db(monkeypatch, settings, pins):
    rank = {1: {"bills": 500, "maxbill": 6}, 2: {"bills": 300, "maxbill": 3}, 3: {"bills": 5, "maxbill": 1},
            4: {"bills": 40, "maxbill": 2}, 5: {"bills": 400, "maxbill": 1}}

    class _Conn:
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def cursor(self):
            return None

    monkeypatch.setattr(fast_mover, "get_settings", lambda store: dict(settings))
    monkeypatch.setattr(fast_mover, "_sales_rank", lambda cur, store, since: rank)
    monkeypatch.setattr(fast_mover, "_pins", lambda cur, store: dict(pins))
    monkeypatch.setattr(fast_mover.database, "get_central_connection", lambda: _Conn())
    yield


def test_apply_to_order_rewrites_only_fast_lines(monkeypatch):
    with _fake_db(monkeypatch, S, {4: "FAST", 2: "NEVER"}):
        rows, records, summary = fast_mover.apply_to_order("NMA", COLUMNS, _rows(), trigger="manual")
    by_code = {r["product_code"]: r for r in records}
    # 1 = top by bills, 4 = pinned; 2 is top but pinned NEVER; 3 not top; 5 is an Additional Row.
    assert set(by_code) == {1, 4}
    assert by_code[1]["reason"] == "TOP" and by_code[4]["reason"] == "PINNED"
    assert summary["active"] and summary["fast_lines"] == 2
    dolo = rows[0]
    assert dolo[8] == decimal.Decimal(4) and isinstance(dolo[8], decimal.Decimal)  # same type as the engine's
    assert dolo[7] == "Fast Mover 8/10 Days"
    assert rows[1][8] == 9.0 and rows[2][8] == 2.0  # untouched
    assert by_code[1]["normal_qty"] == 10 and by_code[1]["fast_qty"] == 4


def test_apply_to_order_off_keeps_quantities_but_records_lines(monkeypatch):
    # Top 3 by bills = 1, 5, 2; 5 is an Additional Row, so 1 and 2 are recorded.
    with _fake_db(monkeypatch, dict(S, enabled=False, top_n=3), {}):
        rows, records, summary = fast_mover.apply_to_order("NMA", COLUMNS, _rows(), trigger="manual")
    assert not summary["active"] and summary["fast_lines"] == 0
    assert rows[0][8] == decimal.Decimal(10)
    assert {r["product_code"] for r in records} == {1, 2}
    assert all(r["rule"] == fast_mover.RULE_NORMAL for r in records)


def test_apply_to_order_leaves_out_lines_stock_already_covers(monkeypatch):
    rows = _rows()
    # DOLO with 120 in stock: 900/90 = 10 a day, so the 8-day fast min (80) is covered.
    rows[0] = (1, "DOLO 650", 120.0, 15.0, 900.0, 130.0, 180.0, "Regular Order Based Min & Max", 1.0, 20261129120000)
    for trigger in ("manual", "morning", "evening", "auto"):
        with _fake_db(monkeypatch, dict(S, enabled=True, auto_enabled=True), {4: "FAST"}):
            out, records, summary = fast_mover.apply_to_order("NMA", COLUMNS, list(rows), trigger=trigger)
        assert [r[0] for r in out] == [2, 3, 4, 5], trigger
        assert {r["product_code"] for r in records} == {4}
        assert summary["excluded_lines"] == 1


def test_apply_to_order_off_keeps_covered_lines(monkeypatch):
    rows = _rows()
    rows[0] = (1, "DOLO 650", 120.0, 15.0, 900.0, 130.0, 180.0, "Regular Order Based Min & Max", 1.0, 20261129120000)
    with _fake_db(monkeypatch, dict(S, enabled=False, auto_enabled=False), {}):
        out, _, summary = fast_mover.apply_to_order("NMA", COLUMNS, list(rows), trigger="morning")
    assert len(out) == 5 and summary["excluded_lines"] == 0


def test_run_override_carries_its_own_fast_days(monkeypatch):
    # The grid's 5/7 instead of the saved 8/10: DOLO (10 a day, stock 40) needs 70 - 40 = 30 -> 2 packs of 15.
    fast_mover.set_run_override("NMA", True, 5, 7)
    with _fake_db(monkeypatch, dict(S, enabled=False), {}):
        rows, records, summary = fast_mover.apply_to_order("NMA", COLUMNS, _rows())
    assert summary["active"] and summary["settings"]["min_days"] == 5 and summary["settings"]["max_days"] == 7
    assert rows[0][7] == "Fast Mover 5/7 Days" and records[0]["fast_days"] == "5/7"
    with pytest.raises(ValueError):
        fast_mover.run_days(S, 9, 4)


def test_run_override_carries_its_own_top_n(monkeypatch):
    # Top 1 by bills is DOLO only (code 5 is an Additional Row, not in the top 1).
    fast_mover.set_run_override("NMA", None, top_n=1)
    with _fake_db(monkeypatch, dict(S, enabled=True, top_n=100), {}):
        _, records, summary = fast_mover.apply_to_order("NMA", COLUMNS, _rows())
    assert summary["active"] and summary["settings"]["top_n"] == 1
    assert {r["product_code"] for r in records} == {1}
    assert fast_mover.run_days(S, None, None, 99999)["top_n"] == fast_mover.TOP_N_LIMIT


def test_ho_order_never_uses_the_fast_rule(monkeypatch):
    # Owner 2026-12-10: regular orders (Min days up to 25) follow the fast rule,
    # manual or automatic; an HO order (Min days over 25) never does.
    for trigger in ("manual", "morning", "evening", "auto"):
        fast_mover.set_run_override("NMA", True, 5, 7)
        with _fake_db(monkeypatch, dict(S, enabled=True, auto_enabled=True), {4: "FAST"}):
            rows, _, summary = fast_mover.apply_to_order("NMA", COLUMNS, _rows(), trigger=trigger, min_days=32)
        assert summary["ho_order"] and not summary["active"], trigger
        assert rows[0][8] == decimal.Decimal(10)  # untouched
    with _fake_db(monkeypatch, dict(S, enabled=True, auto_enabled=True), {}):
        _, _, regular = fast_mover.apply_to_order("NMA", COLUMNS, _rows(), trigger="morning", min_days=25)
    assert regular["active"] and not regular["ho_order"]


def test_run_override_is_used_once(monkeypatch):
    fast_mover.set_run_override("NMA", True)
    with _fake_db(monkeypatch, dict(S, enabled=False), {}):
        _, _, first = fast_mover.apply_to_order("NMA", COLUMNS, _rows())
        _, _, second = fast_mover.apply_to_order("NMA", COLUMNS, _rows())
    assert first["active"] is True and second["active"] is False


def test_network_classes():
    assert net.classify(10, 0, None, 400) == "NO_SALES"
    assert net.classify(10, 0, None, 20) == "NEW"
    assert net.classify(10, 5, 10, 5) == "OVERSTOCK"     # 10 days ago, but 180 days held
    assert net.classify(10, 90, 3, 5) == "ACTIVE"
    assert net.classify(10, 0, 120, 200) == "NM_RISK"
    assert net.classify(10, 0, 200, 300) == "NON_MOVING"
    assert net.classify(10, 0, 400, 500) == "DEAD"


def test_network_free_units():
    need, free = net.free_units(stock=100, expired=10, sold=90, cover_days=18, reserved=20)
    assert need == 18 and free == 52
    assert net.free_units(5, 0, 900, 18, 0) == (180, 0.0)
