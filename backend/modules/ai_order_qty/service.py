"""AI order quantity -- scoring the stores' current orders.

For every line of a store's current order (OrderManagement) the active model
forecasts sales over the order's MaxDays; AI qty (packs) =
ceil(max(0, forecast - stock - pending) / pack). Results are kept per order
line in the legacy order DB's dbo.AiOrderSuggestion; the Procurement screen
reads them via GET /api/legacy-order/ai-qty/{store_name}.

Owner rule (2026-12-09): AI Qty is shown only to a super admin, only in
MediQ, only on the HO where it is switched on (.80). The API enforces it:
super admin + the request's X-Nexora-Client listed in AI_ORDER_QTY_CLIENTS.

A background loop scores new orders (and lines added to an order later) and,
where lightgbm is installed, retrains weekly between 01:00 and 05:00. It only
runs on an HO where the feature is switched on.
Config (env):
  AI_ORDER_QTY_CLIENTS        client apps that may see AI Qty, e.g. "mediq";
                              unset = feature off on this HO
  AI_ORDER_QTY_LOOP           0 disables the loop (default on; idle without a model)
  AI_ORDER_QTY_MINUTES        interval, default 5
  AI_ORDER_QTY_RETRAIN_DAYS   retrain when the model is this old, default 7 (0 = never)
"""
from __future__ import annotations

import datetime as dt
import json
import logging
import os
import threading
import time

import numpy as np

from config.database import get_connection
from modules.ai_order_qty import model as M
from modules.ai_order_qty import train as T

logger = logging.getLogger(__name__)

HISTORY_LINES_DAYS = 60     # earlier orders read for pending / PM-edit features
KEEP_DAYS = 45

_TABLE_SQL = """
IF OBJECT_ID('dbo.AiOrderSuggestion') IS NULL
CREATE TABLE dbo.AiOrderSuggestion (
    StoreName nvarchar(50) NOT NULL,
    OrderId bigint NOT NULL,
    ProductCode int NOT NULL,
    AiQty float NULL,
    AiDemand float NULL,
    CoverDays int NULL,
    Stock float NULL,
    Pending float NULL,
    Sales28 float NULL,
    ModelVersion varchar(40) NULL,
    CreatedAt datetime NOT NULL DEFAULT GETDATE(),
    CONSTRAINT PK_AiOrderSuggestion PRIMARY KEY (StoreName, OrderId, ProductCode)
);
IF COL_LENGTH('dbo.AiOrderSuggestion', 'Detail') IS NULL
ALTER TABLE dbo.AiOrderSuggestion ADD Detail nvarchar(max) NULL
"""

# What the model saw for a line, kept per row so the Procurement screen can
# explain each AI qty ("why"): pack size and the sales signals in units.
_DETAIL_FIELDS = ("s7", "s28", "s91", "ly_h", "b28", "mx28", "mx91", "oos28", "lsd_days", "hist_days",
                  "mc_cust", "mc_units", "mc_due")

# The last 5 received GRNs per product (one GRN's base + free packs, a split
# free-qty line summed per bill), non-transfer, within a year, newest first:
# the newest is the case the AI rounds to, all 5 give the usual purchase.
_LAST_CASE_SQL = """
WITH g AS (
  SELECT pt.ProductCode, pt.Grnnumber, SUM(pt.StockReceived) AS base_qty,
         SUM(pt.FreeQty) AS free_qty, MAX(pt.GRNDate) AS grn_date
  FROM dbo.PurchaseTrans pt WITH (NOLOCK)
  WHERE pt.StoreName = ? AND pt.InvoiceSeries <> 'TI' AND pt.GRNDate >= DATEADD(day, -365, GETDATE())
    AND pt.ProductCode IN (SELECT CAST(om.ProductCode AS int) FROM dbo.OrderManagement om
                           WHERE om.StoreName = ? AND om.OrderId = ? AND om.ProductCode IS NOT NULL)
  GROUP BY pt.ProductCode, pt.Grnnumber
)
SELECT ProductCode, base_qty, free_qty, rn FROM (
  SELECT g.*, ROW_NUMBER() OVER (PARTITION BY ProductCode ORDER BY grn_date DESC, Grnnumber DESC) AS rn FROM g
  WHERE g.base_qty > 0
) x WHERE rn <= 5
"""

