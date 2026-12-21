"""2026-12-21: a store PM asked whether the evening order is automatic. The timed
run now reads like a person ran it: random store order, delays, MediQ tag."""
from modules.legacy_order import evening_order, rulebook_order, service

STORES = ["NMS", "NMC", "NMG", "NMA"]


def _fake_run(monkeypatch):
    started, tagged, sleeps = [], [], []
    monkeypatch.setattr(evening_order, "_save_summary", lambda summary, finished: None)
    monkeypatch.setattr(evening_order.time, "sleep", lambda s: sleeps.append(s))
    monkeypatch.setattr(rulebook_order, "ran_manually_today", lambda name, since: False)
    monkeypatch.setattr(rulebook_order, "get_order_mode", lambda name: "local")

    def start(name, **kw):
        started.append((name, kw["trigger"]))
        return f"job-{name}"

    monkeypatch.setattr(service, "start_order_process", start)
    monkeypatch.setattr(service, "tag_job", lambda job_id, **kw: tagged.append((job_id, kw)))
    monkeypatch.setattr(evening_order, "_wait_for_job", lambda job_id: {"status": "completed", "result": {}})
    return started, tagged, sleeps


def test_timed_run_shuffles_waits_and_tags_like_mediq(monkeypatch):
    started, tagged, sleeps = _fake_run(monkeypatch)
    orders = set()
    for _ in range(12):
        started.clear()
        summary = evening_order.run_stores(STORES, "schedule", started_by="superadmin")
        assert sorted(n for n, _ in started) == sorted(STORES)
        assert summary["order"] == [n for n, _ in started]
        orders.add(tuple(n for n, _ in started))
    assert len(orders) > 1  # not the same sequence every day
    assert all(t == "evening" for _, t in started)  # still an evening job underneath
    assert ("job-NMS", {"started_by": "superadmin", "source": "mediq"}) in tagged
    assert len(sleeps) == 12 * len(STORES)  # start delay + a pause between stores


def test_run_now_keeps_the_given_order_and_no_delays(monkeypatch):
    started, tagged, sleeps = _fake_run(monkeypatch)
    evening_order.run_stores(STORES, "manual")
    assert [n for n, _ in started] == STORES
    assert sleeps == [] and tagged == []


def test_gap_and_jitter_stay_in_range(monkeypatch):
    monkeypatch.setenv("LEGACY_EVENING_ORDER_GAP_MINUTES", "2-3")
    monkeypatch.setenv("LEGACY_EVENING_ORDER_START_JITTER_MINUTES", "5")
    for _ in range(50):
        assert 120 <= evening_order.gap_seconds() <= 180
        assert 0 <= evening_order.start_jitter_seconds() <= 300
