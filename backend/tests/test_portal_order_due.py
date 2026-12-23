import datetime

from modules.legacy_order import portal_order as po


def _cart(n, auto=True, at=10, cutoff=None):
    return {"cart": [{"id": i} for i in range(n)],
            "setting": {"auto_submit": auto, "submit_at_lines": at, "cutoff_time": cutoff}}


NOON = datetime.datetime(2026, 12, 23, 12, 0)


def test_threshold_sends_at_the_supplier_line_count():
    assert po._due(_cart(9), NOON) is None
    assert po._due(_cart(10), NOON) == "THRESHOLD"
    assert po._due(_cart(12, at=12), NOON) == "THRESHOLD"


def test_cutoff_sends_what_is_in_the_cart_shortly_before_the_cutoff():
    assert po._due(_cart(3, cutoff="12:10"), NOON) == "CUTOFF"      # within 15 min before
    assert po._due(_cart(3, cutoff="12:30"), NOON) is None          # too early
    assert po._due(_cart(3, cutoff="11:50"), NOON) is None          # cutoff passed


def test_nothing_without_auto_submit_or_lines():
    assert po._due(_cart(20, auto=False), NOON) is None
    assert po._due(_cart(0, cutoff="12:10"), NOON) is None
