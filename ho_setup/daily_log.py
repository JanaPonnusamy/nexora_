"""Day-rolling, size-bounded writer for service stdout/stderr redirection.

Windows services have no console, so each service sends stdout/stderr to
<install>/logs/<name>.log. A plain append stream grew without limit (one store
PC's C: drive filled up). This keeps today's file plus the last ``keep_days``
days of backups, and never more than ``max_bytes`` in any one file:

    agent.log                      today
    agent.log.2026-12-05           rolled at midnight
    agent.log.2026-12-06_141502    rolled early because it hit max_bytes

Backups older than ``keep_days`` days are deleted at start-up and at every roll.
An oversized live file left by an older, unbounded build is deleted on start so
the first update after this change also reclaims the disk space.

Hand-rolled rather than logging.handlers because the runtime writes via
print()->sys.stdout, and logging must never be able to raise into the service
loop. (this is a copy of store_agent_setup/daily_log.py: the HO and store-agent packages are
frozen separately.)
"""
import threading
import time
from datetime import datetime
from pathlib import Path


class DailyLogStream:
    def __init__(self, path, keep_days=3, max_bytes=20_000_000):
        self.path = Path(path)
        self.keep_days = keep_days
        self.max_bytes = max_bytes
        self._lock = threading.Lock()
        self._f = None
        self._size = 0
        self._day = None
        self._start()

    def _start(self):
        try:
            if self.path.is_file():
                st = self.path.stat()
                if st.st_size > self.max_bytes:
                    self.path.unlink()  # legacy unbounded log: start fresh
                elif datetime.fromtimestamp(st.st_mtime).date() != datetime.now().date():
                    self._archive(datetime.fromtimestamp(st.st_mtime).strftime("%Y-%m-%d"))
        except OSError:
            pass
        self._purge()
        self._open()

    def _open(self):
        self._day = datetime.now().date()
        self._f = open(self.path, "a", buffering=1, encoding="utf-8")
        try:
            self._size = self.path.stat().st_size
        except OSError:
            self._size = 0

    def _archive(self, stamp):
        dest = Path(f"{self.path}.{stamp}")
        n = 1
        while dest.exists():  # never overwrite an earlier backup
            dest = Path(f"{self.path}.{stamp}_{n}")
            n += 1
        try:
            self.path.replace(dest)
        except OSError:
            pass

    def _purge(self):
        cutoff = time.time() - self.keep_days * 86400
        try:
            for p in self.path.parent.glob(self.path.name + ".*"):
                try:
                    if p.stat().st_mtime < cutoff:
                        p.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _roll(self, stamp):
        try:
            self._f.close()
        except Exception:
            pass
        self._archive(stamp)
        self._purge()
        self._open()

    def write(self, data):
        try:
            with self._lock:
                if datetime.now().date() != self._day:
                    self._roll(self._day.strftime("%Y-%m-%d"))
                self._f.write(data)
                self._size += len(data.encode("utf-8", "replace"))
                if self._size >= self.max_bytes:
                    self._roll(datetime.now().strftime("%Y-%m-%d_%H%M%S"))
        except Exception:
            pass

    def flush(self):
        try:
            self._f.flush()
        except Exception:
            pass
