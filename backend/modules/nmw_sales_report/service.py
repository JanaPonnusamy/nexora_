from fastapi import HTTPException

from dependencies.auth import has_full_access
from dependencies.store_scope import is_salesman_only
import logging

from modules.nmw_sales_report import bill_check, reconcile as _reconcile, repository

logger = logging.getLogger(__name__)


def _role_names(user):
    return [str(r or "").strip().lower() for r in (user.get("role_names") or [])]


def _actor(user):
    return user.get("username") or user.get("sub")


def is_checker(user, nmw_store_id):
    """The godown: super admin, or any login assigned to the NMW warehouse
    store itself (whatever its role -- the godown's own login is a salesman
    one). Checks bills, marks mistakes and dispatches them to the stores."""
    if is_super_admin(user):
        return True
    return bool(nmw_store_id) and nmw_store_id in set(repository.user_store_ids(user.get("sub")))


def _require_checker(user, tenant_id):
    nmw_store_id = repository.get_nmw_store_id(tenant_id)
    if not nmw_store_id:
        raise HTTPException(status_code=404, detail="Warehouse store (NMW) not found for this tenant.")
    if not is_checker(user, nmw_store_id):
        raise HTTPException(status_code=403, detail="Only the NMW godown logins can check and dispatch bills.")
    return nmw_store_id


def _assert_can_view(user):
    """Who may see the NMW dispatch-bill LIST: every branch/store login keeps
    its store-scoped view (owner ruling 2026-10-03: "all branches must see the
    NMW stock list"). Only pure salesman logins are barred outright. The
    per-product DETAILS inside a bill are gated separately — see
    _assert_can_view_details(). Guards list_bills()."""
    if is_salesman_only(user):
        raise HTTPException(status_code=403, detail="Salesman logins cannot view NMW dispatch bills.")


def _assert_can_view_details(user):
    """Who may drill into a bill's product/line-item DETAILS (and purchase-entry
    drill-down, and the Excel/CSV export): super-admin / HO plus purchase-manager
    logins on their own stores -- see can_view_details(). PM store scope is
    enforced in get_bill_items() / get_purchase_entry(). Guards both."""
    if not can_view_details(user):
        raise HTTPException(
            status_code=403,
            detail="NMW product details are restricted to super-admin / HO / purchase-manager logins.",
        )


def is_super_admin(user):
    # SUPER_ADMIN / PLATFORM_OWNER (via has_full_access) plus the display-name
    # 'SuperAdmin' variant that lives in dbo.roles.
    if has_full_access(user):
        return True
    return any("superadmin" in name or "super admin" in name for name in _role_names(user))


def is_purchase_manager(user):
    """A purchase-manager (PM-rights) login: any role name containing
    'purchase'. Mirrors the desktop client's canViewPurchaseDetails()."""
    return any("purchase" in name for name in _role_names(user))


def can_view_details(user):
    """Who may drill into a bill's product/line-item DETAILS and export them:
    super-admin / HO (every store) plus purchase-manager logins (only bills
    routed to their own assigned stores). Owner ruling 2026-10-26 (later the
    same day) re-enabled PM bill view + download; STOCK_VIEWER and other
    branch logins still see the bill list only."""
    return is_super_admin(user) or is_purchase_manager(user)


def can_view_all(user):
    """Only a genuine super admin / platform user sees every destination store.

    A role NAME containing "purchase"/"manager"/"admin" is NOT itself a signal
    for cross-store access: this deployment has store-scoped roles that share
    the exact same role_name as a would-be network-wide one (e.g. a
    'PURCHASE_MANAGER' bound to only NMA must see only NMA, even though
    another 'PURCHASE_MANAGER' login might be bound elsewhere) - the store
    binding in dbo.user_store_roles is what actually determines scope, not the
    role label. This mirrors dependencies.store_scope.has_unrestricted_scope
    used elsewhere in the platform for the same reason."""
    return is_super_admin(user)


