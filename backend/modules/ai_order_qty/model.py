"""AI order quantity -- model: LightGBM quantile forecast of daily sales over
an order's cover days, stored as compact tree arrays so the HO can score with
numpy only (LightGBM is needed to TRAIN, not to score).

AI qty (packs) = ceil(max(0, forecast units over MaxDays - stock - pending) / pack)
"""
from __future__ import annotations

import datetime as dt
import json
import zlib

import numpy as np

from modules.ai_order_qty.features import FEATURES

_MISSING = {"None": 0, "Zero": 1, "NaN": 2}


def to_compact(booster):
    """LightGBM booster -> {'trees': [[feat, thr, left, right, value, dleft, mtype], ...]}."""
    trees = []
    for info in booster.dump_model()["tree_info"]:
        feat, thr, left, right, val, dleft, mtype = [], [], [], [], [], [], []

        def walk(node):
            k = len(feat)
            for arr in (feat, thr, left, right, val, dleft, mtype):
                arr.append(0)
            if "leaf_value" in node and "split_feature" not in node:
                feat[k], val[k] = -1, float(node["leaf_value"])
                return k
            if node.get("decision_type", "<=") != "<=":
                raise ValueError("categorical splits are not supported")
            feat[k] = int(node["split_feature"])
            thr[k] = float(node["threshold"])
            dleft[k] = 1 if node.get("default_left") else 0
            mtype[k] = _MISSING.get(node.get("missing_type", "None"), 0)
            left[k] = walk(node["left_child"])
            right[k] = walk(node["right_child"])
            return k

        walk(info["tree_structure"])
        trees.append([feat, thr, left, right, val, dleft, mtype])
    return {"trees": trees}


class Forest:
    """Sum of tree outputs for a numeric-only LightGBM model."""

    def __init__(self, compact):
        self.trees = []
        for feat, thr, left, right, val, dleft, mtype in compact["trees"]:
            self.trees.append(tuple(np.asarray(a) for a in (feat, thr, left, right, val, dleft, mtype)))

    def predict(self, X):
        X = np.asarray(X, dtype=np.float64)
        n = X.shape[0]
        rows = np.arange(n)
        out = np.zeros(n)
        for feat, thr, left, right, val, dleft, mtype in self.trees:
            node = np.zeros(n, dtype=np.int64)
            while True:
                f = feat[node]
                inner = f >= 0
                if not inner.any():
                    break
                x = X[rows, np.maximum(f, 0)]
                nan = np.isnan(x)
                mt = mtype[node]
                x0 = np.where(nan & (mt == 0), 0.0, x)
                missing = ((mt == 2) & nan) | ((mt == 1) & (nan | (np.abs(x0) < 1e-35)))
                go_left = np.where(missing, dleft[node] == 1, x0 <= thr[node])
                nxt = np.where(go_left, left[node], right[node])
                node = np.where(inner, nxt, node)
            out += val[node]
        return out


def matrix(frame):
    # float32 everywhere: training bins and scoring compare the same values.
    return frame[FEATURES].to_numpy(dtype=np.float32)


def ai_packs(demand, stock, pending, su):
    need = np.maximum(np.asarray(demand) - np.asarray(stock) - np.asarray(pending), 0.0)
    return np.ceil(need / np.maximum(np.asarray(su), 1.0) - 1e-9) + 0.0  # + 0.0: no -0


def case_round(packs, case_base, case_free):
    """AI packs rounded to the product's last received case (owner 2026-12-10:
    "rounded like Gaviscon, to the last received case qty"). A case of 22+2
    delivers 24 packs, so 27 packs needed -> 1 case -> order 22. Needs under
    half a case stay loose; a product never bought in cases is unchanged."""
    q = np.asarray(packs, dtype=np.float64)
    base = np.nan_to_num(np.asarray(case_base, dtype=np.float64))
    per = base + np.nan_to_num(np.asarray(case_free, dtype=np.float64))
    use = (base > 1) & (q > 0) & (q >= per * 0.5)
    cases = np.maximum(1.0, np.floor(q / np.where(per > 0, per, 1.0) + 0.5))
    return np.where(use, cases * base, q) + 0.0


BUY_UNIT_SHARE = 0.75   # share of a year's GRNs that must be whole multiples of the billing unit
BOX_SHARE = 0.35        # the usual box = the most common GRN qty, at least this share of GRNs
BOX_DAYS = 3.0          # more than one box only when this many days' need is above a box


