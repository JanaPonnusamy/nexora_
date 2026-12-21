"""Python port of the legacy Order Process (Form1.ProcessOrder).

Flow, unchanged from VB:

    1. FetchSourceData        -- run the 90-day min/max order query
    2. InsertDataIntoDestination
         a. copy the store's current OrderManagement rows to OrderManagementBackup
         b. delete the store's OrderManagement rows
         c. bulk-insert the freshly computed rows
         d. neutralise the 'Additional Row' entries (qty 0, Status 2)
    3. UpdateOrderHeaderDetails -- stamp an OrderHeaderDetails audit row

The order query itself lives in sql/order_local.sql and sql/order_remote.sql,
lifted verbatim from Form1.vb. Two modes, matching the VB radio buttons:

    local  -- run against OrderNMC's own synced copy, filtered by @storename
    remote -- run straight against the branch DB (no StoreName column there)

Note the legacy app does NOT use sp_GenerateBranchOrder; that SP is a simpler,
stale variant. The inline query is the real rule engine and is the one ported.
"""
import datetime
import logging
import os
import re
import threading
import time

import pyodbc

from modules.legacy_order import database
from modules.legacy_order import device_sync
from modules.legacy_order import repository
from modules.legacy_order import sync_engine
from modules.procurement.product_identity import collapse_generated_payload

logger = logging.getLogger(__name__)

_SQL_DIR = os.path.join(os.path.dirname(__file__), "sql")

# NMW is the Nathan-tenant source; a multi-tenant HO (.32: Success + SMS) has
# its own per-tenant warehouse (e.g. SHP for SMS) living in a DIFFERENT central
# database (OrderSMS, not OrderNMC -- see database.LEGACY_DB_DATABASE_BY_TENANT),
# so a single global source name can only ever be right for one tenant at a
# time. LEGACY_WAREHOUSE_STOCK_SOURCE_BY_TENANT overrides it per tenant_id,
# same "tenant_id=value;tenant_id=value" syntax as LEGACY_DB_DATABASE_BY_TENANT;
# a tenant with no entry falls back to LEGACY_WAREHOUSE_STOCK_SOURCE/NMW.
_WAREHOUSE_STOCK_SOURCE = os.getenv("LEGACY_WAREHOUSE_STOCK_SOURCE", "NMW")


def _warehouse_stock_source_map():
    raw = os.getenv("LEGACY_WAREHOUSE_STOCK_SOURCE_BY_TENANT", "")
    mapping = {}
    for part in raw.split(";"):
        part = part.strip()
        if not part or "=" not in part:
            continue
        tenant_id, source = part.split("=", 1)
        tenant_id, source = tenant_id.strip().upper(), source.strip()
        if tenant_id and source:
            mapping[tenant_id] = source
    return mapping


def _warehouse_stock_source_for(store):
    tenant_id = (store.get("tenant_id") or "").upper()
    return _warehouse_stock_source_map().get(tenant_id) or _WAREHOUSE_STOCK_SOURCE

# OrderId is a per-SECOND timestamp stamped by the order query, but
# OrderHeaderDetails' primary key is OrderId alone (not StoreName+OrderId).
# Two stores whose query ran in the same second (e.g. the evening order and a
# manual queue overlapping) collided with a PK violation. Serialize the
# write+stamp step across all stores and bump a clashing OrderId to the next
# free second.
_ORDER_WRITE_LOCK = threading.Lock()

_DEADLOCK_SQLSTATE = "40001"
_DEADLOCK_RETRIES = 3
_DEADLOCK_BACKOFF_SECONDS = 2

# A momentary WAN/VPN blip to a remote branch SQL Server surfaces while pyodbc
# is still *opening* the connection: an 08S01 communication link failure or an
# HYT00/HYT01 connect timeout (classically "TCP Provider ... (10060)" raised on
# SQLSetConnectAttr(SQL_ATTR_AUTOCOMMIT)). update_order_header_details always
# reaches back out to the branch after the long sync, so a single dropped packet
# there used to hard-fail the whole one-click run even though the OrderManagement
# rewrite had already committed. Retry the connect itself a few times with
# backoff before giving up.
_TRANSIENT_CONN_SQLSTATES = {"08S01", "08001", "08003", "HYT00", "HYT01"}
_CONNECT_RETRIES = 3
_CONNECT_BACKOFF_SECONDS = 2


def _connect(conn_str, timeout=30):
    """pyodbc.connect with retry on transient connection failures."""
    for attempt in range(1, _CONNECT_RETRIES + 1):
        try:
            return pyodbc.connect(conn_str, timeout=timeout)
        except pyodbc.Error as exc:
            sqlstate = exc.args[0] if exc.args else None
            if sqlstate in _TRANSIENT_CONN_SQLSTATES and attempt < _CONNECT_RETRIES:
                time.sleep(_CONNECT_BACKOFF_SECONDS * attempt)
                continue
            raise

# start_order_process (service.py) fires one thread per store, and every
# store's InsertDataIntoDestination hits the SAME shared OrderManagement
# table. Without an index, the backup INSERT...SELECT and the DELETE below
# scan the whole table (not just this store's rows), so two stores' scans
# overlap and SQL Server picks one as a deadlock victim (1205). Indexing
# StoreName narrows the scans to seeks, but serializing this block in-process
# removes the race entirely rather than just shrinking it.
_write_lock = threading.Lock()

