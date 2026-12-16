"""Procurement row details for many products in one request.

Selecting a row in the Procurement workspace needs seven reads: Purchase /
Sales / Trend (qty-check), Why, Supplier Recommendation, other stores'
non-moving stock and the All Stores trend. One request per read per row made
every row wait on the HO (6 browser connections, SQL Server Express). MediQ now
preloads the rows ahead of the cursor through here, a few products per call,
so the row is already filled when the operator reaches it.

Each part is the same function its single-product endpoint calls, so the
answers are identical. Results are cached in-process: other PMs and revisits
are answered without touching SQL. A part that fails is left out; the client
then asks that part's own endpoint as before.

The cache lives for the store's current order, not a fixed time (owner
2026-12-16): changes() compares each order product's current-month
ProductTrans figures (stock, sales, purchases, last bill / GRN) every
CHANGE_CHECK_SECONDS, drops only the products whose figures moved, and
everything when a new order is generated. MediQ asks changes() once a minute
and drops the same products from its own caches. CACHE_TTL is only the safety
net for a change the figures do not show."""

import threading
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from modules.legacy_order import database, order_reason, repository

CACHE_TTL = 4 * 60 * 60   # safety net; changes() drops what moved
CHANGE_CHECK_SECONDS = 60
CHANGE_LOG = 200          # versions kept for clients that are behind
MAX_CODES = 20
WORKERS = 3
PARTS = ("purchase", "sales", "monthly", "why", "suggestions", "network", "trends")

_lock = threading.Lock()
_cache = {}  # (tenant, store, store_id, part, code, months) -> (expires, value)


def _canonical(code):
    text = str(code).strip()
    return text[:-2] if text.endswith(".0") else text


def _part(part, store, store_name, tenant_id, store_id, code, months):
    num = int(float(code))
    if part == "purchase":
        return repository.qty_check_purchase_details(store, num, "local")
    if part == "sales":
        return repository.qty_check_sales_details(store, num, "local")
    if part == "monthly":
        return repository.qty_check_monthly_stats(store, num, "local", months)
    if part == "why":
        return order_reason.product_reason(store_name, num)
    from modules.procurement import suggestion_service
    if part == "suggestions":
        return suggestion_service.product_suggestions(tenant_id, store_id, code)
    if part == "network":
        from modules.procurement import nonmoving_network
        return nonmoving_network.product_network(tenant_id, store_id, code, 18)
    if part == "trends":
        return suggestion_service.store_trends(tenant_id, store_id, code)
    raise ValueError(part)


def bundle(store_name, codes, tenant_id=None, store_id=None, months=None, parts=PARTS):
    """{"items": {code: {part: value}}} for up to MAX_CODES products. The
    procurement parts need tenant_id + store_id; without them they are skipped."""
    store = repository.get_store(store_name)
    if not store:
        return None
    codes = list(dict.fromkeys(_canonical(c) for c in codes if str(c).strip()))[:MAX_CODES]
    parts = [p for p in parts if p in PARTS and (p in ("purchase", "sales", "monthly", "why") or (tenant_id and store_id))]
    scope = (str(tenant_id or "").upper(), store_name.upper(), str(store_id or "").upper())
    active = database.active_tenant()
    out = {c: {} for c in codes}
    todo = []
    now = monotonic()
    with _lock:
        for c in codes:
            for p in parts:
                if p == "why":
                    todo.append(c)
                    break
                hit = _cache.get((*scope, p, c, months))
                if hit and hit[0] > now:
                    out[c][p] = hit[1]
                else:
                    todo.append(c)
                    break

    def run(code):
        # contextvars do not follow a pool thread: re-scope to the request's tenant.
        token = database.set_active_tenant(active)
        try:
            got = {}
            for p in parts:
                if p in out[code]:
                    continue
                try:
                    got[p] = _part(p, store, store_name, tenant_id, store_id, code, months)
                except Exception:  # noqa: BLE001 - the client re-asks this part on its own
                    continue
            return code, got
        finally:
            database.reset_active_tenant(token)

    if todo:
        with ThreadPoolExecutor(max_workers=WORKERS) as pool:
            results = list(pool.map(run, todo))
        expires = monotonic() + CACHE_TTL
        with _lock:
            for code, got in results:
                out[code].update(got)
                for p, value in got.items():
                    if p != "why":  # follows the current order; cheap to read live
                        _cache[(*scope, p, code, months)] = (expires, value)
            if len(_cache) > 50000:
                now = monotonic()
                for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
                    _cache.pop(k, None)
    return {"items": out}


