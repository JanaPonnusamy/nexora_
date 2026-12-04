"""2026-11-29: the evening order ran on a Sunday, an order-summary image was sent
18 times to one group, and a warehouse order was not treated as an HO order."""
import datetime

from modules.legacy_order import evening_order, order_notice, service

SUNDAY = datetime.datetime(2026, 11, 29, 18, 30)
MONDAY = datetime.datetime(2026, 11, 30, 18, 30)


def test_evening_does_not_run_on_sunday_by_default():
    assert evening_order.is_due(SUNDAY, "18:25", None, 180) is False
    assert evening_order.is_due(MONDAY, "18:25", None, 180) is True


def test_evening_days_are_configurable():
    assert evening_order.is_due(SUNDAY, "18:25", None, 180, days=[6]) is True
    assert evening_order.is_due(MONDAY, "18:25", None, 180, days=[6]) is False


def test_evening_next_run_skips_sunday():
    saturday_evening_done = datetime.datetime(2026, 11, 28, 19, 0)
    nxt = evening_order.next_run(saturday_evening_done, True, "18:25", datetime.date(2026, 11, 28), 180)
    assert nxt == datetime.datetime(2026, 11, 30, 18, 25)  # Monday, not Sunday
    assert evening_order.next_run(SUNDAY, False, "18:25", None, 180) is None
    assert evening_order.next_run(SUNDAY, True, "18:25", None, 180, days=[]) is None


def test_clean_days_defaults_and_validates():
    assert evening_order.clean_days(None) == [0, 1, 2, 3, 4, 5]
    assert evening_order.clean_days([6, 6, 2, 9, "x"]) == [2, 6]


def test_warehouse_order_is_an_ho_order_even_with_blank_min_days():
    assert "warehouse" in order_notice.skip_reason({"min_days": None}, "NMW")
    assert order_notice.skip_reason({"min_days": None}, "NMA") is None
    assert order_notice.skip_reason({"min_days": 32}, "NMA") is not None  # >= HO threshold


def test_supplier_assignment_change_does_not_resend_the_image(monkeypatch):
    sent = []
    monkeypatch.setattr(order_notice, "send_async", lambda store, job_id=None: sent.append((store, job_id)))
    monkeypatch.setattr(service, "_prewarm_qty_check", lambda store: None)
    import modules.ordernmc_mirror.service as mirror
    monkeypatch.setattr(mirror, "push_for_store", lambda store: [])
    service._push_to_mirrors("NMA")  # router path: no job
    assert sent == []
    service._push_to_mirrors("NMA", "job-1")  # a completed order
    assert sent == [("NMA", "job-1")]
