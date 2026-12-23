"""Order qty engine for MediQ Stock Analysis (owner 2026-12-22: "add one
engine for qty: it must match store sales, a non-moving product is not
ordered and a fast-moving one never goes nil; show a label, an analysis and
an order qty suggestion").

For each product of the loaded list (the source store's codes, normally the
warehouse buying for every store) the engine reads, per retail store, the
matched product's stock and its last 90 days of sale bills, then:

  class      by distinct sale bills (bulk-proof, unlike quantity):
               FAST     >= FAST_BILLS_30 bills in 30 days
               REGULAR  >= REGULAR_BILLS_90 bills in 90 days
               SLOW     at least one bill in 90 days
               NON_MOVING  no sale in 90 days, stock in hand -> never ordered
               NO_SALE     no sale in 90 days, no stock      -> never ordered
  rate       units a day: the faster of the 30- and 90-day sales, with one
             outsize bill (over BULK_TIMES the average bill) left out
  target     FAST: rate x fast days (never below FAST_MIN_DAYS of stock --
             a fast mover must not go nil); REGULAR: rate x regular days;
             SLOW: one biggest bill, at most the 90-day sales
  need       target - stock, never negative

Ordering for the warehouse -- this screen's own rule (owner 2026-12-22: "here
we order for NMW, ACEFLAM-P needs stock"; "NMW stocks for all stores, use a
separate rule only for this screen"; "NMW no sales is not non-moving, we
introduce new products to NMW"): every selling store is covered for the
warehouse cover days (its Order defaults' max days, NMW 30) from its own
sales, and the warehouse keeps the same days of its own despatches (D + TO
bills) when it has any. The order is the larger of the two less the
warehouse stock. A product the warehouse has not sold yet is new to it, not
non-moving. Slow movers still keep one biggest bill and non-moving stores
get nothing. For a retail source the store covers are fast/regular/slow and
the stores' total need is the order.

Units (owner: "AI qty must be in strip packing"): each store counts stock and
sales in its own SaleUnit (a store selling loose tablets has SaleUnit 10 and
counts tablets; NMW mostly has SaleUnit 1 and counts strips), so qty_plan
turns every figure into packs (figure / SaleUnit) before planning. The order
is in whole packs, like the order lists.

Wholesale box qty (owner 2026-12-22: "we place for wholesale, fast mover not
42 but 50, 124 -> 150/100, mostly round box qty, also check previous purchase
history; below 10 keep as it is; if it will sell soon round up, if it may
not sell keep the qty low"): a warehouse order of 10 packs or more is
rounded to a box step (10 below 50, 50 below 300, then 100) -- up for a fast
mover, to the nearest step otherwise. When the warehouse's usual purchase lot
(the most common of its last purchases, 10 or more) is close, that lot's
multiple is taken instead: up to 25% more for a fast mover, within 15%
either way for the rest.

Lowest rate in history (owner 2026-12-22: "why this rate here, cross check
the purchase history lowest rate, for all products"): each plan carries
hist_low, the lowest landed cost (PTR less discount, spread over free qty)
of any supplier purchase (IV) in HIST_DAYS (45; owner: "his low only 45 days,
also check MRP") at the current MRP (the newest bill's) across the source and
every matched store -- the chain's own warehouse/branches as supplier left out --
with its bill (GRN no, date, qty, free, discount, PTR, MRP), and hist_lows,
the HIST_TOP cheapest such bills as the evidence ("who supplied it, show the
bill")."""

import math
import threading
from datetime import date, timedelta
from time import monotonic

from config.database import get_connection
from modules.rate_analysis.repository import _load_codes, _rows
from modules.supplier_purchase_analysis import matching