# OrderManagement column mappings from InsertDataIntoDestination's SqlBulkCopy.
# (source column in the query result -> OrderManagement column). OrderQty is
# deliberately mapped twice: OrgOrderQty preserves the computed quantity so a
# later manual edit to OrderQty can still be compared against the original.
COLUMN_MAP = [
    ("productcode", "ProductCode"),
    ("productname", "ProductName"),
    ("TotalStock", "TotalStock"),
    ("SaleUnit", "SaleUnit"),
    ("slsqty", "SLSQty"),
    ("PurchasePrice", "PurchasePrice"),
    ("MRP", "MRP"),
    ("UnitDescription", "UnitDescription"),
    ("SubLocation", "SubLocation"),
    ("producttype", "ProductType"),
    ("LastReceivedDate", "LastReceivedDate"),
    ("LastSaleDate", "LastSaleDate"),
    ("MaxSaleQty", "MaxSaleQty"),
    ("Transactiondate", "Transactiondate"),
    ("WantedDate", "WantedDate"),
    ("storename", "StoreName"),
    ("StoreCode", "StoreCode"),
    ("OrderId", "OrderId"),
    ("MinQty", "MinQty"),
    ("MaxQty", "MaxQty"),
    ("WantedType", "WantedType"),
    ("OrderQty", "OrderQty"),
    ("OrderQty", "OrgOrderQty"),
    ("productTypeName", "ProductTypeName"),
    ("Frequence", "Frequence"),
    ("Status", "Status"),
]

_PARAM_RE = re.compile(r"@(\w+)")


def _bind(sql, params):
    """Rewrite @named params to pyodbc's positional ? and order the values.

    Lets the ported SQL stay byte-for-byte identical to the VB literal.
    """
    values = []

    def sub(match):
        name = match.group(1)
        key = next((k for k in params if k.lower() == name.lower()), None)
        if key is None:
            raise KeyError(f"Unbound parameter @{name}")
        values.append(params[key])
        return "?"

    return _PARAM_RE.sub(sub, sql), values


def _load_sql(name):
    with open(os.path.join(_SQL_DIR, f"{name}.sql"), encoding="utf-8") as fh:
        return fh.read()


def fetch_source_data(conn_str, odata, store_name, store_code, min_days, max_days,
                      mode, recency_days=10, sql_name=None):
    """Port of FetchSourceData. Returns (columns, rows).

    ``sql_name`` overrides the file (used for ``order_warehouse`` -- see
    run_order_process); otherwise it's the retail local/remote query, unchanged.
    ``recencydays`` is only referenced by order_warehouse.sql; binding it for the
    retail queries is harmless because _bind only substitutes params that appear
    in the SQL text.
    """
    if sql_name is None:
        sql_name = "order_remote" if mode == "remote" else "order_local"
    sql = _load_sql(sql_name)
    sql, values = _bind(sql, {
        "minday": min_days,
        "maxday": max_days,
        "storename": store_name,
        "storecode": store_code,
        "ODATA": odata,
        "status": 0,
        "recencydays": recency_days,
    })

    with _connect(conn_str, timeout=30) as conn:
        conn.timeout = 0
        cur = conn.cursor()
        cur.execute(sql, values)
        columns = [d[0] for d in cur.description]
        return columns, cur.fetchall()


