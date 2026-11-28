"""Saturday afternoon regular order (owner request 2026-11-28, .32 SMS tenant):
one REGULAR Order Process per chosen store, one store at a time in the
configured order (SMA, SMF, SMG), started once between 15:00 and 16:00 on
Saturday, with NO compare against an earlier order.

Separate from the daily evening order (evening_order.py, which compares) and
from the morning order: its own dbo.LegacyOrderSchedule row (ScheduleKey
'SATURDAY'), claimed once per day with a conditional UPDATE so two backends on
the same database can't both run it. Runs against the HO's default legacy
database (OrderSMS on .32).

Env:
  LEGACY_SATURDAY_ORDER_DISABLED=1     don't start the loop (temp/test backends)
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import threading
import time

from modules.legacy_order import database, evening_order, repository

logger = logging.getLogger(__name__)

SCHEDULE_KEY = "SATURDAY"
DEFAULT_RUN_AT = "15:00"
DEFAULT_UNTIL = "16:00"
DEFAULT_DAYS = [5]  # datetime.weekday(): Saturday
POLL_SECONDS = 30
JOB_POLL_SECONDS = 5
JOB_TIMEOUT_SECONDS = 90 * 60

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()


def _hhmm(value, label):
    try:
        return evening_order.parse_run_at(value)
    except ValueError:
        raise ValueError(f"{label} must be HH:MM (24-hour).") from None


def _clean_days(days):
    out = set()
    for d in (DEFAULT_DAYS if days is None else days):
        try:
            if 0 <= int(d) <= 6:
                out.add(int(d))
        except (TypeError, ValueError):
            pass
    return sorted(out)


def is_due(now, run_at, until, days, last_run_date):
    """True on a chosen weekday, inside [run_at, until], once per date."""
    if now.weekday() not in days:
        return False
    if last_run_date is not None and last_run_date >= now.date():
        return False
    start = datetime.datetime.combine(now.date(), _hhmm(run_at, "Start time"))
    end = datetime.datetime.combine(now.date(), _hhmm(until, "Last start"))
    return start <= now <= end


def _read():
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        evening_order._ensure_schema(cur)
        row = cur.execute(
            "SELECT Enabled, RunAt, Stores, Options, LastRunDate, LastRunStartedAt, LastRunFinishedAt, "
            "LastRunSummary, UpdatedAt, UpdatedBy FROM dbo.LegacyOrderSchedule WHERE ScheduleKey = ?",
            SCHEDULE_KEY,
        ).fetchone()
    options = {}
    if row and row.Options:
        try:
            options = json.loads(row.Options) or {}
        except ValueError:
            options = {}
    last_run_date = row.LastRunDate if row else None
    if isinstance(last_run_date, str):
        last_run_date = datetime.date.fromisoformat(last_run_date[:10])
    try:
        last_run = json.loads(row.LastRunSummary) if row and row.LastRunSummary else None
    except ValueError:
        last_run = None
    return {
        "enabled": bool(row and row.Enabled),
        "run_at": (str(row.RunAt).strip() if row and row.RunAt else DEFAULT_RUN_AT),
        "until": options.get("until") or DEFAULT_UNTIL,
        "days": _clean_days(options.get("days")),
        "stores": json.loads(row.Stores) if row and row.Stores else None,
        "last_run_date": last_run_date,
        "last_run_started_at": row.LastRunStartedAt if row else None,
        "last_run_finished_at": row.LastRunFinishedAt if row else None,
        "last_run": last_run,
        "updated_at": row.UpdatedAt if row else None,
        "updated_by": row.UpdatedBy if row else None,
    }


def get_schedule():
    return {**_read(), "running": _run_lock.locked(), "compare": "NONE", "order_type": "REGULAR"}


def set_schedule(enabled, run_at=DEFAULT_RUN_AT, until=DEFAULT_UNTIL, stores=None, days=None, actor=None):
    """stores: ordered StoreNames (the list order is the run order)."""
    run_at = _hhmm(run_at, "Start time").strftime("%H:%M")
    until = _hhmm(until, "Last start").strftime("%H:%M")
    if until < run_at:
        raise ValueError("Last start must be after the start time.")
    if stores is not None:
        seen, ordered = set(), []
        for s in stores:
            name = str(s).strip()
            if name and name.upper() not in seen:
                seen.add(name.upper())
                ordered.append(name)
        stores = ordered
        if enabled and not stores:
            raise ValueError("Pick at least one store for the Saturday order.")
    options = json.dumps({"until": until, "days": _clean_days(days)})
    stores_json = json.dumps(stores) if stores is not None else None
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        evening_order._ensure_schema(cur)
        cur.execute(
            "MERGE dbo.LegacyOrderSchedule AS t USING (SELECT ? AS ScheduleKey) AS s "
            "ON t.ScheduleKey = s.ScheduleKey "
            "WHEN MATCHED THEN UPDATE SET Enabled = ?, RunAt = ?, Stores = ?, Options = ?, "
            "  UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (ScheduleKey, Enabled, RunAt, Stores, Options, UpdatedBy) "
            "  VALUES (?, ?, ?, ?, ?, ?);",
            SCHEDULE_KEY, 1 if enabled else 0, run_at, stores_json, options, actor,
            SCHEDULE_KEY, 1 if enabled else 0, run_at, stores_json, options, actor,
        )
        conn.commit()
    return get_schedule()


def _claim(now):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.LegacyOrderSchedule SET LastRunDate = ?, LastRunStartedAt = ?, "
            "LastRunFinishedAt = NULL, LastRunSummary = NULL "
            "WHERE ScheduleKey = ? AND Enabled = 1 AND (LastRunDate IS NULL OR LastRunDate < ?)",
            now.date(), now, SCHEDULE_KEY, now.date(),
        )
        claimed = cur.rowcount == 1
        conn.commit()
    return claimed


def _save_summary(summary, finished):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.LegacyOrderSchedule SET LastRunSummary = ?, "
            "LastRunFinishedAt = CASE WHEN ? = 1 THEN ? ELSE NULL END WHERE ScheduleKey = ?",
            json.dumps(summary, default=str), 1 if finished else 0, datetime.datetime.now(), SCHEDULE_KEY,
        )
        conn.commit()


def _target_stores(configured):
    """Configured stores in the configured order (None = every active store)."""
    active = [s["store_name"] for s in repository.list_stores(True)]
    if configured is None:
        return active
    by_name = {s.strip().upper(): s for s in active}
    out = []
    for s in configured:
        name = by_name.get(str(s).strip().upper())
        if name and name not in out:
            out.append(name)
    return out


def _wait_for_job(job_id):
    from modules.legacy_order import service

    deadline = time.monotonic() + JOB_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        job = service.get_job(job_id)
        if not job or job["status"] != "running":
            return job
        time.sleep(JOB_POLL_SECONDS)
    return service.get_job(job_id)


def run_stores(stores, trigger):
    """A regular Order Process per store, one after another, compare off.
    Both Order Process warnings are acknowledged (nobody is there to click)."""
    from modules.legacy_order import rulebook_order, service

    summary = {"trigger": trigger, "started_at": datetime.datetime.now().isoformat(timespec="seconds"),
               "stores": [], "finished_at": None}
    for name in stores:
        entry = {"store_name": name, "status": "running"}
        summary["stores"].append(entry)
        _save_summary(summary, finished=False)
        try:
            job_id = service.start_order_process(
                name, mode=rulebook_order.get_order_mode(name) or "local",
                confirmed_stale_order=True, compare_mode="NONE", trigger="saturday",
            )
            entry["job_id"] = job_id
            job = _wait_for_job(job_id) or {}
            entry.update(status=job.get("status") or "lost",
                         rows=(job.get("result") or {}).get("rows"), error=job.get("error"))
        except Exception as exc:  # a job already running, unreachable branch ...
            logger.warning("[SATURDAY_ORDER] %s not run: %s", name, exc)
            entry.update(status="skipped", error=str(exc))
    summary["finished_at"] = datetime.datetime.now().isoformat(timespec="seconds")
    _save_summary(summary, finished=True)
    logger.info("[SATURDAY_ORDER] %s run finished: %s", trigger,
                {e["store_name"]: e["status"] for e in summary["stores"]})
    return summary


def _run_guarded(stores, trigger):
    if not _run_lock.acquire(blocking=False):
        return False
    try:
        run_stores(stores, trigger)
    except Exception:
        logger.exception("[SATURDAY_ORDER] run failed")
    finally:
        _run_lock.release()
    return True


def run_now():
    """'Run now': starts the configured stores in the background and counts as
    today's run (the timed run won't repeat it)."""
    if _run_lock.locked():
        raise ValueError("The Saturday order is already running.")
    sch = _read()
    stores = _target_stores(sch["stores"])
    if not stores:
        raise ValueError("No active store is selected for the Saturday order.")
    now = datetime.datetime.now()
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            "UPDATE dbo.LegacyOrderSchedule SET LastRunDate = ?, LastRunStartedAt = ?, "
            "LastRunFinishedAt = NULL, LastRunSummary = NULL WHERE ScheduleKey = ?",
            now.date(), now, SCHEDULE_KEY)
        conn.commit()
    threading.Thread(target=_run_guarded, args=(stores, "manual"), name="legacy-saturday-order-now",
                     daemon=True).start()
    return {"started": True, "stores": stores}


def tick(now=None):
    """One scheduler check; True when it ran the Saturday order."""
    now = now or datetime.datetime.now()
    sch = _read()
    if not sch["enabled"] or _run_lock.locked():
        return False
    if not is_due(now, sch["run_at"], sch["until"], sch["days"], sch["last_run_date"]):
        return False
    if not _claim(now):
        return False  # another backend on this database already took today's run
    stores = _target_stores(sch["stores"])
    logger.info("[SATURDAY_ORDER] starting for %s", stores)
    return _run_guarded(stores, "schedule")


def _loop():
    time.sleep(60)  # let the backend finish starting first
    last_error_logged = 0.0
    while True:
        try:
            tick()
        except Exception as exc:
            if time.monotonic() - last_error_logged > 600:
                logger.warning("[SATURDAY_ORDER] tick failed: %s", exc)
                last_error_logged = time.monotonic()
        time.sleep(POLL_SECONDS)


def start_background_loop():
    global _started
    if os.getenv("LEGACY_SATURDAY_ORDER_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="legacy-saturday-order", daemon=True).start()
