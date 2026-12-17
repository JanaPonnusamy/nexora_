"""Report-driven partial sync (owner 2026-12-17): when a live report needs fresh data, sync ONLY the tables that report
reads instead of a full sync - e.g. stock distribution = Batches + Products, bills = ProductSaleInformation +
SaleInformation. Saves the store PC and the HO a full pass and gives the report its data in a minute or two.

How: a PENDING dbo.sync_execution row with execution_type 'PARTIAL', trigger_type 'REPORT' and table_filter =
the table list. The store agent picks it up like any task and syncs what get_configuration returns, which is the
filtered list (runtime_repository.get_configuration). A partial run is NOT a full sync: "last sync" readers skip it.
A store already syncing is joined (its running sync covers the tables), never double-queued.
"""
from __future__ import annotations

import time

from config.database import get_connection
from modules.sync import scheduler_repository

# Which synced tables each live report reads (sync.sync_table_master names).
REPORT_TABLES = {
    "stock_distribution": ["Batches", "Products"],
    "bills": ["ProductSaleInformation", "SaleInformation"],
    "purchases": ["PurchaseTrans", "Suppliers"],
    "stock": ["Products", "Batches", "ProductTrans"],
    "rg_sales": ["ProductSaleInformation", "Products", "Batches"],
    "tenant_analysis": ["Products", "Batches", "ProductSaleInformation", "SaleInformation", "PurchaseTrans", "ProductTrans",
                        "Suppliers", "EventLog"],
    "tenant_analysis:nil": ["Products", "Batches", "ProductSaleInformation", "PurchaseTrans", "ProductTrans"],
    "tenant_analysis:ordercycle": ["Products", "PurchaseTrans"],
}

# Tenant Analysis sections -> the tables they read (used by "Run after next sync").
SECTION_TABLES = {
    "nil": ["Products", "Batches", "ProductSaleInformation", "PurchaseTrans", "ProductTrans", "Suppliers"],
    "ageing": ["Products", "Batches", "ProductSaleInformation"],
    "excess": ["Products", "Batches", "ProductSaleInformation"],
    "month": ["ProductTrans", "PurchaseTrans", "Suppliers"],
    "salesman": ["SaleInformation", "ProductSaleInformation", "SalesRep"],
    "suppliers": ["PurchaseTrans", "Suppliers"],
    "rate": ["PurchaseTrans", "Suppliers", "Products"],
    "ratechange": ["PurchaseTrans", "Suppliers", "Products"],
    "margin": ["ProductTrans", "ProductSaleInformation", "Batches", "EventLog"],
    "lowmargin": ["ProductSaleInformation", "PurchaseTrans", "EventLog"],
    "rg": ["ProductSaleInformation", "Products", "Batches"],
    "ordercycle": ["Products", "PurchaseTrans"],
    "rulebook": ["Products", "ProductSaleInformation"],
    "aiqty": [],
}


def tables_for_sections(sections):
    out = []
    for k in sections or []:
        for t in SECTION_TABLES.get(k, []):
            if t not in out:
                out.append(t)
    return out


def _ensure(cur):
    scheduler_repository.ensure_schema(cur)
    cur.execute("IF COL_LENGTH('dbo.sync_execution','table_filter') IS NULL "
                "ALTER TABLE dbo.sync_execution ADD table_filter NVARCHAR(1000) NULL")


def _active_tables(cur, wanted):
    cur.execute("SELECT table_name FROM sync.sync_table_master WHERE is_active = 1")
    have = {str(r[0]).lower(): str(r[0]) for r in cur.fetchall()}
    return [have[t.lower()] for t in wanted if t.lower() in have]


