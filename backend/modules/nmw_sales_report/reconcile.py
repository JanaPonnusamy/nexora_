"""Mirror reconciliation for modified/deleted source bill lines.

Why this exists
---------------
The store POS (Shopaid) keeps only the CURRENT version of a bill in
``dbo.ProductSaleInformation``. When a bill is *modified*, it MOVES the previous
line rows into ``dbo.MProductSaleInformation`` (its modified-history table) and
writes fresh line rows with new ``ID`` values. The old ``ID`` values disappear
from the live table.

Our sync engine is insert/upsert-only (MERGE on PK = ``ID``, watermark =
``TransactionDate``) with NO delete propagation, so once an old line has been
mirrored into ``sync.ProductSaleInformation`` it stays there forever. A modified
bill therefore accumulates BOTH generations in the mirror, which doubled the
lines shown (and exported) by the NMW Sales Report.

Fix
---
Mirror the source POS's OWN behaviour: treat the store's live
``ProductSaleInformation`` as the source of truth and, for any mirror row whose
``(Bnumber, ID)`` no longer exists there, MOVE it into
``sync.MProductSaleInformation`` (a platform-side clone of the modified-history
table) instead of the live mirror. The line stays queryable as history but no
longer doubles the report. Note the source's ``MProductSaleInformation`` re-keys
moved rows onto its own IDENTITY sequence, so it cannot be used as a tombstone
by ID — the disappearance from live PSI is the reliable signal.

A bill missing from the source entirely is never touched. A modified bill
whose new rows have not been synced yet still loses its superseded rows at
once (owner 2026-12-02: no doubled bill, no Reconcile click); it is reported as
still syncing until the next sync brings the new rows.

``maybe_auto_reconcile`` runs this as a throttled, best-effort self-heal on
report load, and ``reconcile_bill`` cleans one bill right before its lines are
shown, so a freshly-modified bill never shows doubled lines.

Source credentials are read per store from OrderNMC's ``dbo.Stores`` (exactly
where the legacy tooling keeps them); see modules.legacy_order.database.
"""

import logging
import threading
from datetime import datetime, timedelta

from config.database import get_connection
from modules.legacy_order import database as legacy_db

logger = logging.getLogger(__name__)

# How often the throttled self-heal is allowed to run per store.
AUTO_INTERVAL_MINUTES = 3


def _norm(value):
    return "".join(ch for ch in (value or "").upper() if ch.isalnum())


def resolve_source(tenant_id, store_id):
    """Return (server, database, username, password, store_code) for a platform
    store by matching it to its OrderNMC dbo.Stores row (by store code/name)."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT store_code, store_name FROM dbo.stores WHERE tenant_id = ? AND store_id = ?",
            (tenant_id, store_id),
        )
        row = cur.fetchone()
        if not row:
            raise ValueError("platform store not found")
        store_code, store_name = row[0], row[1]
    finally:
        cur.close()
        conn.close()

    targets = {_norm(store_code), _norm(store_name)}
    targets.discard("")

    legacy = legacy_db.get_central_connection()
    lcur = legacy.cursor()
    try:
        lcur.execute(
            "SELECT StoreName, ServerName, [Database], UserName, Password "
            "FROM dbo.Stores WHERE IsActive = 1"
        )
        for r in lcur.fetchall():
            name, server, database, user, pwd = r
            if _norm(name) in targets and server and database:
                return server, database, user, pwd, store_code
    finally:
        lcur.close()
        legacy.close()
    raise ValueError(f"no OrderNMC source mapping for store '{store_code}'")


def _source_live_ids(server, database, username, password):
    """{Bnumber: set(ID)} of every current line in the store's live PSI."""
    conn = legacy_db.get_branch_connection(server, database, username, password, timeout=60)
    cur = conn.cursor()
    try:
        cur.execute("SELECT BNumber, ID FROM dbo.ProductSaleInformation")
        out = {}
        for bn, id_ in cur.fetchall():
            out.setdefault(bn, set()).add(id_)
        return out
    finally:
        cur.close()
        conn.close()


