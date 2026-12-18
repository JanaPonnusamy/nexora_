"""Run log + per-tenant settings for Tenant Analysis (NEXORA_PLATFORM)."""
from __future__ import annotations

import json
import socket
import uuid

_SCHEMA = """
IF OBJECT_ID('dbo.tenant_analysis_settings') IS NULL
CREATE TABLE dbo.tenant_analysis_settings (
    tenant_id varchar(40) NOT NULL PRIMARY KEY,
    settings nvarchar(max) NOT NULL,
    updated_at datetime NOT NULL DEFAULT GETDATE(),
    updated_by nvarchar(100) NULL
);
IF OBJECT_ID('dbo.tenant_analysis_runs') IS NULL
CREATE TABLE dbo.tenant_analysis_runs (
    run_id varchar(40) NOT NULL PRIMARY KEY,
    tenant_id varchar(40) NOT NULL,
    status varchar(20) NOT NULL,
    trigger_type varchar(20) NOT NULL DEFAULT 'MANUAL',
    wait_for_sync bit NOT NULL DEFAULT 0,
    requested_by nvarchar(100) NULL,
    requested_at datetime NOT NULL DEFAULT GETDATE(),
    started_at datetime NULL,
    finished_at datetime NULL,
    asof date NULL,
    summary nvarchar(max) NULL,
    pdf_path nvarchar(500) NULL,
    xlsx_path nvarchar(500) NULL,
    log nvarchar(max) NULL,
    error nvarchar(max) NULL
);
IF COL_LENGTH('dbo.tenant_analysis_runs', 'sections') IS NULL
    ALTER TABLE dbo.tenant_analysis_runs ADD sections nvarchar(400) NULL;
IF COL_LENGTH('dbo.tenant_analysis_runs', 'options') IS NULL
    ALTER TABLE dbo.tenant_analysis_runs ADD options nvarchar(max) NULL;
IF COL_LENGTH('dbo.tenant_analysis_runs', 'options') <> -1
    ALTER TABLE dbo.tenant_analysis_runs ALTER COLUMN options nvarchar(max) NULL;
IF COL_LENGTH('dbo.tenant_analysis_runs', 'runner') IS NULL
    ALTER TABLE dbo.tenant_analysis_runs ADD runner varchar(120) NULL;   -- HO machine that executes the run
IF OBJECT_ID('dbo.tenant_analysis_profiles') IS NULL
CREATE TABLE dbo.tenant_analysis_profiles (
    profile_id varchar(40) NOT NULL PRIMARY KEY,
    tenant_id varchar(40) NOT NULL,
    owner nvarchar(100) NULL,            -- NULL = shared with the tenant's super admins; else this user's own
    name nvarchar(100) NOT NULL,
    body nvarchar(max) NULL,             -- {"sections": [...], "section_opts": {...}}
    is_default bit NOT NULL DEFAULT 0,
    updated_at datetime NOT NULL DEFAULT GETDATE(),
    updated_by nvarchar(100) NULL
);
"""

# Starting settings for tenants already analysed by hand (Dec 2026). Editable from MediQ.
DEFAULTS = {
    "SUCCESS": {
        "own_supplier_pattern": r"SUCCES|MURUGAN HOSPITAL ?SUPPLIES",
        "store_names": {"SMA": "Senthur Medical (A)", "SMAG": "Senthur Medical (AG)", "SMBS": "Senthur Medical Bus Stand",
                        "SMGH": "Senthur Medical (GH)", "SMKP": "Senthur Medical (KP)", "MWH": "MWH warehouse (Murugan)",
                        "SUC": "SUCCESS HEALTHCARE warehouse"},
    },
    "SMS": {"own_supplier_pattern": r"WESTERN MEDICARE|SHARADHA HOSPITAL|SHARADA HOSPITAL"},
    "NATHAN": {"own_supplier_pattern": r"^NATHAN MEDICALS C\b", "warehouses": ["NMW"], "high_discount_pattern": r"^KASI|^LIFE ?CARE",
               "sister_supplier_pattern": r"^NATHAN MEDICALS?\b(?!\s*AGENC)", "store_names": {"NMW": "NMW warehouse (C[B])"}},
}
BASE = {"own_supplier_pattern": "", "store_names": {}, "warehouses": [], "nil_min_bills": 3, "nil_recent_days": 30,
        "rate_days": 90, "auto_daily_time": "", "wait_timeout_minutes": 180,
        "sections": [], "high_discount_pattern": "", "sister_supplier_pattern": "", "excess_keep_days": 30, "month_count": 6, "salesman_min_bills": 10,
        "supplier_days": 90, "supplier_top": 30, "lowmargin_bands": ["below5"], "lowmargin_days": 90, "lowmargin_min_sale": 500,
        "profiles_seeded": False}

