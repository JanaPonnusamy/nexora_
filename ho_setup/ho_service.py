"""UniNex HO backend Windows-service host (pywin32).

Built into the SELF-CONTAINED HO_Backend.exe (PyInstaller onedir). The exe
embeds its own Python and the entire backend, so the target needs NO machine
Python. When the SCM starts the service it loads the deployed production config
(<install>\\config\\ho.env) and runs the FastAPI app under uvicorn in a worker
thread, mirroring the Store Agent's agent_service host.

Also runnable from source for development:
    python -m ho_setup.ho_service install --startup auto
    python -m ho_setup.ho_service start|stop|remove|selftest
"""
import os
import socket
import sys
import threading
import time
from datetime import datetime
from pathlib import Path

import servicemanager
import win32event
import win32service
import win32serviceutil

from . import (
    CONFIG_DIR_NAME,
    DEFAULT_HOST,
    DEFAULT_PORT,
    ENV_FILE_NAME,
    SERVICE_DESCRIPTION,
    SERVICE_DISPLAY_NAME,
    SERVICE_NAME,
)
from .daily_log import DailyLogStream


# Listener watchdog: probe every 30s, exit after 4 straight misses (~2 min).
_WATCH_INTERVAL = 30
_WATCH_MISSES = 4


def _install_root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    env = os.environ.get("NEXORA_HO_INSTALL")
    return Path(env) if env else Path.cwd()


def _load_env_file(root):
    """Load <root>/config/ho.env into os.environ before the app imports."""
    env_path = root / CONFIG_DIR_NAME / ENV_FILE_NAME
    if not env_path.is_file():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ[key.strip()] = value.strip()


def _redirect_logs(root):
    """A Windows service has no console; send backend output to a log file."""
    try:
        logs = Path(os.environ.get("UNINEX_LOG_PATH") or (root / "logs"))
        logs.mkdir(parents=True, exist_ok=True)
        stream = DailyLogStream(logs / "backend.log")
        stream.write(f"\n==== HO backend start {datetime.now().isoformat()} ====\n")
        sys.stdout = stream
        sys.stderr = stream
    except OSError:
        pass


def _prepare_environment():
    root = _install_root()
    os.environ["NEXORA_HO_INSTALL"] = str(root)
    _load_env_file(root)
    # Backend uses top-level imports (api.app, config.*, controllers.*). In
    # source mode the backend directory must be importable; the frozen bundle
    # already collects those packages.
    if not getattr(sys, "frozen", False):
        backend_dir = Path(__file__).resolve().parent.parent / "backend"
        if backend_dir.is_dir() and str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))
    _redirect_logs(root)
    return root


