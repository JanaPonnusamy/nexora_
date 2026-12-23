"""Review reports (MediQ "Review Reports", super admin): the tenant review pack and its reports, built by scripts/build_all.py.

One run = fresh data from the HO copy of every store (read only) -> review pack, compare, all-stores stock review, supplier contribution,
buying findings, expiry, deep analysis, salesman / purchase entry, RG Life sales, into exports/review_reports/<tenant>/<run_id>/.
A run takes 30-40 minutes, so it runs as a child process; its state is a small JSON file next to the files (survives a restart).
The scripts need Python with pandas / reportlab / pymupdf: the backend's own interpreter, or REVIEW_REPORTS_PYTHON on a frozen HO build.
REVIEW_REPORTS_BACKEND = another backend tree to run the scripts from (e.g. a clean origin/main worktree on a dev box whose live
tree is older): its scripts folder and its modules are used."""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import uuid
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[2]
RUN_BACKEND = Path(os.getenv("REVIEW_REPORTS_BACKEND") or BACKEND_DIR)
SCRIPTS = RUN_BACKEND / "modules" / "review_reports" / "scripts"
OUT_ROOT = Path(os.getenv("REVIEW_REPORTS_DIR") or (BACKEND_DIR / "exports" / "review_reports"))
# the scripts are written for these tenants (store codes, warehouse, own-group suppliers)
SUPPORTED = {"A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D": "Nathan Medicals"}
OPEN = ("QUEUED", "RUNNING")
_lock = threading.Lock()
_procs: dict[str, subprocess.Popen] = {}
_MONTH = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
_RUN = re.compile(r"^\d{8}-\d{6}-[0-9a-f]{6}$")


def _key(tenant_id) -> str:
    return str(tenant_id or "").strip().upper()


def supported(tenant_id) -> bool:
    return _key(tenant_id) in {_key(k) for k in SUPPORTED}


def python_exe():
    """Interpreter for the scripts: REVIEW_REPORTS_PYTHON, else this backend's own Python (not on a frozen build)."""
    exe = os.getenv("REVIEW_REPORTS_PYTHON")
    if exe:
        return exe if os.path.isfile(exe) else None
    if getattr(sys, "frozen", False):
        return None
    return sys.executable


def _tenant_dir(tenant_id) -> Path:
    return OUT_ROOT / _key(tenant_id)


def _read(run_dir: Path):
    try:
        return json.loads((run_dir / "state.json").read_text(encoding="utf-8"))
    except Exception:
        return None


def _write(run_dir: Path, state: dict):
    tmp = run_dir / "state.json.tmp"
    tmp.write_text(json.dumps(state, indent=1), encoding="utf-8")
    os.replace(tmp, run_dir / "state.json")


def _now():
    return dt.datetime.now().isoformat(timespec="seconds")


