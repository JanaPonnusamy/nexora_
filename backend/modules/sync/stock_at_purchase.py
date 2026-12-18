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

Filling (owner 2026-12-10, after the backfill was done on .73 and .32): only
NEW purchase lines are filled -- lines whose StockAtPurchase is still empty,
found through the filtered index -- and only for their products, so a pass
reads a few hundred rows instead of whole months of the store's history
(the old every-15-minutes month rebuild read ~330 MB per pass on the .73 SQL
Express and pushed the Procurement grid's pages out of its 1.4 GB cache).
A PurchaseTrans sync chunk with new rows wakes the filler (notify_purchase),
and a cheap check every STOCK_AT_PURCHASE_MINUTES covers rows merged by
another HO process. Month rebuilds (run_once) are for the backfill script.

Config (env):
  STOCK_AT_PURCHASE_LOOP          0 disables the background filler (default on)
  STOCK_AT_PURCHASE_MINUTES       fallback check interval, default 15 (minimum 5)
  STOCK_AT_PURCHASE_BACKFILL_MONTHS  older months per store per run_once pass,
                                  default 6 (backfill script only)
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


# New lines only: the products of the store-month that still have empty
# StockAtPurchase lines (filtered index), and every movement of just those
# products in the month, read through the (tenant_id, store_id, ProductCode)
# indexes. Returns the IDs and values written.
_FILL_SQL = f"""
SET NOCOUNT ON;
DECLARE @sid uniqueidentifier = ?, @tid uniqueidentifier = ?, @ms datetime = ?;
DECLARE @me datetime = DATEADD(month, 1, @ms);

IF OBJECT_ID('tempdb..#sap_todo') IS NOT NULL DROP TABLE #sap_todo;
IF OBJECT_ID('tempdb..#sap_ev') IS NOT NULL DROP TABLE #sap_ev;
IF OBJECT_ID('tempdb..#sap_res') IS NOT NULL DROP TABLE #sap_res;

SELECT DISTINCT ProductCode INTO #sap_todo
FROM sync.PurchaseTrans
WHERE store_id = @sid AND grndate >= @ms AND grndate < @me
  AND StockAtPurchase IS NULL AND ProductCode IS NOT NULL;

CREATE TABLE #sap_ev (ProductCode int NOT NULL, k datetime NULL, src tinyint NOT NULL,
                      tie bigint NOT NULL, pt_id int NULL, qty float NOT NULL);

INSERT INTO #sap_ev (ProductCode, k, src, tie, pt_id, qty)
SELECT p.ProductCode, COALESCE(p.TransactionTime, p.grndate), 0, p.ID, p.ID,
       (ISNULL(p.stockreceived, 0) + ISNULL(p.FreeQty, 0)) * ISNULL(NULLIF(p.SaleUnit, 0), 1)
FROM #sap_todo d
JOIN sync.PurchaseTrans p ON p.tenant_id = @tid AND p.store_id = @sid AND p.ProductCode = d.ProductCode
WHERE p.grndate >= @ms AND p.grndate < @me;

INSERT INTO #sap_ev (ProductCode, k, src, tie, pt_id, qty)
SELECT s.ProductCode, COALESCE(s.Transactiontime, s.TransactionDate), 1, s.ID, NULL,
       CASE WHEN RTRIM(s.SeriesName) IN ({_SALE_SERIES}) THEN -ISNULL(s.Quantity, 0)
            WHEN RTRIM(s.SeriesName) = 'TO' THEN -ISNULL(s.Quantity, 0)
            ELSE ISNULL(s.Quantity, 0) + ISNULL(s.Freequantity, 0) END
FROM #sap_todo d
JOIN sync.ProductSaleInformation s ON s.tenant_id = @tid AND s.store_id = @sid AND s.ProductCode = d.ProductCode
WHERE s.TransactionDate >= @ms AND s.TransactionDate < @me
  AND ISNULL(s.TransactionValidity, 0) = 0
  AND RTRIM(s.SeriesName) IN ({_SALE_SERIES}, {_ADJ_SERIES}, 'TO');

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

DECLARE @done TABLE (ID int NOT NULL, v float NULL);
UPDATE P SET StockAtPurchase = r.v
OUTPUT INSERTED.ID, INSERTED.StockAtPurchase INTO @done
FROM sync.PurchaseTrans P
JOIN #sap_res r ON P.store_id = @sid AND P.ID = r.pt_id
WHERE P.StockAtPurchase IS NULL OR P.StockAtPurchase <> r.v;
SELECT ID, v FROM @done;

DROP TABLE #sap_todo;
DROP TABLE #sap_ev;
DROP TABLE #sap_res;
"""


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


def _open_months(cur):
    """(store_id, store_code, tenant_id, month) with empty StockAtPurchase
    lines -- read off the filtered index, nearly free when nothing is new."""
    cur.execute(
        "SELECT CONVERT(varchar(40), p.store_id), s.store_code, CONVERT(varchar(40), s.tenant_id), "
        "DATEADD(month, DATEDIFF(month, 0, p.grndate), 0) "
        "FROM sync.PurchaseTrans p JOIN dbo.stores s ON s.store_id = p.store_id "
        "WHERE p.StockAtPurchase IS NULL AND p.grndate IS NOT NULL "
        "GROUP BY p.store_id, s.store_code, s.tenant_id, DATEADD(month, DATEDIFF(month, 0, p.grndate), 0)"
    )
    return [(r[0], r[1], r[2], r[3]) for r in cur.fetchall()]


def fill_new(store_ids=None):
    """Fill StockAtPurchase for new (empty) purchase lines, product-scoped,
    then copy just those lines to the legacy order DBs. ``store_ids`` (lower
    case) limits it to stores whose PurchaseTrans just synced."""
    filled = {}
    conn = get_connection()
    try:
        conn.timeout = 0
        cur = conn.cursor()
        ensure_platform_column(cur)
        covers = {}
        for store_id, code, tenant_id, month in _open_months(cur):
            if store_ids is not None and store_id.lower() not in store_ids:
                continue
            if store_id not in covers:
                covers[store_id] = _coverage_start(cur, store_id)
            # Months the sales history does not cover cannot be rebuilt.
            if covers[store_id] is None or month < covers[store_id] or not tenant_id:
                continue
            try:
                cur.execute(_FILL_SQL, store_id, tenant_id, month)
                while cur.description is None and cur.nextset():
                    pass
                rows = cur.fetchall()
                conn.commit()
            except Exception:
                conn.rollback()
                logger.exception("StockAtPurchase fill %s %s failed", code, month.date())
                continue
            if rows:
                filled.setdefault(code, {}).update({int(i): v for i, v in rows})
    finally:
        conn.close()
    if filled:
        push_lines_to_legacy(filled)
    result = {code: len(ids) for code, ids in filled.items()}
    legacy = fill_legacy_gaps()
    if legacy:
        result["legacy"] = legacy
    return result


def fill_legacy_gaps(months_back=1):
    """The legacy Purchasetrans gets its lines later than sync.PurchaseTrans
    (Order Process copy), so its empty lines of this and last month are
    copied from the platform -- read through a filtered index on the empty
    lines only."""
    import pyodbc

    from modules.legacy_order import database

    platform_db = os.getenv("DB_DATABASE", "NEXORA_PLATFORM").replace("]", "")
    since = _add_months(_month_start(date.today()), -months_back)
    summary, done = {}, set()
    for tenant in [None] + database.mapped_tenants():
        token = database.set_active_tenant(tenant)
        try:
            dbname = database._database_name()
            if dbname in done:
                continue
            done.add(dbname)
            with pyodbc.connect(database.central_connection_string(), timeout=30) as conn:
                conn.timeout = 0
                cur = conn.cursor()
                _ensure_legacy_column(cur)
                cur.execute(
                    "SELECT DISTINCT StoreName FROM dbo.Purchasetrans "
                    "WHERE StockAtPurchase IS NULL AND grndate >= ?", since)
                for (store_name,) in cur.fetchall():
                    store_id = database.platform_store_id(store_name)
                    if not store_id:
                        continue
                    cur.execute(
                        "SET NOCOUNT ON; "
                        "UPDATE O SET StockAtPurchase = P.StockAtPurchase "
                        "FROM dbo.Purchasetrans O "
                        f"JOIN [{platform_db}].sync.PurchaseTrans P "
                        "  ON P.store_id = ? AND P.ID = O.ID AND P.ProductCode = O.ProductCode "
                        "WHERE O.StoreName = ? AND O.StockAtPurchase IS NULL AND O.grndate >= ? "
                        "AND P.StockAtPurchase IS NOT NULL; SELECT @@ROWCOUNT;",
                        store_id, store_name, since)
                    n = int(cur.fetchone()[0] or 0)
                    conn.commit()
                    if n:
                        summary[store_name] = n
        except Exception:
            logger.exception("StockAtPurchase legacy gap fill (tenant %s) failed", tenant)
        finally:
            database.reset_active_tenant(token)
    return summary


def push_lines_to_legacy(filled):
    """Write {store_code: {ID: value}} into each legacy order DB's Purchasetrans
    (same IDs, clustered on ID) in batches -- no cross-database scan."""
    import pyodbc

    from modules.legacy_order import database

    done = set()
    for tenant in [None] + database.mapped_tenants():
        token = database.set_active_tenant(tenant)
        try:
            dbname = database._database_name()
            if dbname in done:
                continue
            done.add(dbname)
            with pyodbc.connect(database.central_connection_string(), timeout=30) as conn:
                cur = conn.cursor()
                _ensure_legacy_column(cur)
                cur.execute("SELECT DISTINCT StoreName FROM dbo.Stores WHERE StoreName IS NOT NULL")
                stores = {r[0] for r in cur.fetchall()}
                for code, values in filled.items():
                    if code not in stores:
                        continue
                    items = list(values.items())
                    for a in range(0, len(items), 500):
                        part = items[a:a + 500]
                        cur.execute(
                            "UPDATE O SET StockAtPurchase = v.val FROM dbo.Purchasetrans O "
                            "JOIN (VALUES " + ",".join("(?, ?)" for _ in part) + ") v(id, val) "
                            "ON O.ID = v.id WHERE O.StoreName = ?",
                            [x for pair in part for x in pair] + [code],
                        )
                    conn.commit()
        except Exception:
            logger.exception("StockAtPurchase line push (tenant %s) failed", tenant)
        finally:
            database.reset_active_tenant(token)


def _ensure_legacy_column(cur):
    cur.execute("SELECT COL_LENGTH('dbo.Purchasetrans', 'StockAtPurchase')")
    if cur.fetchone()[0] is None:
        cur.execute("ALTER TABLE dbo.Purchasetrans ADD StockAtPurchase float NULL")
        cur.connection.commit()
    # Empty lines only (fill_legacy_gaps), so finding them is a seek.
    cur.execute(
        "SELECT 1 FROM sys.indexes WHERE object_id = OBJECT_ID('dbo.Purchasetrans') "
        "AND name = 'IX_Purchasetrans_StockAtPurchase_Null'"
    )
    if cur.fetchone() is None:
        cur.execute(
            "CREATE NONCLUSTERED INDEX IX_Purchasetrans_StockAtPurchase_Null "
            "ON dbo.Purchasetrans (grndate, StoreName) INCLUDE (ProductCode) WHERE StockAtPurchase IS NULL"
        )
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


_wake = threading.Event()
_dirty_lock = threading.Lock()
_dirty_stores = set()
_DEBOUNCE_SECONDS = 60   # a sync sends PurchaseTrans in several chunks


def notify_purchase(store_id):
    """A PurchaseTrans sync chunk merged new rows for this store: fill its new
    lines shortly (after the rest of the sync's chunks land)."""
    if not _ENABLED or not store_id:
        return
    with _dirty_lock:
        _dirty_stores.add(str(store_id).lower())
    _wake.set()


def _loop():
    time.sleep(120)  # let the backend finish starting
    while True:
        woken = _wake.wait(_INTERVAL)
        if woken:
            time.sleep(_DEBOUNCE_SECONDS)
        _wake.clear()
        with _dirty_lock:
            stores = set(_dirty_stores) if woken else None
            _dirty_stores.clear()
        try:
            with _run_lock:
                result = fill_new(stores)
            if result:
                logger.info("StockAtPurchase filled: %s", result)
        except Exception:
            logger.exception("StockAtPurchase fill failed")


def start_background_loop():
    global _started
    if not _ENABLED:
        return
    with _start_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="stock-at-purchase", daemon=True).start()
    logger.info("StockAtPurchase filler started (on PurchaseTrans sync, else every %ss)", _INTERVAL)
