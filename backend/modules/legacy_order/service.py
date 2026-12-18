"""Job orchestration for the legacy Order console.

Sync and Order Process both take minutes, so they run on a worker thread and the
UI polls a job record -- the web equivalent of the VB BackgroundWorker +
ProgressBar + lblStatus.

Jobs live in memory: a restart loses history, which is the same guarantee the
desktop app gave. Nothing here is a source of truth; OrderNMC is.
"""
import datetime
import logging
import os
import socket
import threading
import uuid

from modules.legacy_order import database, device_sync, order_process, repository, sync_engine

logger = logging.getLogger(__name__)

_jobs = {}
_lock = threading.Lock()

DEFAULT_MIN_DAYS = 13
DEFAULT_MAX_DAYS = 18
DEFAULT_RECENCY_DAYS = int(os.getenv("LEGACY_RECENCY_DAYS", "15"))

# Warehouse stores (e.g. NMW) get the warehouse order query: demand counts
# Transfer-Out to branches, not just retail billing (see sql/order_warehouse.sql).
# Which stores are warehouses, their recency window, and their default Min/Max
# days are all env-overridable; defaults match how NMW has historically been
# ordered (90-day average, ~32/35 day cover).
WAREHOUSE_STORES = {
    s.strip().upper()
    for s in os.getenv("LEGACY_WAREHOUSE_STORES", "NMW").split(",")
    if s.strip()
}
WAREHOUSE_RECENCY_DAYS = int(os.getenv("LEGACY_WAREHOUSE_RECENCY_DAYS", "90"))
WAREHOUSE_MIN_DAYS = int(os.getenv("LEGACY_WAREHOUSE_MIN_DAYS", "32"))
WAREHOUSE_MAX_DAYS = int(os.getenv("LEGACY_WAREHOUSE_MAX_DAYS", "35"))


def is_warehouse_store(store_name):
    """True if this store should use the warehouse order query (Transfer-Out
    demand + configurable recency) instead of the retail query."""
    return bool(store_name) and store_name.strip().upper() in WAREHOUSE_STORES


def default_recency_days(store_name):
    """Default "sold in the last N days" gate: 15 for a store, 90 (the whole
    sales window) for a warehouse, which supplies slow movers to branches."""
    return WAREHOUSE_RECENCY_DAYS if is_warehouse_store(store_name) else DEFAULT_RECENCY_DAYS


# Agent-synced stores (e.g. NMV) have NO direct branch SQL connection from HO:
# their POS data arrives via the NMV Integration agent (outbound HTTPS) and is
# already in the central OrderNMC copy. For these stores the Order Process runs
# entirely against that central copy -- no branch connection test, no pre-order
# branch pull, and the header watermark reads come from central (StoreName-
# scoped). Env-overridable, same shape as WAREHOUSE_STORES. The five LAN stores
# (NMA/NMW/NMC/NMG/NMS) are NOT in this set, so their path is unchanged.
AGENT_SYNCED_STORES = {
    s.strip().upper()
    for s in os.getenv("LEGACY_AGENT_SYNCED_STORES", "NMV").split(",")
    if s.strip()
}


def is_agent_synced_store(store_name, store=None):
    """True if this store's data arrives via an agent rather than a direct
    HO->branch SQL pull (so the Order Process must read the already-synced
    central copy, never the branch): listed in LEGACY_AGENT_SYNCED_STORES, or
    its OrderNMC.Stores row says ConnectionType = 'AGENT'."""
    if store and store.get("connection_type") == "AGENT":
        return True
    return bool(store_name) and store_name.strip().upper() in AGENT_SYNCED_STORES


def _new_job(kind, store_name, total_steps):
    job_id = uuid.uuid4().hex
    with _lock:
        _jobs[job_id] = {
            "job_id": job_id,
            "kind": kind,
            "store_name": store_name,
            "status": "running",
            "step": 0,
            "total_steps": total_steps,
            "message": "Starting...",
            "log": [],
            "result": None,
            "error": None,
            "warning": None,
            "started_at": datetime.datetime.now(),
            "finished_at": None,
            # Who/where started it, so every client (web console, MediQ, PM
            # entry) can show a run it did not start itself. tenant_id is
            # captured from the request (or tenant_scoped thread) that
            # created the job and scopes list_jobs.
            "tenant_id": database.active_tenant(),
            "started_by": None,
            "source": None,
            # Which PC asked for it (owner 2026-12-18: the super admin must see
            # where an NMW order was run from) and the HO that runs it.
            "client_ip": None,
            "client_host": None,
            "ho_host": socket.gethostname(),
            "warehouse": is_warehouse_store(store_name),
        }
    if kind == "order":
        # Owner 2026-12-16: the store PM follows the order from the trigger --
        # open the Stock Client on the store's PCs now (it shows the progress
        # card), not only when the order is ready.
        threading.Thread(target=_open_store_clients_quietly, args=(store_name,), daemon=True).start()
    return job_id


def _open_store_clients_quietly(store_name):
    from modules.legacy_order import order_notice
    try:
        asked = order_notice.open_store_clients(store_name)
        if asked:
            logger.info("[ORDER] %s order started: opened the Stock Client on %s", store_name, ", ".join(asked))
    except Exception:
        logger.warning("[ORDER] could not open the Stock Client for %s", store_name, exc_info=True)


def tag_job(job_id, **fields):
    """Attach origin details (started_by / source / client PC) after a route started a job."""
    allowed = {k: v for k, v in fields.items()
               if k in ("started_by", "source", "client_ip", "client_host") and v}
    if not allowed:
        return
    with _lock:
        job = _jobs.get(job_id)
        if job:
            job.update(allowed)


def _update(job_id, **fields):
    with _lock:
        job = _jobs.get(job_id)
        if not job:
            return
        message = fields.get("message")
        if message:
            job["log"].append({
                "at": datetime.datetime.now().isoformat(timespec="seconds"),
                "message": message,
            })
        job.update(fields)


def _log(job_id, message):
    """Task-log line that leaves the job's status message alone."""
    with _lock:
        job = _jobs.get(job_id)
        if job:
            job["log"].append({
                "at": datetime.datetime.now().isoformat(timespec="seconds"),
                "message": message,
            })


