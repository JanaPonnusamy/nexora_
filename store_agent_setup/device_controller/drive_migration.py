"""Move the Device Controller and Store Agent off the system drive (C:).

Run as ``NexoraDeviceController.exe migrate-drive`` (elevated; the controller
starts it detached after its first good heartbeat). The sequence never leaves a
PC without a working service:

    1. pick a fixed non-system drive with room (D: first, then E: ...)
    2. copy the new files to that drive while the old service keeps running
    3. stop the old service, take a final copy, point the service at the new
       copy and start it
    4. check one full cycle (the controller must complete an HO heartbeat; the
       store agent must stay running and keep writing its log)
    5. only then delete the old copy on C:
    Any failed check puts the old files and service config back and restarts it.

The controller's state folder moves behind a directory junction
(C:\\ProgramData\\Nexora\\DeviceController -> <drive>:\\NexoraData\\DeviceController),
so the Stock Client enrolment inbox and every path in the code keep working.
"""
import ctypes
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

from . import (
    CONTROLLER_VERSION, EXE_NAME, INSTALL_DIR, SERVICE_NAME, STATE_DIR,
)
from .util import log, run, wait_until

MIN_FREE_BYTES = 2 * 1024 ** 3
MARKER = STATE_DIR / "private" / "drive_migration.json"
HEARTBEAT_OK = STATE_DIR / "last_heartbeat_ok.txt"
MAX_ATTEMPTS = 3


def _system_drive():
    return (os.environ.get("SystemDrive") or "C:").upper()[:2]


def pick_data_drive():
    """First fixed non-system drive with >= 2 GB free, preferring D: then E:."""
    letters = [c for c in "DEFGHIJKLMNOPQRSTUVWXYZ" if f"{c}:" != _system_drive()]
    for c in letters:
        root = f"{c}:\\"
        try:
            if ctypes.windll.kernel32.GetDriveTypeW(root) != 3:  # DRIVE_FIXED
                continue
            if shutil.disk_usage(root).free >= MIN_FREE_BYTES:
                return Path(root)
        except (AttributeError, OSError):
            continue
    return None


def is_junction(path):
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))
        return attrs != -1 and bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except (AttributeError, OSError):
        return False


def on_system_drive(path):
    return str(Path(path).resolve()).upper().startswith(_system_drive())


