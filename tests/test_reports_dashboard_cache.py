"""Read-through cache for the Dashboard reports (reports_router._cached). No DB."""

import os
import sys
import threading
import time

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_BACKEND = os.path.join(_REPO_ROOT, "backend")
if _BACKEND not in sys.path:
    sys.path.insert(0, _BACKEND)

from modules.procurement.reports import reports_router as rr  # noqa: E402


def setup_function():
    rr._cache.clear()
    rr._cache_locks.clear()


def test_hit_within_ttl_and_miss_after(monkeypatch):
    calls = []
    compute = lambda: calls.append(1) or len(calls)  # noqa: E731
    assert rr._cached(("k",), 60, compute) == 1
    assert rr._cached(("k",), 60, compute) == 1
    assert len(calls) == 1
    # Age the entry past its TTL.
    at, value = rr._cache[("k",)]
    rr._cache[("k",)] = (at - 120, value)
    assert rr._cached(("k",), 60, compute) == 2


def test_concurrent_first_requests_share_one_run():
    calls = []

    def slow():
        calls.append(1)
        time.sleep(0.2)
        return "report"

    results = []
    threads = [threading.Thread(target=lambda: results.append(rr._cached(("dash", "T"), 60, slow))) for _ in range(5)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert results == ["report"] * 5
    assert len(calls) == 1


def test_failed_compute_is_not_cached():
    def boom():
        raise RuntimeError("db down")

    try:
        rr._cached(("x",), 60, boom)
    except RuntimeError:
        pass
    assert ("x",) not in rr._cache
    assert rr._cached(("x",), 60, lambda: "ok") == "ok"
