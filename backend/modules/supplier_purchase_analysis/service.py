"""Supplier Purchase Analysis — product by product, what the warehouse received
from a supplier (e.g. RG Life Science) and where it went: warehouse stock,
despatch to stores, each store's stock and sales, days of cover and a
slow-moving flag. Quantities are strips (loose units / Products.SaleUnit)."""

import threading
from collections import defaultdict
from copy import deepcopy
from datetime import date, timedelta
from time import monotonic

from fastapi import HTTPException

from modules.rate_analysis.service import _dt, net_rate, norm_key
from modules.supplier_purchase_analysis import matching
from modules.supplier_purchase_analysis import repository as repo

SLOW_COVER_DAYS = 90

# Answers are cached in-process: re-opening a supplier, typing in a search box
# or coming back to a product does not re-run the SQL. refresh=True rebuilds.
SUPPLIERS_TTL = 10 * 60
ANALYSIS_TTL = 10 * 60
DETAIL_TTL = 3 * 60
_cache = {}
_cache_lock = threading.Lock()


def _cached(key, ttl, build, refresh=False):
    if not refresh:
        with _cache_lock:
            hit = _cache.get(key)
        if hit and hit[0] > monotonic():
            return deepcopy(hit[1])
    value = build()
    with _cache_lock:
        _cache[key] = (monotonic() + ttl, value)
        if len(_cache) > 500:
            now = monotonic()
            for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
                _cache.pop(k, None)
    return deepcopy(value)


def _warehouses(tenant_id):
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id is required")
    wh = [s for s in repo.tenant_stores(tenant_id, include_warehouse=True) if s["is_warehouse"]]
    if not wh:
        raise HTTPException(status_code=404, detail="This tenant has no warehouse store")
    return wh


def suppliers(tenant_id, search="", months=12, refresh=False):
    def build():
        wh = _warehouses(tenant_id)
        end = date.today() + timedelta(days=1)
        rows = repo.warehouse_suppliers(tenant_id, [w["store_id"] for w in wh], _dt(end - timedelta(days=30 * months)), _dt(end))
        out = [{"supplier_code": r["supplier_code"], "supplier_name": r["supplier_name"], "bills": r["bills"],
                "products": r["products"], "value": round(float(r["value"] or 0))} for r in rows]
        out.sort(key=lambda x: -x["value"])
        return out

    rows = _cached(("suppliers", str(tenant_id).upper(), months), SUPPLIERS_TTL, build, refresh)
    q = (search or "").strip().upper()
    return {"suppliers": [r for r in rows if not q or q in (r["supplier_name"] or "").upper()]}


def analysis(tenant_id, supplier_codes, months=6, refresh=False):
    key = ("analysis", str(tenant_id).upper(), tuple(sorted({str(c).strip() for c in supplier_codes})), months)
    return _cached(key, ANALYSIS_TTL, lambda: _analysis(tenant_id, supplier_codes, months), refresh)


