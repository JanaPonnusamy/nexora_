"""NMW Sales Report (Bill-wise) API.

Warehouse (NMW) -> store dispatch bills. A bill becomes visible once despatched
(sync.SaleInformation.IssuedDate set); a super admin approves the dispatch before
store devices display it. Store users are scoped server-side to their own store's
inbound bills; super admin / purchase-manager users view every destination store.
"""

from fastapi import APIRouter, Depends

from dependencies.auth import get_current_user
from modules.nmw_sales_report import service
from modules.nmw_sales_report.schemas import (
    ApproveRequest,
    ApproveResult,
    CheckRequest,
    RemindRequest,
    ReplyRequest,
    WatchReply,
    NmwPurchaseEntry,
    NmwSalesBillItemList,
    NmwSalesBillList,
)

router = APIRouter(prefix="/api/nmw-sales-report", tags=["NMW Sales Report"])


@router.get("/bills", response_model=NmwSalesBillList)
def list_bills(
    tenant_id: str,
    store_id: str = "",
    status: str = "all",
    date_from: str = "",
    date_to: str = "",
    purchase_status: str = "all",
    current_user: dict = Depends(get_current_user),
):
    return service.list_bills(
        current_user, tenant_id, store_id.strip() or None, status, date_from, date_to, purchase_status,
    )


@router.get("/bills/{bill_no}/items", response_model=NmwSalesBillItemList)
def bill_items(
    bill_no: str,
    tenant_id: str,
    bill_date: str = "",
    current_user: dict = Depends(get_current_user),
):
    return service.get_bill_items(current_user, tenant_id, bill_no, bill_date)


@router.get("/bills/{bill_no}/purchase-entry", response_model=NmwPurchaseEntry)
def purchase_entry(
    bill_no: str,
    tenant_id: str,
    bill_date: str = "",
    current_user: dict = Depends(get_current_user),
):
    """Store-side purchase-entry status for one bill (Completed/Pending/Not
    Found + the receiving GRN number(s)/date, when found). Called only when a
    bill is opened in the detail panel -- the /bills list already carries a
    per-bill purchase_status from one batched lookup, so this is never called
    in a loop over the list."""
    return service.get_purchase_entry(current_user, tenant_id, bill_no, bill_date)


@router.post("/bills/approve", response_model=ApproveResult)
def approve(req: ApproveRequest, current_user: dict = Depends(get_current_user)):
    return service.approve(current_user, req)


# --- Godown check -> dispatch -> store reply ------------------------------


@router.post("/bills/check")
def check_bills(req: CheckRequest, current_user: dict = Depends(get_current_user)):
    """Godown Update: checked bills without a mistake are dispatched (approved
    and the store's WhatsApp group told); bills with a mistake stay back."""
    return service.check_bills(current_user, req)


@router.post("/bills/{bill_no}/corrected")
def mark_corrected(bill_no: str, tenant_id: str, bill_date: str, note: str = "", current_user: dict = Depends(get_current_user)):
    """Godown: a short bill was settled without a bill change -- open its download.
    `note` is the solve detail; it is kept on the bill and told to the store's group."""
    return service.mark_corrected(current_user, tenant_id, bill_no, bill_date, note)


@router.post("/bills/notify-missing")
def notify_missing(tenant_id: str, current_user: dict = Depends(get_current_user)):
    """Godown: tell the stores about recently dispatched bills that never got a notice."""
    return service.notify_missing(current_user, tenant_id)


@router.post("/bills/remind")
def remind(req: RemindRequest, current_user: dict = Depends(get_current_user)):
    """Godown: 'stock ready, come and collect' reminder to each store's group."""
    return service.remind_notices(current_user, req.tenant_id, req.notice_ids)


@router.post("/bills/reply")
def store_reply(req: ReplyRequest, current_user: dict = Depends(get_current_user)):
    """Store PM: Received OK / Shortage for a dispatch notice's bills."""
    return service.store_reply(current_user, req)