FAST_BILLS_30 = 15
REGULAR_BILLS_90 = 6
BULK_TIMES = 3.0
FAST_MIN_DAYS = 4.0          # below this a fast mover is at nil risk
NIL_RISK_DAYS = 3.0          # any FAST/REGULAR store below this is flagged
DEFAULT_COVER = {"fast": 10, "regular": 15, "slow": 30, "warehouse": 30}
PLAN_TTL = 10 * 60
BOX_MIN = 10                 # below this the order is kept as it is
LOT_FAST_UP = 0.25           # a fast mover may go up to the purchase lot by this much
LOT_NEAR = 0.15              # others snap to the purchase lot within this
HIST_DAYS = 45
BILL_DAYS = 180              # bills read: the current MRP and the Low Rate evidence
HIST_TOP = 5
MRP_SAME = 0.01

LABELS = {
    "FAST": "Fast mover",
    "REGULAR": "Regular",
    "SLOW": "Slow mover",
    "NON_MOVING": "Non-moving",
    "NO_SALE": "No sale",
    "NEW": "New · no sale yet",
}
_RANK = {"FAST": 4, "REGULAR": 3, "SLOW": 2, "NON_MOVING": 1, "NO_SALE": 0}

_cache = {}
_lock = threading.Lock()


# ---- the rules (pure) ------------------------------------------------------------

def store_class(bills30, bills90, stock):
    if bills30 >= FAST_BILLS_30:
        return "FAST"
    if bills90 >= REGULAR_BILLS_90:
        return "REGULAR"
    if bills90 > 0:
        return "SLOW"
    return "NON_MOVING" if stock > 0 else "NO_SALE"


def daily_rate(s30, s90, bills30, bills90, maxbill90):
    """Units a day, with one outsize (bulk) bill left out of both windows."""
    if bills90 <= 0:
        return 0.0
    avg = s90 / bills90
    bulk = bills90 >= 3 and maxbill90 > BULK_TIMES * avg
    s90n = s90 - maxbill90 if bulk else s90
    # The biggest bill may be older than 30 days: only take it off s30 when
    # it cannot be explained by the 30-day bills alone.
    s30n = s30 - maxbill90 if bulk and s30 >= maxbill90 and bills30 >= 2 else s30
    return max(s30n / 30.0, s90n / 90.0, 0.0)


def store_need(cls, rate, stock, maxbill90, s90, cover, for_warehouse=False):
    """(target units, need units, cover days used) for one store."""
    if cls in ("NON_MOVING", "NO_SALE"):
        return 0.0, 0.0, 0
    if for_warehouse and cls in ("FAST", "REGULAR"):
        days = cover["warehouse"]
        target = rate * days
    elif cls == "FAST":
        days = max(cover["fast"], FAST_MIN_DAYS)
        target = rate * days
    elif cls == "REGULAR":
        days = cover["regular"]
        target = rate * days
    else:
        days = cover["slow"]
        target = min(max(rate * days, maxbill90), max(s90, 1.0))
    return target, max(0.0, target - stock), days