# A year of receipts per product (one GRN's base packs; supplier bills and
# NMW transfers) -- what M.buy_units learns the billing unit / usual box from.
_BUY_UNITS_SQL = """
SELECT pt.ProductCode, SUM(pt.StockReceived) AS base_qty
FROM dbo.PurchaseTrans pt WITH (NOLOCK)
WHERE pt.StoreName = ? AND pt.GRNDate >= DATEADD(day, -365, GETDATE())
  AND pt.ProductCode IN (SELECT CAST(om.ProductCode AS int) FROM dbo.OrderManagement om
                         WHERE om.StoreName = ? AND om.OrderId = ? AND om.ProductCode IS NOT NULL)
GROUP BY pt.ProductCode, pt.InvoiceSeries, pt.Grnnumber
HAVING SUM(pt.StockReceived) > 0
"""

# A year of the order's products' sale bills (one bill's units per product),
# split into usual and bulk bills (M.BULK_TIMES x the product's median bill):
# per month for the month-wise view, and the last 28 / 91 days for M.bulk_cap.
_BULK_SQL = """
SET NOCOUNT ON;
DECLARE @d0 date = ?, @t date = ?;
IF OBJECT_ID('tempdb..#ai_bills') IS NOT NULL DROP TABLE #ai_bills;
SELECT s.ProductCode AS pc, CAST(s.TransactionDate AS date) AS dd, SUM(s.Quantity) AS q
INTO #ai_bills
FROM sync.ProductSaleInformation s WITH (NOLOCK)
{join}
WHERE s.tenant_id = ? AND s.store_id = ? AND s.TransactionDate >= @d0 AND s.TransactionDate < @t
  AND ISNULL(s.TransactionValidity, 0) = 0 AND RTRIM(s.SeriesName) IN ({sale})
GROUP BY s.ProductCode, CAST(s.TransactionDate AS date), s.Bnumber
HAVING SUM(s.Quantity) > 0;
WITH m AS (
    SELECT pc, dd, q, PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY q) OVER (PARTITION BY pc) AS med FROM #ai_bills
), f AS (
    SELECT pc, dd, q, med, CASE WHEN q > ? * med AND q >= ? THEN 1 ELSE 0 END AS isbulk FROM m
)
SELECT pc, YEAR(dd) * 100 + MONTH(dd) AS ym, SUM(q), COUNT(*), SUM(isbulk * q), SUM(isbulk), MAX(med),
       SUM(CASE WHEN dd >= DATEADD(day, -28, @t) THEN q ELSE 0 END),
       SUM(CASE WHEN dd >= DATEADD(day, -28, @t) THEN isbulk * q ELSE 0 END),
       SUM(CASE WHEN dd >= DATEADD(day, -91, @t) THEN q ELSE 0 END),
       SUM(CASE WHEN dd >= DATEADD(day, -91, @t) THEN isbulk * q ELSE 0 END),
       SUM(CASE WHEN dd >= DATEADD(day, -91, @t) THEN isbulk ELSE 0 END)
FROM f GROUP BY pc, YEAR(dd) * 100 + MONTH(dd);
DROP TABLE #ai_bills;
"""
BULK_MONTHS = 6             # months shown in the month-wise view

_model_cache = {}            # tenant_id (None = HO-wide) -> (loaded at, model)
_model_lock = threading.Lock()
_run_lock = threading.Lock()
_order_locks = {}           # (store, order) -> lock: one scoring of an order at a time
_retry_after = {}           # order key -> time; orders that could not be scored
_started = False
_ENABLED = os.getenv("AI_ORDER_QTY_LOOP", "1") != "0"
try:
    _INTERVAL = max(1, int(os.getenv("AI_ORDER_QTY_MINUTES", "5"))) * 60