def list_bills(user, tenant_id, store_id, status, date_from, date_to, purchase_status=None):
    nmw_store_id = repository.get_nmw_store_id(tenant_id)
    checker = is_checker(user, nmw_store_id)
    if not checker:
        _assert_can_view(user)
    if not nmw_store_id:
        return {"bills": [], "can_approve": is_super_admin(user), "scope": "all" if can_view_all(user) else "store"}

    # Throttled, best-effort self-heal: move any superseded (modified-bill) lines
    # out of the live mirror before listing, so doubled bills never surface.
    # Runs in the background and never blocks or fails the report.
    try:
        _reconcile.maybe_auto_reconcile(tenant_id, nmw_store_id)
    except Exception:
        pass

    # Short bills NMW has modified since the store's answer open for download.
    try:
        bill_check.refresh_corrections(tenant_id, nmw_store_id)
    except Exception:
        logger.warning("NMW shortage-correction check failed", exc_info=True)

    broad = can_view_all(user) or checker
    if broad:
        # Optional narrowing filter supplied by the client.
        dest_store_ids = [store_id] if store_id else None
        effective_status = status or "all"
    else:
        # Store user: locked to their assigned stores and approved bills only.
        allowed = repository.user_store_ids(user.get("sub"))
        if store_id:
            allowed = [s for s in allowed if s == store_id]
        dest_store_ids = allowed
        effective_status = "approved"

    date_from = (date_from or "").strip() or None
    date_to = (date_to or "").strip() or None
    bills = repository.list_bills(tenant_id, nmw_store_id, dest_store_ids, effective_status, date_from, date_to)

    # Purchase-entry status: ONE extra batched query for every bill just
    # fetched (never one lookup per bill -- see repository docstring for why
    # there is no bill-number key to join on and how the match works).
    purchase_error = None
    try:
        status_map = repository.get_purchase_status_map(tenant_id, nmw_store_id, dest_store_ids, date_from, date_to)
    except Exception:
        status_map = None
        purchase_error = "Purchase-entry status could not be checked right now."

    for bill in bills:
        if status_map is None:
            bill["purchase_status"] = "error"
            bill["purchase_entry_no"] = None
        else:
            info = status_map.get((bill.get("bill_no"), bill.get("bill_date")))
            # No entry = the bill's lines aren't in the mirror (a bill modified
            # at NMW is mid-sync: old lines moved out, new ones not landed). That
            # is "not checked yet", so it gets the same grace as a bill with no
            # receipt: Pending for PURCHASE_GRACE_DAYS, only then Not Found.
            bill["purchase_status"] = info["purchase_status"] if info else repository._classify_purchase_status(
                1, 0, False, bill.get("bill_date")
            )
            # Only surface the GRN in the list for a genuinely completed entry, so
            # a partial (Pending) bill's GRNs don't read as "done" at a glance.
            bill["purchase_entry_no"] = (
                info["entry_no"] if info and info["purchase_status"] == "completed" else None
            )

    # Every bill of a store's dispatch received + purchase-entered: tell its group once.
    try:
        bill_check.notify_completion(tenant_id, nmw_store_id, bills)
    except Exception:
        logger.warning("NMW completion notice failed", exc_info=True)

    if purchase_status and purchase_status.lower() != "all":
        bills = [b for b in bills if b["purchase_status"] == purchase_status.lower()]

    return {
        "bills": bills,
        "can_approve": is_super_admin(user),
        "can_check": checker,
        "scope": "all" if broad else "store",
        "purchase_status_error": purchase_error,
    }


def get_purchase_entry(user, tenant_id, bill_no, bill_date):
    _assert_can_view_details(user)
    nmw_store_id = repository.get_nmw_store_id(tenant_id)
    if not nmw_store_id:
        raise HTTPException(status_code=404, detail="Warehouse store (NMW) not found for this tenant.")
    detail = repository.get_purchase_entry_detail(tenant_id, nmw_store_id, bill_no, (bill_date or "").strip() or None)

    if not can_view_all(user):
        allowed = set(repository.user_store_ids(user.get("sub")))
        dest_store_id = detail.get("dest_store_id")
        # A store user may only see purchase-entry info for their own store's
        # bills. If the bill didn't route to a store at all (dest_store_id is
        # None), there's nothing store-specific to leak, so let it through as
        # the same 'not_found'-shaped response a broad user would see.
        if dest_store_id and dest_store_id not in allowed:
            raise HTTPException(status_code=403, detail="You cannot view purchase-entry data for another store.")
    return detail