def _check_checkpoint(job_id, store_name, checkpoint):
    """After the pre-order sync, the operator's last bill / last GRN must be in
    OrderNMC. Returns (ok, check); check is None when nothing was entered. A
    check that cannot run counts as a miss: no order on unverified data."""
    bill, grn = checkpoint or (None, None)
    if not bill and grn is None:
        return True, None
    if bill == repository.TODAY_BILL:
        _update(job_id, message="Checking today's sale bills in SaleInformation...")
        try:
            check = repository.check_today_bill(store_name)
        except Exception as exc:
            logger.exception("today's bill check failed for %s", store_name)
            check = {"ok": False, "message": f"Could not check today's bills: {exc}", "bill": None, "grn": None}
        _update(job_id, message=check["message"])
        return check["ok"], check
    _update(job_id, message="Checking the last bill / last GRN in OrderNMC...")
    try:
        check = repository.check_order_checkpoint(store_name, bill, grn)
    except Exception as exc:
        logger.exception("last bill / last GRN check failed for %s", store_name)
        check = {"ok": False, "message": f"Could not check the last bill / last GRN: {exc}",
                 "bill": None, "grn": None}
    _update(job_id, message=check["message"])
    return check["ok"], check


def get_job(job_id):
    with _lock:
        job = _jobs.get(job_id)
        return dict(job) if job else None


class PreviousOrderNotFinalized(ValueError):
    """The store's order from an earlier day is still open: the PM must
    finish (review + finalize) it before a new order is generated."""


class GapReviewRequired(ValueError):
    """Order Entry step 1 is not done: the PM has not reviewed the current
    order's gap (Order Gap Review -> Review done)."""


def require_gap_review(store_name):
    """Order Entry runs Review pending -> Last bill / GRN -> Process order:
    refuse the PM submit until the current order's gap has been reviewed."""
    status = repository.gap_review_status(store_name)
    if status["required"] and not status["done"]:
        raise GapReviewRequired(
            f"Review the pending products of order #{status['order_id']} first: open Pending Supply Review, "
            "mark the products still expected as pending, then press Review done."
        )
    return status


def start_pm_order(store_name, last_bill, last_grn, order_type="REGULAR", confirmed=False, trigger="manual"):
    """A purchase manager's Order Process for their own store (owner rulings
    2026-11-05): last bill + last GRN are required, the previous day's order
    must be finalized first, and a WH order is never compared."""
    if not str(last_bill or "").strip() or not str(last_grn or "").strip():
        raise ValueError("Enter the store's last bill and last GRN.")
    order_type = str(order_type or "REGULAR").upper()
    if order_type not in ("REGULAR", "WH"):
        raise ValueError("Order type must be REGULAR or WH.")
    block = repository.previous_day_order_block(store_name)
    if block:
        raise PreviousOrderNotFinalized(
            f"Finish order #{block.get('order_no') or block['order_id']} from "
            f"{str(block['order_id'])[6:8]}/{str(block['order_id'])[4:6]} first: "
            f"{block['qty_pending']} quantity checks and {block['unassigned_lines']} supplier "
            "assignments are pending. Review and Finalize it in the Order Workspace."
        )
    # A finalized earlier-day order is not a stale order to warn about.
    latest = repository.order_workflow_summary(store_name).get("order_id")
    earlier_day = latest is not None and str(latest)[:8] != datetime.date.today().strftime("%Y%m%d")
    return start_order_process(
        store_name, confirmed_stale_order=bool(confirmed or earlier_day),
        compare_mode="HO" if order_type == "WH" else None,
        last_bill=last_bill, last_grn=last_grn, trigger=trigger,
    )


def _job_is_store(job, store_name):
    """Same store name, and -- when both sides know it -- the same tenant: .32
    has an SMA in both Success and SMS. A job without a tenant still matches,
    so an untagged run keeps blocking a second run of that name."""
    if job["store_name"] != store_name:
        return False
    tenant = database.active_tenant()
    return not tenant or not job.get("tenant_id") or job["tenant_id"] == tenant


def latest_job(store_name, kind="order"):
    with _lock:
        jobs = [j for j in _jobs.values() if _job_is_store(j, store_name) and j["kind"] == kind]
        return dict(max(jobs, key=lambda j: j["started_at"])) if jobs else None


def list_jobs(limit=20):
    """Newest first. A tenant-scoped caller sees only its own tenant's jobs; a
    platform caller (no tenant in scope) sees every job on this HO."""
    tenant = database.active_tenant()
    with _lock:
        jobs = sorted(_jobs.values(), key=lambda j: j["started_at"], reverse=True)
        if tenant:
            jobs = [j for j in jobs if (j.get("tenant_id") or None) == tenant]
        return [dict(j) for j in jobs[:limit]]


def _running_job_kind(store_name):
    """Kind of job already running for this store, if any."""
    with _lock:
        for job in _jobs.values():
            if _job_is_store(job, store_name) and job["status"] == "running":
                return job["kind"]
    return None


def _resolve_store(store_name):
    # Not request-scoped (called from the auto-sync/evening-order background
    # loops as well as HTTP handlers already scoped by router._scope_tenant),
    # so the tenant must be resolved here too -- from the platform DB, which
    # needs no legacy-DB connection to answer. A no-op when _scope_tenant
    # already set it (per-request resolution wins; database.set_active_tenant
    # just gets called again with the same value).
    tenant_id = database.platform_tenant_id_by_store_name(store_name)
    if tenant_id:
        database.set_active_tenant(tenant_id)
    store = repository.get_store(store_name)
    if not store:
        raise ValueError(f"Store '{store_name}' is not configured in OrderNMC.Stores.")
    # An ambiguous name (.32 SMA) leaves no tenant in scope; the row itself
    # knows it, so jobs started for it are tagged with the right tenant.
    if not database.active_tenant() and store.get("tenant_id"):
        database.set_active_tenant(store["tenant_id"])
    # Agent-synced stores (NMV) legitimately have no branch server/database -- HO
    # never connects to them directly; their data arrives via the NMV Integration
    # agent. LAN stores still require a configured source DB (unchanged).
    if not is_agent_synced_store(store_name, store) and (
        not store["server_name"] or not store["database"]
    ):
        raise ValueError(
            f"Store '{store_name}' has no source server/database configured."
        )
    return store


# ----- Sync -------------------------------------------------------------------