def _mirror_ids(tenant_id, store_id):
    """{Bnumber: set(ID)} of every mirrored line for the store."""
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT Bnumber, ID FROM sync.ProductSaleInformation WHERE tenant_id = ? AND store_id = ?",
            (tenant_id, store_id),
        )
        out = {}
        for bn, id_ in cur.fetchall():
            out.setdefault(bn, set()).add(id_)
        return out
    finally:
        cur.close()
        conn.close()


def _ensure_archive(cur):
    """Create the platform-side modified-history table (a structural clone of
    ``sync.ProductSaleInformation``) plus a lookup index, once. Superseded lines
    are MOVED here instead of being hard-deleted, mirroring how the source POS
    keeps ``dbo.MProductSaleInformation``."""
    cur.execute(
        """
        IF OBJECT_ID('sync.MProductSaleInformation') IS NULL
            SELECT TOP (0) * INTO sync.MProductSaleInformation
            FROM sync.ProductSaleInformation;

        IF OBJECT_ID('sync.MProductSaleInformation') IS NOT NULL
           AND NOT EXISTS (
               SELECT 1 FROM sys.indexes
               WHERE name = 'IX_MProductSaleInformation_key'
                 AND object_id = OBJECT_ID('sync.MProductSaleInformation'))
            CREATE INDEX IX_MProductSaleInformation_key
                ON sync.MProductSaleInformation (tenant_id, store_id, Bnumber, ID);
        """
    )


def _shared_columns(cur):
    """Columns common to both tables, in source order — used to build an explicit
    INSERT..SELECT that survives either table gaining a column later."""
    cur.execute(
        """
        SELECT c.COLUMN_NAME
        FROM INFORMATION_SCHEMA.COLUMNS c
        WHERE c.TABLE_SCHEMA = 'sync' AND c.TABLE_NAME = 'ProductSaleInformation'
          AND EXISTS (
              SELECT 1 FROM INFORMATION_SCHEMA.COLUMNS m
              WHERE m.TABLE_SCHEMA = 'sync' AND m.TABLE_NAME = 'MProductSaleInformation'
                AND m.COLUMN_NAME = c.COLUMN_NAME)
        ORDER BY c.ORDINAL_POSITION
        """
    )
    return [r[0] for r in cur.fetchall()]


def _move_orphans(tenant_id, store_id, orphans):
    """Archive then delete the given {bnumber: [ids]} mirror lines. Returns
    (archived, moved)."""
    archived = 0
    moved = 0
    conn = get_connection()
    cur = conn.cursor()
    try:
        _ensure_archive(cur)
        conn.commit()
        cols = _shared_columns(cur)
        col_list = ", ".join(f"[{c}]" for c in cols)
        for bn, ids in orphans.items():
            placeholders = ",".join("?" for _ in ids)
            # Archive first (skip anything already archived), then remove the
            # superseded rows from the live mirror.
            cur.execute(
                f"INSERT INTO sync.MProductSaleInformation ({col_list}) "
                f"SELECT {col_list} FROM sync.ProductSaleInformation psi "
                f"WHERE psi.tenant_id = ? AND psi.store_id = ? AND psi.Bnumber = ? "
                f"AND psi.ID IN ({placeholders}) "
                f"AND NOT EXISTS (SELECT 1 FROM sync.MProductSaleInformation m "
                f"    WHERE m.tenant_id = psi.tenant_id AND m.store_id = psi.store_id "
                f"      AND m.Bnumber = psi.Bnumber AND m.ID = psi.ID)",
                (tenant_id, store_id, bn, *ids),
            )
            archived += cur.rowcount
            cur.execute(
                "DELETE FROM sync.ProductSaleInformation "
                f"WHERE tenant_id = ? AND store_id = ? AND Bnumber = ? AND ID IN ({placeholders})",
                (tenant_id, store_id, bn, *ids),
            )
            moved += cur.rowcount
        conn.commit()
    finally:
        cur.close()
        conn.close()
    return archived, moved