def plan_product(stores, wh_stock, pack, cover=None, wh=None):
    """stores: [{store_code, stock, s30, s90, bills30, bills90, maxbill90,
    last_sale}] for the retail stores; wh: the same figures for the warehouse
    the order is for (None for a retail source). Returns the product's plan."""
    cover = {**DEFAULT_COVER, **(cover or {})}
    pack = max(1.0, float(pack or 1))
    rows, total_need, nil_risk = [], 0.0, []
    for s in stores:
        stock = max(0.0, float(s.get("stock") or 0))
        cls = store_class(s["bills30"], s["bills90"], stock)
        rate = daily_rate(s["s30"], s["s90"], s["bills30"], s["bills90"], s["maxbill90"])
        target, need, days = store_need(cls, rate, stock, s["maxbill90"], s["s90"], cover, wh is not None)
        days_left = round(stock / rate, 1) if rate > 0 else None
        if cls in ("FAST", "REGULAR") and days_left is not None and days_left < NIL_RISK_DAYS:
            nil_risk.append(s["store_code"])
        total_need += need
        rows.append({**s, "class": cls, "label": LABELS[cls], "rate": round(rate, 2), "days_left": days_left,
                     "cover_days": days, "target": round(target, 1), "need": round(need, 1)})
    wh_row = None
    if wh is not None:
        # The warehouse's own despatches: its cover days of them. No sale
        # yet means new to the warehouse, never non-moving.
        wstock = max(0.0, float(wh.get("stock") or 0))
        b30, b90 = int(wh.get("bills30") or 0), int(wh.get("bills90") or 0)
        wcls = store_class(b30, b90, 0) if b90 else "NEW"
        wrate = daily_rate(float(wh.get("s30") or 0), float(wh.get("s90") or 0), b30, b90,
                           float(wh.get("maxbill90") or 0))
        wtarget = wrate * cover["warehouse"] if wcls != "NEW" else 0.0
        wh_row = {"store_code": wh.get("store_code") or "WH", "stock": wstock, "class": wcls,
                  "rate": round(wrate, 2), "cover_days": cover["warehouse"], "target": round(wtarget, 1),
                  "days_left": round(wstock / wrate, 1) if wrate > 0 else None}
    wh = wh_row["stock"] if wh_row else max(0.0, float(wh_stock or 0))
    demand = max(total_need, wh_row["target"]) if wh_row else total_need
    to_buy = max(0.0, demand - wh)
    # whole packs; a sliver over (under 5% of a pack) is not a pack more
    order = math.ceil(to_buy / pack - 0.05) * pack if to_buy > 0.05 * pack else 0.0
    if wh_row:
        wh_row["need"] = round(to_buy, 1)
    best = max(rows, key=lambda r: _RANK[r["class"]], default=None)
    overall = best["class"] if best else "NO_SALE"
    if wh_row and wcls in _RANK and _RANK[wcls] > _RANK[overall]:
        overall = wcls
    moving = [r for r in rows if r["class"] in ("FAST", "REGULAR", "SLOW")]
    if not moving and not (wh_row and wh_row["rate"] > 0):
        if any(r["class"] == "NON_MOVING" for r in rows):
            overall = "NON_MOVING"
        elif wh_row:
            overall = "NEW"
        else:
            overall = "NON_MOVING" if wh > 0 else "NO_SALE"
    flags = []
    if nil_risk:
        flags.append("NIL_RISK")
    if demand > 0 and wh >= demand:
        flags.append("WAREHOUSE_COVERS")
    if overall == "NEW":
        flags.append("NEW")
    label = LABELS[overall]
    if nil_risk:
        label = f"{label} · nil risk"
    elif "WAREHOUSE_COVERS" in flags:
        label = f"{label} · warehouse covers"
    return {
        "class": overall, "label": label, "flags": flags, "pack": pack,
        "stores": rows, "warehouse": wh_row, "wh_stock": wh, "total_need": round(total_need, 1),
        "demand": round(demand, 1),
        "order_qty": order, "order_packs": int(round(order / pack)) if order else 0,
        "analysis": _analysis(rows, wh, total_need, order, pack, nil_risk, overall, wh_row, demand),
    }


def _step(q):
    return 10 if q < 50 else 50 if q < 300 else 100


def box_round(q, fast, lot=None):
    """(box qty, why) for a warehouse order of q packs."""
    if q < BOX_MIN:
        return q, ""
    step = _step(q)
    box = math.ceil(q / step - 1e-9) * step if fast else max(step, round(q / step) * step)
    why = f"box of {step}s, {'up: it sells fast' if fast else 'nearest: kept low'}"
    if lot and lot >= BOX_MIN:
        k = max(1, (math.ceil if fast else round)(q / lot - 1e-9))
        m = k * lot
        if (fast and q <= m <= q * (1 + LOT_FAST_UP)) or (not fast and abs(m - q) <= q * LOT_NEAR):
            box, why = m, f"usual purchase lot {_f(lot)}"
    return float(box), why


def _f(v):
    return f"{v:,.0f}" if abs(v - round(v)) < 0.05 else f"{v:,.1f}"


