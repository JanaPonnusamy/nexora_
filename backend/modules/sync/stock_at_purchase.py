"""PurchaseTrans.StockAtPurchase -- the store's stock in hand just before each
purchase line was entered (in sale units, the same unit as
ProductTrans.StockInHand). The third-party POS never stores it, so it is
rebuilt here and kept on sync.PurchaseTrans and on every legacy order DB's
Purchasetrans (OrderNMC / OrderSMS / OrderSuccess).

How the value is built, per store and GRN month (re-anchored every month, so
an error can never carry past one month):

    ProductTrans.OpeningStock of the GRN month   (no row: the latest earlier
                                                  month's StockInHand, else 0)
  + every movement of that product in the month that happened BEFORE the line:
      PurchaseTrans        +(stockreceived + FreeQty) * SaleUnit   (all series:
                           IV/ING purchases, TI transfer-in, PR returns < 0)
      ProductSaleInformation (TransactionValidity = 0 only)
        C/M/W/X/CR/D/R     -Quantity     sales (R = sale return, already < 0)
        SA/ER/SEA          +Quantity + Freequantity   adjustments / expiry
        TO                 -Quantity     transfer out

"Before" uses the real entry time: PurchaseTrans.TransactionTime and
ProductSaleInformation.Transactiontime (captured since 2026-11-25). Older
lines have no GRN time, so their cut is the START of the GRN day plus the
earlier lines of that day (lower ID); that day's sales are not counted.

The series mapping was checked against ProductTrans for Oct 2026: the rebuilt
month-end equals StockInHand for 97-99% of products in every store.

StockAtPurchase is deliberately NOT in sync.sync_column_mapping: the agent
MERGE only writes mapped columns, so the sync never overwrites it.

Config (env):
  STOCK_AT_PURCHASE_LOOP          0 disables the background loop (default on)
  STOCK_AT_PURCHASE_MINUTES       interval, default 15 (minimum 5)
  STOCK_AT_PURCHASE_BACKFILL_MONTHS  older months filled per store per pass,
                                  default 6
"""
from __future__ import annotations

import logging
import os
import threading
import time
from datetime import date, datetime

from config.database import get_connection

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()

_ENABLED = os.getenv("STOCK_AT_PURCHASE_LOOP", "1") != "0"


def _int_env(name, default, minimum=0):
    try:
        return max(minimum, int(os.getenv(name, str(default))))
    except ValueError:
        return default


_INTERVAL = _int_env("STOCK_AT_PURCHASE_MINUTES", 15, 5) * 60
_BACKFILL_MONTHS = _int_env("STOCK_AT_PURCHASE_BACKFILL_MONTHS", 6)

_SALE_SERIES = "'C','M','W','X','CR','D','R'"
_ADJ_SERIES = "'SA','ER','SEA'"

_COMPUTE_SQL = f"""
SET NOCOUNT ON;
DECLARE @sid uniqueidentifier = ?, @ms datetime = ?;
DECLARE @me datetime = DATEADD(month, 1, @ms);

IF OBJECT_ID('tempdb..#sap_ev') IS NOT NULL DROP TABLE #sap_ev;
IF OBJECT_ID('tempdb..#sap_res') IS NOT NULL DROP TABLE #sap_res;

CREATE TABLE #sap_ev (ProductCode int NOT NULL, k datetime NULL, src tinyint NOT NULL,
                      tie bigint NOT NULL, pt_id int NULL, qty float NOT NULL);

INSERT INTO #sap_ev (ProductCode, k, src, tie, pt_id, qty)
SELECT ProductCode, COALESCE(TransactionTime, grndate), 0, ID, ID,
       (ISNULL(stockreceived, 0) + ISNULL(FreeQty, 0)) * ISNULL(NULLIF(SaleUnit, 0), 1)
FROM sync.PurchaseTrans
WHERE store_id = @sid AND grndate >= @ms AND grndate < @me AND ProductCode IS NOT NULL;

INSERT INTO #sap_ev (ProductCode, k, src, tie, pt_id, qty)
SELECT ProductCode, COALESCE(Transactiontime, TransactionDate), 1, ID, NULL,
       CASE WHEN RTRIM(SeriesName) IN ({_SALE_SERIES}) THEN -ISNULL(Quantity, 0)
            WHEN RTRIM(SeriesName) = 'TO' THEN -ISNULL(Quantity, 0)
            ELSE ISNULL(Quantity, 0) + ISNULL(Freequantity, 0) END
FROM sync.ProductSaleInformation
WHERE store_id = @sid AND TransactionDate >= @ms AND TransactionDate < @me
  AND ISNULL(TransactionValidity, 0) = 0 AND ProductCode IS NOT NULL
  AND RTRIM(SeriesName) IN ({_SALE_SERIES}, {_ADJ_SERIES}, 'TO');

-- Running total of everything strictly before each line. At the same instant
-- purchase lines (src 0, by ID) come before sales/adjustments (src 1), so a
-- date-only GRN line never counts its own day's sales.
WITH o AS (
    SELECT pt_id, ProductCode,
           SUM(qty) OVER (PARTITION BY ProductCode ORDER BY k, src, tie
                          ROWS UNBOUNDED PRECEDING) - qty AS before_qty
    FROM #sap_ev
)
SELECT o.pt_id, ROUND(ISNULL(a.anchor, 0) + o.before_qty, 3) AS v
INTO #sap_res
FROM o
OUTER APPLY (
    SELECT TOP 1 CASE WHEN t.MonthOfStatistics = @ms THEN t.OpeningStock
                      ELSE t.StockInHand END AS anchor
    FROM sync.ProductTrans t
    WHERE t.store_id = @sid AND t.ProductCode = o.ProductCode
      AND t.MonthOfStatistics <= @ms
    ORDER BY t.MonthOfStatistics DESC
) a
WHERE o.pt_id IS NOT NULL;

UPDATE P SET StockAtPurchase = r.v
FROM sync.PurchaseTrans P
JOIN #sap_res r ON P.store_id = @sid AND P.ID = r.pt_id
WHERE P.StockAtPurchase IS NULL OR P.StockAtPurchase <> r.v;
SELECT @@ROWCOUNT;

DROP TABLE #sap_ev;
DROP TABLE #sap_res;
"""


