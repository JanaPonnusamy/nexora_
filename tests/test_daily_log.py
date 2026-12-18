import os
import time
from datetime import datetime, timedelta

from store_agent_setup.daily_log import DailyLogStream


def _age(path, days):
    t = time.time() - days * 86400
    os.utime(path, (t, t))


def test_writes_and_flushes(tmp_path):
    s = DailyLogStream(tmp_path / "a.log")
    s.write("hello\n")
    s.flush()
    assert (tmp_path / "a.log").read_text() == "hello\n"


def test_old_live_file_is_archived_and_old_backups_purged(tmp_path):
    live = tmp_path / "a.log"
    live.write_text("yesterday\n")
    _age(live, 1)
    old = tmp_path / "a.log.2026-01-01"
    old.write_text("ancient\n")
    _age(old, 10)
    DailyLogStream(live).write("today\n")
    names = sorted(p.name for p in tmp_path.iterdir())
    yesterday = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")
    assert names == ["a.log", f"a.log.{yesterday}"]
    assert live.read_text() == "today\n"


def test_oversized_legacy_file_is_removed_on_start(tmp_path):
    live = tmp_path / "a.log"
    live.write_bytes(b"x" * 2000)
    DailyLogStream(live, max_bytes=1000)
    assert not live.exists() or live.stat().st_size == 0


def test_size_cap_rolls_within_the_day_and_stays_bounded(tmp_path):
    s = DailyLogStream(tmp_path / "a.log", max_bytes=1000)
    for _ in range(50):
        s.write("y" * 100 + "\n")
    total = sum(p.stat().st_size for p in tmp_path.iterdir())
    assert total <= 50 * 102  # Windows writes 

    assert all(p.stat().st_size <= 1100 for p in tmp_path.iterdir())
    assert len(list(tmp_path.glob("a.log.*"))) >= 4


def test_midnight_rollover(tmp_path):
    s = DailyLogStream(tmp_path / "a.log")
    s.write("day1\n")
    s._day = (datetime.now() - timedelta(days=1)).date()  # pretend the clock passed midnight
    s.write("day2\n")
    s.flush()
    assert (tmp_path / "a.log").read_text() == "day2\n"
    stamp = s._day  # unchanged; backup is named for the previous day
    backups = list(tmp_path.glob("a.log.*"))
    assert len(backups) == 1 and backups[0].read_text() == "day1\n"
