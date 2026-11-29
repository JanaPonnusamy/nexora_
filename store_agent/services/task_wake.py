"""Wake the sync loop early when HO has work for us.

The full sync cycle (config refresh + store SQL connection + task poll) runs
every SYNC_POLL_SECONDS (60s). Running it more often would hit each store's
database far more, but waiting a full minute meant a "Sync now" pressed in the
Sync dashboard sat PENDING for up to 60s (plus the multi-store stagger) before
any progress appeared. Between cycles we instead ask HO's cheap read-only
pending-task endpoint every few seconds and cut the sleep short as soon as a
task is waiting, so a manual sync starts within a few seconds.
"""
import time

import requests

WAKE_CHECK_SECONDS = 4
WAKE_REQUEST_TIMEOUT = 5


def pending_store_ids(ho_url, store_ids, session=None):
    """Store ids (from ``store_ids``) that have a PENDING task on HO.

    Never raises: an unreachable HO just reports nothing pending, and the
    regular full cycle keeps its own failover handling."""
    http = session or requests
    base = (ho_url or "").rstrip("/")
    found = []
    for store_id in store_ids:
        try:
            response = http.get(
                f"{base}/api/sync/tasks/pending/{store_id}",
                timeout=WAKE_REQUEST_TIMEOUT,
            )
            if response.status_code == 200 and response.json():
                found.append(store_id)
        except Exception:
            continue
    return found


def wait_for_task(ho_url_fn, store_ids_fn, max_wait_seconds,
                  check_every=WAKE_CHECK_SECONDS, sleep=time.sleep,
                  clock=time.monotonic, checker=pending_store_ids):
    """Sleep up to ``max_wait_seconds``; return early with the store ids that
    have a PENDING task as soon as HO reports one. Returns [] on timeout.

    ``ho_url_fn`` / ``store_ids_fn`` are called on every check so a route
    failover or a changed store assignment is picked up mid-wait."""
    deadline = clock() + max_wait_seconds
    with requests.Session() as session:
        while True:
            remaining = deadline - clock()
            if remaining <= 0:
                return []
            sleep(min(check_every, remaining))
            if clock() >= deadline:
                return []
            try:
                found = checker(ho_url_fn(), list(store_ids_fn()), session=session)
            except Exception:
                found = []
            if found:
                return found