def defaults(today=None):
    today = today or dt.date.today()
    last = (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
    return {"date": today.isoformat(), "month": last, "month_a": "2025-04", "month_b": last}


def _public(state: dict, run_dir: Path) -> dict:
    out = {k: v for k, v in state.items() if k not in ("pid",)}
    if state.get("status") in OPEN and state["run_id"] not in _procs:
        out["status"] = "FAILED"                     # the backend restarted while it ran
        out["error"] = out.get("error") or "Interrupted (the backend restarted during the run)"
    if out.get("status") == "DONE":
        try:
            man = json.loads((run_dir / "manifest.json").read_text(encoding="utf-8"))
            out["files"] = man.get("files", [])
        except Exception:
            out["files"] = []
    return out


def list_runs(tenant_id, limit=30):
    d = _tenant_dir(tenant_id)
    if not d.is_dir():
        return []
    runs = []
    for run_dir in sorted((p for p in d.iterdir() if p.is_dir() and _RUN.match(p.name)), key=lambda p: p.name, reverse=True)[:limit]:
        st = _read(run_dir)
        if st:
            runs.append(_public(st, run_dir))
    return runs


def status(tenant_id):
    exe = python_exe()
    reason = ""
    if not supported(tenant_id):
        reason = "The review reports are built for Nathan Medicals only."
    elif not exe:
        reason = "This HO runs a packaged build without Python; generate the reports on the dev HO (192.168.10.80) or set REVIEW_REPORTS_PYTHON."
    elif not (SCRIPTS / "build_all.py").is_file():
        reason = "The report scripts are missing on this HO."
    return {"tenant_id": tenant_id, "tenant_name": SUPPORTED.get(next((k for k in SUPPORTED if _key(k) == _key(tenant_id)), ""), ""),
            "available": not reason, "reason": reason, "defaults": defaults(), "runs": list_runs(tenant_id)}


def get_run(tenant_id, run_id):
    if not _RUN.match(run_id or ""):
        return None
    run_dir = _tenant_dir(tenant_id) / run_id
    st = _read(run_dir) if run_dir.is_dir() else None
    return _public(st, run_dir) if st else None


def file_path(tenant_id, run_id, name):
    run = get_run(tenant_id, run_id)
    if not run or run.get("status") != "DONE":
        return None
    if name not in {f["name"] for f in run.get("files", [])}:
        return None
    p = _tenant_dir(tenant_id) / run_id / name
    return p if p.is_file() else None


def zip_path(tenant_id, run_id):
    """All the run's files in one zip (made once, on first download)."""
    run = get_run(tenant_id, run_id)
    if not run or run.get("status") != "DONE":
        return None
    run_dir = _tenant_dir(tenant_id) / run_id
    z = run_dir / f"Review reports {run['params']['date']}.zip"
    if not z.is_file():
        import zipfile
        with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
            for f in run.get("files", []):
                if (run_dir / f["name"]).is_file():
                    zf.write(run_dir / f["name"], f["name"])
    return z


def start(tenant_id, user, date=None, month=None, month_a=None, month_b=None):
    """Start a run; returns (run, created). One run at a time on the HO (it reads every store's data)."""
    st = status(tenant_id)
    if not st["available"]:
        raise ValueError(st["reason"])
    p = defaults()
    if date:
        dt.date.fromisoformat(date)
        p["date"] = date
    for k, v in (("month", month), ("month_a", month_a), ("month_b", month_b)):
        if v:
            if not _MONTH.match(v):
                raise ValueError(f"{k} must be YYYY-MM")
            p[k] = v
    if not month_b and month:
        p["month_b"] = p["month"]
    if p["month_a"] >= p["month_b"]:
        raise ValueError("Compare month A must be before month B")
    with _lock:
        for k_ in list(_procs):
            if _procs[k_].poll() is not None:
                _procs.pop(k_, None)
        if _procs:
            busy = next(iter(_procs))
            same = get_run(tenant_id, busy)
            if same:
                return same, False
            raise ValueError("Another review report run is in progress on this HO; try again when it finishes.")
        run_id = f"{dt.datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}"
        run_dir = _tenant_dir(tenant_id) / run_id
        run_dir.mkdir(parents=True, exist_ok=True)
        state = {"run_id": run_id, "tenant_id": tenant_id, "requested_by": user, "requested_at": _now(), "params": p, "status": "QUEUED",
                 "step": 0, "steps": 0, "step_name": "", "started_at": None, "finished_at": None, "error": None}
        _write(run_dir, state)
        cmd = [python_exe(), str(SCRIPTS / "build_all.py"), str(run_dir), "--date", p["date"], "--month", p["month"],
               "--month-a", p["month_a"], "--month-b", p["month_b"]]
        env = dict(os.environ, NX_TENANT=_key(tenant_id), NX_BACKEND=str(RUN_BACKEND), PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        flags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
        proc = subprocess.Popen(cmd, cwd=str(SCRIPTS), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                encoding="utf-8", errors="replace", creationflags=flags)
        _procs[run_id] = proc
        state.update(status="RUNNING", started_at=_now(), pid=proc.pid)
        _write(run_dir, state)
    threading.Thread(target=_follow, args=(run_dir, state, proc), name=f"review-reports-{run_id[-6:]}", daemon=True).start()
    return _public(state, run_dir), True


def _follow(run_dir: Path, state: dict, proc: subprocess.Popen):
    """Read the build's STEP / DONE / FAILED lines into the state file until it ends."""
    try:
        for line in proc.stdout:
            line = line.strip()
            m = re.match(r"^STEP (\d+)/(\d+) (.*)$", line)
            if m:
                state.update(step=int(m.group(1)), steps=int(m.group(2)), step_name=m.group(3))
                _write(run_dir, state)
            elif line.startswith("FAILED"):
                state["error"] = line[7:][:500]
        code = proc.wait()
        state.update(status="DONE" if code == 0 else "FAILED", finished_at=_now())
        if code != 0 and not state.get("error"):
            state["error"] = f"Build stopped (exit {code}); see build.log"
        if code == 0:
            for d in ("_data", "_work"):                 # data files run to ~0.6 GB a run; the deliverables stay
                shutil.rmtree(run_dir / d, ignore_errors=True)
    except Exception as ex:                              # never let the follower die silently
        state.update(status="FAILED", finished_at=_now(), error=str(ex)[:500])
    finally:
        state.pop("pid", None)
        _write(run_dir, state)
        with _lock:
            _procs.pop(state["run_id"], None)