def start_sync(store_name, tables=None, live_device_sync=True):
    """``live_device_sync=False`` (the auto-sync loop) copies whatever the store
    agent has already delivered to NEXORA_PLATFORM instead of first asking the
    device for a fresh full sync. Only meaningful for agent-synced stores."""
    store = _resolve_store(store_name)

    running = _running_job_kind(store_name)
    if running:
        raise ValueError(
            f"A {running} job is already running for '{store_name}'. Wait for it to finish."
        )

    plan = [(s, d) for s, d in sync_engine.TABLE_PLAN if not tables or s in tables]
    if not plan:
        raise ValueError("No known tables selected to sync.")

    # Agent-synced stores (NMV) have no branch to pull: their live data is in
    # NEXORA_PLATFORM.sync.* (delivered by the platform sync pipeline). Copy that
    # into central OrderNMC, filtered by the store's platform store_id.
    if is_agent_synced_store(store_name, store):
        store_id = database.platform_store_id(store["store_name"])
        if not store_id:
            raise ValueError(
                f"'{store_name}' has no platform store_id in NEXORA_PLATFORM.dbo.stores."
            )
        job_id = _new_job("sync", store_name, len(plan) + 1)
        threading.Thread(
            target=database.tenant_scoped(store, _run_agent_sync),
            args=(job_id, store, store_id, plan, live_device_sync),
            daemon=True,
        ).start()
        return job_id

    ok, error = repository.test_branch_connection(store)
    if not ok:
        raise ConnectionError(f"Failed to connect to {store['server_name']}: {error}")

    job_id = _new_job("sync", store_name, len(plan))
    threading.Thread(
        target=database.tenant_scoped(store, _run_sync), args=(job_id, store, plan), daemon=True
    ).start()
    return job_id


def _run_sync(job_id, store, plan):
    source_cs = order_process.database.branch_connection_string(
        store["server_name"], store["database"], store["username"], store["password"]
    )
    dest_cs = order_process.database.central_connection_string()

    tables, failed = [], []
    for index, (src, dest) in enumerate(plan):
        _update(job_id, step=index, message=f"Starting sync: {src}")
        try:
            rows, batch_errors = sync_engine.sync_table(
                source_cs, dest_cs, src, dest, store["store_name"]
            )
            if batch_errors:
                failed.append(src)
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "partial", "error": "; ".join(batch_errors)})
                _update(job_id, step=index + 1,
                        message=f"Partial: {src} -- {len(batch_errors)} batch(es) failed")
            else:
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "ok", "error": None})
                _update(job_id, step=index + 1,
                        message=f"Completed: {src} ({rows} rows)")
        except Exception as exc:
            # VB logged and carried on to the next table, so one bad table did not
            # abandon the rest. Same here -- but the job ends 'failed', because a
            # partial sync that reports success is how stale orders get placed.
            logger.exception("legacy sync failed for %s", src)
            failed.append(src)
            tables.append({"table": src, "destination": dest, "rows": 0,
                           "status": "error", "error": str(exc)})
            _update(job_id, step=index + 1, message=f"Error syncing {src}: {exc}")

    status = "failed" if failed else "completed"
    try:
        repository.mark_sync_result(
            store["store_name"], "SUCCESS" if not failed else "FAILED"
        )
    except Exception:
        logger.exception("could not update Stores.LastSyncStatus")

    warning = None
    try:
        warning = repository.stale_sale_bill_warning(store["store_name"])
    except Exception:
        logger.exception("could not check last sale bill freshness")

    _update(
        job_id,
        status=status,
        result={"tables": tables},
        error=(f"{len(failed)} table(s) failed: {', '.join(failed)}" if failed else None),
        warning=warning,
        message=("Sync completed." if not failed
                 else f"Sync finished with {len(failed)} failed table(s)."),
        finished_at=datetime.datetime.now(),
    )


# ----- Order Process ----------------------------------------------------------

class QtyCheckConfirmationRequired(ValueError):
    """More than one qty_check=1/status=0 product exists on the current-date
    order (pending supplier assignment) -- this is a WARNING, not a lock:
    processing is never permanently blocked by it. The caller must either
    not have more than one such product, or explicitly pass confirmed=True
    (with a matching confirmed_order_id/confirmed_count) to acknowledge the
    warning and proceed -- this is an ordinary confirmation, not a
    privileged action; it requires no special authorization."""
    def __init__(self, order_id, count, sample):
        self.order_id = order_id
        self.count = count
        self.sample = sample
        super().__init__(
            f"{count} products are pending supplier assignment for order '{order_id}'. "
            "Confirm Order & Process to continue."
        )


class StaleCurrentOrder(ValueError):
    """The store's latest order exists but was not generated today (see
    repository.current_date_order) -- there is no current-date order to
    validate pending rows against. This is a WARNING, not a lock, matching
    QtyCheckConfirmationRequired's shape: the caller must either pass
    confirmed=True to acknowledge and proceed anyway (the operator has
    looked and decided a fresh order is fine despite the stale one), or
    investigate first (e.g. via Compare Previous Order)."""
    def __init__(self, reason):
        self.reason = reason
        super().__init__(f"{reason} Confirm Order & Process to continue anyway.")


def _set_fast_override(store_name, fast_rule, min_days=None, max_days=None, top_n=None):
    """A manual run's one-off Fast-mover on/off (None = the store setting)
    and its own fast min / max days and top-N (None = the saved values)."""
    if fast_rule is None and (min_days is not None or max_days is not None):
        fast_rule = True  # days are only typed with the box ticked
    try:
        from modules.legacy_order import fast_mover
        fast_mover.set_run_override(store_name, fast_rule, min_days, max_days, top_n)
    except Exception:  # noqa: BLE001 - the order runs on the store setting
        logger.exception("fast-mover override not set for %s", store_name)