def insert_data_into_destination(columns, rows, store_name):
    """Port of InsertDataIntoDestination: backup -> delete -> insert -> flag."""
    index = {c.lower(): i for i, c in enumerate(columns)}
    missing = [src for src, _ in COLUMN_MAP if src.lower() not in index]
    if missing:
        raise ValueError(f"Order query result is missing columns: {missing}")

    dest_cols = [dest for _, dest in COLUMN_MAP]
    picks = [index[src.lower()] for src, _ in COLUMN_MAP]
    # Qtycheck has no source column (the order query never selects it) and the
    # legacy table has no DEFAULT on it, so a bare INSERT left it NULL. Every
    # count/filter downstream tests "QtyCheck = 0" for an unreviewed line, and
    # NULL = 0 is NULL (not TRUE) in SQL Server, so fresh rows silently never
    # matched -- Order Process looked like it skipped straight to Supplier
    # Assignment. Stamp it explicitly so every new row starts unreviewed.
    dest_cols = dest_cols + ["Qtycheck"]
    payload = [tuple(r[i] for i in picks) + (0,) for r in rows]
    # The order query can emit the same store product twice (a demand line and
    # an "Additional Row"). One OrderManagement line per product code; the
    # demand line wins over a zero additional copy. Quantity is not summed.
    payload = collapse_generated_payload(
        payload,
        dest_cols.index("ProductCode"),
        dest_cols.index("OrderQty"),
        dest_cols.index("WantedType"),
    )
    order_id_pos = dest_cols.index("OrderId")
    new_order_ids = {row[order_id_pos] for row in payload}
    # Skip-rule columns/table must exist BEFORE the transaction below: their
    # DDL runs on its own connection and would block on this run's locks.
    repository._ensure_skip_schema()
    repository._ensure_offer_schema()

    # Multiple stores' one-click runs can land in this transaction at the same
    # time; all writes are scoped to StoreName so a deadlocked attempt is safe
    # to redo from scratch rather than needing the whole job to fail. The
    # in-process lock below removes the concurrent-writer race for this app;
    # the retry loop stays as a safety net for anything still writing to
    # OrderManagement outside this process (e.g. the legacy desktop app).
    with _write_lock:
        for attempt in range(1, _DEADLOCK_RETRIES + 1):
            with _connect(database.central_connection_string(), timeout=30) as conn:
                conn.timeout = 0
                cur = conn.cursor()
                try:
                    # Short-lived concurrency guard, INSIDE this same
                    # transaction, immediately before the destructive writes
                    # below: takes the per-store sp_getapplock (@LockOwner =
                    # 'Transaction') so a second, concurrent Process run (or
                    # a concurrent restore_backup_order call) for this exact
                    # store blocks until this transaction commits or rolls
                    # back. This is ONLY the requirement-9 concurrency lock
                    # that prevents two simultaneous processing runs -- there
                    # is no durable "pending-export business lock" anymore
                    # (that table/unlock-admin-action mechanism was removed;
                    # pending Status = 0 lines are now a request-time WARNING
                    # the caller already confirmed past in service.
                    # start_order_process, not something re-checked again
                    # here at write time).
                    repository._with_store_applock(cur, store_name)

                    # Audit signal (not a separate backup mechanism -- the
                    # unconditional INSERT INTO OrderManagementBackup below
                    # already covers every row/status unconditionally): if
                    # more than one row on the order about to be overwritten
                    # is both reviewed and already assigned to a supplier,
                    # record that explicitly before it's gone.
                    repository.record_protected_backup_snapshot(
                        cur, store_name, repository._latest_order_id(cur, store_name),
                    )

                    # A re-run that lands on the same per-second OrderID as a
                    # run that already completed (retry after a client-side
                    # timeout, a double-submitted job, ...) would otherwise
                    # violate PK_OrderManagementBackup here: the prior run's
                    # backup copy for that (StoreName, OrderId) is already
                    # committed. It is a byte-for-byte duplicate of what we are
                    # about to insert, so clearing it first makes the backup
                    # step idempotent instead of aborting the whole order run.
                    #
                    # Two separate collisions are possible, so both are
                    # cleared: (1) the backup slot for OrderManagement's
                    # *current* OrderId (a prior run that got this far before),
                    # and (2) the backup slot for the *new* OrderId this run is
                    # about to produce (a prior attempt whose backup insert
                    # committed but then died before clearing OrderManagement,
                    # leaving a stale row under the id we're about to reuse).
                    cur.execute(
                        "DELETE b FROM OrderManagementBackup b "
                        "INNER JOIN OrderManagement om "
                        "ON om.StoreName = b.StoreName AND om.OrderId = b.OrderId "
                        "AND om.ProductCode = b.ProductCode "
                        "WHERE om.StoreName = ?",
                        store_name,
                    )
                    for new_order_id in new_order_ids:
                        cur.execute(
                            "DELETE FROM OrderManagementBackup "
                            "WHERE StoreName = ? AND OrderId = ?",
                            store_name,
                            new_order_id,
                        )
                    cur.execute(
                        "INSERT INTO OrderManagementBackup "
                        "SELECT * FROM OrderManagement WHERE StoreName = ?",
                        store_name,
                    )
                    cur.execute("DELETE FROM OrderManagement WHERE StoreName = ?", store_name)

                    if payload:
                        col_list = ", ".join(f"[{c}]" for c in dest_cols)
                        placeholders = ", ".join("?" for _ in dest_cols)
                        cur.fast_executemany = True
                        cur.executemany(
                            f"INSERT INTO OrderManagement ({col_list}) VALUES ({placeholders})",
                            payload,
                        )
                        cur.fast_executemany = False

                    cur.execute(
                        "UPDATE OrderManagement SET OrderQty = 0, OrgOrderQty = 0, Status = 2, "
                        "Remarks = 'Additional' "
                        "WHERE StoreName = ? AND WantedType = 'Additional Row'",
                        store_name,
                    )

                    # IsOffer: set once per product here, in a single
                    # set-based UPDATE, instead of recomputed live per grid
                    # row on every screen load (see migration 0007 for the
                    # full story -- that per-row EXISTS against PurchaseTrans
                    # measured at 77s for a 1385-row/278K-PurchaseTrans-row
                    # store, well over the desktop client's 45s timeout).
                    # This UPDATE still scans PurchaseTrans, but once per
                    # order-generation run for the store, not once per grid
                    # load -- the cost moves from "every time someone opens
                    # the screen" to "once when the order is generated".
                    if payload:
                        cur.execute(
                            "UPDATE om SET om.IsOffer = 1 "
                            "FROM OrderManagement om "
                            "WHERE om.StoreName = ? "
                            "AND EXISTS (SELECT 1 FROM PurchaseTrans pt WITH (NOLOCK) "
                            "  WHERE pt.ProductCode = CAST(om.ProductCode AS INT) "
                            "  AND pt.StoreName = om.StoreName "
                            "  AND pt.InvoiceSeries <> 'TI' AND pt.FreeQty > 0)",
                            store_name,
                        )
                        # The last offer (scheme) on each new line, so the
                        # order screens read it off OrderManagement instead
                        # of PurchaseTrans (owner 2026-12-10); the pages are
                        # hot from the IsOffer pass just above.
                        repository.fill_offer_columns(cur, store_name)
                    # Skip rules: 'Until Next Sales/Demand' skips carry into
                    # this new order until the product sells again.
                    if payload:
                        repository.apply_carried_skips(cur, store_name)
                    conn.commit()
                    # Customer Enquiry lines not ordered on the previous order
                    # are carried into this one until received (own
                    # connections, after the commit; never fails the run).
                    from modules.customer_enquiry import order_link as enquiry_order_link
                    enquiry_order_link.after_order_generated(store_name)
                    # Lines a sister store holds unsold become transfer
                    # requests (background; never fails the run).
                    from modules.legacy_order import sister_stock_guard
                    sister_stock_guard.after_order_generated(store_name)
                    return len(payload)
                except pyodbc.Error as exc:
                    conn.rollback()
                    sqlstate = exc.args[0] if exc.args else None
                    if sqlstate == _DEADLOCK_SQLSTATE and attempt < _DEADLOCK_RETRIES:
                        time.sleep(_DEADLOCK_BACKOFF_SECONDS * attempt)
                        continue
                    raise