def buy_units(base_qtys):
    """(billing unit, usual box) in packs, learned from one product's GRN qtys
    at one store over a year (owner 2026-12-11: Levolin respules billed in 6,
    Budecort 5, Zenegra 100 in 3, Hansaplast from NMW by the jar of 100,
    Dolo one box of 30/32). Billing unit = the biggest qty that 75% of the
    GRNs are whole multiples of; usual box = the most common GRN qty. Fewer
    than 3 GRNs learn nothing: (1, 0)."""
    b = np.asarray(base_qtys, dtype=np.float64)
    b = b[b > 0]
    if len(b) < 3:
        return 1.0, 0.0
    mult = 1.0
    for m in sorted({float(x) for x in b if x >= 2 and float(x).is_integer()}, reverse=True):
        if (np.mod(b, m) == 0).mean() >= BUY_UNIT_SHARE:
            mult = m
            break
    v, n = np.unique(b, return_counts=True)
    k = int(n.argmax())
    box = float(v[k]) if v[k] > 1 and n[k] >= 3 and n[k] / len(b) >= BOX_SHARE else 0.0
    return mult, box


def buy_unit_round(packs, rate, stock, pending, su, mult, box, days=BOX_DAYS):
    """Order the way the product is bought. The store orders every day, so a
    product bought in a usual box gets whole boxes, one unless the next `days`
    need more -- not the whole cover ("Dolo: don't dump 30 days, order the box
    of 30/32"); under half a box stays loose. Then whole billing units
    (nearest, at least one).
    Returns (packs, step): step 1 = box rule, 2 = billing unit, 3 = both."""
    q = np.asarray(packs, dtype=np.float64)
    rate = np.asarray(rate, dtype=np.float64)
    have = np.asarray(stock, dtype=np.float64) + np.asarray(pending, dtype=np.float64)
    su = np.maximum(np.asarray(su, dtype=np.float64), 1.0)
    mult = np.maximum(np.nan_to_num(np.asarray(mult, dtype=np.float64)), 1.0)
    box = np.nan_to_num(np.asarray(box, dtype=np.float64))
    soon = np.ceil(np.maximum(rate * days - have, 0.0) / su - 1e-9)
    cap_to = np.maximum(1.0, np.ceil(soon / np.where(box > 0, box, 1.0) - 1e-9)) * box
    boxes = np.floor(q / np.where(box > 0, box, 1.0) + 0.5) * box
    capped = (box > 1) & (q >= box * 0.5)
    q1 = np.where(capped, np.minimum(np.maximum(boxes, box), cap_to), q)
    use = (mult > 1) & (q1 > 0)
    q2 = np.where(use, np.maximum(mult, np.floor(q1 / mult + 0.5) * mult), q1)
    step = np.where(capped & (q1 != q), 1, 0) + np.where(use & (q2 != q1), 2, 0)
    return q2 + 0.0, step


def monthly_need(mc_due, stock, pending, su, mult):
    """Packs needed so stock + pending covers what the monthly customers are
    due to buy in the window (owner 2026-12-11: "keep stock for monthly
    customer bills"), in whole billing units."""
    short = np.maximum(np.nan_to_num(np.asarray(mc_due, dtype=np.float64))
                       - np.asarray(stock, dtype=np.float64) - np.asarray(pending, dtype=np.float64), 0.0)
    packs = np.ceil(short / np.maximum(np.asarray(su, dtype=np.float64), 1.0) - 1e-9)
    mult = np.maximum(np.asarray(mult, dtype=np.float64), 1.0)
    return np.ceil(packs / mult - 1e-9) * mult + 0.0


def unit_after_topup(qty, rule, mult):
    """A top-up / cap (stock_topup) still has to be whole billing units: a
    top-up under half a unit is not ordered yet (stock lasts a week; 10
    plasters can't be bought when NMW bills the jar of 100)."""
    q = np.asarray(qty, dtype=np.float64)
    mult = np.maximum(np.nan_to_num(np.asarray(mult, dtype=np.float64)), 1.0)
    use = (np.asarray(rule) > 0) & (mult > 1) & (q > 0)
    whole = np.floor(q / mult + 0.5) * mult
    return np.where(use, np.where(np.asarray(rule) == 1, whole, np.maximum(whole, mult)), q) + 0.0