# Saved settings every tenant starts with (shared with the tenant; the first one loads when the page opens). Periods are
# presets, so they move with the date. (name, body, default)
_P = lambda k: {"preset": k}
SEED_VERSION = 3
SEED_PROFILES = [
    ("Standard review", {"sections": ["nil", "ageing", "excess", "month", "suppliers", "rate", "ratechange", "margin", "lowmargin", "ordercycle"],
                         "section_opts": {"common": {"period": _P("last_90_days")}, "nil": {"period": _P("last_31_days")},
                                          "month": {"period": _P("last_6_months")}, "margin": {"period": _P("last_6_months")},
                                          "lowmargin": {"bands": ["neg", "0-2", "2-5"]}}}, True),
    ("Monthly MD review", {"sections": ["month", "nil", "ageing", "excess", "suppliers", "rate", "ratechange", "margin", "lowmargin", "salesman", "rg",
                                        "rulebook", "aiqty"],
                           "section_opts": {"common": {"period": _P("last_month")}, "month": {"period": _P("last_12_months")},
                                            "margin": {"period": _P("last_12_months")}, "ageing": {"min_days": 181, "min_value": 5000},
                                            "lowmargin": {"bands": ["neg", "0-2", "2-5", "5-10"]}}}, False),
    ("Purchase manager weekly", {"sections": ["ordercycle", "nil", "rate", "ratechange", "suppliers", "rulebook", "aiqty"],
                                 "section_opts": {"common": {"period": _P("last_7_days")}, "nil": {"period": _P("last_7_days"), "min_days": 1},
                                                  "rate": {"period": _P("last_30_days")}, "ratechange": {"period": _P("last_30_days")},
                                                  "suppliers": {"period": _P("last_30_days")}}}, False),
    ("Stock health (nil, expiry, non-moving)", {"sections": ["nil", "ageing", "excess"],
                                                "section_opts": {"nil": {"period": _P("last_31_days"), "min_nil_days": 2, "top_n": 40, "top_n2": 40},
                                                                 "ageing": {"min_days": 91, "expiry_months": 3, "top_n": 40}}}, False),
    ("Nil stock focus", {"sections": ["nil", "ordercycle"], "section_opts": {"nil": {"period": _P("last_31_days"), "top_n": 50, "top_n2": 50}}}, False),
]


# Several HO backends can share one NEXORA_PLATFORM database (.80 uses .73's), so a run belongs to the machine that runs it.
HOST = socket.gethostname().upper()[:120]


def ensure(cur):
    cur.execute(_SCHEMA)


def _has_runs(cur):
    cur.execute("SELECT OBJECT_ID('dbo.tenant_analysis_runs')")
    return cur.fetchone()[0] is not None


def get_settings(cur, tenant_id, tenant_code=None):
    """Read only (the CLI uses it too): no table yet -> defaults."""
    cur.execute("SELECT OBJECT_ID('dbo.tenant_analysis_settings')")
    row = None
    if cur.fetchone()[0] is not None:
        cur.execute("SELECT settings FROM dbo.tenant_analysis_settings WHERE tenant_id = ?", tenant_id)
        row = cur.fetchone()
    s = dict(BASE)
    s.update(DEFAULTS.get(str(tenant_code or "").upper(), {}))
    if row and row[0]:
        try:
            s.update(json.loads(row[0]))
        except ValueError:
            pass
    return s