def update_order_header_details(source_cs, store_name, min_days, max_days,
                                from_central=False, trigger="manual"):
    """Port of UpdateOrderHeaderDetails.

    Last sale bill and last GRN are the watermarks that later tell the GRN
    reconciliation where this order stopped.

    For LAN stores they come from the BRANCH database (``from_central`` False),
    even when the order query itself ran in local mode -- unchanged behaviour.

    For an agent-synced store (e.g. NMV, ``from_central`` True) HO has no direct
    branch SQL connection: the store's ProductSaleInformation / PurchaseTrans
    rows are already in the central OrderNMC copy, stamped with StoreName by the
    NMV Integration uplink. The two watermark reads therefore run against that
    central copy instead, scoped by ``StoreName`` so no other store's rows can
    leak in. The selected columns, ``'C%'`` / ``'IV'`` filters and ordering are
    otherwise identical to the branch reads.
    """
    last_sale_bill_no = ""
    last_bill_datetime = None
    last_grn = ""

    if from_central:
        # Already-synced NMV copy -- same columns/filters, StoreName-scoped.
        with _connect(database.central_connection_string(), timeout=30) as src:
            cur = src.cursor()
            row = cur.execute(
                "SELECT TOP 1 Transactiondate, BNumber FROM ProductSaleInformation "
                "WHERE StoreName = ? AND BNumber LIKE 'C%' "
                "ORDER BY Transactiondate DESC, BNumber DESC",
                store_name,
            ).fetchone()
            if row:
                last_sale_bill_no = str(row.BNumber or "")
                last_bill_datetime = row.Transactiondate

            row = cur.execute(
                "SELECT TOP 1 Grnnumber FROM Purchasetrans "
                "WHERE StoreName = ? AND InvoiceSeries = 'IV' ORDER BY Grndate DESC",
                store_name,
            ).fetchone()
            if row:
                last_grn = str(row.Grnnumber or "")
    else:
        with _connect(source_cs, timeout=30) as src:
            cur = src.cursor()
            row = cur.execute(
                "SELECT TOP 1 Transactiondate, BNumber FROM ProductSaleInformation "
                "WHERE BNumber LIKE 'C%' ORDER BY Transactiondate DESC, BNumber DESC"
            ).fetchone()
            if row:
                last_sale_bill_no = str(row.BNumber or "")
                last_bill_datetime = row.Transactiondate

            row = cur.execute(
                "SELECT TOP 1 Grnnumber FROM Purchasetrans WHERE InvoiceSeries = 'IV' "
                "ORDER BY Grndate DESC"
            ).fetchone()
            if row:
                last_grn = str(row.Grnnumber or "")

    with _connect(database.central_connection_string(), timeout=30) as conn:
        cur = conn.cursor()
        row = cur.execute(
            "SELECT TOP 1 WantedDate, OrderId, StoreName FROM OrderManagement "
            "WHERE StoreName = ? ORDER BY OrderId DESC",
            store_name,
        ).fetchone()
        # No rows, or a null WantedDate, means there is nothing to stamp: the VB
        # returned silently here rather than writing a header.
        if not row or row.WantedDate is None:
            return None

        wanted_date = row.WantedDate
        if not (datetime.datetime(1753, 1, 1) <= wanted_date <= datetime.datetime(9999, 12, 31)):
            return None

        or_store_name = row.StoreName
        order_id = int(row.OrderId)

        count = cur.execute(
            "SELECT COUNT(*) FROM OrderHeaderDetails "
            "WHERE StoreName = ? AND CONVERT(date, OrderDateTime) = ?",
            or_store_name,
            datetime.date.today(),
        ).fetchone()[0]
        order_no = count + 1 if count > 0 else 1

        # RunType: owner-requested audit column (2026-11-24) -- "Manual" for an
        # operator-clicked run (trigger == "manual"), "Scheduled" for anything
        # automated (evening_order.run_stores passes trigger="evening"; any
        # future scheduled trigger value also maps to "Scheduled" via the
        # else branch, so a new automated trigger name never silently reads
        # as Manual).
        # Owner 2026-12-21: the evening order is kept like a manual order --
        # written "Manual" too (see evening_order's module docstring).
        run_type = "Manual" if trigger in ("manual", "evening") else "Scheduled"
        cur.execute(
            "INSERT INTO OrderHeaderDetails (StoreName, OrderId, OrderNo, OrderDateTime, "
            "LastSaleBillNo, LastBillDateTime, LastGRN, MinDays, MaxDays, RunType) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            or_store_name, order_id, order_no, wanted_date,
            last_sale_bill_no, last_bill_datetime, last_grn, min_days, max_days, run_type,
        )
        conn.commit()

    return {"order_id": order_id, "order_no": order_no, "last_grn": last_grn,
            "last_sale_bill_no": last_sale_bill_no}


# Products+Batches is the minimum the stock figure itself needs (Batches is
# summed into TotalStock, Products supplies name/SubLocation -- see
# repository._MASTER_STOCK_SQL_CENTRAL). PurchaseTrans only feeds
# ProductDiscPercent via an optional LEFT JOIN there, so it is deliberately
# left out of the blocking wait below (owner ruling 2026-11-16: don't wait
# for the rest of the sync plan, only for the stock figure itself).
_WAREHOUSE_STOCK_SYNC_PLAN = [
    (src, dest) for src, dest in sync_engine.TABLE_PLAN
    if src in ("Products", "Batches")
]

# Every retail store sharing one agent-synced warehouse calls this before its
# own order-process run -- without a floor, 3 stores ordering minutes apart
# (SMA/SMF/SMG against SHP) would each force their own full device sync of
# the SAME source back-to-back. A fresh-enough last sync is reused instead;
# env-overridable per deployment, not per tenant (same source, same floor,
# whichever tenant it is).
_WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS = int(
    os.getenv("LEGACY_WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS", "900")
)

