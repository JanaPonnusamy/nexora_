"""AI order quantity -- scoring the stores' current orders.

For every line of a store's current order (OrderManagement) the active model
forecasts sales over the order's MaxDays; AI qty (packs) =
ceil(max(0, forecast - stock - pending) / pack). Results are kept per order
line in the legacy order DB's dbo.AiOrderSuggestion; the Procurement screen
reads them via GET /api/legacy-order/ai-qty/{store_name}.

A background loop scores new orders (and lines added to an order later) and,
where lightgbm is installed, retrains weekly between 01:00 and 05:00.
Config (env):
  AI_ORDER_QTY_LOOP           0 disables the loop (default on; idle without a model)
  AI_ORDER_QTY_MINUTES        interval, default 5
  AI_ORDER_QTY_RETRAIN_DAYS   retrain when the model is this old, default 7 (0 = never)
"""
from __future__ import annotations

import datetime as dt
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
)
"""

_model_cache = {"at": 0.0, "value": None}
_model_lock = threading.Lock()
_run_lock = threading.Lock()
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


def active_model(max_age=600):
    with _model_lock:
        if time.time() - _model_cache["at"] > max_age:
            conn = get_connection()
            try:
                _model_cache["value"] = M.load_active(conn)
            finally:
                conn.close()
            _model_cache["at"] = time.time()
        return _model_cache["value"]


def _ensure_table(cur):
    cur.execute(_TABLE_SQL)
    cur.connection.commit()


def score_order(store_name, order_id=None):
    """Score one order (default: the store's current one) and store the rows.
    Returns {'order_id', 'model_version', 'lines'} or None without a model."""
    loaded = active_model()
    if loaded is None:
        return None
    version, _alpha, meta, forest = loaded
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
                return {"order_id": None, "model_version": version, "lines": 0}
        store = T.store_meta(pcur, store_name)
        if store is None:
            return {"order_id": int(order_id), "model_version": version, "lines": 0}
        store_id, tenant_id, is_wh = store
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
        rate = np.maximum(forest.predict(cur[meta["features"]].to_numpy(dtype=np.float32)), 0.0)
        h = cur["h"].to_numpy(dtype=np.float64)
        demand = rate * h
        qty = M.ai_packs(demand, cur["stock"], cur["pending"], cur["line_su"])
        rows = [
            (store_name, int(order_id), int(pc), float(q), round(float(d), 3), int(hh),
             float(st), float(pe), float(s28), version)
            for pc, q, d, hh, st, pe, s28 in zip(cur["pc"], qty, demand, h, cur["stock"],
                                                  cur["pending"], cur["s28"])
        ]
        lcur.execute("DELETE FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                     store_name, int(order_id))
        lcur.fast_executemany = True
        lcur.executemany(
            "INSERT INTO dbo.AiOrderSuggestion (StoreName, OrderId, ProductCode, AiQty, AiDemand, "
            "CoverDays, Stock, Pending, Sales28, ModelVersion) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            rows,
        )
        lcur.fast_executemany = False
        lconn.commit()
        return {"order_id": int(order_id), "model_version": version, "lines": len(rows)}
    finally:
        lconn.close()
        pconn.close()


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
        cur.execute("SELECT COUNT(*) FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                    store_name, int(order_id))
        have = cur.fetchone()[0]
    finally:
        lconn.close()
    if not have and score_order(store_name, order_id) is None:
        return {"order_id": int(order_id), "model_version": None, "items": {}}
    lconn = T.legacy_connection()
    try:
        cur = lconn.cursor()
        cur.execute("SELECT ProductCode, AiQty, AiDemand, CoverDays, Stock, Pending, Sales28, ModelVersion "
                    "FROM dbo.AiOrderSuggestion WHERE StoreName = ? AND OrderId = ?",
                    store_name, int(order_id))
        items, version = {}, None
        for pc, q, d, h, st, pe, s28, ver in cur.fetchall():
            version = ver
            items[str(pc)] = {"qty": q, "demand": d, "cover_days": h, "stock": st,
                              "pending": pe, "sales_28": s28}
        return {"order_id": int(order_id), "model_version": version, "items": items}
    finally:
        lconn.close()


def run_once():
    """Score every current order that has lines without an AI row."""
    from modules.legacy_order import database

    if active_model() is None:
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
    _model_cache["at"] = 0.0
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
    if not _ENABLED:
        return
    with _model_lock:
        if _started:
            return
        _started = True
    threading.Thread(target=_loop, name="ai-order-qty", daemon=True).start()
    logger.info("AI order qty loop started (every %ss)", _INTERVAL)
