"""Connections for the SMS offer-loss analysis (read only).

Credentials come from backend/.env (DB_* values) and are never printed.
connect(database) opens the local SQL Server on any database name."""
from __future__ import annotations

import os
from pathlib import Path

import pyodbc

BACKEND = Path(__file__).resolve().parents[2]
REPO = BACKEND.parent
FERNET_KEY = REPO / "store_agent" / "config" / "fernet.key"


def _env():
    vals = {}
    for line in (BACKEND / ".env").read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            k, v = line.split("=", 1)
            vals[k.strip()] = v.strip().strip('"').strip("'")
    return {**vals, **{k: v for k, v in os.environ.items() if k.startswith("DB_")}}


def connect(database, timeout=30):
    e = _env()
    driver = e.get("DB_DRIVER") or "ODBC Driver 18 for SQL Server"
    parts = [f"DRIVER={{{driver}}}", f"SERVER={e['DB_SERVER']}", f"DATABASE={database}", "TrustServerCertificate=yes"]
    if (e.get("DB_AUTH_MODE") or "").lower() in ("windows", "trusted", "integrated"):
        parts.append("Trusted_Connection=yes")
    else:
        parts += [f"UID={e['DB_USERNAME']}", f"PWD={e['DB_PASSWORD']}"]
    return pyodbc.connect(";".join(parts), timeout=timeout)


def fetch_df(database, sql, params=()):
    import pandas as pd
    conn = connect(database)
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        cols = [c[0] for c in cur.description]
        return pd.DataFrame.from_records([tuple(r) for r in cur.fetchall()], columns=cols)
    finally:
        conn.close()