def _analysis(rows, wh, total_need, order, pack, nil_risk, overall, wh_row=None, demand=None):
    demand = total_need if demand is None else demand
    moving = sorted((r for r in rows if r["rate"] > 0), key=lambda r: -r["rate"])
    parts = []
    if overall == "NEW":
        return (f"No sale yet at {wh_row['store_code']} or any store: new product"
                f"{f', {_f(wh)} in stock' if wh else ''}. No sale history to order from.")
    if not moving and not (wh_row and wh_row["rate"] > 0):
        held = sum(r["stock"] for r in rows) + wh
        return (f"No sale in 90 days in any store{f' ({_f(held)} in stock)' if held else ''}: "
                "not ordered. Clear or return the stock before buying again.")
    day = sum(r["rate"] for r in moving)
    if moving:
        parts.append(f"Stores sell ~{_f(day)} a day ({', '.join(f'{r['store_code']} {_f(r['rate'])}' for r in moving[:5])}).")
    if wh_row:
        parts.append(f"{wh_row['store_code']} stocks every store for {wh_row['cover_days']} days.")
        if wh_row["rate"] > 0:
            parts.append(f"{wh_row['store_code']} sends out ~{_f(wh_row['rate'])} a day: "
                         f"{wh_row['cover_days']}-day stock {_f(wh_row['target'])}.")
        else:
            parts.append(f"New to {wh_row['store_code']} (no despatch yet): from store sales.")
    if nil_risk:
        low = [r for r in rows if r["store_code"] in nil_risk]
        parts.append("Nil risk: " + ", ".join(
            f"{r['store_code']} {_f(r['stock'])} left (~{_f(r['days_left'])} d)" for r in low) + ".")
    idle = [r["store_code"] for r in rows if r["class"] == "NON_MOVING"]
    if idle:
        parts.append(f"Not moving at {', '.join(idle)}: nothing for them"
                     f"{' (shift that stock to a selling store)' if moving else ''}.")
    needs = [r for r in rows if r["need"] > 0]
    if needs:
        parts.append("Stores need " + ", ".join(
            f"{r['store_code']} {_f(r['need'])} ({r['cover_days']} d)" for r in needs) + f" = {_f(total_need)}.")
    else:
        parts.append("Every store already holds its cover.")
    if wh_row and wh_row["target"] > total_need:
        parts.append(f"Needed: {_f(wh_row['target'])} (its own despatch stock).")
    if wh > 0 and demand > 0:
        name = wh_row["store_code"] if wh_row else "Warehouse"
        parts.append(f"{name} holds {_f(wh)}"
                     f"{': it covers the need' + ('' if wh_row else ', send it to the stores') if wh >= demand else ''}.")
    if order > 0:
        packs = order / pack
        parts.append(f"Order {_f(order)}" + (f" ({_f(packs)} × {_f(pack)})" if pack > 1 else "") + ".")
    else:
        parts.append("No order now.")
    return " ".join(parts)


# ---- data -----------------------------------------------------------------------