# Now that the device sync runs on a background thread (doesn't block the
# caller -- see _sync_agent_source_stock), several stores can hit this within
# the same second before any thread finishes and updates last_sync_time. This
# in-process set is the guard against firing one redundant background sync
# per store for the same source in that window.
_WAREHOUSE_STOCK_SYNC_IN_PROGRESS = set()
_WAREHOUSE_STOCK_SYNC_IN_PROGRESS_LOCK = threading.Lock()

# One shared pull per source per cycle, fanned out to every subscribing
# store's SupplierStock -- SMA/SMF/SMG all read the SAME SHP rows, so there is
# no reason for each to independently re-read central_branch_stock() and
# re-run replace_supplier_stock()'s match/insert work. Keyed by source store
# name; value is (rows, computed_at). Reused by refresh_warehouse_stock()
# while still within _WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS of the last
# compute, same floor as the device-sync skip above so neither one leads to
# a staler read than the other.
_WAREHOUSE_STOCK_ROWS_CACHE = {}
_WAREHOUSE_STOCK_ROWS_CACHE_LOCK = threading.Lock()


def _cached_central_branch_stock(source_store_name):
    """central_branch_stock(), but computed at most once per
    _WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS across ALL stores sharing this
    source -- the read itself (not just the device trigger) is shared."""
    now = time.time()
    with _WAREHOUSE_STOCK_ROWS_CACHE_LOCK:
        cached = _WAREHOUSE_STOCK_ROWS_CACHE.get(source_store_name)
        if cached and now - cached[1] < _WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS:
            return cached[0]
    rows = repository.central_branch_stock(source_store_name)
    with _WAREHOUSE_STOCK_ROWS_CACHE_LOCK:
        _WAREHOUSE_STOCK_ROWS_CACHE[source_store_name] = (rows, now)
    return rows


def _sync_agent_source_stock_blocking(store_name, store_id, on_progress=None):
    """The actual device-trigger-and-pull, run on a background thread by
    _sync_agent_source_stock so a slow/offline source device never blocks the
    retail store's own order generation (see that function's docstring)."""
    def report(msg):
        if on_progress:
            on_progress(msg)
    try:
        device_sync.trigger_and_wait(store_id, store_name, on_progress=report)
        dest_cs = database.central_connection_string()
        platform_cs = database.platform_connection_string()
        for src, dest in _WAREHOUSE_STOCK_SYNC_PLAN:
            rows, batch_errors = sync_engine.sync_table(
                platform_cs, dest_cs, src, dest, store_name, store_id=store_id,
            )
            if batch_errors:
                report(f"{store_name}: {src} sync had errors ({'; '.join(batch_errors)}).")
        report(f"{store_name}'s device sync completed; stock is current.")
    except (device_sync.DeviceSyncTimeout, device_sync.DeviceSyncFailed) as exc:
        report(f"{store_name}'s device sync did not complete ({exc}); reading last-known stock instead.")
    except Exception:
        logger.exception("live stock sync failed for agent-synced source %s", store_name)
        report(f"Live sync for {store_name} failed; reading last-known stock instead.")
    finally:
        with _WAREHOUSE_STOCK_SYNC_IN_PROGRESS_LOCK:
            _WAREHOUSE_STOCK_SYNC_IN_PROGRESS.discard(store_name)


def _sync_agent_source_stock(source_store, on_progress=None):
    """Kick off a live device sync of just the stock-relevant tables
    (Products/Batches -- see _WAREHOUSE_STOCK_SYNC_PLAN) for an AGENT-connection-type warehouse
    source (e.g. SHP under the SMS tenant, or any future agent-synced
    warehouse -- never hardcoded to one tenant/store), WITHOUT waiting for it
    -- every retail store sharing that source (SMA/SMF/SMG against SHP) reads
    whatever is already in the central copy immediately and proceeds with its
    own order generation as usual, while the live pull from the source's
    device runs in the background for next time. Owner ruling 2026-11-16:
    order process must never block on another store's device sync -- SHP's
    device being offline/unbound used to stall SMF/SMG/SMA for the full
    15-minute device_sync timeout each.

    Skipped (no thread started) if the source already synced within
    _WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS (see its docstring).
    """
    def report(msg):
        if on_progress:
            on_progress(msg)

    store_name = source_store["store_name"]
    last_sync_time = source_store.get("last_sync_time")
    if last_sync_time:
        age_seconds = (datetime.datetime.now() - last_sync_time).total_seconds()
        if 0 <= age_seconds < _WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS:
            report(
                f"{store_name} synced {int(age_seconds)}s ago (within "
                f"{_WAREHOUSE_STOCK_SYNC_MIN_INTERVAL_SECONDS}s floor); skipping live sync."
            )
            return
    store_id = database.platform_store_id(store_name)
    if not store_id:
        report(f"{store_name} has no platform store_id; skipping live sync, reading last-known stock.")
        return
    with _WAREHOUSE_STOCK_SYNC_IN_PROGRESS_LOCK:
        if store_name in _WAREHOUSE_STOCK_SYNC_IN_PROGRESS:
            report(f"{store_name}'s device sync already in progress (started by another store's order "
                    f"run); reading last-known stock now.")
            return
        _WAREHOUSE_STOCK_SYNC_IN_PROGRESS.add(store_name)
    report(f"Requesting a live stock sync from {store_name}'s device in the background "
           f"(not waiting); reading last-known stock now.")
    threading.Thread(
        target=_sync_agent_source_stock_blocking,
        args=(store_name, store_id),
        kwargs={"on_progress": None},  # background thread outlives this job's reporter
        daemon=True,
    ).start()