def start_order_process(store_name, min_days=None, max_days=None, mode="local",
                         confirmed=False,
                         confirmed_order_id=None, confirmed_count=None,
                         confirmed_stale_order=False, engine=None, recency_days=None,
                         compare_today_previous=None, last_bill=None, last_grn=None,
                         compare_mode=None, trigger="manual", require_today_bill=False, notify_group=True,
                         fast_rule=None, fast_min_days=None, fast_max_days=None, fast_top_n=None):
    """recency_days: only products sold in the last N days are ordered (the
    store's Order settings); None = default_recency_days(store_name).
    last_bill/last_grn: the store's last sale bill and last GRN as the
    operator reads them off the POS. After the pre-order sync both must be in
    OrderNMC (repository.check_order_checkpoint), or the order is not
    generated. None = no check (the evening order, older clients).
    compare_today_previous: after the order is generated, run Compare against
    the store's earlier order from TODAY (skipped when there is none); None =
    the store's saved setting (rulebook_order.get_compare_today).
    confirmed_order_id/confirmed_count are the caller's claim about WHICH
    order/count it is acknowledging, purely to satisfy requirement 8
    ("revalidate ... require renewed confirmation if the relevant state has
    changed") -- they are an assertion that gets compared against a fresh
    server-side recompute below, never trusted as the count itself.
    confirmed is the caller's acknowledgement of the pending-supplier-
    assignment warning; this is an ordinary confirmation (any authenticated
    caller may set it), not a privileged override.
    confirmed_stale_order is a SEPARATE flag acknowledging the stale-
    current-order warning (StaleCurrentOrder) -- kept independent of
    `confirmed` so confirming one warning never silently waves through the
    other; a caller who hits both must see and confirm each in turn.
    trigger: "manual" (default -- a person clicked Generate/Continue, or the
    PM's Order Entry) records LastManualOrderAt so the evening schedule skips
    this store for the rest of today instead of generating a second order on
    top of it; evening_order.run_stores passes trigger="evening" so its own
    runs don't record themselves as a manual run."""
    checkpoint = repository.normalize_checkpoint(last_bill, last_grn)
    # require_today_bill (the morning auto order): after the sync, a sale bill
    # dated today must be in SaleInformation, or no order is generated.
    if require_today_bill and not checkpoint[0]:
        checkpoint = (repository.TODAY_BILL, checkpoint[1])
    store = _resolve_store(store_name)
    warehouse = is_warehouse_store(store_name)
    agent_synced = is_agent_synced_store(store_name, store)
    if trigger == "manual":
        from modules.legacy_order import rulebook_order as _rb
        try:
            _rb.mark_manual_order(store["store_name"])
        except Exception:
            logger.exception("could not record the manual Order Process marker for %s", store_name)
    # Engine: this run's choice, else the store's setting (default RULEBOOK).
    # Both engines stay available; neither replaces the other.
    from modules.legacy_order import rulebook_order
    engine = str(engine).upper() if engine else rulebook_order.get_store_engine(store["store_name"])
    if engine not in rulebook_order.ENGINES:
        raise ValueError(f"Engine must be one of {', '.join(rulebook_order.ENGINES)}.")
    store["engine"] = engine
    if fast_min_days is not None or fast_max_days is not None or fast_top_n is not None:
        from modules.legacy_order import fast_mover
        # Refuse a bad pair now (max below min) instead of skipping the rule mid-order.
        fast_mover.run_days(fast_mover.get_settings(store["store_name"]), fast_min_days, fast_max_days, fast_top_n)
    # Compare mode (rulebook_order.COMPARE_MODES): this run's choice, else the
    # legacy on/off flag (on = TODAY), else the store's saved mode.
    if compare_mode:
        compare_mode = str(compare_mode).upper()
        if compare_mode not in rulebook_order.COMPARE_MODES:
            raise ValueError(f"Compare mode must be one of {', '.join(rulebook_order.COMPARE_MODES)}.")
    elif compare_today_previous is not None:
        compare_mode = "TODAY" if compare_today_previous else "NONE"
    else:
        try:
            compare_mode = rulebook_order.get_compare_mode(store["store_name"])
        except Exception:
            logger.exception("could not read the compare mode for %s", store_name)
            compare_mode = "NONE"
    compare_today_previous = compare_mode

    # Warehouse Min/Max default to the warehouse profile (not the retail 13/18),
    # unless the store has its own saved Min/Max/Recency (owner request:
    # settable per-store defaults, not just a per-run manual override).
    saved_defaults = rulebook_order.get_order_defaults(store["store_name"])
    default_min = WAREHOUSE_MIN_DAYS if warehouse else DEFAULT_MIN_DAYS
    default_max = WAREHOUSE_MAX_DAYS if warehouse else DEFAULT_MAX_DAYS
    default_min = saved_defaults["min_days"] if saved_defaults["min_days"] is not None else default_min
    default_max = saved_defaults["max_days"] if saved_defaults["max_days"] is not None else default_max
    min_days = default_min if min_days is None else min_days
    max_days = default_max if max_days is None else max_days
    if min_days <= 0 or max_days <= 0:
        raise ValueError("Min days and max days must be positive.")
    if min_days > max_days:
        raise ValueError("Min days cannot be greater than max days.")
    if recency_days is None:
        recency_days = saved_defaults["recency_days"]
    recency_days = default_recency_days(store_name) if recency_days is None else recency_days
    if recency_days <= 0:
        raise ValueError("Recency days must be positive.")
    if mode not in ("local", "remote", "nexora"):
        raise ValueError("Mode must be 'local', 'remote', or 'nexora'.")
    # The warehouse query (order_warehouse.sql) is StoreName-scoped and can
    # only read the central copy -- there is no branch-schema equivalent, so
    # "remote" is forced down to "local" for a warehouse (Remote live would
    # be a silent no-op, since the branch DB has no StoreName column at all).
    # "nexora" is NOT force-downgraded here: it stays "nexora" so the
    # platform-sync-then-order dispatch below still runs the relay before
    # order_process reads the (same) central copy warehouse always reads --
    # Nexora live is fully compatible with a warehouse store, Remote live
    # structurally is not.
    if warehouse and mode == "remote":
        mode = "local"

    running = _running_job_kind(store_name)
    if running:
        raise ValueError(
            f"A {running} job is already running for '{store_name}'. Wait for it to finish."
        )

    # Agent-synced stores (NMV) have no branch to pull and no operator ever
    # directly works their grids between runs the way an on-LAN store's
    # operator does -- there's nothing for the stale-order/pending-supplier-
    # assignment WARNINGS to be protecting against here, so both are skipped
    # outright for this path (owner-simplified 2026-10-23: "remove gate
    # just internet connect store first sync to nexora_platform then that to
    # ordernmc then generate order no more confusion"). Their live data
    # lands in NEXORA_PLATFORM.sync.* via the platform sync pipeline, so
    # Order Process begins with a fresh platform->central copy (filtered by
    # store_id) and then generates the order against the central copy --
    # mirroring the LAN path's sync-then-order shape, just with a different
    # sync source and no confirmation gates. LAN stores keep both warnings
    # and the branch path below.
    if agent_synced:
        store_id = database.platform_store_id(store["store_name"])
        if not store_id:
            raise ValueError(
                f"'{store_name}' has no platform store_id in NEXORA_PLATFORM.dbo.stores."
            )
        plan = list(sync_engine.TABLE_PLAN)
        job_id = _new_job("order", store_name, len(plan) + 4)
        _update(job_id, trigger=trigger, min_days=min_days, notify_group=notify_group)
        _set_fast_override(store_name, fast_rule, fast_min_days, fast_max_days, fast_top_n)
        threading.Thread(
            target=database.tenant_scoped(store, _run_agent_sync_then_order),
            args=(job_id, store, store_id, plan, min_days, max_days, mode,
                  warehouse, recency_days, compare_today_previous, checkpoint),
            kwargs={"trigger": trigger},
            daemon=True,
        ).start()
        return job_id

    # Current-date order check: if this store already has an order, it must
    # be provably today's (see repository.current_date_order) before the Qty
    # Check gate below is allowed to treat its pending rows as live. A store
    # with no order yet is fine (nothing to validate); a store whose latest
    # order is from a previous day and was simply never regenerated is NOT --
    # silently falling back to that stale order's pending count would let a
    # leftover/forgotten order be reprocessed as if it were today's.
    #
    # This is a WARNING (confirm-and-proceed), not a hard lock: confirmed=True
    # acknowledges it and skips straight to generating a fresh order, same
    # shape as the pending-supplier-assignment warning below. There is no
    # order_id/count to revalidate here (unlike that warning) since a stale
    # order never becomes "current" between the dialog opening and the
    # retry -- only a NEW order process run changes that state, and this
    # very call is that run.
    #
    # Owner ruling 2026-10-26: ONE warning only. Confirming either dialog
    # (stale order, or pending supplier assignment) acknowledges both and
    # goes straight to processing -- chaining a second warning after
    # "Continue" made it look like Continue did nothing.
    if not (confirmed_stale_order or confirmed):
        try:
            repository.require_current_date_order_if_any(store_name)
        except repository.NoCurrentDateOrder as exc:
            raise StaleCurrentOrder(str(exc)) from exc

    # Pending-supplier-assignment WARNING (not a lock): more than one
    # qty_check=1/status=0 product on the current-date order requires
    # confirmation to proceed. Recomputed here fresh every call (never
    # trusted from the request alone) so a stale preview, a direct API call
    # that skipped the preview endpoint, or state that changed between the
    # dialog opening and Order & Process being clicked all get caught:
    # confirmed_order_id/confirmed_count (the dialog's own snapshot) must
    # still match the live order_id/count, or the caller must re-fetch and
    # reconfirm (requirement: "require renewed confirmation if the relevant
    # state has changed").
    #
    # Skipped once the stale-order warning was confirmed (single warning --
    # see above).
    if not confirmed_stale_order:
        order_id, count, sample = repository.qty_check_confirmation_count(store_name)
        if order_id is not None and count > 1:
            if not confirmed or confirmed_order_id != order_id or confirmed_count != count:
                raise QtyCheckConfirmationRequired(order_id, count, sample)

    # "Nexora live" (mode == "nexora"): a manual, per-run choice for a LAN
    # store that is NOT agent-synced -- reuses the same platform-sync ->
    # central-order pipeline as the agent_synced branch above
    # (sync_engine.platform_query_for_table via _run_platform_sync), but as
    # a one-off read source, not a permanent migration. Placed AFTER the two
    # warning checks above (stale-order, pending-supplier-assignment) so
    # this manual mode still goes through them, unlike the agent_synced
    # branch which the owner explicitly simplified to skip both -- Nexora
    # mode is an operator-initiated run on a store someone is actively
    # working, not an unattended agent store. No branch connection test
    # (test_branch_connection below is LAN-only): there is no branch pull in
    # this mode. live_device_sync=False: no device agent to trigger-and-wait
    # for on a LAN store -- this reads whatever is already in
    # NEXORA_PLATFORM.sync.* from that store's existing sync pipeline.
    if mode == "nexora":
        store_id = database.platform_store_id(store["store_name"])
        if not store_id:
            raise ValueError(
                f"'{store_name}' has no platform store_id in NEXORA_PLATFORM.dbo.stores."
            )
        plan = list(sync_engine.TABLE_PLAN)
        job_id = _new_job("order", store_name, len(plan) + 4)
        _update(job_id, trigger=trigger, min_days=min_days, notify_group=notify_group)
        _set_fast_override(store_name, fast_rule, fast_min_days, fast_max_days, fast_top_n)
        threading.Thread(
            target=database.tenant_scoped(store, _run_agent_sync_then_order),
            args=(job_id, store, store_id, plan, min_days, max_days, mode,
                  warehouse, recency_days, compare_today_previous, checkpoint),
            kwargs={"live_device_sync": False, "trigger": trigger},
            daemon=True,
        ).start()
        return job_id

    # Order Process always begins with a fresh full branch sync.
    ok, error = repository.test_branch_connection(store)
    if not ok:
        raise ConnectionError(f"Failed to connect to {store['server_name']}: {error}")

    plan = list(sync_engine.TABLE_PLAN)
    job_id = _new_job("order", store_name, len(plan) + 3)
    _update(job_id, trigger=trigger, min_days=min_days, notify_group=notify_group)
    _set_fast_override(store_name, fast_rule, fast_min_days, fast_max_days, fast_top_n)
    threading.Thread(
        target=database.tenant_scoped(store, _run_sync_then_order),
        args=(job_id, store, plan, min_days, max_days, mode, warehouse, recency_days,
              compare_today_previous, checkpoint),
        kwargs={"trigger": trigger},
        daemon=True,
    ).start()
    return job_id