def get_bill_items(user, tenant_id, bill_no, bill_date):
    nmw_store_id = repository.get_nmw_store_id(tenant_id)
    checker = is_checker(user, nmw_store_id)
    if not checker:
        _assert_can_view_details(user)
    if not nmw_store_id:
        return {"items": [], "summary": None}
    bd = (bill_date or "").strip() or None

    # A store-scoped (non-super-admin, e.g. purchase-manager) login may only
    # drill into bills routed to one of their own stores. Mirror the same check
    # get_purchase_entry() already makes so a PM can't pull another store's line
    # items (PTR / discount / cost) by guessing a bill number. A bill not routed
    # to any store (dest None) carries no store-specific data, so it's allowed
    # through -- same as the purchase-entry path.
    if not (can_view_all(user) or checker):
        allowed = set(repository.user_store_ids(user.get("sub")))
        dest_store_id = repository.get_bill_dest_store_id(tenant_id, nmw_store_id, bill_no, bd)
        if dest_store_id and dest_store_id not in allowed:
            raise HTTPException(status_code=403, detail="You cannot view line items for another store's bill.")

    # A bill modified at NMW: move its superseded lines out before showing it,
    # so it never shows doubled (no Reconcile click). Best effort: the NMW PC
    # may be off, then the throttled store-wide pass catches it later.
    syncing = False
    try:
        syncing = _reconcile.reconcile_bill(tenant_id, nmw_store_id, bill_no)["syncing"]
    except Exception:
        logger.info("NMW per-bill reconcile skipped for %s", bill_no, exc_info=True)

    items = repository.get_bill_items(tenant_id, nmw_store_id, bill_no, bd)
    summary = repository.get_bill_summary(tenant_id, nmw_store_id, bill_no, bd)
    return {"items": items, "summary": summary, "syncing": syncing}


def list_store_cust_codes(user, tenant_id):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can manage store customer codes.")
    return {"stores": repository.list_store_cust_codes(tenant_id)}


def set_store_cust_code(user, tenant_id, store_id, cust_code, code_type="cust"):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can set a store customer code.")
    updated = repository.set_store_cust_code(tenant_id, store_id, cust_code, code_type)
    return {"updated": updated}


def import_cust_codes(user, tenant_id):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can import store customer codes.")
    return repository.import_cust_codes_from_legacy(tenant_id)


def auto_match_cust_codes(user, tenant_id, apply_changes):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can auto-match store customer codes.")
    return repository.auto_match_cust_codes(tenant_id, apply_changes=apply_changes)


def approve(user, req):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can approve NMW dispatch bills.")
    nmw_store_id = repository.get_nmw_store_id(req.tenant_id)
    if not nmw_store_id:
        raise HTTPException(status_code=404, detail="Warehouse store (NMW) not found for this tenant.")
    status = req.status if req.status in ("approved", "pending") else "approved"
    approved_by = _actor(user)
    if status == "approved":
        # Same as a clean godown check: dispatched + the store's group told.
        res = bill_check.approve_with_notice(
            req.tenant_id, nmw_store_id, [{"bill_date": b.bill_date, "bill_no": b.bill_no} for b in req.bills],
            approved_by, req.remarks)
        return {"approved": res["approved"], "status": status}
    count = repository.approve(req.tenant_id, nmw_store_id, req.bills, status, approved_by, req.remarks)
    return {"approved": count, "status": status}