def _stores(tenant_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT CAST(store_id AS VARCHAR(36)) AS store_id, RTRIM(store_code) AS store_code,
                      RTRIM(ISNULL(store_name, '')) AS store_name,
                      CAST(ISNULL(is_warehouse, 0) AS INT) AS is_warehouse
                 FROM dbo.stores WHERE tenant_id = ? AND ISNULL(is_active, 1) = 1
                ORDER BY ISNULL(store_order, 999), store_code""", tenant_id)
        return _rows(cur)
    finally:
        conn.close()


def _figures(tenant_id, pairs, today):
    """{(STORE_ID, code): {stock, sale_unit, s30, s90, bills30, bills90,
    maxbill90, last_sale}} for (store_id, code) pairs."""
    pairs = sorted({(str(s), int(c)) for s, c in pairs})
    out = {(s.upper(), c): {"stock": 0.0, "sale_unit": 1.0, "s30": 0.0, "s90": 0.0, "bills30": 0,
                            "bills90": 0, "maxbill90": 0.0, "last_sale": None} for s, c in pairs}
    if not pairs:
        return out
    d90 = today - timedelta(days=90)
    d30 = today - timedelta(days=30)
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, pairs)
        cur.execute(
            """SELECT CAST(r.store_id AS VARCHAR(36)), r.ProductCode, ISNULL(p.TotalStock, 0), ISNULL(p.SaleUnit, 1)
                 FROM #rc r LEFT JOIN sync.Products p ON p.store_id = r.store_id AND p.ProductCode = r.ProductCode""")
        for sid, code, stock, su in cur.fetchall():
            row = out[(sid.upper(), int(code))]
            row["stock"], row["sale_unit"] = float(stock or 0), float(su or 1) or 1.0
        cur.execute(
            """WITH b AS (
                 SELECT x.store_id, x.ProductCode, x.BillNumber, MAX(x.TransactionDate) AS d, SUM(x.Quantity) AS q
                   FROM #rc r
                   JOIN sync.ProductSaleInformation x
                     ON x.tenant_id = ? AND x.store_id = r.store_id AND x.ProductCode = r.ProductCode
                  WHERE ISNULL(x.TransactionValidity, 0) = 0 AND x.TransactionDate >= ?
                  GROUP BY x.store_id, x.ProductCode, x.BillNumber)
               SELECT CAST(store_id AS VARCHAR(36)), ProductCode,
                      SUM(CASE WHEN d >= ? THEN q ELSE 0 END), SUM(q),
                      SUM(CASE WHEN d >= ? THEN 1 ELSE 0 END), COUNT(*), MAX(q), MAX(d)
                 FROM b WHERE q > 0 GROUP BY store_id, ProductCode""",
            tenant_id, d90, d30, d30)
        for sid, code, s30, s90, b30, b90, mx, last in cur.fetchall():
            row = out[(sid.upper(), int(code))]
            row.update(s30=float(s30 or 0), s90=float(s90 or 0), bills30=int(b30 or 0), bills90=int(b90 or 0),
                       maxbill90=float(mx or 0), last_sale=last.strftime("%Y-%m-%d") if last else None)
    finally:
        conn.close()
    return out


def _lots(tenant_id, store_id, codes, today):
    """{code: usual purchase lot in packs}: the most common qty of the
    store's last 6 supplier purchases (IV) in 180 days, the larger on a tie."""
    if not codes:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, [(str(store_id), int(c)) for c in codes])
        cur.execute(
            """SELECT ProductCode, stockreceived FROM (
                 SELECT t.ProductCode, t.stockreceived,
                        ROW_NUMBER() OVER (PARTITION BY t.ProductCode ORDER BY t.grndate DESC, t.ID DESC) AS rn
                   FROM #rc r JOIN sync.PurchaseTrans t ON t.store_id = r.store_id AND t.ProductCode = r.ProductCode
                  WHERE t.tenant_id = ? AND t.InvoiceSeries = 'IV' AND t.stockreceived > 0 AND t.grndate >= ?) x
                WHERE rn <= 6""", tenant_id, today - timedelta(days=180))
        seen = {}
        for code, qty in cur.fetchall():
            seen.setdefault(int(code), []).append(float(qty))
    finally:
        conn.close()
    out = {}
    for code, qs in seen.items():
        out[code] = max(set(qs), key=lambda q: (qs.count(q), q))
    return out


