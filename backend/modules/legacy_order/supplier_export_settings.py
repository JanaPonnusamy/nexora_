"""Per store + supplier order-export settings (owner request 2026-11-28).

A supplier can need its own export shape -- e.g. SMS supplier code 292 wants
20 rows per file. A super admin saves it once (Procurement > Export Settings)
for a store (or '*' = every store) and the supplier code; every Order Export
for that store + supplier then uses it automatically. No saved row = the
export goes out exactly as before (the operator's own choices / defaults).

A setting holds: rows per file, file format, and the ordered column list with
a header label for each column. Any part left empty falls back to what the
export request asked for. Product code / name / order qty are always exported.
"""
from __future__ import annotations

import json
import logging

from modules.legacy_order import database

logger = logging.getLogger(__name__)

ALL_STORES = "*"
FORMATS = ("xls", "xlsx", "csv")

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.SupplierExportSetting', 'U') IS NULL
    CREATE TABLE dbo.SupplierExportSetting (
        StoreName NVARCHAR(100) NOT NULL,
        SupplierCode NVARCHAR(100) NOT NULL,
        RowsPerFile INT NULL,
        FileFormat VARCHAR(8) NULL,
        ColumnsJson NVARCHAR(MAX) NULL,
        UpdatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        UpdatedBy NVARCHAR(128) NULL,
        CONSTRAINT PK_SupplierExportSetting PRIMARY KEY (StoreName, SupplierCode)
    );
"""


def _catalog():
    from modules.legacy_order import order_export

    return [{"key": k, "label": v[0], "required": k in order_export._EXPORT_REQUIRED_COLUMNS}
            for k, v in order_export._EXPORT_COLUMN_MAP.items() if k != "remarks"]


def column_catalog():
    return _catalog()


def _clean_columns(columns):
    """[{key, label}] in order; unknown keys dropped, blank labels = default."""
    valid = {c["key"]: c["label"] for c in _catalog()}
    out, seen = [], set()
    for item in columns or []:
        key = str((item or {}).get("key") or "").strip()
        if key not in valid or key in seen:
            continue
        seen.add(key)
        label = " ".join(str((item or {}).get("label") or "").split())[:40]
        out.append({"key": key, "label": label if label and label != valid[key] else ""})
    return out


def _row(r):
    try:
        cols = json.loads(r.ColumnsJson) if r.ColumnsJson else []
    except ValueError:
        cols = []
    return {"store_name": r.StoreName, "supplier_code": r.SupplierCode,
            "rows_per_file": r.RowsPerFile, "file_format": r.FileFormat, "columns": cols,
            "updated_at": r.UpdatedAt.isoformat(timespec="seconds") if r.UpdatedAt else None,
            "updated_by": r.UpdatedBy}


def list_all():
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        conn.commit()
        rows = cur.execute(
            "SELECT StoreName, SupplierCode, RowsPerFile, FileFormat, ColumnsJson, UpdatedAt, UpdatedBy "
            "FROM dbo.SupplierExportSetting ORDER BY SupplierCode, StoreName"
        ).fetchall()
    return [_row(r) for r in rows]


def get_effective(store_name, supplier_code):
    """The setting for this store + supplier (the exact store first, then the
    '*' all-stores row), or None when nothing is saved. Never raises: an export
    must not fail because the settings table is unreachable."""
    try:
        with database.get_central_connection() as conn:
            cur = conn.cursor()
            cur.execute(_SCHEMA_SQL)
            conn.commit()
            rows = cur.execute(
                "SELECT StoreName, SupplierCode, RowsPerFile, FileFormat, ColumnsJson, UpdatedAt, UpdatedBy "
                "FROM dbo.SupplierExportSetting WHERE SupplierCode = ? AND StoreName IN (?, ?)",
                str(supplier_code).strip(), store_name, ALL_STORES,
            ).fetchall()
    except Exception:
        logger.exception("export settings lookup failed for %s / %s", store_name, supplier_code)
        return None
    found = {r.StoreName: r for r in rows}
    row = found.get(store_name) or found.get(ALL_STORES)
    return _row(row) if row else None


def save(store_name, supplier_code, rows_per_file, file_format, columns, actor=None):
    store_name = (store_name or "").strip() or ALL_STORES
    supplier_code = str(supplier_code or "").strip()
    if not supplier_code:
        raise ValueError("Pick a supplier.")
    rows_per_file = int(rows_per_file) if rows_per_file not in (None, "") else None
    if rows_per_file is not None and not 0 <= rows_per_file <= 5000:
        raise ValueError("Rows per file must be between 0 and 5000.")
    file_format = (file_format or "").strip().lower() or None
    if file_format and file_format not in FORMATS:
        raise ValueError("File format must be xls, xlsx or csv.")
    cols = _clean_columns(columns)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        cur.execute(
            "MERGE dbo.SupplierExportSetting AS t USING (SELECT ? AS S, ? AS C) AS s "
            "ON t.StoreName = s.S AND t.SupplierCode = s.C "
            "WHEN MATCHED THEN UPDATE SET RowsPerFile = ?, FileFormat = ?, ColumnsJson = ?, "
            "UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (StoreName, SupplierCode, RowsPerFile, FileFormat, ColumnsJson, UpdatedBy) "
            "VALUES (?, ?, ?, ?, ?, ?);",
            store_name, supplier_code,
            rows_per_file, file_format, json.dumps(cols) if cols else None, actor,
            store_name, supplier_code, rows_per_file, file_format, json.dumps(cols) if cols else None, actor,
        )
        conn.commit()
    return {"store_name": store_name, "supplier_code": supplier_code}


def delete(store_name, supplier_code):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_SCHEMA_SQL)
        cur.execute("DELETE FROM dbo.SupplierExportSetting WHERE StoreName = ? AND SupplierCode = ?",
                    (store_name or ALL_STORES), str(supplier_code).strip())
        conn.commit()