# Compare modes that run a compare after the order is generated (same set as
# rulebook_order.COMPARING_MODES; not imported here, rulebook_order is only
# imported lazily in this module).
_COMPARING_MODES = ("PREVIOUS_PENDING", "TODAY", "PENDING_LIST", "TODAY_PENDING")


def _compare_for_mode(job_id, store_name, mode):
    """PREVIOUS_PENDING: the original VB compare with the store's previous
    order; TODAY: every earlier order of today (see below); PENDING_LIST:
    the PM's pending list; TODAY_PENDING: today's earlier orders, then the
    pending list (only lines today's compare left open are touched)."""
    if mode == "PENDING_LIST":
        return _compare_pending_list(job_id, store_name)
    if mode == "TODAY_PENDING":
        today = _compare_todays_previous(job_id, store_name)
        pending = _compare_pending_list(job_id, store_name)
        return {**today, "pending": pending,
                "affected_rows": (today.get("affected_rows") or 0) + (pending.get("affected_rows") or 0)}
    if mode != "PREVIOUS_PENDING":
        return _compare_todays_previous(job_id, store_name)
    try:
        previous = repository.latest_previous_order_id(store_name)
        if previous is None:
            _update(job_id, message="Compare skipped: no previous order.")
            return {"order_id": None, "order_ids": [], "affected_rows": 0}
        compared = repository.compare_previous_order(store_name, previous)
        _update(job_id, message=f"Compared with the previous order {previous} ({compared['affected_rows']} row updates).")
        return {**compared, "order_ids": [previous]}
    except Exception as exc:
        logger.exception("compare with the previous order failed for %s", store_name)
        _update(job_id, message=f"Compare with the previous order failed: {exc}")
        return {"order_id": None, "order_ids": [], "affected_rows": 0, "error": str(exc)}