def _upload_missing(tenant_id, store_id, source_cur, missing):
    """Copy the NEW lines of modified bills straight from the store's live
    ProductSaleInformation into the mirror, instead of waiting for the next
    sync (whose TransactionDate watermark can skip a modified bill's fresh
    rows, leaving the bill empty). missing = {bnumber: [ids]}. Returns rows
    inserted. The sync engine's MERGE on ID later sets row_hash as normal."""
    if not missing:
        return 0
    conn = get_connection()
    cur = conn.cursor()
    try:
        cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = 'sync' AND TABLE_NAME = 'ProductSaleInformation'"
        )
        mirror_cols = {r[0].lower(): r[0] for r in cur.fetchall()}
        source_cur.execute(
            "SELECT COLUMN_NAME FROM INFORMATION_SCHEMA.COLUMNS "
            "WHERE TABLE_SCHEMA = 'dbo' AND TABLE_NAME = 'ProductSaleInformation'"
        )
        cols = [r[0] for r in source_cur.fetchall()
                if r[0].lower() in mirror_cols and r[0].lower() not in ("store_id", "tenant_id", "row_hash")]
        if "id" not in {c.lower() for c in cols}:
            return 0
        src_list = ", ".join(f"[{c}]" for c in cols)
        dst_list = ", ".join(["store_id", "tenant_id"] + [f"[{mirror_cols[c.lower()]}]" for c in cols])
        marks = ", ".join(["?"] * (len(cols) + 2))
        inserted = 0
        for bn, ids in missing.items():
            ids = sorted(ids)
            for i in range(0, len(ids), 500):
                chunk = ids[i:i + 500]
                ph = ",".join("?" for _ in chunk)
                source_cur.execute(
                    f"SELECT {src_list} FROM dbo.ProductSaleInformation WHERE BNumber = ? AND ID IN ({ph})",
                    (bn, *chunk),
                )
                for row in source_cur.fetchall():
                    cur.execute(
                        f"INSERT INTO sync.ProductSaleInformation ({dst_list}) VALUES ({marks})",
                        (store_id, tenant_id, *row),
                    )
                    inserted += 1
        conn.commit()
        return inserted
    finally:
        cur.close()
        conn.close()


def reconcile_bill(tenant_id, store_id, bill_no):
    """The same clean-up for ONE bill, run before its lines are shown, so an
    opened bill never shows a modification doubled -- no Reconcile click and
    no wait for the throttled store-wide pass. Returns {"moved", "syncing"}
    (syncing = the bill's new lines have not reached the mirror yet)."""
    server, database, username, password, _code = resolve_source(tenant_id, store_id)
    sconn = legacy_db.get_branch_connection(server, database, username, password, timeout=8)
    scur = sconn.cursor()
    try:
        scur.execute("SELECT ID FROM dbo.ProductSaleInformation WHERE BNumber = ?", (bill_no,))
        live = {r[0] for r in scur.fetchall()}
        if not live:
            return {"moved": 0, "syncing": False}
        conn = get_connection()
        cur = conn.cursor()
        try:
            cur.execute(
                "SELECT ID FROM sync.ProductSaleInformation WHERE tenant_id = ? AND store_id = ? AND Bnumber = ?",
                (tenant_id, store_id, bill_no),
            )
            mirror = {r[0] for r in cur.fetchall()}
        finally:
            cur.close()
            conn.close()
        extra = mirror - live
        moved = 0
        if extra:
            _archived, moved = _move_orphans(tenant_id, store_id, {bill_no: sorted(extra)})
            logger.info("NMW reconcile bill %s: moved %d superseded line(s)", bill_no, moved)
        missing = live - mirror
        uploaded = 0
        if missing:
            try:
                uploaded = _upload_missing(tenant_id, store_id, scur, {bill_no: missing})
                logger.info("NMW reconcile bill %s: uploaded %d new line(s)", bill_no, uploaded)
            except Exception:
                logger.warning("NMW upload of new lines for %s failed", bill_no, exc_info=True)
        return {"moved": moved, "uploaded": uploaded, "syncing": uploaded < len(missing)}
    finally:
        scur.close()
        sconn.close()