# Push Stock (the button) must hand the stores the warehouse's stock AS OF NOW,
# not the copy left by its last scheduled sync: the order process reads the
# last-known copy and syncs in the background (it must never wait), but a push
# that did the same wrote yesterday's/earlier stock and the fresh sync landed
# a minute later, unpushed (SHP 2026-11-27: pushed 97 products/978 units at
# 08:54:48, central became 99/1189 at 08:56:05). SMA/SMF/SMG pushing together
# share one sync: they queue on a per-source lock, and a sync that finished
# within the last minute is reused.
_WAREHOUSE_PUSH_SYNC_REUSE_SECONDS = 60
_WAREHOUSE_PUSH_LOCKS = {}
_WAREHOUSE_PUSH_LAST_SYNC = {}
_WAREHOUSE_PUSH_LOCKS_GUARD = threading.Lock()


def _sync_agent_source_stock_and_wait(source_store, on_progress=None):
    """Live-sync an AGENT source's Products/Batches and RETURN only when the
    central copy is current (or the device sync failed/timed out -- then the
    last-known copy is read and the progress message says so)."""
    def report(msg):
        if on_progress:
            on_progress(msg)

    store_name = source_store["store_name"]
    with _WAREHOUSE_PUSH_LOCKS_GUARD:
        lock = _WAREHOUSE_PUSH_LOCKS.setdefault(store_name, threading.Lock())
    report(f"Waiting for {store_name}'s live stock sync...")
    with lock:
        if time.time() - _WAREHOUSE_PUSH_LAST_SYNC.get(store_name, 0) < _WAREHOUSE_PUSH_SYNC_REUSE_SECONDS:
            report(f"{store_name} was synced moments ago by another store's push; reusing it.")
            return
        store_id = database.platform_store_id(store_name)
        if not store_id:
            report(f"{store_name} has no platform store_id; reading last-known stock.")
            return
        # A background sync started by an order process may be mid-flight.
        deadline = time.time() + 900
        while time.time() < deadline:
            with _WAREHOUSE_STOCK_SYNC_IN_PROGRESS_LOCK:
                if store_name not in _WAREHOUSE_STOCK_SYNC_IN_PROGRESS:
                    _WAREHOUSE_STOCK_SYNC_IN_PROGRESS.add(store_name)
                    break
            time.sleep(3)
        else:
            report(f"{store_name}'s earlier sync is still running; reading last-known stock.")
            return
        _sync_agent_source_stock_blocking(store_name, store_id, on_progress=report)
        _WAREHOUSE_PUSH_LAST_SYNC[store_name] = time.time()
        with _WAREHOUSE_STOCK_ROWS_CACHE_LOCK:
            _WAREHOUSE_STOCK_ROWS_CACHE.pop(store_name, None)


def refresh_warehouse_stock(store, source_store_name, on_progress=None, wait_for_sync=False):
    """Pull ``source_store_name``'s (e.g. NMW) live branch stock into this
    store's SupplierStock rows (central OrderNMC.SupplierStock, filed under
    this store's own Ho_code), then bridge SupplierProductMatch via
    dbo.product_mapping so the existing "Order Based Supplier Stock" join
    (repository.orders_by_supplier mode='stock') can actually surface it.

    Shared by service._run_stock_update's background job and by
    run_order_process, which calls this automatically before every retail
    order generation so NMW's stock is never stale by the time a store's
    supplier-stock screen is checked.

    ``wait_for_sync`` (Push Stock button): block until the source's live sync
    has landed, so the stores get its stock as of now. The order process
    leaves it False -- it reads the last-known copy and never waits.

    Returns (inserted, matched) row counts. Raises on failure -- the caller
    (run_order_process) wraps this in its own try/except so a stale/
    unreachable warehouse never blocks normal order generation; service's
    standalone stock-update job surfaces the raised error to its own job
    status instead.
    """
    def report(msg):
        if on_progress:
            on_progress(msg)

    source_store = repository.get_store(source_store_name)
    if not source_store:
        report(f"{source_store_name} is not configured in OrderNMC.Stores; skipping stock refresh.")
        return 0, 0
    report(f"Reading stock from {source_store_name}...")
    # Agent-synced source (e.g. SHP) has no direct-SQL branch connection HO
    # can reach -- its own stock arrives via the agent into NEXORA_PLATFORM.
    # sync.* and is copied into this tenant's central Products/Batches/
    # PurchaseTrans by the regular per-store sync. That copy can be stale if
    # nothing else has recently synced the source itself (an agent-synced
    # warehouse has no scheduled sync of its own unless Evening Order is
    # configured for it) -- so ask its device to sync now, for ANY tenant's
    # agent-synced warehouse, before reading the central copy.
    if (source_store.get("connection_type") or "").upper() == "AGENT":
        if wait_for_sync:
            _sync_agent_source_stock_and_wait(source_store, on_progress)
        else:
            _sync_agent_source_stock(source_store, on_progress)
        # Shared read: SMA/SMF/SMG all pull the SAME SHP rows, so one cached
        # read per source per cycle is reused across every store's refresh
        # instead of each one re-querying the central copy independently.
        rows = _cached_central_branch_stock(source_store["store_name"])
    else:
        rows = repository.branch_stock(source_store)
    report(f"Read {len(rows)} products. Updating {store['store_name']}'s supplier stock...")
    # suppliercode is THIS store's own code for the source ("HO") supplier
    # (dbo.Stores.Ho_code), not the source store's name -- NMS/NMA file it
    # under '94', NMC under 'ST_2', NMG under '99', etc.
    inserted = repository.replace_supplier_stock(store["store_name"], store["ho_code"], rows)
    # Bridge SupplierProductMatch via product_mapping too -- without this,
    # the SupplierStock rows just inserted are unreachable from
    # orders_by_supplier(mode='stock') because that join requires a matching
    # SupplierProductMatch row, and NMW never gets one from the manual
    # Supplier Excel Mapping flow real suppliers use.
    matched = repository.sync_supplier_product_match_from_mapping(
        store["store_name"], store["ho_code"], source_store_name, rows,
    )
    report(f"{source_store_name} stock refreshed ({inserted} rows, {matched} product_mapping matches).")
    return inserted, matched