def _compare_pending_list(job_id, store_name):
    """Compare the order just generated with the store's pending list
    (repository.compare_pending_list). Like the other compares, a failure is
    logged on the job but never fails it."""
    try:
        res = repository.compare_pending_list(store_name)
        if not res["pending_products"]:
            _update(job_id, message="Pending list compare skipped: the pending list is empty.")
        else:
            _update(job_id, message=f"Compared with the pending list ({res['pending_products']} products): "
                                    f"{res['covered']} covered, {res['reduced']} reduced.")
        return res
    except Exception as exc:
        logger.exception("compare with the pending list failed for %s", store_name)
        _update(job_id, message=f"Compare with the pending list failed: {exc}")
        return {"affected_rows": 0, "error": str(exc)}


def _compare_todays_previous(job_id, store_name):
    """Compare the order just generated with EVERY earlier order the store
    generated TODAY (VB CompareOrderManagement rules, repository.
    compare_previous_order), oldest first, so a product decided in several of
    them keeps the newest decision. Never compares across days: the day's
    first order is left as generated (owner ruling 2026-11-05). A failure is
    logged on the job but never fails it -- the order itself is already
    generated. order_id in the result is the newest one compared."""
    try:
        previous = repository.todays_previous_order_ids(store_name)
        label = "today's earlier order"
        if not previous:
            _update(job_id, message="Compare skipped: no earlier order today.")
            return {"order_id": None, "order_ids": [], "affected_rows": 0}
        affected = 0
        for order_id in previous:
            affected += repository.compare_previous_order(store_name, order_id)["affected_rows"]
        _update(job_id, message=f"Compared with {label}{'s' if len(previous) > 1 else ''} "
                                f"{', '.join(map(str, previous))} ({affected} row updates).")
        return {"store_name": store_name, "order_id": previous[-1], "order_ids": previous,
                "affected_rows": affected}
    except Exception as exc:
        logger.exception("compare with today's previous order failed for %s", store_name)
        _update(job_id, message=f"Compare with today's previous order failed: {exc}")
        return {"order_id": None, "affected_rows": 0, "error": str(exc)}


def _run_sync_then_order(job_id, store, plan, min_days, max_days, mode,
                         is_warehouse=False, recency_days=10, compare_today=False,
                         checkpoint=None, trigger="manual"):
    """One durable job: full sync must succeed before order generation."""
    source_cs = order_process.database.branch_connection_string(
        store["server_name"], store["database"], store["username"], store["password"]
    )
    dest_cs = order_process.database.central_connection_string()
    tables, failed = [], []

    for index, (src, dest) in enumerate(plan):
        _update(job_id, step=index, message=f"Syncing {src} before order process...")
        try:
            rows, batch_errors = sync_engine.sync_table(
                source_cs, dest_cs, src, dest, store["store_name"]
            )
            if batch_errors:
                failed.append(src)
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "partial", "error": "; ".join(batch_errors)})
            else:
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "ok", "error": None})
            _update(job_id, step=index + 1, message=f"Synced {src} ({rows} rows).")
        except Exception as exc:
            logger.exception("pre-order sync failed for %s", src)
            failed.append(src)
            tables.append({"table": src, "destination": dest, "rows": 0,
                           "status": "error", "error": str(exc)})
            _update(job_id, step=index + 1, message=f"Error syncing {src}: {exc}")

    try:
        repository.mark_sync_result(store["store_name"], "FAILED" if failed else "SUCCESS")
    except Exception:
        logger.exception("could not update Stores.LastSyncStatus")

    warning = None
    try:
        warning = repository.stale_sale_bill_warning(store["store_name"])
    except Exception:
        logger.exception("could not check last sale bill freshness")

    if failed:
        _update(
            job_id, status="failed", result={"tables": tables},
            error=f"Order process stopped because sync failed: {', '.join(failed)}",
            warning=warning,
            message="Pre-order sync failed. Order generation was not started.",
            finished_at=datetime.datetime.now(),
        )
        return

    ok, check = _check_checkpoint(job_id, store["store_name"], checkpoint)
    if not ok:
        _update(
            job_id, status="failed", result={"tables": tables, "checkpoint": check},
            error=check["message"], warning=warning,
            message="Order not generated: the last bill / last GRN was not found after sync.",
            finished_at=datetime.datetime.now(),
        )
        return

    base_step = len(plan)
    step = {"n": 0}

    def report(message):
        step["n"] += 1
        _update(job_id, step=min(base_step + step["n"], base_step + 3), message=message)

    try:
        _update(job_id, step=base_step, message="Sync completed. Starting order process...")
        result = order_process.run_order_process(
            store, min_days, max_days, mode, report,
            is_warehouse=is_warehouse, recency_days=recency_days, trigger=trigger,
        )
        result["tables"] = tables
        result["checkpoint"] = check
        if compare_today in _COMPARING_MODES:
            result["compare"] = _compare_for_mode(job_id, store["store_name"], compare_today)
        _update(
            job_id, status="completed", step=base_step + 3, result=result,
            warning=warning,
            message=f"Sync and order processing completed ({result['rows']} rows).",
            finished_at=datetime.datetime.now(),
        )
        _push_to_mirrors(store["store_name"], job_id)
    except Exception as exc:
        logger.exception("legacy order process failed after sync")
        _update(
            job_id, status="failed", result={"tables": tables}, error=str(exc),
            warning=warning,
            message=f"Sync completed, but order processing failed: {exc}",
            finished_at=datetime.datetime.now(),
        )


# ----- Agent-synced sync (platform sync.* -> central OrderNMC) ----------------

