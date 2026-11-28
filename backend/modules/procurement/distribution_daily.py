"""Daily NMW stock report -> every store's WhatsApp group (owner request 2026-11-28).

The Distribution screen's "Generate All" already builds each store's stock Excel
and sends it, one store after another, to that store's group (or queues it for
the store's own WhatsApp). This loop presses that same button once a day inside
a time window (default 13:00-14:00) so nobody has to.

A day counts as done once a run finishes without a hard error, or when a manual
run earlier today already attempted WhatsApp sends for this source (no double
send). A failed or errored run is retried on the next tick until the window ends.

Config (env):
  DISTRIBUTION_DAILY_SOURCES   comma-separated "tenant_id:source_store_code"
                               pairs, e.g. "2D5ED813-...:NMW"; unset = off
  DISTRIBUTION_DAILY_PROVIDER  stock provider, default "legacy" (NMW, LAN)
  DISTRIBUTION_DAILY_START     window start hour, default 13
  DISTRIBUTION_DAILY_END       window end hour (exclusive), default 14
"""
from __future__ import annotations

import datetime
import logging
import os
import threading
import time

logger = logging.getLogger(__name__)

_started = False
_lock = threading.Lock()
_done = {}  # "tenant:source" -> date already sent


def _pairs():
    pairs = []
    for raw in os.getenv("DISTRIBUTION_DAILY_SOURCES", "").split(","):
        raw = raw.strip()
        if ":" in raw:
            tenant_id, code = (p.strip() for p in raw.split(":", 1))
            if tenant_id and code:
                pairs.append((tenant_id, code))
    return pairs


def _hour(name, default):
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def in_window(now=None):
    now = now or datetime.datetime.now()
    return _hour("DISTRIBUTION_DAILY_START", 13) <= now.hour < _hour("DISTRIBUTION_DAILY_END", 14)


def _sent_today(tenant_id, source_store_code):
    """True when a run today already attempted WhatsApp sends for this source."""
    from config.database import get_connection

    conn = get_connection()
    try:
        row = conn.cursor().execute(
            "SELECT TOP 1 1 FROM procurement.distribution_run r "
            "JOIN procurement.distribution_run_item i ON i.run_id = r.run_id "
            "WHERE r.tenant_id = ? AND r.source_store_code = ? "
            "AND r.started_at >= CAST(CAST(GETDATE() AS DATE) AS DATETIME) "
            "AND ISNULL(i.whatsapp_status, 'not_queued') <> 'not_queued'",
            (tenant_id, source_store_code),
        ).fetchone()
        return bool(row)
    finally:
        conn.close()


def run_once(now=None):
    """One tick: send today's report for each configured source if due."""
    from modules.procurement import distribution_service

    today = (now or datetime.datetime.now()).date()
    provider = os.getenv("DISTRIBUTION_DAILY_PROVIDER", "legacy").strip() or "legacy"
    out = {}
    for tenant_id, code in _pairs():
        key = f"{tenant_id}:{code}"
        if _done.get(key) == today:
            continue
        try:
            if _sent_today(tenant_id, code):
                _done[key] = today
                out[key] = "already sent today"
                continue
            result = distribution_service.generate(tenant_id, code, provider, started_by=None)
            out[key] = result
            if result.get("run_id") and not result.get("error"):
                _done[key] = today
        except Exception as exc:
            logger.exception("[DISTRIBUTION_DAILY] %s failed", key)
            out[key] = f"error: {exc}"
    return out


def _loop():
    time.sleep(90)
    while True:
        try:
            if in_window():
                logger.info("[DISTRIBUTION_DAILY] %s", run_once())
        except Exception:
            logger.exception("[DISTRIBUTION_DAILY] tick failed")
        time.sleep(300)


def start_background_loop():
    global _started
    if not _pairs():
        return False
    with _lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="distribution-daily", daemon=True).start()
    print(f"[DISTRIBUTION_DAILY] {_hour('DISTRIBUTION_DAILY_START', 13)}:00-"
          f"{_hour('DISTRIBUTION_DAILY_END', 14)}:00 for {_pairs()}")
    return True