def _ensure_unique_order_id(columns, rows, store_name, report):
    """Move this run's OrderId to the next free second if another store already
    owns it in OrderHeaderDetails/OrderManagement. Call under _ORDER_WRITE_LOCK."""
    if not rows:
        return rows
    pos = next((i for i, c in enumerate(columns) if c.lower() == "orderid"), None)
    if pos is None or rows[0][pos] in (None, ""):
        return rows
    original = rows[0][pos]
    order_id = int(original)
    with _connect(database.central_connection_string(), timeout=30) as conn:
        cur = conn.cursor()

        def taken(oid):
            return cur.execute(
                "SELECT CASE WHEN EXISTS (SELECT 1 FROM OrderHeaderDetails WHERE OrderId = ? AND StoreName <> ?) "
                "OR EXISTS (SELECT 1 FROM OrderManagement WHERE OrderId = ? AND StoreName <> ?) "
                "THEN 1 ELSE 0 END",
                oid, store_name, oid, store_name,
            ).fetchone()[0]

        stamp = datetime.datetime.strptime(str(order_id), "%Y%m%d%H%M%S")
        while taken(order_id):
            stamp += datetime.timedelta(seconds=1)
            order_id = int(stamp.strftime("%Y%m%d%H%M%S"))
    if order_id == int(original):
        return rows
    report(f"OrderId {original} already used by another store; using {order_id}.")
    new_value = type(original)(order_id) if isinstance(original, (str, int)) else order_id
    fixed = []
    for r in rows:
        r = list(r)
        r[pos] = new_value
        fixed.append(r)
    return fixed