def _analysis(tenant_id, supplier_codes, months):
    wh = _warehouses(tenant_id)
    wh_ids = [w["store_id"] for w in wh]
    stores = [s for s in repo.tenant_stores(tenant_id) if not s["is_warehouse"]]
    code_of = {s["store_id"].upper(): s["store_code"] for s in stores}
    end = date.today() + timedelta(days=1)
    start = end - timedelta(days=30 * months)
    d0, d1 = _dt(start), _dt(end)
    wanted = sorted({str(c).strip() for c in supplier_codes})

    lines = repo.supplier_purchase_lines(tenant_id, wh_ids, wanted, d0, d1)
    empty = {"months": months, "stores": [s["store_code"] for s in stores], "rows": [], "totals": {}}
    if not lines:
        return empty

    # Warehouse products received, one row per normalised product name.
    prod = {}
    for r in lines:
        key = norm_key(r["product_name"])
        p = prod.setdefault(key, {"name": r["product_name"], "wh_codes": set(), "unit": float(r["sale_unit"] or 1) or 1.0,
                                  "received": 0.0, "free": 0.0, "value": 0.0, "bills": set(),
                                  "last_date": None, "last_ptr": 0.0, "mrp": 0.0})
        p["wh_codes"].add((r["store_id"], int(r["product_code"])))
        q, fr = float(r["qty"] or 0), float(r["free_qty"] or 0)
        p["received"] += q + fr
        p["free"] += fr
        p["value"] += net_rate(r["ptr"], r["disc_pct"], q, fr) * (q + fr)
        p["bills"].add(r["grn_no"])
        if p["last_date"] is None or r["grn_date"] > p["last_date"]:
            p["last_date"], p["last_ptr"], p["mrp"] = r["grn_date"], float(r["ptr"] or 0), float(r["mrp"] or 0)

    wh_codes = [c for p in prod.values() for c in p["wh_codes"]]
    wh_stock = repo.live_stock(wh_codes)
    sent = repo.despatch_by_store(tenant_id, wh_ids[0], wh_codes, d0, d1)

    # The same product in each retail store: codes are store-local, so each
    # warehouse code goes through the shared matcher (mapping -> name -> fuzzy).
    store_ids = [s["store_id"] for s in stores]
    resolved = {}
    for wh_sid in {s for p in prod.values() for s, _ in p["wh_codes"]}:
        codes = [c for p in prod.values() for s, c in p["wh_codes"] if s == wh_sid]
        for c, m in matching.resolve_many(tenant_id, wh_sid, codes, store_ids).items():
            resolved[(wh_sid, c)] = m
    retail = defaultdict(list)
    match_of = defaultdict(dict)  # product key -> {store_code: method}
    for key, p in prod.items():
        seen = set()
        for wh_sid, wh_code in sorted(p["wh_codes"]):
            for sid, m in resolved.get((wh_sid, wh_code), {}).items():
                if sid in seen:
                    continue
                seen.add(sid)
                match_of[key][code_of.get(sid, "?")] = m["method"]
                retail[key].extend((sid, c, u) for c, u in m["codes"])
    rcodes = [(s, c) for v in retail.values() for s, c, _ in v]
    r_stock = repo.stock_qty(rcodes)
    r_sales = repo.monthly_sales_qty(rcodes, _dt(start.replace(day=1)))

    days = max((end - start).days, 1)
    rows = []
    for key, p in prod.items():
        u = p["unit"]
        per_store = {}
        for sid, pc, su in retail.get(key, []):
            d = per_store.setdefault(code_of.get(sid.upper(), "?"), {"sent": 0.0, "stock": 0.0, "sales": 0.0})
            d["stock"] += r_stock.get((sid.upper(), pc), 0.0) / su
            d["sales"] += r_sales.get((sid.upper(), pc), 0.0) / su
        for (pc, sid), q in sent.items():
            if any(pc == c for _, c in p["wh_codes"]):
                d = per_store.setdefault(code_of.get(sid, "?"), {"sent": 0.0, "stock": 0.0, "sales": 0.0})
                d["sent"] += q / u
        w_stock = sum(wh_stock.get((s.upper(), c), 0.0) for s, c in p["wh_codes"])
        w_sent = sum(d["sent"] for d in per_store.values())
        st_stock = sum(d["stock"] for d in per_store.values())
        st_sales = sum(d["sales"] for d in per_store.values())
        total_stock = w_stock + st_stock
        avg_day = st_sales / days
        cover = round(total_stock / avg_day) if avg_day > 0 else None
        flag = "Dead" if st_sales <= 0 and total_stock > 0 else ("Slow" if cover is not None and cover > SLOW_COVER_DAYS else "")
        rows.append({
            "product": p["name"], "wh_store_id": sorted(p["wh_codes"])[0][0], "product_code": sorted(p["wh_codes"])[0][1],
            "received": round(p["received"], 1), "free": round(p["free"], 1),
            "value": round(p["value"]), "bills": len(p["bills"]),
            "last_grn": p["last_date"].strftime("%Y-%m-%d") if p["last_date"] else "",
            "last_ptr": round(p["last_ptr"], 2), "mrp": round(p["mrp"], 2),
            "wh_stock": round(w_stock, 1), "despatched": round(w_sent, 1),
            "store_stock": round(st_stock, 1), "store_sales": round(st_sales, 1),
            "total_stock": round(total_stock, 1), "avg_day": round(avg_day, 2), "cover_days": cover, "flag": flag,
            "stores": {c: {"sent": round(d["sent"], 1), "stock": round(d["stock"], 1), "sales": round(d["sales"], 1),
                           "match": match_of[key].get(c, "")} for c, d in per_store.items()},
            "fuzzy_stores": sorted(c for c, m in match_of[key].items() if m == "fuzzy"),
        })
    rows.sort(key=lambda r: -r["value"])
    tot = {k: round(sum(r[k] for r in rows), 1)
           for k in ("received", "value", "wh_stock", "despatched", "store_stock", "store_sales", "total_stock")}
    tot["products"] = len(rows)
    tot["slow"] = sum(1 for r in rows if r["flag"])
    return {"months": months, "stores": empty["stores"], "rows": rows, "totals": tot}