BULK_TIMES, BULK_MIN = 10.0, 10.0  # a bill this many times the usual bill (and this many units) is bulk
BULK_SHARE = 0.25                   # bulk bills this share of 91 days' sales = the forecast follows them
BULK_SAFETY = 1.3                   # headroom over the normal (non-bulk) rate


def bulk_cap(rate, reg28, reg91, bulk91, tot91):
    """One-off big bills (owner 2026-12-14: "one month high sales, next month
    low -- Placentrex amp, Evion 400 at NMA") are not ordered for again: when
    bulk bills make BULK_SHARE of the last 91 days' sales, the daily rate is
    held to the normal sales without them (the higher of 28 / 91 days) plus
    BULK_SAFETY. Returns (rate, capped)."""
    rate = np.asarray(rate, dtype=np.float64)
    reg = np.maximum(np.asarray(reg28, dtype=np.float64) / 28.0, np.asarray(reg91, dtype=np.float64) / 91.0)
    tot = np.asarray(tot91, dtype=np.float64)
    use = (tot > 0) & (np.asarray(bulk91, dtype=np.float64) >= BULK_SHARE * tot)
    capped = use & (rate > reg * BULK_SAFETY)
    return np.where(capped, reg * BULK_SAFETY, rate), capped


FAST_DAYS = (4, 6)                  # fast-mover cover (min, max) days, plus the biggest normal sales day


def fast_cover(qty, rate, stock, pending, su, fast, min_days, max_days, mult, box=0.0, maxday=0.0):
    """Fast movers keep low stock (owner 2026-12-14: "Amlong has 1k+ in stock
    and still orders 5"; later "must cover min 4 to 6 days and one day max
    sales; abnormal sales are not max sales, like Evion 400"). The store
    orders every day, so stock + pending covering `min_days` plus the biggest
    normal sales day (`maxday`, bulk bills left out) orders nothing; below
    that the order tops stock up to `max_days` plus that day, in whole billing
    units. One usually bought in a box gets whole boxes, at least one ("Dolo
    under 1000: order 1 box").
    Returns (qty, cut): cut 1 = stock lasts, 2 = set to the max-days cover, 3 = boxes."""
    q = np.asarray(qty, dtype=np.float64)
    rate = np.asarray(rate, dtype=np.float64)
    have = np.asarray(stock, dtype=np.float64) + np.asarray(pending, dtype=np.float64)
    su = np.maximum(np.asarray(su, dtype=np.float64), 1.0)
    mult = np.maximum(np.nan_to_num(np.asarray(mult, dtype=np.float64)), 1.0)
    day = np.maximum(np.nan_to_num(np.asarray(maxday, dtype=np.float64)), 0.0)
    fast = np.asarray(fast, dtype=bool) & (q > 0)
    lasts = fast & (have >= rate * min_days + day)
    want = np.ceil(np.maximum(rate * max_days + day - have, 0.0) / su - 1e-9)
    want_u = np.maximum(np.ceil(want / mult - 1e-9), 1.0) * mult
    box = np.nan_to_num(np.asarray(box, dtype=np.float64))
    boxes = np.maximum(1.0, np.floor(want / np.where(box > 0, box, 1.0) + 0.5)) * box
    in_box = fast & ~lasts & (box > 1) & (boxes != q)
    reset = fast & ~lasts & (box <= 1) & (want_u != q)
    out = np.where(lasts, 0.0, np.where(in_box, boxes, np.where(reset, want_u, q)))
    return out + 0.0, np.where(lasts, 1, np.where(in_box, 3, np.where(reset, 2, 0)))


LOW_QTY = 3.0                       # a loose order this small waits while stock covers a day