def _month_start(d):
    return datetime(d.year, d.month, 1)


def _add_months(d, n):
    m = d.month - 1 + n
    return datetime(d.year + m // 12, m % 12 + 1, 1)


def ensure_platform_column(cur):
    """Add sync.PurchaseTrans.StockAtPurchase (+ a filtered index that makes
    "which months still have empty rows" a cheap seek). Idempotent."""
    cur.execute("SELECT COL_LENGTH('sync.PurchaseTrans', 'StockAtPurchase')")
    if cur.fetchone()[0] is None:
        cur.execute("ALTER TABLE sync.PurchaseTrans ADD StockAtPurchase float NULL")
    cur.execute(
        "SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('sync.PurchaseTrans') "
        "AND name = 'IX_PurchaseTrans_StockAtPurchase_Null'"
    )
    if cur.fetchone() is None:
        cur.execute(
            "CREATE NONCLUSTERED INDEX IX_PurchaseTrans_StockAtPurchase_Null "
            "ON sync.PurchaseTrans (store_id, grndate) WHERE StockAtPurchase IS NULL"
        )
    cur.connection.commit()


def _coverage_start(cur, store_id):
    """First month this store's sales history fully covers -- earlier months
    cannot be rebuilt and are left empty."""
    cur.execute(
        "SELECT TOP 1 TransactionDate FROM sync.ProductSaleInformation "
        "WHERE store_id = ? ORDER BY ID",
        store_id,
    )
    row = cur.fetchone()
    if not row or not row[0]:
        return None
    first = row[0]
    start = _month_start(first)
    return start if first.day == 1 else _add_months(start, 1)


def _stores(cur):
    cur.execute(
        "SELECT CONVERT(varchar(40), s.store_id), s.store_code FROM dbo.stores s "
        "WHERE EXISTS (SELECT 1 FROM sync.PurchaseTrans p WHERE p.store_id = s.store_id)"
    )
    return [(r[0], r[1]) for r in cur.fetchall()]


def _empty_months(cur, store_id, since):
    cur.execute(
        "SELECT DISTINCT DATEADD(month, DATEDIFF(month, 0, grndate), 0) "
        "FROM sync.PurchaseTrans WHERE store_id = ? AND grndate >= ? "
        "AND StockAtPurchase IS NULL",
        store_id, since,
    )
    return {r[0] for r in cur.fetchall()}


def compute_month(cur, store_id, month):
    """Rebuild one store-month; returns the number of rows changed."""
    cur.execute(_COMPUTE_SQL, store_id, month)
    while cur.description is None and cur.nextset():
        pass
    changed = int(cur.fetchone()[0] or 0)
    cur.connection.commit()
    return changed


def refresh_platform(backfill_months=None, today=None):
    """One pass over every store: the current month (and last month during the
    first 3 days, for late-arriving data) is always recomputed; older months
    with empty rows are backfilled newest first, up to ``backfill_months``
    per store (None = all)."""
    today = today or date.today()
    current = _month_start(today)
    recent = {current}
    if today.day <= 3:
        recent.add(_add_months(current, -1))
    limit = _BACKFILL_MONTHS if backfill_months is None else backfill_months

    summary = {}
    conn = get_connection()
    try:
        conn.timeout = 0
        cur = conn.cursor()
        ensure_platform_column(cur)
        for store_id, code in _stores(cur):
            cover = _coverage_start(cur, store_id)
            if cover is None:
                continue
            empty = sorted(_empty_months(cur, store_id, cover), reverse=True)
            older = [m for m in empty if m not in recent]
            if limit >= 0:
                older = older[:limit]
            months = sorted({m for m in recent if m >= cover} | set(older), reverse=True)
            changed = 0
            for month in months:
                try:
                    changed += compute_month(cur, store_id, month)
                except Exception:
                    conn.rollback()
                    logger.exception("StockAtPurchase %s %s failed", code, month.date())
            summary[code] = {"months": len(months), "changed": changed}
    finally:
        conn.close()
    return summary


def _ensure_legacy_column(cur):
    cur.execute("SELECT COL_LENGTH('dbo.Purchasetrans', 'StockAtPurchase')")
    if cur.fetchone()[0] is None:
        cur.execute("ALTER TABLE dbo.Purchasetrans ADD StockAtPurchase float NULL")
        cur.connection.commit()


def push_to_legacy(since=None):
    """Copy StockAtPurchase into each legacy order DB's Purchasetrans, matched
    by StoreName -> platform store_id and ID (same IDs on both sides). The
    legacy DBs live on the same SQL Server instance as NEXORA_PLATFORM, so it
    is one cross-database UPDATE per store. ``since`` limits it to lines with
    grndate >= since (None = every line)."""
    import pyodbc

    from modules.legacy_order import database

    platform_db = os.getenv("DB_DATABASE", "NEXORA_PLATFORM").replace("]", "")
    tenants = [None] + database.mapped_tenants()
    summary = {}
    for tenant in tenants:
        token = database.set_active_tenant(tenant)
        try:
            dbname = database._database_name()
            if dbname in summary:
                continue
            counts = {}
            with pyodbc.connect(database.central_connection_string(), timeout=30) as conn:
                conn.timeout = 0
                cur = conn.cursor()
                _ensure_legacy_column(cur)
                cur.execute("SELECT DISTINCT StoreName FROM dbo.Stores WHERE StoreName IS NOT NULL")
                for (store_name,) in cur.fetchall():
                    store_id = database.platform_store_id(store_name)
                    if not store_id:
                        continue
                    sql = (
                        "SET NOCOUNT ON; "
                        "UPDATE O SET StockAtPurchase = P.StockAtPurchase "
                        "FROM dbo.Purchasetrans O "
                        f"JOIN [{platform_db}].sync.PurchaseTrans P "
                        "  ON P.store_id = ? AND P.ID = O.ID AND P.ProductCode = O.ProductCode "
                        "WHERE O.StoreName = ? AND P.StockAtPurchase IS NOT NULL "
                        "AND (O.StockAtPurchase IS NULL OR O.StockAtPurchase <> P.StockAtPurchase)"
                    )
                    params = [store_id, store_name]
                    if since is not None:
                        sql += " AND O.grndate >= ?"
                        params.append(since)
                    sql += "; SELECT @@ROWCOUNT;"
                    try:
                        cur.execute(sql, params)
                        counts[store_name] = int(cur.fetchone()[0] or 0)
                        conn.commit()
                    except Exception:
                        conn.rollback()
                        logger.exception("StockAtPurchase push %s/%s failed", dbname, store_name)
            summary[dbname] = counts
        except Exception:
            logger.exception("StockAtPurchase push to legacy DB (tenant %s) failed", tenant)
        finally:
            database.reset_active_tenant(token)
    return summary


def run_once(backfill_months=None, full_push=False):
    with _run_lock:
        platform = refresh_platform(backfill_months)
        since = None if full_push else _add_months(_month_start(date.today()), -1)
        # Backfill passes touch older months, so they push everything.
        if any(v["months"] > 2 for v in platform.values()):
            since = None
        legacy = push_to_legacy(since)
    return {"platform": platform, "legacy": legacy}


def _loop():
    time.sleep(120)  # let the backend finish starting
    while True:
        try:
            result = run_once()
            logger.info("StockAtPurchase pass: %s", result)
        except Exception:
            logger.exception("StockAtPurchase pass failed")
        time.sleep(_INTERVAL)


def start_background_loop():
    global _started
    if not _ENABLED:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="stock-at-purchase", daemon=True).start()
    logger.info("StockAtPurchase loop started (every %ss)", _INTERVAL)