def run_order_process(store, min_days, max_days, mode, on_progress=None,
                      is_warehouse=False, recency_days=10, is_agent_synced=False,
                      trigger="manual"):
    """Port of ProcessOrder + the FetchOrderData worker branch.

    A warehouse store (``is_warehouse``) runs the order_warehouse.sql query
    against the central OrderNMC copy. That query is StoreName-scoped (like
    order_local), counts Transfer-Out demand, and takes a configurable recency
    window -- see sql/order_warehouse.sql. Retail stores are untouched.

    An agent-synced store (``is_agent_synced``, e.g. NMV) has no direct branch
    SQL connection from HO -- its data arrives via the NMV Integration agent and
    is already in the central OrderNMC copy. The order query is therefore forced
    to local mode (reads the central copy, StoreName-scoped exactly like every
    other local run) and the header watermark reads come from central too
    (``from_central``). The 90-day CTE, min/max, quantity and status logic are
    byte-for-byte the same as every other local run -- only the data *source*
    differs. LAN stores are unaffected.
    """
    def report(msg):
        if on_progress:
            on_progress(msg)

    odata = (datetime.date.today() - datetime.timedelta(days=90)).strftime("%Y-%m-%d")
    source_cs = database.branch_connection_string(
        store["server_name"], store["database"], store["username"], store["password"]
    )
    if is_warehouse:
        sql_name = "order_warehouse"
        # order_warehouse.sql filters by StoreName, which only the central copy
        # has -- the branch DB has no StoreName column. The order QUERY always
        # reads central regardless of mode (unchanged). The header-watermark
        # read, however, keeps its original behaviour EXCEPT for "nexora": a
        # plain warehouse run still reads its last-bill/last-GRN watermarks
        # from the branch DB (read_header_from_central stays False, same as
        # before this change) -- only mode == "nexora" forces that to central
        # too, since service.start_order_process has already relayed this
        # store's branch data into the central copy before this function was
        # called (see service._run_agent_sync_then_order), making a branch
        # read redundant/stale for that one run.
        read_header_from_central = mode == "nexora"
        query_cs = database.central_connection_string()
        mode_label = "warehouse-nexora" if mode == "nexora" else "warehouse"
    elif is_agent_synced or mode == "nexora":
        # No branch to query -- the retail order query runs against the central
        # copy either the NMV Integration agent (is_agent_synced) or the
        # on-demand "Nexora live" platform-sync relay (mode == "nexora", see
        # service.start_order_process) already populated. Forced local;
        # source_cs is built but never used (update_order_header_details reads
        # central instead -- see read_header_from_central below, which also
        # covers "nexora" since plain is_agent_synced would miss it once mode
        # is overwritten to "local" on the next line).
        read_header_from_central = True
        sql_name = None
        mode = "local"
        query_cs = database.central_connection_string()
        mode_label = "agent-synced" if is_agent_synced else "nexora-live"
    else:
        read_header_from_central = False
        sql_name = None
        query_cs = source_cs if mode == "remote" else database.central_connection_string()
        mode_label = mode

    warehouse_stock_source = _warehouse_stock_source_for(store)
    if not is_warehouse and store["store_name"] != warehouse_stock_source and store["ho_code"]:
        try:
            refresh_warehouse_stock(store, warehouse_stock_source, report)
        except Exception as exc:
            logger.exception("warehouse stock refresh failed for %s", store["store_name"])
            report(f"{warehouse_stock_source} stock refresh failed (continuing order generation): {exc}")

    # Engine: LEGACY = the ported VB.NET SQL above; RULEBOOK = the Procurement
    # rule book (rulebook_order.py). Both write through the same backup ->
    # rewrite -> header steps below, into the same tables.
    engine = store.get("engine") or "LEGACY"
    rulebook_summary = None
    if engine == "RULEBOOK":
        from modules.legacy_order import rulebook_order
        report("Calculating the order by the rule book (central OrderNMC data)...")
        columns, rows, rulebook_summary = rulebook_order.build_order(store, warehouse=is_warehouse, recency_days=recency_days)
        report(f"Rule book ordered {len(rows)} of {rulebook_summary['evaluated']} products.")
    else:
        report(f"Fetching order data ({mode_label} mode, since {odata})...")
        columns, rows = fetch_source_data(
            query_cs, odata, store["store_name"], store["store_code"],
            min_days, max_days, mode, recency_days=recency_days, sql_name=sql_name,
        )
        report(f"Order query returned {len(rows)} rows.")

    # Fast-mover cover rule (fast_mover.py): optional per store, never for a
    # warehouse. A failure here leaves the order exactly as calculated.
    fast_records, fast_summary = [], None
    if not is_warehouse:
        try:
            from modules.legacy_order import fast_mover
            if rulebook_summary:
                rp = rulebook_summary.get("params") or {}
                normal_days = f"{rp.get('min_days')}/{rp.get('max_days')}"
            else:
                normal_days = f"{min_days}/{max_days}"
            rows, fast_records, fast_summary = fast_mover.apply_to_order(
                store["store_name"], columns, rows, trigger=trigger, normal_days=normal_days, min_days=min_days,
            )
            st = fast_summary["settings"]
            if fast_summary.get("ho_order"):
                report(f"Fast-mover rule not used: HO order (Min days {min_days} > {fast_mover.HO_ORDER_MIN_DAYS}).")
            elif fast_summary["active"]:
                report(f"Fast-mover rule {st['min_days']}/{st['max_days']} days on {fast_summary['fast_lines']} lines "
                       f"({fast_summary['packs_saved']} packs less; {fast_summary['excluded_lines']} products left out - "
                       f"stock already covers {st['min_days']} days).")
            elif fast_records:
                report(f"Fast-mover rule off for this run ({len(fast_records)} lines can be switched to "
                       f"{st['min_days']}/{st['max_days']} days in review).")
        except Exception as exc:  # noqa: BLE001 - never stop the order
            logger.exception("fast-mover rule failed for %s", store["store_name"])
            report(f"Fast-mover rule skipped: {exc}")
            fast_records, fast_summary = [], None

    # The pending-supplier-assignment warning was already confirmed (or
    # admin-overridden) at request time in service.start_order_process --
    # there is nothing left to re-check here. insert_data_into_destination
    # still takes the short-lived per-store applock inside its own
    # transaction purely to prevent a second concurrent Process run (or a
    # concurrent restore) for this store, not to re-validate any business
    # rule.
    with _ORDER_WRITE_LOCK:
        rows = _ensure_unique_order_id(columns, rows, store["store_name"], report)
        report("Backing up and rewriting OrderManagement...")
        inserted = insert_data_into_destination(columns, rows, store["store_name"])

        report("Stamping OrderHeaderDetails...")
        header = update_order_header_details(
            source_cs, store["store_name"], min_days, max_days,
            from_central=read_header_from_central, trigger=trigger,
        )

    report(f"Order processing completed ({inserted} rows).")
    result = {"rows": inserted, "odata": odata, "header": header, "engine": engine}
    if rulebook_summary:
        result["rulebook"] = rulebook_summary
    if not is_warehouse:
        try:
            from modules.legacy_order import fast_mover
            pos = next((i for i, c in enumerate(columns) if c.lower() == "orderid"), None)
            order_id = rows[0][pos] if rows and pos is not None else None
            fast_mover.save_cover(store["store_name"], order_id, fast_records)
            if fast_summary:
                result["fast_mover"] = {k: v for k, v in fast_summary.items() if k != "settings"}
        except Exception as exc:  # noqa: BLE001
            logger.exception("saving fast-mover lines failed for %s", store["store_name"])
            report(f"Fast-mover lines not saved (review switch unavailable for this order): {exc}")

    # Local SQLite order cache (plan doc: Order_Sync_Redesign_Plan.md
    # section 3.3) -- additive, opt-in per the "keep existing one for safe"
    # rule: disabled unless LEGACY_ORDER_CACHE_ENABLED=1, so the always-safe
    # existing OrderManagement path above is never affected by this failing.
    # Standalone module (legacy_order.order_cache), no other module wired in.
    #
    # Owner ruling (order cache monitor turn): a cache rebuild that cannot
    # drain the PREVIOUS order's pending write-back must BLOCK -- the
    # previous order's full record (qty/status/supplier edits made on the
    # store PC) must always reach HO before it is overwritten by the next
    # order's cache. The order itself (OrderManagement, already committed
    # above) is never rolled back; only the cache rebuild + an admin alert
    # happen here, so Order Process still reports success for the order but
    # surfaces this as a hard error the admin must act on.
    if os.environ.get("LEGACY_ORDER_CACHE_ENABLED") == "1":
        from .order_cache import builder as order_cache_builder
        from .order_cache import monitor as order_cache_monitor
        try:
            path = order_cache_builder.build_cache_for_store(store["store_name"])
            report(f"Local order cache updated ({path}).")
            result["order_cache_path"] = path
        except RuntimeError as exc:
            # build_cache_for_store raises exactly this when drain() left
            # pending_writeback non-empty -- the one case the owner wants
            # blocked + alerted, distinct from an unexpected crash below.
            logger.error("order cache BLOCKED for %s: pending write-back did not drain (%s)", store["store_name"], exc)
            report(f"Order cache update BLOCKED: {exc}")
            order_cache_monitor.send_blocked_alert(store["store_name"], str(exc))
            result["order_cache_blocked"] = True
            result["order_cache_error"] = str(exc)
        except Exception as exc:
            logger.exception("order cache build failed for %s (order processing itself succeeded)", store["store_name"])
            report(f"Local order cache update failed (order itself was processed fine): {exc}")
            result["order_cache_error"] = str(exc)

    return result
