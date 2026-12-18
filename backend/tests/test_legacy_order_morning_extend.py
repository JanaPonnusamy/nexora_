"""Morning auto order (owner 2026-12-09, .32 SMS): the rule book takes the
store's saved Min/Max, `extend` keeps retrying past the last start time until
the store has its order, and WhatsApp alerts name stores without one."""
from __future__ import annotations

import datetime

import pytest

from modules.legacy_order import morning_alert, morning_order as mo, rulebook_order as rb

DAY = datetime.date(2026, 12, 10)
TENANT = {"tenant_id": None, "tenant_name": None, "database": "OrderSMS"}


def _settings(**kw):
    s = {"enabled": True, "run_at": "07:45", "until": "09:00", "retry_minutes": 10, "days": [0, 1, 2, 3, 4, 5],
         "extend": False, "alert_chat": "SMS Orders", "stores": ["SMG", "SMA", "SMF"]}
    s.update(kw)
    return s


def test_rule_params_use_the_stores_saved_min_max(monkeypatch):
    monkeypatch.setattr(rb.database, "platform_store_id", lambda name: None)
    monkeypatch.setattr(rb, "get_order_defaults", lambda name: {"min_days": 10, "max_days": 15, "recency_days": None})
    from modules.legacy_order import service
    monkeypatch.setattr(service, "default_recency_days", lambda name: 15)
    p = rb.rule_params("SMG")
    assert (p["min_days"], p["max_days"], p["recency_days"]) == (10, 15, 15)


def test_rule_params_keep_rule_book_values_when_nothing_saved(monkeypatch):
    monkeypatch.setattr(rb.database, "platform_store_id", lambda name: None)
    monkeypatch.setattr(rb, "get_order_defaults", lambda name: {"min_days": None, "max_days": None, "recency_days": None})
    from modules.legacy_order import service
    monkeypatch.setattr(service, "default_recency_days", lambda name: 15)
    p = rb.rule_params("SMG")
    assert (p["min_days"], p["max_days"]) == (13, 18)


@pytest.fixture
def run(monkeypatch):
    """run_store with the job failing on 'no bill from today'; returns the marks and alerts."""
    from modules.legacy_order import service

    marks, alerts = [], []
    monkeypatch.setattr(mo.morning_repair, "prepare", lambda *a, **k: None)
    monkeypatch.setattr(mo, "_mark", lambda store, day, status, message, **kw: marks.append((status, message, kw)))
    monkeypatch.setattr(mo, "_day_rows", lambda day: {"SMA": {"attempts": 20}})
    monkeypatch.setattr(mo.morning_alert, "queue", lambda store, day, kind, chat, text: alerts.append((kind, chat, text)))
    monkeypatch.setattr(mo.database, "active_database_name", lambda: "OrderSMS")
    monkeypatch.setattr(service, "start_order_process", lambda *a, **k: "job1")
    monkeypatch.setattr(rb, "get_order_mode", lambda name: "local")
    monkeypatch.setattr(mo, "_wait_for_job", lambda job_id: {
        "status": "failed", "result": {"checkpoint": {"ok": False, "message": "No sale bill from today yet."}}})
    return marks, alerts


def test_extend_keeps_retrying_past_until_with_no_try_limit(run):
    marks, alerts = run
    now = datetime.datetime.combine(DAY, datetime.time(10, 30))
    mo.run_store("SMA", _settings(extend=True), now, tenant=TENANT)
    status, message, kw = marks[-1]
    assert status == mo.WAITING and "Retrying at 10:40" in message
    assert not alerts


def test_extend_gives_up_only_when_the_day_is_over(run):
    marks, alerts = run
    now = datetime.datetime.combine(DAY, datetime.time(23, 55))
    mo.run_store("SMA", _settings(extend=True), now, tenant=TENANT)
    assert marks[-1][0] == mo.FAILED
    assert alerts and alerts[0][0] == morning_alert.FAILED and alerts[0][1] == "SMS Orders"


def test_without_extend_past_until_gives_up_and_alerts(run):
    marks, alerts = run
    now = datetime.datetime.combine(DAY, datetime.time(8, 55))
    mo.run_store("SMA", _settings(), now, tenant=TENANT)
    assert marks[-1][0] == mo.FAILED
    assert alerts[0][0] == morning_alert.FAILED and "SMS morning order - SMA: gave up" in alerts[0][2]


def test_cutoff_alerts_only_stores_without_an_order(monkeypatch):
    alerts = []
    monkeypatch.setattr(mo, "_target_stores", lambda configured: ["SMG", "SMA", "SMF"])
    monkeypatch.setattr(mo, "_day_rows", lambda day: {
        "SMG": {"status": mo.DONE}, "SMA": {"status": mo.WAITING, "message": "No sale bill from today yet."}})
    monkeypatch.setattr(mo.morning_alert, "queue", lambda store, day, kind, chat, text: alerts.append((store, kind, text)))
    mo._cutoff_alerts(TENANT, _settings(extend=True), datetime.datetime.combine(DAY, datetime.time(9, 1)))
    assert [a[0] for a in alerts] == ["SMA", "SMF"]
    assert all(a[1] == morning_alert.CUTOFF for a in alerts)
    assert "no order at 09:00" in alerts[0][2] and "Still retrying every 10 min" in alerts[0][2]
    assert "never came online" in alerts[1][2]


def test_alert_label_is_the_tenant_not_nathan():
    assert morning_alert.label(TENANT) == "SMS"
    assert morning_alert.label({"tenant_name": "Success", "database": "OrderSuccess"}) == "Success"
