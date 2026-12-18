"""Live device sync gate: a stuck execution the reaper failed and re-queued
is followed to its fresh retry instead of failing the Order Process."""
import pytest

from modules.legacy_order import device_sync


def _patch(monkeypatch, statuses, retry=None):
    seq = iter(statuses)
    monkeypatch.setattr(device_sync, "_tenant_id", lambda store_id: "T1")
    monkeypatch.setattr(device_sync.scheduler_repository, "claim_manual",
                        lambda *a, **k: {"execution_id": "STUCK", "status": "PENDING", "created": False})
    monkeypatch.setattr(device_sync, "_execution_status", lambda execution_id: next(seq)[execution_id])
    monkeypatch.setattr(device_sync, "_fresh_retry_for", lambda store_id, execution_id: retry)
    monkeypatch.setattr(device_sync, "_agent_heartbeat_age_seconds", lambda store_id: 5)
    monkeypatch.setattr(device_sync.time, "sleep", lambda s: None)


def test_follows_the_fresh_retry_after_a_stuck_execution_is_failed(monkeypatch):
    _patch(monkeypatch, [{"STUCK": "PENDING"}, {"STUCK": "FAILED"}, {"FRESH": "RUNNING"}, {"FRESH": "COMPLETED"}],
           retry="FRESH")
    assert device_sync.trigger_and_wait("S1", "SMA") == "FRESH"


def test_failed_without_a_fresh_retry_still_fails(monkeypatch):
    _patch(monkeypatch, [{"STUCK": "FAILED"}])
    with pytest.raises(device_sync.DeviceSyncFailed):
        device_sync.trigger_and_wait("S1", "SMA")