except ValueError:
    _INTERVAL = 300
try:
    _RETRAIN_DAYS = int(os.getenv("AI_ORDER_QTY_RETRAIN_DAYS", "7"))
except ValueError:
    _RETRAIN_DAYS = 7


def enabled_clients():
    return {c.strip().lower() for c in os.getenv("AI_ORDER_QTY_CLIENTS", "").split(",") if c.strip()}


def client_enabled(client):
    """True when AI Qty is switched on here for this client app (X-Nexora-Client)."""
    return (client or "").strip().lower() in enabled_clients()


def active_model(max_age=600, tenant_id=None):
    """The tenant's own model, else the HO-wide one (None when neither)."""
    key = (tenant_id or "").upper() or None
    with _model_lock:
        at, value = _model_cache.get(key, (0.0, None))
        if time.time() - at > max_age:
            conn = get_connection()
            try:
                value = M.load_active(conn, key)
            finally:
                conn.close()
            _model_cache[key] = (time.time(), value)
        return value


def _any_model():
    """True when any model (HO-wide or a tenant's own) is active here."""
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("IF OBJECT_ID('dbo.ai_order_qty_models') IS NULL SELECT 0 "
                    "ELSE SELECT COUNT(*) FROM dbo.ai_order_qty_models WHERE is_active = 1")
        return cur.fetchone()[0] > 0
    finally:
        conn.close()


def _ensure_table(cur):
    cur.execute(_TABLE_SQL)
    cur.connection.commit()


def _fast_movers(lcur, store_name):
    """(codes, min_days, max_days): the store's fast movers as Order Process
    picks them -- top N by bills in 90 days plus FAST pins, never NEVER pins --
    and its fast cover days. Empty on any failure (the rule is then skipped)."""
    from modules.legacy_order import fast_mover as FM
    try:
        settings = FM.get_settings(store_name)
        since = (dt.datetime.now() - dt.timedelta(days=FM.WINDOW_DAYS)).strftime("%Y-%m-%d")
        rank = FM._sales_rank(lcur, store_name, since)
        pins = FM._pins(lcur, store_name)
    except Exception:
        logger.exception("AI order qty: fast movers of %s", store_name)
        return set(), 0, 0
    top = sorted(rank, key=lambda c: (-rank[c]["bills"], c))[: settings["top_n"]]
    codes = {c for c in top if pins.get(c) != FM.PIN_NEVER} | {c for c, p in pins.items() if p == FM.PIN_FAST}
    days = (settings["min_days"], settings["max_days"]) if settings.get("saved") else M.FAST_DAYS
    return codes, int(days[0]), int(days[1])


def _bulk_bills(pcur, tenant_id, store_id, today, codes):
    """pc -> {tot28, reg28, tot91, reg91, bulk91, bills91, med, mon}: sales with
    and without bulk bills; `mon` = the last BULK_MONTHS months as [yyyymm,
    units, bills, bulk units, bulk bills]."""
    join = T.F._codes_join(pcur, "s", codes)
    pcur.execute(_BULK_SQL.format(join=join, sale=T.F._in(T.F.SALE_SERIES)),
                 (today - dt.timedelta(days=365)).date(), (today + dt.timedelta(days=1)).date(),
                 tenant_id, store_id, M.BULK_TIMES, M.BULK_MIN)
    while pcur.description is None and pcur.nextset():
        pass
    rows = pcur.fetchall() if pcur.description else []
    first = today.year * 100 + today.month
    for _ in range(BULK_MONTHS - 1):
        first = first - 1 if first % 100 > 1 else first - 89
    out = {}
    for pc, ym, q, n, bq, bn, med, t28, b28, t91, b91, n91 in rows:
        o = out.setdefault(int(pc), {"tot28": 0.0, "reg28": 0.0, "tot91": 0.0, "reg91": 0.0,
                                     "bulk91": 0.0, "bills91": 0, "med": float(med or 0), "mon": []})
        o["tot28"] += float(t28 or 0)
        o["reg28"] += float(t28 or 0) - float(b28 or 0)
        o["tot91"] += float(t91 or 0)
        o["reg91"] += float(t91 or 0) - float(b91 or 0)
        o["bulk91"] += float(b91 or 0)
        o["bills91"] += int(n91 or 0)
        if int(ym) >= first:
            o["mon"].append([int(ym), round(float(q or 0), 1), int(n or 0), round(float(bq or 0), 1), int(bn or 0)])
    for o in out.values():
        o["mon"].sort()
    return out