def claim(tenant_id, store_id, tables, reason="REPORT"):
    """One store: join its running sync, else queue a partial run of `tables`. dict(execution_id, status, created, partial)."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        _ensure(cur)
        conn.commit()
        tables = _active_tables(cur, tables)
        if not tables:
            return {"execution_id": None, "status": "NOTHING_TO_SYNC", "created": False, "partial": True}
        cur.execute("DECLARE @r INT; EXEC @r = sp_getapplock @Resource=?, @LockMode='Exclusive', @LockOwner='Transaction', "
                    "@LockTimeout=5000; SELECT @r;", ("nexora_sync_store:" + str(store_id),))
        got = cur.fetchone()[0]
        if got is None or got < 0:
            conn.rollback()
            raise TimeoutError("Could not acquire sync lock for store %s" % store_id)
        cur.execute("SELECT TOP 1 execution_id, execution_status, ISNULL(execution_type, '') FROM dbo.sync_execution "
                    "WHERE store_id = ? AND execution_status IN ('PENDING','RUNNING') ORDER BY started_at DESC", (store_id,))
        row = cur.fetchone()
        if row is not None:
            conn.commit()
            return {"execution_id": str(row[0]), "status": row[1], "created": False, "partial": row[2] == "PARTIAL"}
        cur.execute("""INSERT INTO dbo.sync_execution (tenant_id, store_id, execution_type, sync_mode, execution_status, trigger_type,
                           total_tables, claimed_by, started_at, table_filter, skip_reason)
                       OUTPUT INSERTED.execution_id
                       VALUES (?, ?, 'PARTIAL', 'FULL', 'PENDING', 'REPORT', ?, ?, GETDATE(), ?, ?)""",
                    (tenant_id, store_id, len(tables), scheduler_repository.WORKER_ID, ",".join(tables), ("report: " + str(reason))[:500]))
        new_id = cur.fetchone()[0]
        conn.commit()
        return {"execution_id": str(new_id), "status": "PENDING", "created": True, "partial": True, "tables": tables}
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def request(tenant_id, tables=None, report=None, store_ids=None, reason=None):
    """Queue a partial sync for every active store of the tenant (or the given stores). Returns per-store results."""
    tables = list(tables or REPORT_TABLES.get(report or "", []))
    if not tables:
        raise ValueError("No tables: give tables or a known report (%s)" % ", ".join(sorted(REPORT_TABLES)))
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT CAST(store_id AS varchar(40)), store_code FROM dbo.stores WHERE tenant_id = ? AND is_active = 1", (tenant_id,))
        stores = [(r[0], r[1]) for r in cur.fetchall()]
    finally:
        conn.close()
    if store_ids:
        want = {str(s).upper() for s in store_ids}
        stores = [s for s in stores if s[0].upper() in want or str(s[1]).upper() in want]
    out = []
    for sid, code in stores:
        try:
            r = claim(tenant_id, sid, tables, reason or report or "report")
        except Exception as ex:
            r = {"execution_id": None, "status": "ERROR", "error": str(ex)[:300]}
        out.append({"store_id": sid, "store_code": code, **r})
    return out


def status(execution_ids):
    ids = [i for i in execution_ids if i]
    if not ids:
        return []
    conn = get_connection()
    try:
        cur = conn.cursor()
        q = ",".join("?" for _ in ids)
        cur.execute(f"SELECT CAST(execution_id AS varchar(40)), execution_status, completed_at FROM dbo.sync_execution "
                    f"WHERE CAST(execution_id AS varchar(40)) IN ({q})", ids)
        return [{"execution_id": r[0], "status": r[1], "completed_at": None if r[2] is None else str(r[2])} for r in cur.fetchall()]
    finally:
        conn.close()


def wait(execution_ids, timeout_s=900, poll_s=15):
    """Block until every execution finished (COMPLETED / FAILED / CANCELLED) or the timeout. Returns the final status list."""
    end = time.time() + timeout_s
    while True:
        st = status(execution_ids)
        if all(s["status"] not in ("PENDING", "RUNNING", "PAUSED") for s in st) or time.time() >= end:
            return st
        time.sleep(poll_s)
