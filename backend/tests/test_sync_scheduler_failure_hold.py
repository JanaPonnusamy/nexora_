import datetime as dt

from modules.sync import scheduler_repository as repo
from modules.sync import scheduler_service as svc

STORE = {"store_id": "S1", "store_code": "SHP", "store_name": "SHP", "tenant_id": "T"}
SCHEDULE = {"schedule_id": 1, "tenant_id": "T", "store_id": None, "schedule_name": "Every 30",
            "interval_minutes": 30, "sync_mode": "FULL"}


class _Cur:
    def execute(self, *a, **k):
        return self

    def fetchall(self):
        return []


class _Conn:
    def cursor(self):
        return _Cur()

    def commit(self):
        pass


def _tick(monkeypatch, state, slot_used=False):
    """Run one scheduler pass with a fake store whose (failed, offline) is
    ``state``; returns the slots dispatch() was called with."""
    calls = []
    monkeypatch.setattr(repo, "ensure_schema", lambda cur: None)
    monkeypatch.setattr(svc.SyncAdminRepository, "ensure_schema", lambda self, cur: None)
    monkeypatch.setattr(svc.SyncAdminRepository, "_reap_stale_executions", lambda self, cur: None)
    monkeypatch.setattr(repo, "ensure_default_schedules", lambda cur: 0)
    monkeypatch.setattr(repo, "get_enabled_interval_schedules", lambda cur: [SCHEDULE])
    monkeypatch.setattr(repo, "count_active_syncs", lambda cur: 0)
    monkeypatch.setattr(repo, "resolve_stores", lambda cur, t, s: [STORE])
    monkeypatch.setattr(repo, "failed_and_offline", lambda cur, sid: state)
    monkeypatch.setattr(repo, "get_slot_execution", lambda *a: ("X", "FAILED") if slot_used else None)

    def dispatch(schedule, store, slot, has_slot):
        calls.append(slot)
        return {"outcome": "CLAIMED", "execution_id": "E"}

    monkeypatch.setattr(repo, "dispatch", dispatch)
    svc._run_tick_locked(_Conn())
    return calls


def test_failed_and_offline_creates_no_sync(monkeypatch):
    svc._held.clear()
    assert _tick(monkeypatch, (True, True)) == []
    assert _tick(monkeypatch, (True, True)) == []  # every later slot too
    assert "S1" in svc._held


def test_heartbeat_back_starts_sync_now_even_if_slot_used(monkeypatch):
    svc._held.clear()
    _tick(monkeypatch, (True, True))
    calls = _tick(monkeypatch, (True, False), slot_used=True)
    assert len(calls) == 1
    assert calls[0].second == 0 and calls[0] > dt.datetime.now() - dt.timedelta(minutes=1)
    assert "S1" not in svc._held


def test_offline_after_a_good_sync_still_gets_its_one_try(monkeypatch):
    svc._held.clear()
    assert len(_tick(monkeypatch, (False, True))) == 1


def test_online_store_with_failed_sync_keeps_normal_slots(monkeypatch):
    svc._held.clear()
    calls = _tick(monkeypatch, (True, False))
    assert len(calls) == 1 and calls[0].minute in (0, 30)