def _bills(tenant_id, pairs, since, internal_prefix):
    """{(STORE_ID, code): [bill, ...]}: each pair's supplier purchases (IV)
    since the date, newest first; internal marks the chain's own
    warehouse/branches as supplier."""
    from modules.rate_analysis.service import net_rate
    pairs = sorted({(str(sid), int(c)) for sid, c in pairs})
    if not pairs:
        return {}
    conn = get_connection()
    try:
        cur = conn.cursor()
        _load_codes(cur, pairs)
        cur.execute(
            """SELECT CAST(t.store_id AS VARCHAR(36)), t.ProductCode, t.purchaseprice, ISNULL(t.ProductDiscPercent, 0),
                      t.stockreceived, ISNULL(t.FreeQty, 0), t.grndate,
                      RTRIM(COALESCE(sp.suppliername, CAST(t.SupplierCode AS VARCHAR(50)))), t.Grnnumber, t.mrp
                 FROM #rc r
                 JOIN sync.PurchaseTrans t ON t.store_id = r.store_id AND t.ProductCode = r.ProductCode
                 LEFT JOIN sync.Suppliers sp ON sp.store_id = t.store_id AND sp.suppliercode = t.SupplierCode
                WHERE t.tenant_id = ? AND t.InvoiceSeries = 'IV' AND t.grndate >= ?
                  AND t.purchaseprice > 0 AND t.stockreceived > 0""",
            tenant_id, since)
        out = {}
        for sid, code, ptr, disc, qty, free, grn, sup, grn_no, mrp in cur.fetchall():
            out.setdefault((sid.upper(), int(code)), []).append({
                "cost": round(net_rate(ptr, disc, qty, free), 2), "ptr": float(ptr), "disc": float(disc or 0),
                "qty": float(qty or 0), "free": float(free or 0), "mrp": float(mrp or 0), "grn_no": grn_no,
                "supplier": sup, "date": grn.strftime("%Y-%m-%d") if grn else None,
                "internal": bool(internal_prefix) and (sup or "").upper().startswith(internal_prefix)})
    finally:
        conn.close()
    for bills in out.values():
        bills.sort(key=lambda b: (b["date"] or "", str(b["grn_no"])), reverse=True)
    return out


def pick_hist(bills, today):
    """(current MRP, the HIST_TOP cheapest supplier bills of the last
    HIST_DAYS at that MRP) from a product's bills (any order)."""
    newest = max(bills, key=lambda b: (b["date"] or "", str(b["grn_no"])), default=None)
    mrp = newest["mrp"] if newest else 0.0
    since = (today - timedelta(days=HIST_DAYS)).strftime("%Y-%m-%d")
    pool = [b for b in bills if not b["internal"] and (b["date"] or "") >= since
            and (not mrp or not b["mrp"] or abs(b["mrp"] - mrp) <= MRP_SAME * mrp)]
    pool.sort(key=lambda b: (b["cost"], b["date"] or ""))
    return mrp, pool[:HIST_TOP]


