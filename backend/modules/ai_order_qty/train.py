"""AI order quantity -- training data, backtest and model training.

Training needs lightgbm (installed on the dev box; the HO only scores):

    python -m modules.ai_order_qty.train            # backtest only
    python -m modules.ai_order_qty.train --save     # + train on everything, activate

Training rows: every 7th day of each store's history, every product that sold
in the 91 days before, with a cover window h drawn from the order types used
(stores 13/18/36 days, warehouse 30-36) -- target = units sold in the next h
days as a daily rate; rows whose shelf ran empty get half weight.

Backtest: the real order lines (from 23 Oct 2026) whose cover window is over.
The model only sees history whose window ended before the first tested order.
Each policy's qty is judged against what really sold: shortage = sales that
stock + pending + qty could not cover, excess = what was left over. Policies:
the order engine (OrgOrderQty), the PM's final OrderQty, and AI at each
forecast quantile (alpha). The saved model uses the alpha with the least
excess value whose shortage is not worse than the engine's.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import time

import numpy as np
import pandas as pd
import pyodbc

from config.database import get_connection
from modules.ai_order_qty import features as F
from modules.ai_order_qty import model as M

ALPHAS = (0.5, 0.6, 0.7, 0.8)
H_CHOICES = {False: (13, 18, 18, 18, 36), True: (30, 35, 36)}
SNAPSHOT_STEP = 7
ROWS_PER_STORE = 200000
CHUNK_PRODUCTS = 5000
ORDER_LINES_SINCE = dt.datetime(2026, 10, 1)
TRAIN_FROM = dt.datetime(2025, 4, 1)      # sync.* sales history starts here


def today_midnight():
    return dt.datetime.combine(dt.date.today(), dt.time())


def train_history_days(today):
    return (today - TRAIN_FROM).days


def legacy_connection():
    from modules.legacy_order import database
    conn = pyodbc.connect(database.central_connection_string(), timeout=30)
    conn.timeout = 0
    return conn


def store_meta(plat_cur, store_name):
    """(store_id, tenant_id, is_warehouse) or None when not on the platform."""
    from modules.legacy_order import database, service
    sid = database.platform_store_id(store_name)
    if not sid:
        return None
    plat_cur.execute("SELECT CONVERT(varchar(40), tenant_id) FROM dbo.stores WHERE store_id = ?", sid)
    row = plat_cur.fetchone()
    return sid, (row[0] if row else None), service.is_warehouse_store(store_name)


def unit_map(plat_cur):
    plat_cur.execute("SELECT TOP 60 UPPER(LTRIM(RTRIM(UnitDescription))) u, COUNT(*) n FROM sync.Products "
                     "WHERE UnitDescription IS NOT NULL AND LTRIM(RTRIM(UnitDescription)) <> '' "
                     "GROUP BY UPPER(LTRIM(RTRIM(UnitDescription))) ORDER BY n DESC")
    return {r[0]: k + 1 for k, r in enumerate(plat_cur.fetchall())}


def _calendar(hist, t):
    days = pd.Timestamp(hist.d0) + pd.to_timedelta(t, unit="D")
    return (days.weekday.to_numpy(np.float64), days.month.to_numpy(np.float64),
            days.day.to_numpy(np.float64))


def snapshots(hist, store_idx, units, rng, cap=ROWS_PER_STORE):
    """Training rows from one store's history (label window complete)."""
    rows_i, rows_t = [], []
    for t in range(91, hist.today_i - 2, SNAPSHOT_STEP):
        active = np.nonzero(hist.cs[:, t] - hist.cs[:, t - 91] > 0)[0]
        rows_i.append(active)
        rows_t.append(np.full(len(active), t, dtype=np.int64))
    i, t = np.concatenate(rows_i), np.concatenate(rows_t)
    h = rng.choice(np.array(H_CHOICES[hist.is_wh]), size=len(i))
    keep = t + 1 + h <= hist.today_i
    i, t, h = i[keep], t[keep], h[keep]
    if len(i) > cap:
        pick = np.sort(rng.choice(len(i), cap, replace=False))
        i, t, h = i[pick], t[pick], h[pick]
    f = hist.features(i, t, h, store_idx, units, *_calendar(hist, t))
    f[F.FEATURES] = f[F.FEATURES].astype(np.float32)
    f["y"] = hist.label(i, t, h)
    f["stocked_out"] = hist.stocked_out(i, t, h)
    f["t"] = t
    f["end"] = t + 1 + h
    return f