def reconcile(user, tenant_id, store_id, apply_changes):
    """Move mirror bill-line rows the source POS no longer has (superseded by a
    bill modification) into sync.MProductSaleInformation history. Super admin
    only. store_id defaults to the NMW warehouse."""
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can reconcile NMW bill lines.")
    target_store = (store_id or "").strip() or repository.get_nmw_store_id(tenant_id)
    if not target_store:
        raise HTTPException(status_code=404, detail="No store to reconcile (NMW warehouse not found).")
    try:
        return _reconcile.reconcile_store(tenant_id, target_store, apply_changes=apply_changes)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def backfill_amounts(user, tenant_id, store_id):
    """Re-pull BillAmount/GrossAmount/CGSTAmount/TaxAmount from the branch's live
    SaleInformation for every bill of this store, correcting mirror rows the
    incremental sync's si_window watermark left stale after a POS-side edit.
    Super admin only. store_id defaults to the NMW warehouse."""
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can backfill NMW bill amounts.")
    target_store = (store_id or "").strip() or repository.get_nmw_store_id(tenant_id)
    if not target_store:
        raise HTTPException(status_code=404, detail="No store to backfill (NMW warehouse not found).")
    try:
        return _reconcile.backfill_header_amounts(tenant_id, target_store)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


def approve_before(user, tenant_id, cutoff_date):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can bulk-approve NMW bills.")
    nmw_store_id = repository.get_nmw_store_id(tenant_id)
    if not nmw_store_id:
        raise HTTPException(status_code=404, detail="Warehouse store (NMW) not found for this tenant.")
    if not (cutoff_date or "").strip():
        raise HTTPException(status_code=400, detail="A cutoff date (YYYY-MM-DD) is required.")
    approved_by = user.get("username") or user.get("sub")
    count = repository.approve_before(tenant_id, nmw_store_id, cutoff_date.strip(), approved_by)
    return {"approved": count, "cutoff": cutoff_date.strip()}


# --- Godown check -> dispatch -> store reply (bill_check.py) -----------------


def check_bills(user, req):
    """Godown Update: clean bills are dispatched (approved + the store's group
    told), bills with a mistake stay back."""
    nmw_store_id = _require_checker(user, req.tenant_id)
    if not req.bills:
        raise HTTPException(status_code=400, detail="Select the bills you checked.")
    bills = [{"bill_date": b.bill_date, "bill_no": b.bill_no, "mistake": b.mistake, "note": b.note,
              "lines": b.lines} for b in req.bills]
    return bill_check.check_bills(req.tenant_id, nmw_store_id, bills, _actor(user))


def mark_corrected(user, tenant_id, bill_no, bill_date, note=None):
    nmw_store_id = _require_checker(user, tenant_id)
    return {"updated": bill_check.mark_corrected(tenant_id, nmw_store_id, bill_no, bill_date, note, _actor(user))}


def notify_missing(user, tenant_id):
    nmw_store_id = _require_checker(user, tenant_id)
    return {"notices": bill_check.queue_missing_notices(tenant_id, nmw_store_id, _actor(user))}


def _store_pm_store_ids(user):
    """A store login (never the super admin) sends its own store's completion notices."""
    if is_super_admin(user):
        return []
    return repository.user_store_ids(user.get("sub"))


def pending_notices(user, tenant_id):
    """Notices this PC's WhatsApp may send now: the godown its dispatch notices,
    a store PM the 'all entries finished' notice of its own store."""
    if is_checker(user, repository.get_nmw_store_id(tenant_id)):
        return {"notices": bill_check.pending_notices(tenant_id, _actor(user))}
    store_ids = _store_pm_store_ids(user)
    if store_ids:
        return {"notices": bill_check.pending_notices(tenant_id, _actor(user), store_ids)}
    return {"notices": []}


def _require_sender(user, tenant_id, notice_id):
    """Dispatch / solve notices: the godown. Completion notices: a login of the destination store."""
    notice = bill_check.get_notice(notice_id)
    if notice and bill_check.is_completion_ref(notice.get("ref_code")):
        dest = (bill_check.notice_dest_store_id(notice_id) or "").lower()
        if dest and dest in {str(x).lower() for x in _store_pm_store_ids(user)}:
            return
        raise HTTPException(status_code=403, detail="Only the destination store's login sends this notice.")
    _require_checker(user, tenant_id)


def claim_notice(user, tenant_id, notice_id):
    _require_sender(user, tenant_id, notice_id)
    row = bill_check.claim(notice_id, _actor(user))
    if not row:
        raise HTTPException(status_code=409, detail="Another PC is sending this notice, or it was already sent.")
    return row


