"""Create Nextech_platform: a control-plane-only copy of NEXORA_PLATFORM.

Same SQL Server, new database. Copies structure (tables, PK/unique/default/
check, indexes, FKs between copied tables) and data for the tables that
describe the fleet: tenants, licenses, stores, HO routes/nodes, users, roles
and user logs, devices/controllers, store agents, and releases/deployments.
Heavy data (product_mapping, sync.*, heartbeat logs, procurement, labels)
stays behind in NEXORA_PLATFORM.

Read-only against the source. Refuses to touch an existing target DB unless
--drop-existing is passed.

Run: backend/.venv/Scripts/python.exe backend/scripts/create_nextech_platform.py [--target-db Nextech_platform]
"""
from __future__ import annotations

import argparse
import io
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import _sql_export_lib as lib  # noqa: E402
import nexora_platform_db_extract as ex  # noqa: E402

CONTROL_PLANE_TABLES = {
    # tenants / licensing / stores / HO links
    "tenants", "tenant_licenses", "tenant_license_audit", "tenant_usage_status",
    "stores", "ho_routes", "platform_ho_nodes", "platform_tenant_links",
    "platform_settings", "store_sync_settings", "store_agent_registry",
    "store_onboarding_log", "store_connection_test_log", "ordernmc_mirror_targets",
    # users / roles / access / user logs
    "users", "roles", "modules", "role_module_access", "user_store_roles",
    "user_module_override", "user_login_security", "user_prefs", "user_appearance",
    "user_grid_settings", "audit_logs", "global_audit_log", "mobile_refresh_tokens",
    # devices
    "dc_devices", "dc_enroll_codes", "dc_app_desired", "dc_commands", "dc_packages",
    "dc_terminal_sessions", "dc_terminal_io", "device_registrations",
    "device_store_assignments", "desktop_clients", "desktop_client_config",
    "nmv_agent_device", "nmv_enrollment_code", "agent_watchdog_status",
    "agent_watchdog_audit", "stock_client_installations", "stock_client_events",
    # versions / releases / deployments
    "agent_releases", "agent_version_catalog", "stock_client_releases",
    "stock_client_deployments", "stock_client_deployment_targets",
    # sync config (small)
    "sync_schedule", "sync_table_registry",
}


def batches(script: str):
    for part in re.split(r"^\s*GO\s*$", script, flags=re.M | re.I):
        if part.strip():
            yield part


def main():
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--target-db", default="Nextech_platform")
    ap.add_argument("--drop-existing", action="store_true")
    args = ap.parse_args()
    tgt = args.target_db
    src_db = os.getenv("DB_DATABASE", "NEXORA_PLATFORM")

    src = ex.connect_source()
    src.autocommit = True
    cur = src.cursor()
    exists = cur.execute("SELECT DB_ID(?)", tgt).fetchone()[0] is not None
    if exists and not args.drop_existing:
        sys.exit(f"{tgt} already exists; pass --drop-existing to rebuild it.")

    tables = lib.fetch_tables(src)
    tables = {k: t for k, t in tables.items() if t.schema.lower() == "dbo" and t.name in CONTROL_PLANE_TABLES}
    missing = CONTROL_PLANE_TABLES - {t.name for t in tables.values()}
    if missing:
        print("Not in source (skipped):", ", ".join(sorted(missing)))
    lib.fetch_columns(src, tables)
    lib.fetch_primary_and_unique_keys(src, tables)
    lib.fetch_check_constraints(src, tables)
    lib.fetch_default_constraints(src, tables)
    lib.fetch_indexes(src, tables)
    # fetch_foreign_keys only keeps FKs whose both ends are in `tables`
    fks = lib.fetch_foreign_keys(src, tables)
    order, _ = lib.topological_order(tables, fks)
    ordered = [tables[o] for o in order]

    if exists:
        cur.execute(f"ALTER DATABASE {lib.quoted(tgt)} SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
        cur.execute(f"DROP DATABASE {lib.quoted(tgt)}")
    cur.execute(f"CREATE DATABASE {lib.quoted(tgt)}")
    print(f"Created {tgt}")

    buf = io.StringIO()
    w = ex.Writer(buf)
    ex.write_tables_section(w, ordered)
    ex.write_constraints_section(w, ordered)
    head = buf.getvalue()
    buf = io.StringIO()
    w = ex.Writer(buf)
    ex.write_fk_section(w, fks, {"tables_with_fk": 0})
    ex.write_index_section(w, ordered)
    tail = buf.getvalue()

    cur.execute(f"USE {lib.quoted(tgt)}")
    cur.execute("SET ANSI_NULLS ON")
    cur.execute("SET QUOTED_IDENTIFIER ON")
    for b in batches(head):
        cur.execute(b)

    for t in ordered:
        cols = ", ".join(lib.quoted(c.name) for c in t.insertable_columns)
        q = f"{lib.quoted(src_db)}.{t.qualified_name}"
        stmt = f"INSERT INTO {t.qualified_name} ({cols}) SELECT {cols} FROM {q}"
        if t.has_identity:
            stmt = (f"SET IDENTITY_INSERT {t.qualified_name} ON; {stmt}; "
                    f"SET IDENTITY_INSERT {t.qualified_name} OFF;")
        cur.execute(stmt)
    for b in batches(tail):
        cur.execute(b)

    bad = total = 0
    for t in ordered:
        n_src = cur.execute(f"SELECT COUNT_BIG(*) FROM {lib.quoted(src_db)}.{t.qualified_name}").fetchone()[0]
        n_tgt = cur.execute(f"SELECT COUNT_BIG(*) FROM {t.qualified_name}").fetchone()[0]
        total += n_tgt
        bad += n_src != n_tgt
        print(f"{t.display_name:50s} {n_src:>8} -> {n_tgt:>8}{'' if n_src == n_tgt else '  <-- MISMATCH'}")
    print(f"\n{len(ordered)} tables, {total} rows, {len(fks)} FKs, {bad} mismatches")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