def _run_platform_sync(job_id, store, store_id, plan, live_device_sync=True):
    """Trigger a live device sync, wait for it to land in NEXORA_PLATFORM.sync.*,
    then copy it (filtered by store_id) into central OrderNMC, reusing the
    legacy sync engine's watermark + StoreName stamp + MERGE.

    Returns (tables, failed). Raises DeviceSyncTimeout/DeviceSyncFailed if the
    device never completes the live sync -- the caller must treat that as a
    hard job failure, not fall back to whatever stale data is already in
    sync.*.
    """
    # HO base rule: correct this node's clock from internet time before syncing
    # (the agent's signed pulls and every SYSUTCDATETIME stamp depend on it).
    try:
        from modules.ho_ops.clock import ensure_ho_clock
        ensure_ho_clock(reason="before-sync")
    except Exception:
        logger.exception("pre-sync clock check failed (continuing)")

    if live_device_sync:
        device_sync.trigger_and_wait(
            store_id, store["store_name"],
            on_progress=lambda message: _update(job_id, step=0, message=message),
        )

    dest_cs = database.central_connection_string()
    platform_cs = database.platform_connection_string()
    tables, failed = [], []
    for index, (src, dest) in enumerate(plan):
        _update(job_id, step=index + 1, message=f"Syncing {src} from platform sync.* ...")
        try:
            rows, batch_errors = sync_engine.sync_table(
                platform_cs, dest_cs, src, dest, store["store_name"], store_id=store_id
            )
            if batch_errors:
                failed.append(src)
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "partial", "error": "; ".join(batch_errors)})
            else:
                tables.append({"table": src, "destination": dest, "rows": rows,
                               "status": "ok", "error": None})
            _update(job_id, step=index + 2, message=f"Synced {src} ({rows} rows).")
        except Exception as exc:
            logger.exception("platform sync failed for %s", src)
            failed.append(src)
            tables.append({"table": src, "destination": dest, "rows": 0,
                           "status": "error", "error": str(exc)})
            _update(job_id, step=index + 2, message=f"Error syncing {src}: {exc}")

    try:
        repository.mark_sync_result(store["store_name"], "FAILED" if failed else "SUCCESS")
    except Exception:
        logger.exception("could not update Stores.LastSyncStatus")
    return tables, failed


def _run_agent_sync(job_id, store, store_id, plan, live_device_sync=True):
    """Sync-only job for an agent-synced store (the /sync trigger)."""
    try:
        tables, failed = _run_platform_sync(job_id, store, store_id, plan, live_device_sync)
    except (device_sync.DeviceSyncTimeout, device_sync.DeviceSyncFailed) as exc:
        _update(
            job_id, status="failed", result=None, error=str(exc),
            message=f"Live device sync did not complete: {exc}",
            finished_at=datetime.datetime.now(),
        )
        return
    total = sum(t["rows"] for t in tables)
    warning = None
    try:
        warning = repository.stale_sale_bill_warning(store["store_name"])
    except Exception:
        logger.exception("could not check last sale bill freshness")
    _update(
        job_id,
        status=("failed" if failed else "completed"),
        result={"tables": tables},
        error=(f"{len(failed)} table(s) failed: {', '.join(failed)}" if failed else None),
        warning=warning,
        message=("Sync completed." if not failed
                 else f"Sync finished with {len(failed)} failed table(s)."),
        finished_at=datetime.datetime.now(),
    )


def _run_agent_sync_then_order(job_id, store, store_id, plan, min_days, max_days,
                               mode, is_warehouse=False, recency_days=10, compare_today=False,
                               checkpoint=None, live_device_sync=True, trigger="manual"):
    """One durable job for an agent-synced store: platform sync must succeed
    before order generation (same guarantee as the LAN sync-then-order path).

    live_device_sync=False is the "Nexora live" manual mode on a LAN store
    (service.start_order_process's mode == "nexora" branch): there is no
    device agent to trigger-and-wait for, so this just copies whatever is
    already in NEXORA_PLATFORM.sync.* for that store into central OrderNMC
    before generating the order.
    """
    try:
        tables, failed = _run_platform_sync(job_id, store, store_id, plan, live_device_sync)
    except (device_sync.DeviceSyncTimeout, device_sync.DeviceSyncFailed) as exc:
        _update(
            job_id, status="failed", result=None, error=str(exc),
            message=f"Live device sync did not complete. Order generation was not started: {exc}",
            finished_at=datetime.datetime.now(),
        )
        return

    warning = None
    try:
        warning = repository.stale_sale_bill_warning(store["store_name"])
    except Exception:
        logger.exception("could not check last sale bill freshness")

    if failed:
        _update(
            job_id, status="failed", result={"tables": tables},
            error=f"Order process stopped because sync failed: {', '.join(failed)}",
            warning=warning,
            message="Platform sync failed. Order generation was not started.",
            finished_at=datetime.datetime.now(),
        )
        return

    ok, check = _check_checkpoint(job_id, store["store_name"], checkpoint)
    if not ok:
        _update(
            job_id, status="failed", result={"tables": tables, "checkpoint": check},
            error=check["message"], warning=warning,
            message="Order not generated: the last bill / last GRN was not found after sync.",
            finished_at=datetime.datetime.now(),
        )
        return

    base_step = len(plan) + 1
    step = {"n": 0}

    def report(message):
        step["n"] += 1
        _update(job_id, step=min(base_step + step["n"], base_step + 3), message=message)

    try:
        _update(job_id, step=base_step, message="Sync completed. Starting order process...")
        result = order_process.run_order_process(
            store, min_days, max_days, mode, report,
            is_warehouse=is_warehouse, is_agent_synced=True, recency_days=recency_days,
            trigger=trigger,
        )
        result["tables"] = tables
        result["checkpoint"] = check
        if compare_today in _COMPARING_MODES:
            result["compare"] = _compare_for_mode(job_id, store["store_name"], compare_today)
        _update(
            job_id, status="completed", step=base_step + 3, result=result,
            warning=warning,
            message=f"Sync and order processing completed ({result['rows']} rows).",
            finished_at=datetime.datetime.now(),
        )
        _push_to_mirrors(store["store_name"], job_id)
    except Exception as exc:
        logger.exception("agent order process failed after sync")
        _update(
            job_id, status="failed", result={"tables": tables}, error=str(exc),
            warning=warning,
            message=f"Sync completed, but order processing failed: {exc}",
            finished_at=datetime.datetime.now(),
        )


# ----- Stock Update (internal supplier distribution) --------------------------

def start_stock_update(store_name, source_store_name="NMW"):
    """Push ``source_store_name``'s own branch stock into this store's
    SupplierStock rows (central OrderNMC.SupplierStock), same as running the
    Excel import but sourced live from the HO branch instead of a file."""
    store = _resolve_store(store_name)
    if store_name == source_store_name:
        raise ValueError(f"'{store_name}' is the source store; nothing to update.")
    source_store = _resolve_store(source_store_name)
    if not store["ho_code"]:
        raise ValueError(
            f"'{store_name}' has no Ho_code configured in dbo.Stores -- "
            f"don't know what supplier code its own order screen uses for {source_store_name}."
        )

    running = _running_job_kind(store_name)
    if running:
        raise ValueError(
            f"A {running} job is already running for '{store_name}'. Wait for it to finish."
        )

    # Agent-synced source (e.g. SHP) has no direct-SQL branch connection HO
    # can reach -- its stock is read from the central sync copy instead (see
    # order_process.refresh_warehouse_stock), so there is nothing to pre-flight.
    if (source_store.get("connection_type") or "").upper() != "AGENT":
        ok, error = repository.test_branch_connection(source_store)
        if not ok:
            raise ConnectionError(f"Failed to connect to source store '{source_store_name}': {error}")

    job_id = _new_job("stock", store_name, 2)
    threading.Thread(
        target=database.tenant_scoped(store, _run_stock_update), args=(job_id, store, source_store), daemon=True
    ).start()
    return job_id


