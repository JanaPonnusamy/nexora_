"""Weekly index check of every database this HO serves (owner 2026-12-17: "every Monday 10-12 check each tenant
index, rebuild if needed").

Window (HO local time, env INDEX_MAINTENANCE_WINDOW, default "MON 10:00-12:00"): once per week, inside the window,
each database -- NEXORA_PLATFORM (all tenants' sync tables) and every tenant's order database (OrderNMC / OrderSMS /
...) -- is checked with sys.dm_db_index_physical_stats (LIMITED, indexes of 1,000+ pages):

    fragmentation 10-30%                 -> ALTER INDEX ... REORGANIZE   (online, can stop any time) + UPDATE STATISTICS
    fragmentation over 30%, <= 100k pages -> ALTER INDEX ... REBUILD     (SQL Express rebuilds offline: a short lock)
    fragmentation over 30%, bigger        -> REORGANIZE                  (a long offline lock would stop the sync)

Work stops at the window's end; what is left waits for next week. Every action is logged in NEXORA_PLATFORM
dbo.db_index_maintenance (and shown by GET /api/db-monitor/index-maintenance). INDEX_MAINTENANCE=0 turns it off.
"""
from __future__ import annotations

import datetime as dt
import logging
import os
import re
import threading
import time

from config.database import get_connection

logger = logging.getLogger(__name__)

_ENABLED = os.getenv("INDEX_MAINTENANCE", "1") != "0"
_DAYS = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
MIN_PAGES, REORG_AT, REBUILD_AT, REBUILD_MAX_PAGES = 1000, 10.0, 30.0, 100_000

_started = False
_run_lock = threading.Lock()

_LOG_SQL = """
IF OBJECT_ID('dbo.db_index_maintenance') IS NULL
CREATE TABLE dbo.db_index_maintenance (
    id bigint IDENTITY(1,1) PRIMARY KEY,
    run_id varchar(20) NOT NULL,
    at datetime NOT NULL DEFAULT GETDATE(),
    database_name nvarchar(128) NOT NULL,
    table_name nvarchar(300) NULL,
    index_name nvarchar(300) NULL,
    pages bigint NULL,
    frag_before float NULL,
    action varchar(20) NOT NULL,          -- REORGANIZE | REBUILD | CHECKED | DEFERRED | ERROR
    seconds float NULL,
    note nvarchar(1000) NULL
);
"""

_STATS_SQL = """
SELECT s.name + '.' + o.name AS tbl, QUOTENAME(s.name) + '.' + QUOTENAME(o.name) AS qtbl, i.name AS idx,
       ps.page_count, ps.avg_fragmentation_in_percent
FROM sys.dm_db_index_physical_stats(DB_ID(), NULL, NULL, NULL, 'LIMITED') ps
JOIN sys.indexes i ON i.object_id = ps.object_id AND i.index_id = ps.index_id
JOIN sys.objects o ON o.object_id = ps.object_id
JOIN sys.schemas s ON s.schema_id = o.schema_id
WHERE o.is_ms_shipped = 0 AND i.name IS NOT NULL AND ps.alloc_unit_type_desc = 'IN_ROW_DATA'
  AND ps.page_count >= ? AND ps.avg_fragmentation_in_percent >= ?
ORDER BY ps.page_count DESC
"""


def window(now=None):
    """(in the window now, window end) from INDEX_MAINTENANCE_WINDOW = "MON 10:00-12:00"."""
    now = now or dt.datetime.now()
    m = re.fullmatch(r"\s*([A-Z]{3})\s+(\d\d):(\d\d)-(\d\d):(\d\d)\s*", os.getenv("INDEX_MAINTENANCE_WINDOW", "MON 10:00-12:00").upper())
    if not m or m.group(1) not in _DAYS:
        return False, None
    start = now.replace(hour=int(m.group(2)), minute=int(m.group(3)), second=0, microsecond=0)
    end = now.replace(hour=int(m.group(4)), minute=int(m.group(5)), second=0, microsecond=0)
    return (now.weekday() == _DAYS.index(m.group(1)) and start <= now < end), end


def _databases():
    """[(label, connect)] - the platform DB first, then every tenant's order database."""
    out = [("NEXORA_PLATFORM", get_connection)]
    try:
        from modules.legacy_order import database, morning_order
        for t in morning_order.tenants():
            def conn(tid=t["tenant_id"]):
                tok = database.set_active_tenant(tid)
                try:
                    return database.get_central_connection()
                finally:
                    database.reset_active_tenant(tok)
            out.append((t["database"], conn))
    except Exception:
        logger.exception("index maintenance: tenant databases unavailable")
    return out