def _store_pairs(tenant_id, wh_store_id, product_code, stores):
    """Supplier Stock Analysis's (pairs, unresolved) for one warehouse product,
    resolved through the shared matcher -- the same stores the list matched,
    fuzzy ones included (store_match_status 'mapped' / 'name' / 'fuzzy')."""
    wh = str(wh_store_id).upper()
    matches = matching.resolve(tenant_id, wh, product_code, [s["store_id"] for s in stores])
    pairs, unresolved = [], []
    for st in stores:
        sid = st["store_id"]
        m = matches.get(str(sid).upper())
        if str(sid).upper() == wh:
            pairs.append({"store_id": sid, "product_code": str(int(product_code)), "product_name": None,
                          "store_match_status": "source"})
        elif m:
            pairs.append({"store_id": sid, "product_code": str(m["product_code"]), "product_name": m["product_name"],
                          "store_match_status": m["method"]})
        else:
            unresolved.append({
                "store_id": sid, "store_code": st.get("store_code"), "store_name": st.get("store_name"),
                "product_code": None, "product_name": None, "total_stock": 0, "sale_unit": None,
                "unit_description": None, "mrp": None, "ptr": None, "last_grn_date": None,
                "last_sale_date": None, "store_match_status": "unresolved"})
    return pairs, unresolved


def product_detail(tenant_id, wh_store_id, product_code, months=4, refresh=False):
    """Per-store stock / trend / batches / purchases / latest bills for one
    warehouse product — the Supplier Stock Analysis dashboard with a fast
    billing-history query."""
    key = ("detail", str(tenant_id).upper(), str(wh_store_id).upper(), str(product_code), months)
    return _cached(key, DETAIL_TTL, lambda: _product_detail(tenant_id, wh_store_id, product_code, months), refresh)