def _run_stock_update(job_id, store, source_store):
    try:
        _update(job_id, step=0, message=f"Reading stock from {source_store['store_name']}...")
        inserted, matched = order_process.refresh_warehouse_stock(
            store, source_store["store_name"],
            on_progress=lambda msg: _update(job_id, step=1, message=msg),
            wait_for_sync=True,
        )
        _update(
            job_id, status="completed", step=2,
            result={"rows": inserted, "matched": matched, "source_store": source_store["store_name"], "supplier_code": store["ho_code"]},
            message=f"Supplier stock updated ({inserted} rows from {source_store['store_name']}, {matched} product_mapping matches, filed as supplier '{store['ho_code']}').",
            finished_at=datetime.datetime.now(),
        )
    except Exception as exc:
        logger.exception("legacy stock update failed")
        _update(
            job_id, status="failed", error=str(exc),
            message=f"Stock update failed: {exc}",
            finished_at=datetime.datetime.now(),
        )


def start_stock_update_all(source_store_name=None):
    """Push the warehouse's stock into EVERY other active store of the
    current tenant's SupplierStock in one click (e.g. SHP -> SMA/SMF/SMG for
    the SMS tenant), instead of running "Stock update only" once per store.

    source_store_name is optional: when omitted, it's resolved the same way
    order_process.refresh_warehouse_stock already resolves the per-tenant
    warehouse for the AUTOMATIC per-order-process refresh (see
    order_process._warehouse_stock_source_for), so this button and the
    automatic refresh always agree on which store is "the warehouse" for the
    tenant currently in scope -- no separate NMW-only default to drift out of
    sync with SMS's SHP.

    Launches one independent job per target store (same job kind/shape as
    start_stock_update), skipping stores that already have a job running and
    the source store itself. Returns the list of job_ids started plus any
    stores skipped and why, so the UI can show a single combined result
    instead of the caller having to loop over /stock-update itself.
    """
    stores = [s for s in repository.list_stores(active_only=True)]
    if not source_store_name:
        warehouses = [s for s in stores if is_warehouse_store(s["store_name"])]
        if not warehouses:
            raise ValueError("No warehouse store is configured for this tenant.")
        source_store_name = warehouses[0]["store_name"]

    started = []
    skipped = []
    for store in stores:
        store_name = store["store_name"]
        if store_name == source_store_name:
            continue
        running = _running_job_kind(store_name)
        if running:
            skipped.append({"store_name": store_name, "reason": f"A {running} job is already running."})
            continue
        # Captured before the job starts (and before its delete+reinsert), so
        # the caller can show a real before/after count per store even though
        # each push runs on its own background thread.
        before_count = repository.supplier_stock_count(store_name, store["ho_code"]) if store["ho_code"] else None
        try:
            job_id = start_stock_update(store_name, source_store_name)
        except (ValueError, ConnectionError) as exc:
            skipped.append({"store_name": store_name, "reason": str(exc)})
            continue
        started.append({"store_name": store_name, "job_id": job_id, "supplier_code": store["ho_code"], "before_count": before_count})

    return {"source_store": source_store_name, "started": started, "skipped": skipped}


def _prewarm_qty_check(store_name):
    from modules.legacy_order import database as _database, repository as _repository

    tenant = _database._active_tenant_id.get()

    def run():
        token = _database.set_active_tenant(tenant)
        try:
            _repository.qty_check_rows(store_name)
        except Exception:
            logger.exception("qty-check warm-up failed for %s", store_name)
        finally:
            _database.reset_active_tenant(token)

    threading.Thread(target=run, name=f"qty-check-warm-{store_name}", daemon=True).start()


def _push_to_mirrors(store_name, job_id=None):
    """A finished order goes to every remote OrderNMC that carries this store
    on the agent's next pull (OrderNMC mirror), instead of after the next
    change-detection pass. Best effort: never fails the order job. A store
    with no remote OrderNMC has no mirror target, so nothing is sent."""
    try:
        from modules.ordernmc_mirror import service as mirror_service

        pushed = mirror_service.push_for_store(store_name)
        if pushed and job_id:
            _log(job_id, f"Sent to {len(pushed)} remote OrderNMC on its next pull.")
    except Exception:
        logger.exception("could not push %s to the OrderNMC mirror", store_name)
    # Warm Qty Check now, so the first PM / app that opens it after the order is
    # built reads a hot result instead of paying the cold PurchaseTrans cost.
    try:
        _prewarm_qty_check(store_name)
    except Exception:
        logger.exception("could not queue the qty-check warm-up for %s", store_name)
    # A completed order (always called with its job_id): the summary image to the
    # store's linked WhatsApp group (order_notice.py; best effort, own thread).
    # The router also calls this without a job_id whenever a supplier assignment
    # changes; that is not a new order and must never re-send the image (it sent
    # 18 copies to one group in a few minutes on 2026-11-29).
    if not job_id:
        return
    try:
        from modules.legacy_order import order_notice

        order_notice.send_async(store_name, job_id)
    except Exception:
        logger.exception("could not queue the order summary image for %s", store_name)


def _run_order(job_id, store, min_days, max_days, mode, is_warehouse=False,
               is_agent_synced=False, recency_days=10):
    step = {"n": 0}

    def report(message):
        step["n"] += 1
        _update(job_id, step=min(step["n"], 3), message=message)

    try:
        result = order_process.run_order_process(
            store, min_days, max_days, mode, report,
            is_warehouse=is_warehouse, is_agent_synced=is_agent_synced,
            recency_days=recency_days,
        )
        _update(
            job_id,
            status="completed",
            step=3,
            result=result,
            message=f"Order processing completed ({result['rows']} rows).",
            finished_at=datetime.datetime.now(),
        )
        _push_to_mirrors(store["store_name"], job_id)
    except Exception as exc:
        logger.exception("legacy order process failed")
        _update(
            job_id,
            status="failed",
            error=str(exc),
            message=f"Order processing failed: {exc}",
            finished_at=datetime.datetime.now(),
        )