class HoBackendService(win32serviceutil.ServiceFramework):
    _svc_name_ = SERVICE_NAME
    _svc_display_name_ = SERVICE_DISPLAY_NAME
    _svc_description_ = SERVICE_DESCRIPTION

    def __init__(self, args):
        super().__init__(args)
        self.stop_event = win32event.CreateEvent(None, 0, 0, None)
        self.server = None
        self.worker = None

    def SvcStop(self):
        self.ReportServiceStatus(win32service.SERVICE_STOP_PENDING)
        if self.server is not None:
            self.server.should_exit = True  # ask uvicorn to shut down
        win32event.SetEvent(self.stop_event)

    def SvcDoRun(self):
        servicemanager.LogMsg(
            servicemanager.EVENTLOG_INFORMATION_TYPE,
            servicemanager.PYS_SERVICE_STARTED,
            (self._svc_name_, ""),
        )
        _prepare_environment()
        self.worker = threading.Thread(target=self._guarded_run, daemon=True)
        self.worker.start()
        threading.Thread(target=self._listener_watchdog, daemon=True).start()
        # Tell the SCM startup is complete -- without this the service sits in
        # START_PENDING (sc query shows STATE: 2) until the SCM's wait-hint
        # timeout kills it, which looks like a working service that simply
        # never opens its port (connection refused on /health).
        self.ReportServiceStatus(win32service.SERVICE_RUNNING)
        win32event.WaitForSingleObject(self.stop_event, win32event.INFINITE)

    def _listener_watchdog(self):
        """Exit the process if :port stops accepting while the service runs.

        2026-12-12 on .32: asyncio closed the listening socket after one bad
        accept, but the process (and its schedulers) kept running, so the
        service stayed "Running" and nothing restarted it. A plain TCP connect
        only fails when nothing is listening -- a busy backend still accepts
        into the backlog -- so this never kills a slow-but-alive server.
        Exiting non-zero lets SCM recovery / the Device Controller restart it.
        """
        port = int(os.environ.get("UNINEX_PORT", DEFAULT_PORT))
        misses = 0
        while True:
            time.sleep(_WATCH_INTERVAL)
            server = self.server
            if server is None or not server.started or server.should_exit:
                misses = 0  # still starting up, or stopping on purpose
                continue
            try:
                socket.create_connection(("127.0.0.1", port), timeout=5).close()
                misses = 0
            except OSError as ex:
                misses += 1
                print(f"[HO] listener check {misses}/{_WATCH_MISSES} failed: {ex}")
                if misses >= _WATCH_MISSES:
                    servicemanager.LogErrorMsg(
                        f"UniNexHO: port {port} stopped accepting connections; exiting for restart")
                    print(f"[HO] port {port} not accepting -- exiting so the service restarts")
                    sys.stdout.flush()
                    os._exit(1)

    def _guarded_run(self):
        try:
            self._serve()
        except Exception as ex:  # pragma: no cover - service runtime
            servicemanager.LogErrorMsg(f"UniNexHO backend crashed: {ex}")
            import traceback

            print("BACKEND CRASH:\n" + traceback.format_exc())

    def _serve(self):
        import logging

        import uvicorn

        from api.app import app  # imported after env + sys.path are prepared

        # log_config=None leaves uvicorn's loggers with no handler at all, so
        # every per-request unhandled-exception traceback (which uvicorn
        # itself logs via logging.getLogger("uvicorn.error")) is silently
        # discarded instead of reaching backend.log -- the request still
        # 500s, but with zero trace anywhere a request failure could be
        # debugged from. Attach a basic handler to root instead of passing
        # uvicorn's own dictConfig (which wants to open its own stream
        # separate from the stdout/stderr _redirect_logs already repointed
        # at backend.log).
        logging.basicConfig(level=logging.INFO, format="%(asctime)s %(name)s %(levelname)s %(message)s")
        host = os.environ.get("UNINEX_HOST", DEFAULT_HOST)
        port = int(os.environ.get("UNINEX_PORT", DEFAULT_PORT))
        config = uvicorn.Config(app, host=host, port=port, log_config=None)
        self.server = uvicorn.Server(config)
        print(f"[HO] uvicorn serving on {host}:{port}")
        self.server.run()  # uvicorn skips signal handlers off the main thread


def _selftest():
    """Prove the executable is self-contained: import the full backend app and
    its uvicorn host from the embedded bundle."""
    _prepare_environment()
    modules = ["uvicorn", "fastapi", "pyodbc", "api.app"]
    import importlib

    failed = []
    for name in modules:
        try:
            importlib.import_module(name)
        except Exception as ex:  # noqa: BLE001
            failed.append(f"{name}: {ex}")
    print(f"frozen={getattr(sys, 'frozen', False)} executable={sys.executable}")
    print(f"checked {len(modules)} modules, {len(failed)} failed")
    for f in failed:
        print("  MISSING:", f)
    if failed:
        print("SELFTEST: FAIL")
        return 1
    print("SELFTEST: PASS - HO backend executable is self-contained")
    return 0


def main(argv=None):
    argv = list(sys.argv if argv is None else argv)
    if len(argv) >= 2 and argv[1] == "selftest":
        sys.exit(_selftest())
    if len(argv) == 1:
        # Launched by the SCM (frozen exe with no args).
        servicemanager.Initialize()
        servicemanager.PrepareToHostSingle(HoBackendService)
        servicemanager.StartServiceCtrlDispatcher()
    else:
        win32serviceutil.HandleCommandLine(HoBackendService, argv=argv)


if __name__ == "__main__":
    main()