@router.get("/notices/pending")
def pending_notices(tenant_id: str, current_user: dict = Depends(get_current_user)):
    return service.pending_notices(current_user, tenant_id)


@router.post("/notices/{notice_id}/claim")
def claim_notice(notice_id: int, tenant_id: str, current_user: dict = Depends(get_current_user)):
    return service.claim_notice(current_user, tenant_id, notice_id)


@router.post("/notices/{notice_id}/result")
def notice_result(notice_id: int, tenant_id: str, body: dict, current_user: dict = Depends(get_current_user)):
    return service.notice_result(current_user, tenant_id, notice_id, body.get("status"),
                                 body.get("sent_to"), body.get("error"))


@router.get("/notices/watch")
def watch_notices(tenant_id: str, current_user: dict = Depends(get_current_user)):
    return service.watch_notices(current_user, tenant_id)


@router.post("/notices/{notice_id}/watch-reply")
def watch_reply(notice_id: int, tenant_id: str, body: WatchReply, current_user: dict = Depends(get_current_user)):
    return service.watch_reply(current_user, tenant_id, notice_id, body.text, body.by)


@router.post("/notices/{notice_id}/resend")
def resend_notice(notice_id: int, current_user: dict = Depends(get_current_user)):
    return service.resend_notice(current_user, notice_id)


@router.post("/bills/approve-before")
def approve_before(tenant_id: str, cutoff: str, current_user: dict = Depends(get_current_user)):
    """Bulk-approve every routable NMW bill with BillDate < cutoff (YYYY-MM-DD)."""
    return service.approve_before(current_user, tenant_id, cutoff)


@router.post("/bills/reconcile")
def reconcile(
    tenant_id: str,
    store_id: str = "",
    apply: bool = False,
    current_user: dict = Depends(get_current_user),
):
    """Delete mirror bill-line rows the source POS no longer has (lines superseded
    by a bill modification and moved to its history table). Pass apply=false to
    preview. store_id defaults to the NMW warehouse. Super admin only."""
    return service.reconcile(current_user, tenant_id, store_id.strip() or None, apply)


@router.post("/bills/backfill-amounts")
def backfill_amounts(
    tenant_id: str,
    store_id: str = "",
    current_user: dict = Depends(get_current_user),
):
    """Re-pull BillAmount/GrossAmount/CGSTAmount/TaxAmount for every bill of this
    store straight from the branch's live SaleInformation. Corrects header values
    the incremental sync's si_window watermark left stale after a bill was edited
    at the POS post-sync. store_id defaults to the NMW warehouse. Super admin only."""
    return service.backfill_amounts(current_user, tenant_id, store_id.strip() or None)


# --- Store customer-code administration (super admin) ----------------------
# Maps each store to its NMW customer code (dbo.stores.ho_cust_code), which the
# report joins against SaleInformation.CustomerCode to route bills store-wise.


@router.get("/store-cust-codes")
def list_store_cust_codes(tenant_id: str, current_user: dict = Depends(get_current_user)):
    return service.list_store_cust_codes(current_user, tenant_id)


@router.put("/store-cust-codes/{store_id}")
def set_store_cust_code(
    store_id: str,
    tenant_id: str,
    cust_code: str = "",
    code_type: str = "cust",
    current_user: dict = Depends(get_current_user),
):
    return service.set_store_cust_code(current_user, tenant_id, store_id, cust_code, code_type)


@router.post("/store-cust-codes/import-legacy")
def import_store_cust_codes(tenant_id: str, current_user: dict = Depends(get_current_user)):
    return service.import_cust_codes(current_user, tenant_id)


@router.post("/store-cust-codes/auto-match")
def auto_match_store_cust_codes(
    tenant_id: str,
    apply: bool = True,
    current_user: dict = Depends(get_current_user),
):
    """Match each store to its most-similar NMW customer name and fill
    ho_cust_code. Pass apply=false to preview without writing."""
    return service.auto_match_cust_codes(current_user, tenant_id, apply)