def _log(rows):
    if not rows:
        return
    conn = get_connection()
    try:
        conn.autocommit = True
        cur = conn.cursor()
        cur.execute(_LOG_SQL)
        cur.executemany("""INSERT INTO dbo.db_index_maintenance (run_id, database_name, table_name, index_name, pages, frag_before, action,
                           seconds, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", rows)
    finally:
        conn.close()


def ran_this_week(now=None):
    now = now or dt.datetime.now()
    monday = (now - dt.timedelta(days=now.weekday())).replace(hour=0, minute=0, second=0, microsecond=0)
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(_LOG_SQL)
        conn.commit()
        cur.execute("SELECT COUNT(*) FROM dbo.db_index_maintenance WHERE action = 'CHECKED' AND at >= ?", monday)
        return cur.fetchone()[0] > 0
    finally:
        conn.close()


def run(until=None, log=logger.info):
    """Check and fix every database; stops starting new work at `until`. Returns the logged rows."""
    if not _run_lock.acquire(blocking=False):
        return []
    run_id = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    done = []
    try:
        for label, connect in _databases():
            rows = []
            t0 = time.time()
            try:
                conn = connect()
            except Exception as ex:
                done.append((run_id, label, None, None, None, None, "ERROR", 0, f"connect: {ex}"[:1000]))
                continue
            try:
                conn.autocommit = True
                try:
                    conn.timeout = 3600
                except Exception:
                    pass
                cur = conn.cursor()
                cur.execute(_STATS_SQL, MIN_PAGES, REORG_AT)
                todo = cur.fetchall()
                for tbl, qtbl, idx, pages, frag in todo:
                    if until and dt.datetime.now() >= until:
                        rows.append((run_id, label, tbl, idx, pages, frag, "DEFERRED", 0, "window ended"))
                        continue
                    act = "REBUILD" if frag >= REBUILD_AT and pages <= REBUILD_MAX_PAGES else "REORGANIZE"
                    t1 = time.time()
                    try:
                        if act == "REBUILD":
                            cur.execute(f"ALTER INDEX [{idx}] ON {qtbl} REBUILD WITH (SORT_IN_TEMPDB = ON, MAXDOP = 1)")
                        else:
                            cur.execute(f"ALTER INDEX [{idx}] ON {qtbl} REORGANIZE")
                            cur.execute(f"UPDATE STATISTICS {qtbl} [{idx}]")
                        while cur.nextset():
                            pass
                        rows.append((run_id, label, tbl, idx, pages, round(frag, 1), act, round(time.time() - t1, 1), None))
                    except Exception as ex:
                        rows.append((run_id, label, tbl, idx, pages, round(frag, 1), "ERROR", round(time.time() - t1, 1), str(ex)[:1000]))
                rows.append((run_id, label, None, None, None, None, "CHECKED", round(time.time() - t0, 1),
                             f"{len(todo)} indexes at {REORG_AT:g}%+ fragmentation"))
                log(f"index maintenance {label}: {len(todo)} fragmented indexes handled in {time.time() - t0:.0f}s")
            except Exception as ex:
                rows.append((run_id, label, None, None, None, None, "ERROR", round(time.time() - t0, 1), str(ex)[:1000]))
                logger.exception("index maintenance failed on %s", label)
            finally:
                conn.close()
            _log(rows)
            done += rows
    finally:
        _run_lock.release()
    return done


def recent(limit=200):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT OBJECT_ID('dbo.db_index_maintenance')")
        if cur.fetchone()[0] is None:
            return []
        cur.execute(f"""SELECT TOP {int(limit)} run_id, at, database_name, table_name, index_name, pages, frag_before, action, seconds, note
                        FROM dbo.db_index_maintenance ORDER BY id DESC""")
        cols = [c[0] for c in cur.description]
        return [dict(zip(cols, [str(v) if isinstance(v, dt.datetime) else v for v in r])) for r in cur.fetchall()]
    finally:
        conn.close()


def _loop():
    while True:
        try:
            inside, end = window()
            if inside and not ran_this_week():
                logger.info("index maintenance: weekly window open, checking every database")
                run(until=end)
        except Exception:
            logger.exception("index maintenance loop")
        time.sleep(300)


def start_background_loop():
    global _started
    if _started or not _ENABLED:
        return
    _started = True
    threading.Thread(target=_loop, name="index-maintenance", daemon=True).start()