def qty_plan(tenant_id, source_store_id, codes, cover=None, refresh=False):
    """{code: plan} for the source store's product codes."""
    codes = sorted({int(c) for c in codes if str(c).strip()})
    cover_in = cover
    cover = {**DEFAULT_COVER, **{k: int(v) for k, v in (cover or {}).items() if k in DEFAULT_COVER and v}}
    key = (str(tenant_id).upper(), str(source_store_id).upper(), tuple(codes), tuple(sorted(cover.items())))
    if not refresh:
        with _lock:
            hit = _cache.get(key)
        if hit and hit[0] > monotonic():
            return hit[1]
    stores = _stores(tenant_id)
    src = str(source_store_id).upper()
    if "warehouse" not in {k for k in (cover_in or {})}:
        # The warehouse cover is its own Order defaults' max days (NMW 30).
        try:
            from modules.legacy_order import rulebook_order
            code = next((s["store_code"] for s in stores if s["store_id"].upper() == src), None)
            days = rulebook_order.get_order_defaults(code).get("max_days") if code else None
            if days:
                cover["warehouse"] = int(days)
        except Exception:
            pass
    retail = [s for s in stores if not s["is_warehouse"] and s["store_id"].upper() != src]
    warehouses = [s for s in stores if s["is_warehouse"]]
    matches = matching.resolve_many(tenant_id, source_store_id, codes, [s["store_id"] for s in retail])
    pairs = [(source_store_id, c) for c in codes]
    for c in codes:
        for sid, m in (matches.get(c) or {}).items():
            pairs.append((sid, m["product_code"]))
    figs = _figures(tenant_id, pairs, date.today())
    src_is_wh = any(w["store_id"].upper() == src for w in warehouses)
    try:
        lots = _lots(tenant_id, source_store_id, codes, date.today()) if src_is_wh else {}
    except Exception:
        lots = {}
    try:
        from modules.rate_analysis.service import _internal_prefix
        lows = _bills(tenant_id, pairs, date.today() - timedelta(days=BILL_DAYS), _internal_prefix(stores))
    except Exception:
        lows = {}
    code_of = {s["store_id"].upper(): s["store_code"] for s in stores}
    result = {}
    for c in codes:
        own = figs.get((src, c), {})
        rows = []
        if not src_is_wh:
            rows.append({"store_code": next((s["store_code"] for s in stores if s["store_id"].upper() == src), "SRC"),
                         "product_code": c, "sale_unit": own.get("sale_unit") or 1.0,
                         **{k: own.get(k) for k in ("stock", "s30", "s90", "bills30", "bills90", "maxbill90", "last_sale")}})
        for s in retail:
            m = (matches.get(c) or {}).get(s["store_id"].upper())
            if not m:
                continue
            f = figs.get((s["store_id"].upper(), int(m["product_code"])), {})
            rows.append({"store_code": s["store_code"], "product_code": int(m["product_code"]),
                         "match": m.get("method"), "sale_unit": f.get("sale_unit") or 1.0,
                         **{k: f.get(k) for k in ("stock", "s30", "s90", "bills30", "bills90", "maxbill90", "last_sale")}})
        for r in rows:
            for k in ("stock", "s30", "s90", "maxbill90"):
                r[k] = float(r.get(k) or 0) / r["sale_unit"]
            for k in ("bills30", "bills90"):
                r[k] = int(r.get(k) or 0)
        wh = None
        if src_is_wh:
            su = own.get("sale_unit") or 1.0
            wh = {"store_code": next((s["store_code"] for s in stores if s["store_id"].upper() == src), "WH"),
                  "product_code": c, **{k: float(own.get(k) or 0) / su for k in ("stock", "s30", "s90", "maxbill90")},
                  "bills30": own.get("bills30") or 0, "bills90": own.get("bills90") or 0,
                  "last_sale": own.get("last_sale")}
        # Figures are in packs now; units a pack is shown with the order.
        units = [r["sale_unit"] for r in rows if r["sale_unit"] > 1]
        per_pack = own.get("sale_unit", 1) if (own.get("sale_unit") or 1) > 1 else max(units + [1])
        plan = plan_product(rows, 0, 1, cover, wh)
        plan["units_per_pack"] = per_pack
        plan["need_qty"] = plan["order_qty"]
        keys = [(src, c)] + [(sid, int(m["product_code"])) for sid, m in (matches.get(c) or {}).items()]
        mrp, bills = pick_hist([dict(b, store_code=code_of.get(k[0], "?")) for k in keys for b in lows.get(k, [])],
                               date.today())
        plan["hist_low"] = bills[0] if bills else None
        plan["hist_lows"] = bills
        plan["current_mrp"] = mrp
        plan["hist_days"] = HIST_DAYS
        if src_is_wh and plan["order_qty"] > 0:
            lot = lots.get(c)
            plan["lot"] = lot
            box, why = box_round(plan["order_qty"], plan["class"] == "FAST", lot)
            if box != plan["order_qty"]:
                plan["analysis"] = plan["analysis"].rstrip(".") + f" -> {_f(box)} ({why})."
                plan["order_qty"] = box
                plan["order_packs"] = int(box)
        plan["cover"] = cover
        result[str(c)] = plan
    with _lock:
        _cache[key] = (monotonic() + PLAN_TTL, result)
        if len(_cache) > 50:
            now = monotonic()
            for k in [k for k, (exp, _) in _cache.items() if exp <= now]:
                _cache.pop(k, None)
    return result