def reconcile_store(tenant_id, store_id, apply_changes=False):
    """Move mirror ProductSaleInformation rows the source no longer has into the
    ``sync.MProductSaleInformation`` history table (they were superseded by a bill
    modification).

    apply_changes=False -> dry run (report only). Returns a summary dict.
    """
    server, database, username, password, store_code = resolve_source(tenant_id, store_id)
    source = _source_live_ids(server, database, username, password)
    mirror = _mirror_ids(tenant_id, store_id)

    orphans = {}          # bnumber -> [ids to move]
    missing_new = {}      # bnumber -> [ids the source has but the mirror lacks] (modified bills only)
    skipped_lag = []      # modified bills whose new lines are still syncing
    for bn, mids in mirror.items():
        live = source.get(bn)
        if not live:
            # Bill absent from source live entirely -> don't guess, leave it.
            continue
        # Lines the source no longer has are superseded for good (the POS
        # re-keys them into its history table) -- move them even while the
        # bill's new lines are still syncing, so it never shows doubled.
        extra = mids - live
        if extra:
            orphans[bn] = sorted(extra)
            if not live.issubset(mids):
                skipped_lag.append(bn)
                missing_new[bn] = sorted(live - mids)

    orphan_rows = sum(len(v) for v in orphans.values())
    archived = 0
    moved = 0
    if apply_changes and orphans:
        archived, moved = _move_orphans(tenant_id, store_id, orphans)
        logger.info(
            "NMW reconcile store=%s: moved %d orphan PSI rows (%d archived) across %d bills",
            store_code, moved, archived, len(orphans),
        )

    uploaded = 0
    if apply_changes and missing_new:
        try:
            sconn = legacy_db.get_branch_connection(server, database, username, password, timeout=60)
            scur = sconn.cursor()
            try:
                uploaded = _upload_missing(tenant_id, store_id, scur, missing_new)
            finally:
                scur.close()
                sconn.close()
            logger.info("NMW reconcile store=%s: uploaded %d new line(s)", store_code, uploaded)
        except Exception:
            logger.warning("NMW upload of new lines failed for %s", store_code, exc_info=True)

    return {
        "uploaded": uploaded,
        "store_code": store_code,
        "source_bills": len(source),
        "mirror_bills": len(mirror),
        "affected_bills": len(orphans),
        "orphan_rows": orphan_rows,
        "archived": archived,
        "moved": moved,
        # Back-compat: existing UI reads `deleted` as "rows removed from the live
        # mirror" (now they are moved to history, not destroyed).
        "deleted": moved,
        "skipped_lag_bills": skipped_lag,
        "applied": bool(apply_changes),
        "sample": {bn: len(ids) for bn, ids in list(orphans.items())[:15]},
    }