def _product_detail(tenant_id, wh_store_id, product_code, months):
    from concurrent.futures import ThreadPoolExecutor

    from modules.supplier_stock_analysis import repository as sr
    from modules.supplier_stock_analysis import service as ss

    @ss._tenant_scoped
    def run(tenant_id, source_store_id, product_code, months):
        stores = sr.list_active_stores(tenant_id)
        pairs, unresolved = _store_pairs(tenant_id, source_store_id, product_code, stores)
        meta = {r["store_id"]: r for r in pairs}
        with ThreadPoolExecutor(max_workers=5) as pool:
            f_stock = pool.submit(ss._in_tenant, tenant_id, sr.all_store_stock, tenant_id, pairs)
            f_move = pool.submit(ss._in_tenant, tenant_id, sr.monthly_movement_all_stores, tenant_id, pairs, months)
            f_batch = pool.submit(ss._in_tenant, tenant_id, sr.batches_all_stores, tenant_id, pairs)
            f_purch = pool.submit(ss._in_tenant, tenant_id, sr.purchase_history_all_stores, tenant_id, pairs)
            f_sales = pool.submit(repo.recent_sales, tenant_id, [(r["store_id"], r["product_code"]) for r in pairs])
            stock, movement, batches, purchases, sales = (f.result() for f in (f_stock, f_move, f_batch, f_purch, f_sales))
        # Today's GRNs / bills may not be in the monthly roll-up yet: raise this
        # month's figures to the live transaction totals (never lower them).
        today = date.today()
        live = repo.month_to_date(tenant_id, [(r["store_id"], r["product_code"]) for r in pairs],
                                  _dt(today.replace(day=1)), _dt(today + timedelta(days=1)))
        cur_month = today.strftime("%Y-%m")
        movement = [dict(m) for m in movement]
        for sid, vals in live.items():
            row = next((m for m in movement if m["store_id"].upper() == sid and m["month"] == cur_month), None)
            if row is None:
                st = next((x for x in stores if x["store_id"].upper() == sid), {})
                row = {"store_id": next((r["store_id"] for r in pairs if r["store_id"].upper() == sid), sid),
                       "store_code": st.get("store_code"), "store_name": st.get("store_name"), "month": cur_month,
                       "stock": 0, "purchase_qty": 0, "transfer_in_qty": 0, "sale_qty": 0, "transfer_out_qty": 0,
                       "adjustment_qty": 0}
                movement.append(row)
            for k, v in vals.items():
                if v > (row.get(k) or 0):
                    row[k] = v
        by_store = {r["store_id"]: dict(r) for r in stock}
        for sid, m in meta.items():
            row = by_store.get(sid)
            if row:
                row["product_code"] = row.get("product_code") or m.get("product_code")
                row["product_name"] = row.get("product_name") or m.get("product_name")
                row["store_match_status"] = m.get("store_match_status")
        for r in unresolved:
            by_store[r["store_id"]] = r
        order = {st["store_id"]: i for i, st in enumerate(stores)}
        ordered = sorted(by_store.values(), key=lambda r: order.get(r["store_id"], 999))
        for r in ordered:
            st = next((x for x in stores if x["store_id"] == r["store_id"]), {})
            r["store_code"] = r.get("store_code") or st.get("store_code")
            r["store_name"] = r.get("store_name") or st.get("store_name")
        return {"product_code": product_code, "all_store_stock": ordered, "movement": movement,
                "batches": batches, "purchases": purchases, "sales": sales}

    return run(tenant_id, wh_store_id, product_code, months)


def lookup_products(tenant_id, store_id, items):
    """Excel rows [{product_code?, product_name?}] -> the same rows with the
    store's product (code, name, stock, MRP); a row nothing matches is kept
    with product_code None. A name that fits several products takes the
    active one with the most stock."""
    if not tenant_id or not store_id:
        raise HTTPException(status_code=400, detail="tenant_id and store_id are required")
    codes, names = set(), set()
    for it in items:
        try:
            codes.add(int(float(str(it.get("product_code") or "").strip())))
        except ValueError:
            if str(it.get("product_name") or "").strip():
                names.add(str(it["product_name"]).strip().upper())
    found = repo.lookup_products(tenant_id, store_id, codes, names)
    by_code = {int(r["product_code"]): r for r in found}
    by_name = {}
    for r in sorted(found, key=lambda r: (r["is_active"], float(r["total_stock"] or 0))):
        by_name[str(r["product_name"] or "").strip().upper()] = r
    out = []
    for it in items:
        hit = None
        try:
            hit = by_code.get(int(float(str(it.get("product_code") or "").strip())))
        except ValueError:
            hit = by_name.get(str(it.get("product_name") or "").strip().upper())
        out.append({**(hit or {"product_code": None}), "excel": it})
    return {"items": out, "matched": sum(1 for r in out if r["product_code"] is not None)}