def settle(qty, raw, stock, case_base, case_free, mult, box, maxday, keep, skip_ok=None):
    """The last order rules, every store (owner 2026-12-14):
    - offer products buy the offer, or the store loses the free goods: a need
      (`raw`, the forecast packs) of half an offer (buy + free) or more orders
      the nearest whole offers of the buy qty, at least one -- up from 5 to 9
      at 9+1, down from 14 to 11 at 11+1. Under half an offer with stock in
      hand orders nothing now: after some sales the need reaches the offer.
    - "stock in hand and order qty 1, 2, 3 -> 0, skip until the next sale":
      a loose 1-3 packs while stock covers the biggest normal sales day.
    - "9 moves to 10": a loose qty one short of a 5 (9, 14, 19) takes the 5.
    `keep` (monthly customers due) is never cut to 0.
    `skip_ok`: the PM's previous decisions agree with the low-qty skip (owner
    2026-12-16: "check previous decisions, not blindly 0") -- the product was in
    earlier orders of the last week and the PM never ordered it there. None =
    every line may skip.
    Returns (qty, step): 1 = offer rounding, 2 = offer, wait for sales,
    3 = low qty skipped, 4 = rounded to 5s."""
    q = np.asarray(qty, dtype=np.float64)
    raw = np.asarray(raw, dtype=np.float64)
    st = np.asarray(stock, dtype=np.float64)
    base = np.nan_to_num(np.asarray(case_base, dtype=np.float64))
    per = base + np.nan_to_num(np.asarray(case_free, dtype=np.float64))
    mult = np.nan_to_num(np.asarray(mult, dtype=np.float64))
    box = np.nan_to_num(np.asarray(box, dtype=np.float64))
    keep = np.asarray(keep, dtype=bool)
    scheme = (base > 1) & (per > base)
    near = raw >= per * 0.5
    offers = np.maximum(1.0, np.floor(q / np.where(per > 0, per, 1.0) + 0.5)) * base
    up = scheme & (q > 0) & near & (offers != q)
    wait = scheme & (q > 0) & ~near & (st > 0) & ~keep
    day = np.maximum(np.nan_to_num(np.asarray(maxday, dtype=np.float64)), 1.0)
    agree = np.ones(len(q), dtype=bool) if skip_ok is None else np.asarray(skip_ok, dtype=bool)
    low = ~scheme & (q > 0) & (q <= LOW_QTY) & (st >= day) & ~keep & agree
    five = ~scheme & (mult <= 1) & (box <= 1) & (q >= 9) & (np.mod(q, 5) == 4)
    out = np.where(wait | low, 0.0, np.where(up, offers, np.where(five, q + 1, q)))
    step = np.where(up, 1, np.where(wait, 2, np.where(low, 3, np.where(five, 4, 0))))
    return out + 0.0, step


TOPUP_DAYS = 7.0                    # stock (+ pending) lasting this long = no rush
TOPUP_SLOW, TOPUP_FAST = 5.0, 10.0  # top-up units: selling under / from 1 a day


def stock_topup(qty, rate, stock, pending, su, case_base, buy_med, buy_max, days=TOPUP_DAYS):
    """Single-unit lines (soaps, syrups, food; owner 2026-12-11: "Tedibar has
    60+ and AI adds 20 -- send 5 or 10"). The store orders every day, so when
    stock already lasts `days` the AI only tops up: 5 units for a product
    selling under one a day, else 10, never above the usual purchase (median
    of the last 5 GRNs), in whole cases when a case fits. Lower stock keeps
    the forecast qty, capped at the biggest of the last 5 purchases (or a
    week's need, if more).
    Returns (qty, rule): rule 1 = top-up, 2 = purchase cap, 0 = unchanged."""
    q = np.asarray(qty, dtype=np.float64)
    rate = np.asarray(rate, dtype=np.float64)
    have = np.asarray(stock, dtype=np.float64) + np.asarray(pending, dtype=np.float64)
    single = np.asarray(su, dtype=np.float64) <= 1
    med = np.nan_to_num(np.asarray(buy_med, dtype=np.float64))
    mx = np.nan_to_num(np.asarray(buy_max, dtype=np.float64))
    base = np.nan_to_num(np.asarray(case_base, dtype=np.float64))
    with np.errstate(divide="ignore", invalid="ignore"):
        days_left = np.where(have <= 0, 0.0, np.where(rate > 0, have / np.where(rate > 0, rate, 1.0), np.inf))
    top = np.where(rate < 1, TOPUP_SLOW, TOPUP_FAST)
    # The median of an even number of bills can be half a pack (bills of 1
    # and 2 -> 1.5; owner 2026-12-18: "AI suggests +0.5, how?"): whole packs.
    top = np.where(med > 0, np.minimum(top, np.floor(med + 0.5)), top)
    top = np.where((base > 1) & (base <= top), np.floor(top / np.where(base > 0, base, 1.0)) * base, top)
    top = np.maximum(top, 1.0)
    topup = single & (days_left >= days) & (q > top)
    # The cap never leaves less than `days` of stock.
    mx = np.maximum(mx, np.ceil(rate * days - have - 1e-9))
    cap = single & ~topup & (days_left < days) & (mx > 0) & (q > mx)
    out = np.where(topup, top, np.where(cap, mx, q))
    return out + 0.0, np.where(topup, 1, np.where(cap, 2, 0)), days_left