def rate_evidence(tenant_id, source_store_id, code, supplier=None, rate=None):
    """Where a Low Rate can come from (owner 2026-12-23: "current low rate, how
    can we derive it -- our quote or supply -- also show the history"):
    quotes = the suppliers' live stock lists (SupplierStock) for this product
    in every matched store, cheapest landed rate first; bills = supplier
    purchases (IV) of the last BILL_DAYS, newest first, with the named
    supplier's and the rate's bills marked."""
    code = int(code)
    stores = _stores(tenant_id)
    src = str(source_store_id).upper()
    code_of = {s["store_id"].upper(): s["store_code"] for s in stores}
    others = [s["store_id"] for s in stores if s["store_id"].upper() != src]
    matches = (matching.resolve_many(tenant_id, source_store_id, [code], others) or {}).get(code) or {}
    keys = [(src, code)] + [(sid.upper(), int(m["product_code"])) for sid, m in matches.items()]
    from modules.rate_analysis.service import _internal_prefix
    today = date.today()
    found = _bills(tenant_id, keys, today - timedelta(days=BILL_DAYS), _internal_prefix(stores))
    bills = [dict(b, store_code=code_of.get(k[0], "?")) for k in keys for b in found.get(k, [])]
    mrp, low = pick_hist(bills, today)
    bills = [b for b in bills if not b["internal"]]
    bills.sort(key=lambda b: (b["date"] or "", str(b["grn_no"])), reverse=True)
    word = (supplier or "").strip().upper().split()
    word = word[0] if word else ""
    rate = float(rate) if rate not in (None, "") else None
    for b in bills:
        b["by_supplier"] = bool(word) and (b["supplier"] or "").upper().startswith(word)
        b["at_rate"] = rate is not None and (abs(b["ptr"] - rate) <= 0.005 * rate or abs(b["cost"] - rate) <= 0.005 * rate)
    return {"product_code": code, "current_mrp": mrp, "hist_low": low[0] if low else None, "hist_days": HIST_DAYS,
            "bill_days": BILL_DAYS, "quotes": _quotes(tenant_id, [(code_of.get(k[0]), k[1]) for k in keys]),
            "bills": bills[:30]}


def _quotes(tenant_id, store_codes):
    """Supplier stock-list lines (SupplierStock) for (store code, product)
    pairs, cheapest landed rate first."""
    from modules.legacy_order import database as legacy_db
    pairs = [(sc, str(c)) for sc, c in store_codes if sc]
    if not pairs:
        return []
    where = " OR ".join("(ss.storename = ? AND ss.StoreProductCode = ?)" for _ in pairs)
    params = [v for pr in pairs for v in pr]
    token = legacy_db.set_active_tenant(tenant_id)
    try:
        conn = legacy_db.get_central_connection()
        try:
            cur = conn.cursor()
            cur.execute(
                f"""SELECT ss.storename, RTRIM(COALESCE(os.SupplierNAME, ss.suppliercode)), ss.supplierproductname,
                           ss.mrp, ss.ptr, ISNULL(ss.discound, 0), ss.sch, ss.free, ss.stock, ss.packing, ss.transactiondate
                      FROM SupplierStock ss
                      LEFT JOIN OrderSuppliers os ON os.suppliercode = ss.suppliercode AND os.storename = ss.storename
                     WHERE {where}""", *params)
            rows = cur.fetchall()
        finally:
            conn.close()
    finally:
        legacy_db.reset_active_tenant(token)
    out = []
    for store, sup, name, mrp, ptr, disc, sch, free, stock, packing, when in rows:
        try:
            ptr_f = float(ptr or 0)
            disc_f = float(disc or 0)
        except (TypeError, ValueError):
            continue
        out.append({"store_code": store, "supplier": sup, "product_name": name, "mrp": float(mrp or 0) if str(mrp or "").replace(".", "", 1).isdigit() else mrp,
                    "ptr": ptr_f, "disc": disc_f, "cost": round(ptr_f * (1 - disc_f / 100), 2), "sch": sch, "free": free,
                    "stock": stock, "packing": packing, "date": when.strftime("%Y-%m-%d") if when else None})
    out.sort(key=lambda q: (q["cost"] <= 0, q["cost"]))
    return out