def collect(store_names=None, today=None, log=print, lines_since=None):
    """(training snapshots, order lines for the backtest, units map, store index)."""
    today = today or today_midnight()
    lconn, pconn = legacy_connection(), get_connection()
    pconn.timeout = 0
    rng = np.random.default_rng(7)
    try:
        lcur, pcur = lconn.cursor(), pconn.cursor()
        if not store_names:
            lcur.execute("SELECT DISTINCT StoreName FROM dbo.OrderManagementBackup WHERE StoreName IS NOT NULL")
            store_names = sorted(r[0] for r in lcur.fetchall())
        units = unit_map(pcur)
        store_index = {s: k for k, s in enumerate(store_names)}
        snaps, orders = [], []
        for s in store_names:
            meta = store_meta(pcur, s)
            if meta is None:
                log(f"{s}: not on the platform, skipped")
                continue
            t0 = time.time()
            raw = F.StoreHistory.load_raw(pcur, meta[1], meta[0], today,
                                          history_days=train_history_days(today))
            lines = F.load_lines(lcur, s, lines_since or ORDER_LINES_SINCE)
            # Imported legacy orders can predate the store's synced sales; a line
            # needs 91 days of sales before it and real sales after it.
            pcur.execute("SELECT MIN(TransactionDate) FROM sync.ProductSaleInformation "
                         "WHERE tenant_id = ? AND store_id = ?", meta[1], meta[0])
            first_sale = pcur.fetchone()[0]
            if len(lines) and first_sale is not None:
                lines = lines[lines["order_ts"] >= pd.Timestamp(first_sale) + pd.Timedelta(days=91)]
            codes = F.StoreHistory.raw_codes(raw)
            n_rows, n_lines = 0, 0
            for chunk in np.array_split(codes, max(1, -(-len(codes) // CHUNK_PRODUCTS))):
                hist = F.StoreHistory.build(raw, today, meta[2], chunk)
                snap = snapshots(hist, store_index[s], units, rng,
                                 cap=int(ROWS_PER_STORE * len(chunk) / len(codes)) + 1)
                snap["store"] = s
                snaps.append(snap)
                n_rows += len(snap)
                part = lines[lines["pc"].isin(chunk)] if len(lines) else lines
                lf = F.line_frame(hist, part, store_index[s], units, meta[2]) if len(part) else None
                if lf is not None:
                    lf["store"] = s
                    orders.append(lf)
                    n_lines += int(lf["y"].notna().sum())
                del hist
            del raw
            log(f"{s}: {len(codes):,} products, {n_rows:,} training rows, "
                f"{n_lines:,} finished order lines ({time.time() - t0:.0f}s)")
        return (pd.concat(snaps, ignore_index=True), pd.concat(orders, ignore_index=True),
                units, store_index)
    finally:
        lconn.close()
        pconn.close()


def evaluate(te, policies):
    su = te["line_su"].to_numpy(dtype=np.float64)
    y = te["y"].to_numpy(dtype=np.float64)
    cost = te["line_price"].to_numpy(dtype=np.float64) / np.maximum(su, 1)
    pos0 = te["stock"].to_numpy(dtype=np.float64) + te["pending"].to_numpy(dtype=np.float64)
    ideal = np.ceil(np.maximum(y - pos0, 0) / su - 1e-9) * su
    rows = []
    for name, q in policies.items():
        q = np.asarray(q, dtype=np.float64)
        pos = pos0 + q
        short = np.maximum(y - pos, 0)
        excess = np.maximum(pos - y, 0)
        rows.append({
            "policy": name, "lines": len(te),
            "order_packs": round(float((q / su).sum())), "order_value": round(float((q * cost).sum())),
            "short_units": round(float(short.sum())), "short_lines": int((short > 0).sum()),
            "excess_value": round(float((excess * cost).sum())),
            "mae_packs": round(float((np.abs(q - ideal) / su).mean()), 3),
        })
    return rows


def _xy(frame):
    w = np.where(frame["stocked_out"], 0.5, 1.0)
    return M.matrix(frame), (frame["y"] / frame["h"]).to_numpy(), w


def backtest(snaps, orders, alphas=ALPHAS, log=print, test_from=None):
    te = orders[orders["y"].notna()].copy()
    te["date"] = pd.to_datetime(te["order_ts"]).dt.normalize()
    if test_from is not None:
        te = te[te["date"] >= pd.Timestamp(test_from)]
    te = te.sort_values("order_ts").drop_duplicates(["store", "pc", "date"], keep="last")
    # Day index of the first tested order (every store's history starts on the same d0).
    today = today_midnight()
    d0 = pd.Timestamp(F.month_start(today - dt.timedelta(days=train_history_days(today))))
    first_t = (te["date"].min() - d0).days
    usable = snaps[snaps["end"] <= first_t]
    cut = usable["t"].max() - 42
    tr, va = usable[usable["t"] < cut], usable[usable["t"] >= cut]
    log(f"train {len(tr):,} rows, validation {len(va):,}, test {len(te):,} order lines "
        f"({te['date'].min().date()}..{te['date'].max().date()})")
    policies = {"engine (OrgOrderQty)": te["org_units"], "PM final (OrderQty)": te["pm_units"]}
    best = {}
    for a in alphas:
        t0 = time.time()
        X, y, w = _xy(tr)
        Xv, yv, _ = _xy(va)
        b = M.fit(X, y, w, a, Xv, yv)
        best[a] = b.best_iteration or b.current_iteration()
        demand = np.maximum(b.predict(M.matrix(te), num_iteration=best[a]), 0) * te["h"].to_numpy()
        policies[f"AI alpha {a}"] = M.ai_packs(demand, te["stock"], te["pending"], te["line_su"]) * te["line_su"].to_numpy()
        log(f"alpha {a}: {best[a]} trees ({time.time() - t0:.0f}s)")
    report = {"all": evaluate(te, policies)}
    ok = ~te["stocked_out"].to_numpy()
    report["shelf_never_empty"] = evaluate(te[ok], {k: np.asarray(q)[ok] for k, q in policies.items()})
    return report, best, te


def pick_alpha(report, alphas=ALPHAS):
    rows = {r["policy"]: r for r in report["all"]}
    engine_short = rows["engine (OrgOrderQty)"]["short_units"]
    ok = [a for a in alphas if rows[f"AI alpha {a}"]["short_units"] <= engine_short]
    if ok:
        return min(ok, key=lambda a: rows[f"AI alpha {a}"]["excess_value"])
    return min(alphas, key=lambda a: rows[f"AI alpha {a}"]["short_units"])


def train_final(snaps, alpha, rounds):
    X, y, w = _xy(snaps)
    return M.fit(X, y, w, alpha, rounds=rounds)


def parity(booster, frame, n=3000):
    """Max |numpy Forest - LightGBM| on a sample (must be ~0)."""
    X = M.matrix(frame.head(n))
    return float(np.abs(M.Forest(M.to_compact(booster)).predict(X) - booster.predict(X)).max())


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--stores", default="")
    ap.add_argument("--save", action="store_true")
    ap.add_argument("--alphas", default="")
    ap.add_argument("--tenant", default="", help="save as this tenant's own model (train on its stores only)")
    ap.add_argument("--lines-since", default="", help="order lines from this date (YYYY-MM-DD), incl. imported legacy orders")
    ap.add_argument("--test-from", default="", help="backtest only order lines from this date; history before it trains")
    args = ap.parse_args(argv)
    stores = [s.strip() for s in args.stores.split(",") if s.strip()] or None
    alphas = tuple(float(a) for a in args.alphas.split(",") if a.strip()) or ALPHAS
    lines_since = dt.datetime.strptime(args.lines_since, "%Y-%m-%d") if args.lines_since else None
    test_from = dt.datetime.strptime(args.test_from, "%Y-%m-%d") if args.test_from else None
    snaps, orders, units, store_index = collect(stores, lines_since=lines_since)
    report, best, te = backtest(snaps, orders, alphas, test_from=test_from)
    alpha = pick_alpha(report, alphas)
    print(json.dumps({"backtest": report, "trees": best, "picked_alpha": alpha}, indent=1))
    if not args.save:
        return
    rounds = int(best[alpha] * 1.1) + 1
    booster = train_final(snaps, alpha, rounds)
    print("numpy/LightGBM parity (max abs diff):", parity(booster, te))
    meta = {"features": F.FEATURES, "units": units, "store_index": store_index, "alpha": alpha,
            "rounds": rounds, "rows": len(snaps), "trained_until": str(today_midnight().date()),
            "backtest": report, "tenant_id": args.tenant.upper() or None, "stores": list(store_index)}
    conn = get_connection()
    try:
        version = M.save(conn, M.to_compact(booster), alpha, meta, tenant_id=args.tenant.upper() or None)
    finally:
        conn.close()
    print("saved + activated", version)


if __name__ == "__main__":
    main()
