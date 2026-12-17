"""Running order jobs shared between HOs through OrderNMC (owner 2026-12-17).

Jobs live in the memory of the HO that runs them (service._jobs), so a Stock
Client signed in to another HO -- NMC's PM PC talks to .80 while the orders run
on .73 -- never saw the order run, and its progress card stayed shut. Every
order job is mirrored into dbo.OrderRunLive (one row per store) by a writer
thread, and service.list_jobs adds the rows another HO is running. A row whose
heartbeat is older than FRESH_SECONDS is a dead run (that HO stopped) and is
ignored. Never fails or slows the order job: writes happen on the writer thread.
"""
from __future__ import annotations

import logging
import socket
import threading
import time

from modules.legacy_order import database

logger = logging.getLogger(__name__)

FLUSH_SECONDS = 5
# A running job is written again this often even when nothing changed, so a
# long SQL step does not look like a dead run.
HEARTBEAT_SECONDS = 30
FRESH_SECONDS = 120
READ_CACHE_SECONDS = 5

_SQL = """
IF OBJECT_ID('dbo.OrderRunLive', 'U') IS NULL
    CREATE TABLE dbo.OrderRunLive (
        StoreName NVARCHAR(50) NOT NULL CONSTRAINT PK_OrderRunLive PRIMARY KEY,
        JobId VARCHAR(40) NOT NULL,
        Status VARCHAR(12) NOT NULL,
        Step INT NOT NULL DEFAULT 0,
        TotalSteps INT NOT NULL DEFAULT 0,
        Message NVARCHAR(400) NULL,
        StartedAt DATETIME2(0) NULL,
        HeartbeatAt DATETIME2(0) NOT NULL DEFAULT SYSDATETIME(),
        Host NVARCHAR(64) NULL
    );
"""
_HOST = socket.gethostname()[:64]

_lock = threading.Lock()
_live = {}      # job_id -> latest snapshot of a running (or just finished) order job
_written = {}   # job_id -> (monotonic time, status, step, message) of the last write
_writer_started = False
_read_cache = {}  # tenant -> (monotonic time, rows)


def note(job):
    """Remember the job's latest state; the writer thread stores it."""
    if not job or job.get("kind") != "order":
        return
    with _lock:
        _live[job["job_id"]] = dict(job, log=None)
    _start_writer()


def _start_writer():
    global _writer_started
    with _lock:
        if _writer_started:
            return
        _writer_started = True
    threading.Thread(target=_writer_loop, name="order-run-live", daemon=True).start()


def _writer_loop():
    while True:
        try:
            _flush()
        except Exception:
            logger.warning("[ORDER_RUN_LIVE] flush failed", exc_info=True)
        time.sleep(FLUSH_SECONDS)


def _flush():
    now = time.monotonic()
    with _lock:
        due = []
        for job_id, job in _live.items():
            last = _written.get(job_id)
            state = (job.get("status"), job.get("step"), job.get("message"))
            if not last or last[1:] != state or now - last[0] >= HEARTBEAT_SECONDS:
                due.append(dict(job))
    for job in due:
        if _write(job):
            with _lock:
                _written[job["job_id"]] = (now, job.get("status"), job.get("step"), job.get("message"))
                if job.get("status") != "running":
                    _live.pop(job["job_id"], None)
                    _written.pop(job["job_id"], None)


def _write(job):
    token = database.set_active_tenant(job.get("tenant_id"))
    try:
        with database.get_central_connection() as conn:
            cur = conn.cursor()
            cur.execute(_SQL)
            args = (job["job_id"], str(job.get("status") or "")[:12], int(job.get("step") or 0),
                    int(job.get("total_steps") or 0), str(job.get("message") or "")[:400],
                    job.get("started_at"), _HOST)
            n = cur.execute(
                "UPDATE dbo.OrderRunLive SET JobId = ?, Status = ?, Step = ?, TotalSteps = ?, Message = ?, "
                "StartedAt = ?, Host = ?, HeartbeatAt = SYSDATETIME() WHERE StoreName = ?",
                *args, job["store_name"]).rowcount
            if not n:
                cur.execute(
                    "INSERT INTO dbo.OrderRunLive (JobId, Status, Step, TotalSteps, Message, StartedAt, Host, StoreName) "
                    "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", *args, job["store_name"])
            conn.commit()
        return True
    except Exception:
        logger.warning("[ORDER_RUN_LIVE] could not store %s order run", job.get("store_name"), exc_info=True)
        return False
    finally:
        database.reset_active_tenant(token)


def running_elsewhere(local_ids):
    """Order jobs running on another HO for the active tenant, shaped like
    service job records. Never raises: no table / DB down -> []."""
    tenant = database.active_tenant()
    now = time.monotonic()
    hit = _read_cache.get(tenant)
    if hit and now - hit[0] < READ_CACHE_SECONDS:
        rows = hit[1]
    else:
        try:
            with database.get_central_connection(timeout=5) as conn:
                cur = conn.cursor()
                cur.execute(_SQL)
                conn.commit()
                rows = cur.execute(
                    "SELECT StoreName, JobId, Status, Step, TotalSteps, Message, StartedAt, Host "
                    "FROM dbo.OrderRunLive WHERE Status = 'running' "
                    "AND HeartbeatAt >= DATEADD(second, ?, SYSDATETIME())", -FRESH_SECONDS).fetchall()
        except Exception:
            logger.debug("[ORDER_RUN_LIVE] read failed", exc_info=True)
            rows = []
        _read_cache[tenant] = (now, rows)
    return [_shape(r, tenant) for r in rows if r[1] not in local_ids]


def remote_job(job_id):
    """One order job of another HO by id (any status), so a client watching
    a run it saw in list_jobs also sees it finish. None when unknown."""
    try:
        with database.get_central_connection(timeout=5) as conn:
            cur = conn.cursor()
            cur.execute(_SQL)
            conn.commit()
            r = cur.execute(
                "SELECT StoreName, JobId, Status, Step, TotalSteps, Message, StartedAt, Host, "
                "CASE WHEN Status = 'running' AND HeartbeatAt < DATEADD(second, ?, SYSDATETIME()) THEN 1 ELSE 0 END "
                "FROM dbo.OrderRunLive WHERE JobId = ?", -FRESH_SECONDS, str(job_id)[:40]).fetchone()
    except Exception:
        logger.debug("[ORDER_RUN_LIVE] read failed", exc_info=True)
        return None
    if not r:
        return None
    job = _shape(r, database.active_tenant())
    if r[8]:
        job.update(status="failed", error=f"{r[7] or 'The HO'} stopped answering during this order")
    return job


def _shape(r, tenant):
    return {
        "job_id": r[1], "kind": "order", "store_name": r[0], "status": r[2], "step": r[3],
        "total_steps": r[4], "message": r[5], "log": [], "result": None, "error": None, "warning": None,
        "started_at": r[6], "finished_at": None, "tenant_id": tenant, "started_by": None,
        "source": f"HO {r[7]}" if r[7] else None, "remote": True,
    }
