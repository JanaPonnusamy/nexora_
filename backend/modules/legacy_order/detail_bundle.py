"""Procurement row details for many products in one request.

Selecting a row in the Procurement workspace needs seven reads: Purchase /
Sales / Trend (qty-check), Why, Supplier Recommendation, other stores'
non-moving stock and the All Stores trend. One request per read per row made
every row wait on the HO (6 browser connections, SQL Server Express). MediQ now
preloads the rows ahead of the cursor through here, a few products per call,
so the row is already filled when the operator reaches it.

Each part is the same function its single-product endpoint calls, so the
answers are identical. Results are cached in-process for CACHE_TTL: other
PMs and revisits are answered without touching SQL. A part that fails is
left out; the client then asks that part's own endpoint as before."""

import threading
from concurrent.futures import ThreadPoolExecutor
from time import monotonic

from modules.legacy_order import database, order_reason, repository

CACHE_TTL = 30 * 60  # matches the MediQ panel caches (owner 2026-12-16)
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