def forget(store_name, code=None):
    """Drop cached answers for a store (or one product) after an order change."""
    store_name = str(store_name).upper()
    code = _canonical(code) if code is not None else None
    with _lock:
        for k in [k for k in _cache if k[1] == store_name and (code is None or k[4] == code)]:
            _cache.pop(k, None)


# ---- what changed since a client's last look -------------------------------

_track_lock = threading.Lock()
_track = {}  # (tenant, STORE) -> {"order", "fp", "ver", "reset", "floor", "log", "at", "lock"}

_ORDER_SQL = "SELECT MAX(OrderId) FROM dbo.OrderManagement WHERE StoreName = ?"
# One row per product of the order: its current-month figures. Any sale,
# purchase, transfer or adjustment synced for the product changes the sum.
_FP_SQL = """
SELECT CAST(p.ProductCode AS varchar(20)),
       CHECKSUM(p.StockInHand, p.SaleQuantity, p.PurchaseQuantity, p.AdjustmentQuantity,
                p.TransferInQuantity, p.TransferOutQuantity, p.SaleReturnQuantity,
                p.PurchaseReturnQuantity, p.LastBillDate, p.LastGrnDate,
                p.SaleTransactionCount, p.PurchaseTransactionCount)
FROM dbo.ProductTrans p
WHERE p.StoreName = ?
  AND p.MonthOfStatistics = (SELECT MAX(MonthOfStatistics) FROM dbo.ProductTrans WHERE StoreName = ?)
  AND p.ProductCode IN (SELECT ProductCode FROM dbo.OrderManagement WHERE StoreName = ? AND OrderId = ?)
"""


def _read_state(store_name):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        row = cur.execute(_ORDER_SQL, store_name).fetchone()
        order_id = int(row[0]) if row and row[0] is not None else None
        if order_id is None:
            return None, {}
        rows = cur.execute(_FP_SQL, store_name, store_name, store_name, order_id).fetchall()
    return order_id, {_canonical(r[0]): r[1] for r in rows}


def _refresh(st, store_name):
    order_id, fp = _read_state(store_name)
    if st["order"] is None or order_id != st["order"]:
        # First look, or a new order: nothing cached for the old one is used.
        if st["order"] is not None:
            st["ver"] += 1
            st["reset"] = st["floor"] = st["ver"]
            st["log"] = []
            forget(store_name)
        st["order"], st["fp"] = order_id, fp
        return
    moved = sorted(c for c, v in fp.items() if st["fp"].get(c) != v)
    st["fp"] = fp
    if not moved:
        return
    st["ver"] += 1
    st["log"].append((st["ver"], moved))
    if len(st["log"]) > CHANGE_LOG:
        st["floor"] = st["log"].pop(0)[0]
    moved_set = set(moved)
    with _lock:
        for k in [k for k in _cache if k[1] == store_name.upper() and k[4] in moved_set]:
            _cache.pop(k, None)


def changes(store_name, since=None):
    """{"version", "order_id", "reset", "changed"}: the products whose details
    moved since version `since`. reset = a new order (or `since` is too old
    to answer): drop everything for the store. Without `since` only the
    current version is returned."""
    key = (str(database.active_tenant() or "").upper(), str(store_name).upper())
    with _track_lock:
        st = _track.setdefault(key, {"order": None, "fp": {}, "ver": 1, "reset": 1, "floor": 1, "log": [],
                                     "at": 0.0, "lock": threading.Lock()})
    with st["lock"]:
        if monotonic() - st["at"] >= CHANGE_CHECK_SECONDS:
            _refresh(st, store_name)
            st["at"] = monotonic()
        ver, order_id = st["ver"], st["order"]
        if since is None or since >= ver:
            return {"version": ver, "order_id": order_id, "reset": False, "changed": []}
        if since < st["reset"] or since < st["floor"]:
            return {"version": ver, "order_id": order_id, "reset": True, "changed": []}
        moved = sorted({c for v, codes in st["log"] if v > since for c in codes})
    return {"version": ver, "order_id": order_id, "reset": False, "changed": moved}
