"""Backend location and .env for the report scripts (imported first by every data script).

Inside the repo (backend/modules/review_reports/scripts) the backend is the one the scripts ship with; elsewhere NX_BACKEND or the
origin/main worktree. The backend's .env (DB server and login) is loaded without overriding what the caller already set, and the
backend goes on sys.path so `config.database` and `modules.*` import."""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
if os.environ.get("NX_BACKEND"):
    BACKEND = os.environ["NX_BACKEND"]
elif HERE.parents[1].name == "modules":                      # backend/modules/review_reports/scripts
    BACKEND = str(HERE.parents[2])
else:
    BACKEND = r"E:\_nm\backend"
ENV_FILE = os.environ.get("NX_ENV_FILE") or next((p for p in (os.path.join(BACKEND, ".env"), r"E:\Nexora\backend\.env") if os.path.exists(p)), None)
if ENV_FILE:
    for _l in open(ENV_FILE, encoding="utf-8"):
        _l = _l.strip()
        if _l and not _l.startswith("#") and "=" in _l:
            _k, _v = _l.split("=", 1)
            os.environ.setdefault(_k.strip(), _v.strip().strip('"'))
if BACKEND not in sys.path:
    sys.path.insert(0, BACKEND)
# a run's working folder (page numbers, figures between the reports); the scripts' own folder when run by hand
WORK = os.environ.get("NX_WORK_DIR") or str(HERE)