def notice_result(user, tenant_id, notice_id, status, sent_to=None, error=None):
    _require_sender(user, tenant_id, notice_id)
    return bill_check.report_sent(notice_id, _actor(user), status, sent_to, error)


def watch_notices(user, tenant_id):
    """Sent notices still waiting for the store, sent from this login's WhatsApp."""
    if not is_checker(user, repository.get_nmw_store_id(tenant_id)):
        return {"notices": []}
    return {"notices": bill_check.watch_list(tenant_id, _actor(user))}


def watch_reply(user, tenant_id, notice_id, text, by):
    """The sender's app saw the store's answer in the group."""
    _require_checker(user, tenant_id)
    notice = bill_check.get_notice(notice_id)
    if not notice or notice["status"] == "REPLIED":
        return notice
    return bill_check.record_reply(notice_id, text, by, "WHATSAPP")


def store_reply(user, req):
    """The store PM's Received OK / Shortage from the app. Returns the notice
    plus the text the PM's app posts to the store group from the PM's WhatsApp."""
    nmw_store_id = repository.get_nmw_store_id(req.tenant_id)
    notice = bill_check.get_notice(req.notice_id)
    if not notice or notice["tenant_id"].lower() != req.tenant_id.lower():
        raise HTTPException(status_code=404, detail="Notice not found.")
    if not (is_super_admin(user) or is_checker(user, nmw_store_id)):
        allowed = {s.lower() for s in repository.user_store_ids(user.get("sub"))}
        if (notice["dest_store_id"] or "").lower() not in allowed:
            raise HTTPException(status_code=403, detail="You can answer only your own store's bills.")
    names = {b["bill_no"] for b in notice["bills"]}
    bills = [{"bill_no": b.bill_no, "bill_date": b.bill_date, "kind": "shortage" if b.kind == "shortage" else "ok",
              "note": (b.note or "").strip() or None, "amount": b.amount} for b in req.bills if b.bill_no in names]
    if not bills:
        raise HTTPException(status_code=400, detail="None of these bills belong to this notice.")
    if any(b["kind"] == "shortage" and not b["note"] for b in bills):
        raise HTTPException(status_code=400, detail="Write what is short for each shortage bill.")
    by = _actor(user)
    waiting_before = [b for b in bill_check.reply_states(req.notice_id) if not b["kind"]]
    text = bill_check.reply_text(notice["dest_store_code"], notice["ref_code"], bills, by)
    row = bill_check.record_reply(req.notice_id, text, by, "APP", bills=bills)
    return {"notice": row, "message_text": _group_post(notice, bills, by, waiting_before), "targets": notice["targets"]}


def _group_post(notice, bills, by, waiting_before):
    """ONE group message per notice. Ticking bills one by one posted
    "WB40 Received OK" once per bill (7 copies to NMG GROUP, 2026-12-13). A
    shortage still posts at once; a clean Received OK posts only when it
    answers the notice's last waiting bill, as one line for the whole notice.
    None = nothing to post (the app then sends nothing)."""
    if any(b["kind"] == "shortage" for b in bills):
        return bill_check.reply_text(notice["dest_store_code"], notice["ref_code"], bills, by)
    states = bill_check.reply_states(notice["notice_id"])
    if not waiting_before or any(not b["kind"] for b in states):
        return None
    return bill_check.reply_text(notice["dest_store_code"], notice["ref_code"], states, by)


def remind_notices(user, tenant_id, notice_ids):
    """Godown: 'stock ready, come and collect' reminder, one message per store."""
    _require_checker(user, tenant_id)
    if not notice_ids:
        raise HTTPException(status_code=400, detail="Select the dispatched bills to remind.")
    rows = bill_check.remind(tenant_id, notice_ids)
    return {"queued": len(rows), "notices": rows}


def resend_notice(user, notice_id):
    if not is_super_admin(user):
        raise HTTPException(status_code=403, detail="Only a super admin can resend a notice.")
    row = bill_check.resend(notice_id)
    if not row:
        raise HTTPException(status_code=404, detail="Notice not found.")
    return row