def backfill_header_amounts(tenant_id, store_id):
    """Catch-up: pull BillAmount / GrossAmount / CGSTAmount / TaxAmount from the
    source ``dbo.SaleInformation`` into the mirror for every bill of this store.

    The incremental sync for SaleInformation only re-pulls a header row while
    ``ProductSaleInformation.ID`` for that bill's lines is still within the
    "si_window" watermark (MAX(synced PSI ID) - 1000, see PosSync.cs / sync_engine.py).
    A bill edited at the POS after that window has moved on (e.g. the edit lands
    on existing line IDs rather than fresh ones, or enough other transactions have
    since pushed the watermark past it) never gets its header re-synced, so
    BillAmount (and the GST/gross columns) can go stale in the mirror indefinitely.
    This does a direct, unconditional re-pull from the branch to correct that.

    Keyed on BNumber + BillNumber + BillDate so financial-year-reused BNumbers
    (e.g. two ``TO002000068`` bills on different dates) each get their own values."""
    server, database, username, password, store_code = resolve_source(tenant_id, store_id)
    src = legacy_db.get_branch_connection(server, database, username, password, timeout=120)
    cur = src.cursor()
    try:
        cur.execute(
            "SELECT BNumber, BillNumber, CAST(BillDate AS DATE), "
            "ISNULL(BillAmount, 0), ISNULL(GrossAmount, 0), ISNULL(CGSTAmount, 0), ISNULL(TaxAmount, 0) "
            "FROM dbo.SaleInformation"
        )
        rows = cur.fetchall()
    finally:
        cur.close()
        src.close()

    conn = get_connection()
    pcur = conn.cursor()
    updated = 0
    try:
        for bn, billno, bdate, bill_amount, gross, cgst, tax in rows:
            pcur.execute(
                "UPDATE sync.SaleInformation "
                "SET BillAmount = ?, GrossAmount = ?, CGSTAmount = ?, TaxAmount = ? "
                "WHERE tenant_id = ? AND store_id = ? AND BNumber = ? "
                "AND BillNumber = ? AND CAST(BillDate AS DATE) = ?",
                (float(bill_amount), float(gross), float(cgst), float(tax),
                 tenant_id, store_id, bn, billno, bdate),
            )
            updated += pcur.rowcount
        conn.commit()
    finally:
        pcur.close()
        conn.close()
    logger.info(
        "NMW header-amount backfill store=%s: %d source rows, %d mirror rows updated",
        store_code, len(rows), updated,
    )
    return {"store_code": store_code, "source_rows": len(rows), "updated": updated}


def _ensure_state(cur):
    cur.execute(
        """
        IF OBJECT_ID('dbo.nmw_reconcile_state') IS NULL
        CREATE TABLE dbo.nmw_reconcile_state (
            tenant_id   uniqueidentifier NOT NULL,
            store_id    uniqueidentifier NOT NULL,
            last_run_at datetime         NOT NULL,
            CONSTRAINT PK_nmw_reconcile_state PRIMARY KEY (tenant_id, store_id)
        );
        """
    )


def maybe_auto_reconcile(tenant_id, store_id, interval_minutes=AUTO_INTERVAL_MINUTES):
    """Throttled, best-effort self-heal so a modified bill never shows doubled
    lines even if nobody clicks Reconcile.

    Claims the throttle slot synchronously (so concurrent report loads don't all
    fire), then runs the actual move on a background thread — the report must not
    block on, or fail because of, this cleanup (the source POS may be offline).
    """
    conn = get_connection()
    cur = conn.cursor()
    try:
        _ensure_state(cur)
        cur.execute(
            "SELECT last_run_at FROM dbo.nmw_reconcile_state WHERE tenant_id = ? AND store_id = ?",
            (tenant_id, store_id),
        )
        row = cur.fetchone()
        if row and row[0] and row[0] > datetime.now() - timedelta(minutes=interval_minutes):
            return False  # throttled
        cur.execute(
            """
            MERGE dbo.nmw_reconcile_state AS t
            USING (SELECT ? AS tenant_id, ? AS store_id) s
                ON t.tenant_id = s.tenant_id AND t.store_id = s.store_id
            WHEN MATCHED THEN UPDATE SET last_run_at = GETDATE()
            WHEN NOT MATCHED THEN INSERT (tenant_id, store_id, last_run_at)
                VALUES (s.tenant_id, s.store_id, GETDATE());
            """,
            (tenant_id, store_id),
        )
        conn.commit()
    except Exception:
        logger.warning("NMW auto-reconcile throttle check failed", exc_info=True)
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        cur.close()
        conn.close()

    def _run():
        try:
            reconcile_store(tenant_id, store_id, apply_changes=True)
        except Exception:
            logger.warning("NMW auto-reconcile skipped (source unavailable?)", exc_info=True)

    threading.Thread(target=_run, name="nmw-auto-reconcile", daemon=True).start()
    return True