def save_settings(cur, tenant_id, settings, user):
    ensure(cur)
    body = json.dumps({k: settings[k] for k in BASE if k in settings})
    cur.execute("""MERGE dbo.tenant_analysis_settings AS t USING (SELECT ? AS tenant_id) AS s ON t.tenant_id = s.tenant_id
                   WHEN MATCHED THEN UPDATE SET settings = ?, updated_at = GETDATE(), updated_by = ?
                   WHEN NOT MATCHED THEN INSERT (tenant_id, settings, updated_by) VALUES (?, ?, ?);""",
                tenant_id, body, user, tenant_id, body, user)


def all_settings(cur):
    cur.execute("SELECT OBJECT_ID('dbo.tenant_analysis_settings')")
    if cur.fetchone()[0] is None:
        return {}
    cur.execute("SELECT tenant_id, settings FROM dbo.tenant_analysis_settings")
    out = {}
    for tid, body in cur.fetchall():
        try:
            out[str(tid).upper()] = json.loads(body or "{}")
        except ValueError:
            pass
    return out


# ---------------------------------------------------------------- saved report profiles
def list_profiles(cur, tenant_id, user):
    ensure(cur)
    cur.execute("""SELECT profile_id, owner, name, body, is_default, updated_at, updated_by FROM dbo.tenant_analysis_profiles
                   WHERE tenant_id = ? AND (owner IS NULL OR owner = ?) ORDER BY CASE WHEN owner IS NULL THEN 0 ELSE 1 END, name""",
                tenant_id, user)
    out = []
    for r in cur.fetchall():
        try:
            body = json.loads(r[3]) if r[3] else {}
        except ValueError:
            body = {}
        out.append({"profile_id": r[0], "scope": "tenant" if r[1] is None else "user", "name": r[2], "body": body,
                    "is_default": bool(r[4]), "updated_at": None if r[5] is None else str(r[5]), "updated_by": r[6]})
    return out


def save_profile(cur, tenant_id, user, name, scope, body, is_default=False, profile_id=None):
    ensure(cur)
    owner = None if scope == "tenant" else user
    who, args = ("owner IS NULL", ()) if owner is None else ("owner = ?", (owner,))
    if not profile_id:
        cur.execute(f"SELECT profile_id FROM dbo.tenant_analysis_profiles WHERE tenant_id = ? AND name = ? AND {who}", tenant_id, name, *args)
        row = cur.fetchone()
        profile_id = row[0] if row else str(uuid.uuid4()).upper()
    if is_default:
        cur.execute(f"UPDATE dbo.tenant_analysis_profiles SET is_default = 0 WHERE tenant_id = ? AND {who}", tenant_id, *args)
    cur.execute("""MERGE dbo.tenant_analysis_profiles AS t USING (SELECT ? AS profile_id) AS s ON t.profile_id = s.profile_id
                   WHEN MATCHED THEN UPDATE SET name = ?, owner = ?, body = ?, is_default = ?, updated_at = GETDATE(), updated_by = ?
                   WHEN NOT MATCHED THEN INSERT (profile_id, tenant_id, owner, name, body, is_default, updated_by)
                        VALUES (?, ?, ?, ?, ?, ?, ?);""",
                profile_id, name, owner, json.dumps(body), 1 if is_default else 0, user,
                profile_id, tenant_id, owner, name, json.dumps(body), 1 if is_default else 0, user)
    return profile_id


def delete_profile(cur, profile_id, tenant_id, user):
    ensure(cur)
    cur.execute("DELETE FROM dbo.tenant_analysis_profiles WHERE profile_id = ? AND tenant_id = ? AND (owner IS NULL OR owner = ?)",
                profile_id, tenant_id, user)
    return cur.rowcount


def create_run(cur, tenant_id, user, wait_for_sync, trigger="MANUAL", sections=None, options=None):
    ensure(cur)
    run_id = str(uuid.uuid4()).upper()
    cur.execute("""INSERT INTO dbo.tenant_analysis_runs (run_id, tenant_id, status, trigger_type, wait_for_sync, requested_by, sections, options,
                   runner) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""", run_id, tenant_id, "WAITING" if wait_for_sync else "QUEUED", trigger,
                1 if wait_for_sync else 0, user, json.dumps(list(sections or [])), json.dumps(options or {}), HOST)
    return run_id