def _read_marker():
    try:
        return json.loads(MARKER.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _write_marker(**kw):
    data = _read_marker()
    data.update(kw)
    try:
        MARKER.parent.mkdir(parents=True, exist_ok=True)
        MARKER.write_text(json.dumps(data), encoding="utf-8")
    except OSError:
        pass


def should_auto_run(cfg):
    """True when this PC still has the controller on the system drive and a
    migration is neither done, disabled nor failing repeatedly."""
    if cfg.get("migrate_drive") is False or not getattr(sys, "frozen", False):
        return False
    m = _read_marker()
    if m.get("done") or m.get("attempts", 0) >= MAX_ATTEMPTS:
        return False
    return not is_junction(STATE_DIR) and pick_data_drive() is not None


def _robocopy(src, dst):
    """Mirror src into dst keeping ACLs. robocopy exit codes < 8 are success."""
    code, out = run(["robocopy", str(src), str(dst), "/E", "/COPY:DATSO", "/R:2", "/W:1",
                     "/NFL", "/NDL", "/NJH", "/NJS", "/NP"], timeout=900)
    if code >= 8:
        raise RuntimeError(f"robocopy {src} -> {dst} failed ({code}): {out[-300:]}")


def _service_bin_path(name):
    code, out = run(["sc", "qc", name])
    if code != 0:
        return None
    m = re.search(r"BINARY_PATH_NAME\s*:\s*(.+)", out)
    return m.group(1).strip() if m else None


def _exe_of(bin_path):
    m = re.match(r'\s*"([^"]+)"', bin_path) or re.match(r"\s*(\S+)", bin_path)
    return Path(m.group(1)) if m else None


def _state(name):
    from .apps import service_state
    return service_state(name)


def _stop(name):
    if _state(name) == "running":
        run(["sc", "stop", name])
        wait_until(lambda: _state(name) == "stopped", 60)


def _set_bin_path(name, exe):
    code, out = run(["sc", "config", name, "binPath=", f'"{exe}"'])
    if code != 0:
        raise RuntimeError(f"sc config {name} failed: {out[-200:]}")


def _heartbeat_since(ts):
    try:
        return float(HEARTBEAT_OK.read_text().strip()) > ts
    except (OSError, ValueError):
        return False


def migrate_controller(target_root):
    """Returns a short result string; raises on a failure that was rolled back."""
    old_bin = _service_bin_path(SERVICE_NAME)
    old_exe = _exe_of(old_bin) if old_bin else None
    if not old_exe:
        raise RuntimeError("controller service not found")
    new_dir = target_root / "Nexora" / "DeviceController"
    new_state = target_root / "NexoraData" / "DeviceController"
    new_exe = new_dir / EXE_NAME
    old_state_bak = STATE_DIR.with_name(STATE_DIR.name + ".old")

    # 1. warm copy while the old service keeps running
    new_dir.mkdir(parents=True, exist_ok=True)
    shutil.copy2(str(Path(sys.executable).resolve()), str(new_exe))
    _robocopy(STATE_DIR, new_state)

    # 2. switch
    switched = False
    try:
        _stop(SERVICE_NAME)
        _robocopy(STATE_DIR, new_state)                 # final copy, nothing is writing now
        if old_state_bak.exists():
            shutil.rmtree(str(old_state_bak), ignore_errors=True)
        os.rename(str(STATE_DIR), str(old_state_bak))
        code, out = run(["cmd", "/c", "mklink", "/J", str(STATE_DIR), str(new_state)])
        if code != 0:
            raise RuntimeError(f"mklink failed: {out[-200:]}")
        _set_bin_path(SERVICE_NAME, new_exe)
        switched = True
        started = time.time()
        run(["sc", "start", SERVICE_NAME])

        # 3. one full cycle: running AND an HO heartbeat completed after start
        if not wait_until(lambda: _state(SERVICE_NAME) == "running", 60):
            raise RuntimeError("new controller did not start")
        cfg_enrolled = False
        try:
            cfg_enrolled = bool(json.loads((new_state / "private" / "controller.json")
                                           .read_text(encoding="utf-8")).get("device_id"))
        except (OSError, ValueError):
            pass
        if cfg_enrolled:
            ok = wait_until(lambda: _heartbeat_since(started), 240, interval=5)
        else:
            status = new_state / "status.json"
            ok = wait_until(lambda: status.is_file() and status.stat().st_mtime > started, 240, interval=5)
        if not ok:
            raise RuntimeError("new controller did not complete a connection cycle")
    except Exception:
        # roll back to exactly what was there
        _stop(SERVICE_NAME)
        if is_junction(STATE_DIR):
            run(["cmd", "/c", "rmdir", str(STATE_DIR)])
        if old_state_bak.exists() and not STATE_DIR.exists():
            os.rename(str(old_state_bak), str(STATE_DIR))
        if switched or old_exe.is_file():
            _set_bin_path(SERVICE_NAME, old_exe)
        run(["sc", "start", SERVICE_NAME])
        raise

    # 4. verified: remove the old copy on C:
    shutil.rmtree(str(old_state_bak), ignore_errors=True)
    if old_exe.resolve() != new_exe.resolve():
        try:
            old_exe.unlink()
            if not any(old_exe.parent.iterdir()):
                old_exe.parent.rmdir()
        except OSError:
            pass
    return f"controller now runs from {new_dir}, state in {new_state}"


def migrate_store_agent(target_root):
    """Move the Store Agent folder (and the Mail Transfer / watchdog services
    that live in it) when it sits on the system drive."""
    bin_path = _service_bin_path("NexoraStoreAgent")
    exe = _exe_of(bin_path) if bin_path else None
    if not exe or not on_system_drive(exe):
        return "store agent not on the system drive"
    old_dir = exe.parent
    new_dir = target_root / "NexoraStoreAgent"
    if new_dir.exists() and any(new_dir.iterdir()):
        return f"{new_dir} already exists; left alone"
    names = ["NexoraStoreAgent", "NexoraMailTransfer", "NexoraStoreAgentWatchdog"]
    members = {}
    for n in names:
        b = _service_bin_path(n)
        e = _exe_of(b) if b else None
        if e and old_dir in e.parents:
            members[n] = (e, _state(n) == "running")

    _robocopy(old_dir, new_dir)                          # warm copy, agent keeps running
    moved = []
    try:
        for n in members:
            _stop(n)
        _robocopy(old_dir, new_dir)                      # final copy
        for n, (e, _) in members.items():
            _set_bin_path(n, new_dir / e.relative_to(old_dir))
            moved.append(n)
        started = time.time()
        for n, (_, was_running) in members.items():
            if was_running:
                run(["sc", "start", n])
        if not wait_until(lambda: _state("NexoraStoreAgent") == "running", 90):
            raise RuntimeError("store agent did not start from the new folder")
        log_file = new_dir / "logs" / "agent.log"
        time.sleep(60)  # let it run a heartbeat/sync cycle
        if _state("NexoraStoreAgent") != "running" or not (
                log_file.is_file() and log_file.stat().st_mtime > started):
            raise RuntimeError("store agent is not writing to its log after the move")
    except Exception:
        for n in members:
            _stop(n)
        for n in moved:
            _set_bin_path(n, members[n][0])
        for n, (_, was_running) in members.items():
            if was_running:
                run(["sc", "start", n])
        shutil.rmtree(str(new_dir), ignore_errors=True)
        raise
    shutil.rmtree(str(old_dir), ignore_errors=True)
    return f"store agent now runs from {new_dir}"


def migrate_all():
    """Entry point for ``migrate-drive``; safe to run twice."""
    m = _read_marker()
    _write_marker(attempts=m.get("attempts", 0) + 1, last_try=time.time(), version=CONTROLLER_VERSION)
    root = pick_data_drive()
    if root is None:
        log("[migrate] no fixed non-system drive with 2 GB free; nothing moved")
        return 2
    results = []
    failed = False
    for step in (migrate_controller, migrate_store_agent):
        try:
            results.append(step(root))
        except Exception as ex:
            failed = True
            results.append(f"{step.__name__} FAILED and was rolled back: {ex}")
    for r in results:
        log(f"[migrate] {r}")
    if not failed:
        _write_marker(done=True, drive=str(root))
    return 1 if failed else 0