def score_order(store_name, order_id=None):
    """Score one order (default: the store's current one) and store the rows.
    Returns {'order_id', 'model_version', 'lines'} or None without a model."""
    lconn = T.legacy_connection()
    pconn = get_connection()
    pconn.timeout = 0
    try:
        lcur, pcur = lconn.cursor(), pconn.cursor()
        _ensure_table(lcur)
        if order_id is None:
            lcur.execute("SELECT MAX(OrderId) FROM dbo.OrderManagement WHERE StoreName = ?", store_name)
            row = lcur.fetchone()
            order_id = row[0] if row else None
            if order_id is None:
                return {"order_id": None, "model_version": None, "lines": 0}
        store = T.store_meta(pcur, store_name)
        if store is None:
            return {"order_id": int(order_id), "model_version": None, "lines": 0}
        store_id, tenant_id, is_wh = store
        loaded = active_model(tenant_id=tenant_id)
        if loaded is None:
            return None
        version, _alpha, meta, forest = loaded
        today = T.today_midnight()
        lines = T.F.load_lines(lcur, store_name, today - dt.timedelta(days=HISTORY_LINES_DAYS),
                               current_order_id=order_id)
        current = lines[lines["is_current"]] if len(lines) else lines
        if not len(current):
            return {"order_id": int(order_id), "model_version": version, "lines": 0}
        hist = T.F.StoreHistory.load(pcur, tenant_id, store_id, today, is_wh,
                                     codes=np.unique(current["pc"].to_numpy()))
        frame = T.F.line_frame(hist, lines, meta["store_index"].get(store_name, -1), meta["units"], is_wh)
        if frame is None:
            return {"order_id": int(order_id), "model_version": version, "lines": 0}
        cur = frame[frame["is_current"]]
        cur = cur.drop_duplicates("pc", keep="last")
        # Owner rule (2026-12-14): earlier orders still pending are mostly never
        # billed by the supplier, so they are not taken off -- a raised need is
        # ordered again. (Procurement's pending card still shows them.)
        cur = cur.assign(pending=0.0)
        rate = np.maximum(forest.predict(cur[meta["features"]].to_numpy(dtype=np.float32)), 0.0)
        # Owner rule (2026-12-14): a month lifted by a few big bills is not
        # ordered for again -- the rate keeps to the normal (non-bulk) sales.
        bulk = {} if is_wh else _bulk_bills(pcur, tenant_id, store_id, today, np.unique(cur["pc"].to_numpy()))
        bk = [bulk.get(int(pc), {}) for pc in cur["pc"]]
        rate0 = rate
        rate, bulk_cut = M.bulk_cap(rate, [b.get("reg28", 0.0) for b in bk], [b.get("reg91", 0.0) for b in bk],
                                    [b.get("bulk91", 0.0) for b in bk], [b.get("tot91", 0.0) for b in bk])
        h = cur["h"].to_numpy(dtype=np.float64)
        demand = rate * h
        raw = M.ai_packs(demand, cur["stock"], cur["pending"], cur["line_su"])
        lcur.execute(_LAST_CASE_SQL, store_name, store_name, int(order_id))
        cases, buys = {}, {}
        for r in lcur.fetchall():
            if int(r[3]) == 1:
                cases[int(r[0])] = (float(r[1] or 0), float(r[2] or 0))
            buys.setdefault(int(r[0]), []).append(float(r[1] or 0))
        case_base = np.array([cases.get(int(pc), (0.0, 0.0))[0] for pc in cur["pc"]])
        case_free = np.array([cases.get(int(pc), (0.0, 0.0))[1] for pc in cur["pc"]])
        buy_med = np.array([float(np.median(buys[int(pc)])) if int(pc) in buys else 0.0 for pc in cur["pc"]])
        buy_max = np.array([max(buys[int(pc)]) if int(pc) in buys else 0.0 for pc in cur["pc"]])
        lcur.execute(_BUY_UNITS_SQL, store_name, store_name, int(order_id))
        grns = {}
        for r in lcur.fetchall():
            grns.setdefault(int(r[0]), []).append(float(r[1] or 0))
        units = {pc: M.buy_units(b) for pc, b in grns.items()}
        mult = np.array([units.get(int(pc), (1.0, 0.0))[0] for pc in cur["pc"]])
        box = np.array([units.get(int(pc), (1.0, 0.0))[1] for pc in cur["pc"]])
        # Owner rule (2026-12-11): billing unit + one usual box; a scheme case
        # (last GRN with free) still rounds to that case.
        bu_q, bu_step = M.buy_unit_round(raw, rate, cur["stock"], cur["pending"], cur["line_su"], mult, box)
        scheme = case_free > 0
        qty = np.where(scheme, M.case_round(bu_q, case_base, case_free), bu_q)
        pre = qty
        # Owner rule (2026-12-11): single-unit lines with stock for a week only
        # top up 5 / 10; lower stock never orders more than the biggest recent buy.
        qty, rule, days_left = M.stock_topup(qty, rate, cur["stock"], cur["pending"], cur["line_su"],
                                             case_base, buy_med, buy_max)
        qty = np.where(scheme, qty, M.unit_after_topup(qty, rule, mult))
        # Owner rule (2026-12-14): fast movers keep low stock -- nothing while
        # stock + pending lasts the fast min days, at most up to the fast max.
        fast_codes, fast_min, fast_max = (set(), 0, 0) if is_wh else _fast_movers(lcur, store_name)
        fast = np.array([int(pc) in fast_codes for pc in cur["pc"]], dtype=bool)
        qty, fast_cut = M.fast_cover(qty, rate, cur["stock"], cur["pending"], cur["line_su"], fast,
                                     fast_min, fast_max, np.where(scheme, np.maximum(case_base, 1.0), mult),
                                     np.where(scheme, 0.0, box))
        # Owner rule (2026-12-11): keep stock for the monthly customers due in
        # the cover window, whatever the forecast / top-up / cap says.
        mc_need = M.monthly_need(cur["mc_due"], cur["stock"], cur["pending"], cur["line_su"],
                                 np.where(scheme, 1.0, mult))
        mc_up = mc_need > qty
        qty = np.maximum(qty, mc_need)
        # Owner rule (2026-12-10): a line with no stock and nothing on the way
        # keeps at least 1 pack, even when the forecast says no sale.
        empty = (cur["stock"].to_numpy(dtype=np.float64) + cur["pending"].to_numpy(dtype=np.float64)) <= 0
        raw = np.where(empty, np.maximum(raw, 1.0), raw)
        qty = np.where(empty, np.maximum(qty, np.where(scheme, 1.0, mult)), qty)
        detail = cur[list(_DETAIL_FIELDS)].to_numpy(dtype=np.float64)
        rows = [
            (store_name, int(order_id), int(pc), float(q), round(float(d), 3), int(hh),
             float(st), float(pe), float(s28), version,
             json.dumps({"su": float(su), "org_units": float(ou), "raw": float(rq),
                         "case": float(cb), "case_free": float(cf), "min1": 1,
                         "t1": 1, "mc": int(mu_up), "bu": int(bs), "bu_q": float(bq), "mult": float(mu), "box": float(bo),
                         "pre": float(pq), "rule": int(ru), "buy_med": float(bm), "buy_max": float(bx),
                         "days_left": round(float(dl), 1) if np.isfinite(dl) else 999.0,
                         "fast": int(fs), "fast_cut": int(fc), "fast_days": [fast_min, fast_max],
                         "bulk": int(bc), "rate0": round(float(r0), 3),
                         **({"bulk91": round(b.get("bulk91", 0.0), 1), "bulk_bills91": b.get("bills91", 0),
                             "reg28": round(b.get("reg28", 0.0), 1), "reg91": round(b.get("reg91", 0.0), 1),
                             "bill_med": round(b.get("med", 0.0), 1), "bulk_min": round(max(M.BULK_TIMES * b.get("med", 0.0), M.BULK_MIN), 1),
                             "mon": b.get("mon", [])}
                            if any(m[4] for m in b.get("mon", [])) else {}),
                         **{k: round(float(v), 2) for k, v in zip(_DETAIL_FIELDS, dv)}}))
            for pc, q, d, hh, st, pe, s28, su, ou, dv, rq, cb, cf, pq, ru, bm, bx, dl, bs, bq, mu, bo, mu_up, fs, fc, bc, r0, b in zip(
                cur["pc"], qty, demand, h, cur["stock"], cur["pending"], cur["s28"],
                cur["line_su"], cur["org_units"], detail, raw, case_base, case_free,
                pre, rule, buy_med, buy_max, days_left, bu_step, bu_q, mult, box, mc_up, fast, fast_cut, bulk_cut, rate0, bk)
        ]
        lcur.execute("DELETE FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                     store_name, int(order_id))
        lcur.fast_executemany = True
        lcur.executemany(
            "INSERT INTO dbo.AiOrderSuggestion (StoreName, OrderId, ProductCode, AiQty, AiDemand, "
            "CoverDays, Stock, Pending, Sales28, ModelVersion, Detail) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        lcur.fast_executemany = False
        lconn.commit()
        return {"order_id": int(order_id), "model_version": version, "lines": len(rows)}
    finally:
        lconn.close()
        pconn.close()


def _order_lock(store_name, order_id):
    """Scoring deletes and re-inserts an order's rows; two at once (the loop
    and the screen, or two screen requests) collide on the primary key."""
    with _model_lock:
        return _order_locks.setdefault((str(store_name).upper(), int(order_id)), threading.Lock())


def _stale(store_name, order_id):
    """(rows, old): the order's AI rows, and how many were scored before the
    current Detail fields (case rounding / min-1 / top-up / billing unit /
    monthly customers / fast-mover cover / bulk bills) -- scored again once."""
    lconn = T.legacy_connection()
    try:
        cur = lconn.cursor()
        cur.execute("SELECT COUNT(*), ISNULL(SUM(CASE WHEN Detail LIKE '%\"rate0\"%' THEN 0 ELSE 1 END), 0) "
                    "FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                    store_name, int(order_id))
        n, old = cur.fetchone()
        return int(n), int(old)
    finally:
        lconn.close()


def _rescore_later(store_name, order_id):
    """Score an order with old-format rows in the background; the screen keeps
    showing the old rows meanwhile instead of waiting minutes for the new ones."""
    def work():
        lock = _order_lock(store_name, order_id)
        if not lock.acquire(blocking=False):
            return
        try:
            if _stale(store_name, order_id)[1]:
                score_order(store_name, order_id)
        except Exception:
            logger.exception("AI order qty: rescoring %s/%s failed", store_name, order_id)
        finally:
            lock.release()
    threading.Thread(target=work, name=f"ai-rescore-{store_name}", daemon=True).start()


def suggestions(store_name, order_id=None):
    """AI qty map for an order, scoring it first when it has no rows yet."""
    lconn = T.legacy_connection()
    try:
        cur = lconn.cursor()
        _ensure_table(cur)
        if order_id is None:
            cur.execute("SELECT MAX(OrderId) FROM dbo.OrderManagement WHERE StoreName = ?", store_name)
            row = cur.fetchone()
            order_id = row[0] if row else None
        if order_id is None:
            return {"order_id": None, "model_version": None, "items": {}}
    finally:
        lconn.close()
    rows, old = _stale(store_name, order_id)
    if not rows:
        with _order_lock(store_name, order_id):
            if not _stale(store_name, order_id)[0] and score_order(store_name, order_id) is None:
                return {"order_id": int(order_id), "model_version": None, "items": {}}
    elif old:
        _rescore_later(store_name, order_id)
    lconn = T.legacy_connection()
    try:
        cur = lconn.cursor()
        cur.execute("SELECT ProductCode, AiQty, AiDemand, CoverDays, Stock, Pending, Sales28, ModelVersion, Detail "
                    "FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                    store_name, int(order_id))
        items, version = {}, None
        for pc, q, d, h, st, pe, s28, ver, det in cur.fetchall():
            version = ver
            items[str(pc)] = {"qty": q, "demand": d, "cover_days": h, "stock": st,
                              "pending": pe, "sales_28": s28, "detail": json.loads(det) if det else None}
        return {"order_id": int(order_id), "model_version": version, "items": items}
    finally:
        lconn.close()


def run_once():
    """Score every current order that has lines without an AI row."""
    from modules.legacy_order import database

    if not _any_model():
        return {}
    done = {}
    with _run_lock:
        for tenant in [None] + database.mapped_tenants():
            token = database.set_active_tenant(tenant)
            try:
                lconn = T.legacy_connection()
                try:
                    cur = lconn.cursor()
                    _ensure_table(cur)
                    cur.execute(
                        "SELECT o.StoreName, o.OrderId FROM dbo.OrderManagement o "
                        "LEFT JOIN dbo.AiOrderSuggestion a ON a.StoreName = o.StoreName "
                        " AND a.OrderId = o.OrderId AND a.ProductCode = CAST(o.ProductCode AS int) "
                        "WHERE o.ProductCode IS NOT NULL "
                        "GROUP BY o.StoreName, o.OrderId HAVING COUNT(*) > COUNT(a.ProductCode)"
                    )
                    todo = [(r[0], r[1]) for r in cur.fetchall()]
                    cur.execute("DELETE FROM dbo.AiOrderSuggestion WHERE CreatedAt < DATEADD(day, ?, GETDATE())",
                                -KEEP_DAYS)
                    lconn.commit()
                finally:
                    lconn.close()
                for store_name, order_id in todo:
                    key = f"{tenant}/{store_name}/{order_id}"
                    if _retry_after.get(key, 0) > time.time():
                        continue
                    try:
                        with _order_lock(store_name, order_id):
                            done[key] = score_order(store_name, order_id)
                        if not (done[key] or {}).get("lines"):
                            _retry_after[key] = time.time() + 3600
                    except Exception:
                        _retry_after[key] = time.time() + 900
                        logger.exception("AI order qty: scoring %s/%s failed", store_name, order_id)
            except Exception:
                logger.exception("AI order qty pass (tenant %s) failed", tenant)
            finally:
                database.reset_active_tenant(token)
    return done


def maybe_retrain(now=None):
    """Weekly retrain at night, only where lightgbm is installed (the HO exe
    only scores). Learns from the newest sales, purchases and orders."""
    import importlib.util

    if _RETRAIN_DAYS <= 0 or importlib.util.find_spec("lightgbm") is None:
        return False
    now = now or dt.datetime.now()
    if not (1 <= now.hour < 5):
        return False
    loaded = active_model(max_age=0)
    if loaded is not None:
        trained = loaded[2].get("trained_until")
        if trained and (now.date() - dt.date.fromisoformat(trained)).days < _RETRAIN_DAYS:
            return False
    logger.info("AI order qty: weekly retrain starting")
    T.main(["--save"])
    _model_cache.clear()
    return True


def _loop():
    time.sleep(90)
    while True:
        try:
            done = run_once()
            if done:
                logger.info("AI order qty scored %s", done)
            maybe_retrain()
        except Exception:
            logger.exception("AI order qty loop failed")
        time.sleep(_INTERVAL)


def start_background_loop():
    global _started
    if not _ENABLED or not enabled_clients():
        return
    with _model_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="ai-order-qty", daemon=True).start()
    logger.info("AI order qty loop started (every %ss)", _INTERVAL)