def update_run(cur, run_id, **cols):
    if not cols:
        return
    sets = ", ".join(f"{k} = ?" for k in cols)
    vals = [json.dumps(v, default=str) if k == "summary" else v for k, v in cols.items()]
    cur.execute(f"UPDATE dbo.tenant_analysis_runs SET {sets} WHERE run_id = ?", *vals, run_id)


_COLS = ("run_id", "tenant_id", "status", "trigger_type", "wait_for_sync", "requested_by", "requested_at", "started_at",
         "finished_at", "asof", "summary", "pdf_path", "xlsx_path", "log", "error", "sections", "options")


def _row(r):
    d = dict(zip(_COLS, r))
    try:
        d["summary"] = json.loads(d["summary"]) if d["summary"] else None
    except ValueError:
        d["summary"] = None
    d["has_pdf"], d["has_xlsx"] = bool(d.pop("pdf_path")), bool(d.pop("xlsx_path"))
    try:
        d["sections"] = json.loads(d["sections"]) if d.get("sections") else []
    except ValueError:
        d["sections"] = []
    try:
        d["options"] = json.loads(d["options"]) if d.get("options") else {}
    except ValueError:
        d["options"] = {}
    return d


def list_runs(cur, tenant_id, limit=30):
    if not _has_runs(cur):
        return []
    ensure(cur)
    cur.execute(f"SELECT TOP {int(limit)} {', '.join(_COLS)} FROM dbo.tenant_analysis_runs WHERE tenant_id = ? ORDER BY requested_at DESC", tenant_id)
    return [_row(r) for r in cur.fetchall()]


def get_run(cur, run_id, with_paths=False):
    if not _has_runs(cur):
        return None
    ensure(cur)
    cur.execute(f"SELECT {', '.join(_COLS)} FROM dbo.tenant_analysis_runs WHERE run_id = ?", run_id)
    r = cur.fetchone()
    if not r:
        return None
    d = _row(r)
    if with_paths:
        d["pdf_path"], d["xlsx_path"] = r[_COLS.index("pdf_path")], r[_COLS.index("xlsx_path")]
    return d


def open_run(cur, tenant_id):
    if not _has_runs(cur):
        return None
    cur.execute("SELECT run_id FROM dbo.tenant_analysis_runs WHERE tenant_id = ? AND status IN ('WAITING', 'QUEUED', 'RUNNING')", tenant_id)
    r = cur.fetchone()
    return r[0] if r else None


def auto_run_today(cur, tenant_id):
    cur.execute("""SELECT COUNT(*) FROM dbo.tenant_analysis_runs WHERE tenant_id = ? AND trigger_type = 'AUTO'
                   AND requested_at >= CAST(GETDATE() AS date)""", tenant_id)
    return cur.fetchone()[0] > 0


def recover(cur):
    """After a restart: this machine's RUNNING runs died with the process; its WAITING / QUEUED ones are resumed.
    Runs of another HO sharing the database are left alone unless they have been RUNNING for 6 hours."""
    if not _has_runs(cur):
        return []
    ensure(cur)
    cur.execute("""UPDATE dbo.tenant_analysis_runs SET status = 'FAILED', finished_at = GETDATE(),
                   error = 'Interrupted: the HO backend restarted during the run'
                   WHERE status = 'RUNNING' AND (runner = ? OR (runner IS NULL AND started_at < DATEADD(hour, -1, GETDATE())))""", HOST)
    cur.execute("""UPDATE dbo.tenant_analysis_runs SET status = 'FAILED', finished_at = GETDATE(),
                   error = 'Stopped: the HO running it did not finish in 6 hours'
                   WHERE status = 'RUNNING' AND started_at < DATEADD(hour, -6, GETDATE())""")
    cur.execute("SELECT run_id FROM dbo.tenant_analysis_runs WHERE status IN ('WAITING', 'QUEUED') AND (runner = ? OR runner IS NULL)", HOST)
    return [r[0] for r in cur.fetchall()]