def fit(X, y, w, alpha, X_val=None, y_val=None, rounds=800, params=None):
    import lightgbm as lgb

    p = dict(objective="quantile", alpha=alpha, learning_rate=0.05, num_leaves=63,
             min_data_in_leaf=200, feature_fraction=0.8, bagging_fraction=0.8, bagging_freq=1,
             lambda_l2=1.0, use_missing=False, zero_as_missing=False, verbose=-1, seed=7)
    p.update(params or {})
    train = lgb.Dataset(X, y, weight=w, feature_name=FEATURES, free_raw_data=False)
    if X_val is None:
        return lgb.train(p, train, num_boost_round=rounds)
    val = lgb.Dataset(X_val, y_val, reference=train)
    return lgb.train(p, train, num_boost_round=rounds, valid_sets=[val],
                     callbacks=[lgb.early_stopping(50, verbose=False)])


_TABLE_SQL = """
IF OBJECT_ID('dbo.ai_order_qty_models') IS NULL
CREATE TABLE dbo.ai_order_qty_models (
    model_id int IDENTITY(1,1) PRIMARY KEY,
    version varchar(40) NOT NULL,
    created_at datetime NOT NULL DEFAULT GETDATE(),
    is_active bit NOT NULL DEFAULT 0,
    alpha float NOT NULL,
    meta nvarchar(max) NULL,
    model varbinary(max) NOT NULL
);
IF COL_LENGTH('dbo.ai_order_qty_models', 'tenant_id') IS NULL
ALTER TABLE dbo.ai_order_qty_models ADD tenant_id varchar(40) NULL
"""


def save(conn, compact, alpha, meta, activate=True, tenant_id=None):
    """Store a model in NEXORA_PLATFORM (zlib JSON); returns its version.
    tenant_id = a tenant's own model (trained on its stores only); None = the
    HO-wide model every tenant without its own one uses."""
    cur = conn.cursor()
    cur.execute(_TABLE_SQL)
    version = dt.datetime.now().strftime("ai-%Y%m%d-%H%M")
    blob = zlib.compress(json.dumps(compact, separators=(",", ":")).encode("utf-8"), 9)
    if activate:
        cur.execute("UPDATE dbo.ai_order_qty_models SET is_active = 0 "
                    "WHERE is_active = 1 AND ISNULL(tenant_id, '') = ISNULL(?, '')", tenant_id)
    cur.execute("INSERT INTO dbo.ai_order_qty_models (version, is_active, alpha, meta, model, tenant_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                version, 1 if activate else 0, float(alpha), json.dumps(meta, default=str), blob, tenant_id)
    conn.commit()
    return version


def load_active(conn, tenant_id=None):
    """(version, alpha, meta, Forest) of the active model, or None: the
    tenant's own model when it has one, else the HO-wide one."""
    cur = conn.cursor()
    cur.execute("SELECT OBJECT_ID('dbo.ai_order_qty_models'), COL_LENGTH('dbo.ai_order_qty_models', 'tenant_id')")
    table, has_tenant = cur.fetchone()
    if table is None:
        return None
    if has_tenant is None:
        cur.execute("SELECT TOP 1 version, alpha, meta, model FROM dbo.ai_order_qty_models "
                    "WHERE is_active = 1 ORDER BY model_id DESC")
    else:
        cur.execute("SELECT TOP 1 version, alpha, meta, model FROM dbo.ai_order_qty_models "
                    "WHERE is_active = 1 AND (tenant_id IS NULL OR tenant_id = ?) "
                    "ORDER BY CASE WHEN tenant_id IS NULL THEN 1 ELSE 0 END, model_id DESC",
                    (tenant_id or "").upper() or None)
    row = cur.fetchone()
    if not row:
        return None
    compact = json.loads(zlib.decompress(bytes(row[3])).decode("utf-8"))
    return row[0], float(row[1]), json.loads(row[2] or "{}"), Forest(compact)
