"""AI order quantity -- daily history and features.

The model is a demand forecast: units a store will sell of a product over the
next h days (an order's cover days). It learns from the stores' own sales
history (sync.* since Apr 2025), sampled weekly for every product that sold in
the 91 days before; order lines only exist from late Oct 2026, so they are used
to TEST the suggestion and to score, not to train.

Per store, StoreHistory holds day-by-product matrices:
  D  demand: sales series C/M/W/X/CR/D net of R returns (+ TO for a warehouse,
     like its order engine)
  B  bills that sold the product
  P  receipts from purchase entry (packs + free) x SaleUnit
  Z  closing stock, rebuilt from ProductTrans opening stock + every movement
     (the same mapping as StockAtPurchase); used for out-of-stock days and to
     flag training windows where the shelf ran empty (sales under-state demand)

Monthly customers (owner 2026-12-11): a named customer (bill CustomerCode,
not walk-in 0) who bought the product on 3+ days in the year before, about
monthly (median gap 20-45 days over the last 6 buys). mc_cust / mc_units =
such customers and their usual units a month; mc_due = what they are due to
buy in the order's window (last buy + their gap, from day t up to t+h).

Features never use stock itself (low stock would teach "low sales"), only the
out-of-stock day counts. Everything before day t is history; the target is
sales on days [t+1, t+1+h).

Order lines: the order time is OrderId (yyyymmddHHMMSS) -- the backup's
Transactiondate is NOT the order date. "Pending" = the product's previous
order line that went to a supplier (Status 1) within 7 days, minus what
purchase entry received since.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

HISTORY_DAYS = 400
PENDING_MAX_DAYS = 5        # an order older than this and still not received is not coming
SALE_SERIES = ("C", "M", "W", "X", "CR", "D", "R")
ADJ_SERIES = ("SA", "ER", "SEA")
DEFAULT_DAYS = {False: (13, 18), True: (32, 35)}   # (min, max) when no header

FEATURES = [
    "store_idx", "is_wh", "h", "weekday", "month", "dom",
    "su", "ptype", "unit_code", "mrp", "price",
    "s1", "s3", "s7", "s14", "s28", "s56", "s91", "s182", "s364",
    "b7", "b28", "b91", "ad28", "ad91", "mx28", "mx91", "ly_h", "ly_28", "lsd_days",
    "p28", "p91", "grn_days", "grn_units", "grn_sap", "oos28", "oos91", "hist_days",
    "mc_cust", "mc_units", "mc_due",
]
MC_GAP = (20.0, 45.0)       # median days between a monthly customer's buys
MC_MIN_BUYS = 3             # buy days within the year before
MC_RECENT = 6               # gaps / qtys looked at (the latest ones)
MC_LATE = 15                # a due buy this many days late still counts as due

_PSI_SQL = """
SET NOCOUNT ON;
DECLARE @d0 datetime = ?;
SELECT s.ProductCode, DATEDIFF(day, @d0, s.TransactionDate) AS di,
       SUM(CASE WHEN RTRIM(s.SeriesName) IN ({sale}) THEN s.Quantity ELSE 0 END) AS sale_units,
       SUM(CASE WHEN RTRIM(s.SeriesName) = 'TO' THEN s.Quantity ELSE 0 END) AS to_units,
       SUM(CASE WHEN RTRIM(s.SeriesName) IN ({adj}) THEN s.Quantity ELSE 0 END) AS adj_units,
       COUNT(DISTINCT CASE WHEN RTRIM(s.SeriesName) IN ({sale}) THEN s.Bnumber END) AS bills
FROM sync.ProductSaleInformation s
{join}
WHERE s.tenant_id = ? AND s.store_id = ? AND s.TransactionDate >= @d0
  AND ISNULL(s.TransactionValidity, 0) = 0 AND RTRIM(s.SeriesName) IN ({sale}, {adj}, 'TO')
GROUP BY s.ProductCode, DATEDIFF(day, @d0, s.TransactionDate)
"""

_PURCHASE_SQL = """
SELECT p.ProductCode, DATEDIFF(day, ?, p.grndate) AS di, p.ID, RTRIM(p.InvoiceSeries) AS series,
       (ISNULL(p.stockreceived, 0) + ISNULL(p.FreeQty, 0)) * ISNULL(NULLIF(p.SaleUnit, 0), 1) AS units,
       p.StockAtPurchase
FROM sync.PurchaseTrans p
{join}
WHERE p.store_id = ? AND p.grndate >= ?
"""

# Named-customer sales per product and day (walk-in bills carry CustomerCode 0).
_CUST_SQL = """
SET NOCOUNT ON;
DECLARE @d0 datetime = ?;
SELECT s.ProductCode, DATEDIFF(day, @d0, s.TransactionDate) AS di, LTRIM(RTRIM(h.CustomerCode)) AS cust,
       SUM(s.Quantity) AS units
FROM sync.SaleInformation h WITH (NOLOCK)
JOIN sync.ProductSaleInformation s WITH (NOLOCK)
  ON s.tenant_id = h.tenant_id AND s.store_id = h.store_id AND s.Bnumber = h.BNumber
 AND s.TransactionDate >= h.BillDate AND s.TransactionDate < DATEADD(day, 1, h.BillDate)
{join}
WHERE h.tenant_id = ? AND h.store_id = ? AND h.BillDate >= @d0
  AND h.CustomerCode IS NOT NULL AND LTRIM(RTRIM(h.CustomerCode)) NOT IN ('', '0')
  AND ISNULL(s.TransactionValidity, 0) = 0 AND RTRIM(s.SeriesName) IN ({sale})
GROUP BY s.ProductCode, DATEDIFF(day, @d0, s.TransactionDate), LTRIM(RTRIM(h.CustomerCode))
HAVING SUM(s.Quantity) > 0
"""

_PT_SQL = """
SELECT t.ProductCode, t.MonthOfStatistics, t.OpeningStock
FROM sync.ProductTrans t
{join}
WHERE t.store_id = ? AND t.MonthOfStatistics >= ?
"""

_PRODUCTS_SQL = """
SELECT p.ProductCode, p.SaleUnit, p.ProductType, p.UnitDescription, p.MRP, p.PurchasePrice
FROM sync.Products p
{join}
WHERE p.store_id = ?
"""

_LINES_SQL = """
SELECT CAST(b.ProductCode AS int) AS pc, b.OrderId, b.TotalStock, b.SaleUnit, b.PurchasePrice,
       b.OrderQty, b.OrgOrderQty, b.OrQty, b.OrSupplier, b.Status, b.SkipReason, b.WantedType,
       h.MinDays, h.MaxDays, COALESCE(h.OrderDateTime, b.WantedDate) AS OrderAt
FROM dbo.{table} b
LEFT JOIN dbo.OrderHeaderDetails h ON h.StoreName = b.StoreName AND h.OrderId = b.OrderId
WHERE b.StoreName = ? AND b.ProductCode IS NOT NULL
  AND (b.OrderId >= ? OR (b.OrderId < ? AND b.WantedDate >= ?)){extra}
"""

# Orders from the old VB OrderManagement (imported 2026-12-13 from DELL-DESKTOP
# backups) carry 12-digit OrderIds that are not yyyymmddHHMMSS; their time comes
# from the header's OrderDateTime (else the line's WantedDate).
LEGACY_ORDER_ID_BELOW = 10 ** 13


def month_start(d):
    return dt.datetime(d.year, d.month, 1)


def _in(values):
    return ",".join(f"'{v}'" for v in values)


def _rows(cur, cols):
    return pd.DataFrame.from_records([tuple(r) for r in cur.fetchall()], columns=cols)


def _codes_join(cur, alias, codes):
    """Restrict a sync.* read to the given product codes via a temp table."""
    if codes is None:
        return ""
    cur.execute("IF OBJECT_ID('tempdb..#ai_codes') IS NOT NULL DROP TABLE #ai_codes")
    cur.execute("CREATE TABLE #ai_codes (pc int PRIMARY KEY)")
    cur.fast_executemany = True
    cur.executemany("INSERT INTO #ai_codes (pc) VALUES (?)", [(int(c),) for c in codes])
    cur.fast_executemany = False
    return f"JOIN #ai_codes c ON c.pc = {alias}.ProductCode"


def _cum(m, dtype=np.float32):
    cs = np.zeros((m.shape[0], m.shape[1] + 1), dtype=dtype)
    np.cumsum(m, axis=1, out=cs[:, 1:])
    return cs


_CHUNK = 40000


class StoreHistory:
    """Daily matrices of one store (rows = product codes, cols = days from d0)."""

    def __init__(self, codes, d0, today, is_wh):
        self.codes = pd.Index(np.asarray(codes, dtype="int64"))
        self.d0, self.today, self.is_wh = d0, today, bool(is_wh)
        self.today_i = (today - d0).days
        self.n_days = self.today_i + 1
        shape = (len(self.codes), self.n_days)
        self.D = np.zeros(shape, dtype=np.float32)
        self.B = np.zeros(shape, dtype=np.float32)
        self.P = np.zeros(shape, dtype=np.float32)
        self.Z = np.zeros(shape, dtype=np.float32)
        self.attrs = None
        self.grn = None
        self.mc = {}            # product row -> monthly-customer tables (see _fill_customers)

    @staticmethod
    def load_raw(cur, tenant_id, store_id, today, codes=None, history_days=HISTORY_DAYS):
        """One read of the store's sync.* history (optionally only ``codes``)."""
        d0 = month_start(today - dt.timedelta(days=history_days))
        join = _codes_join(cur, "s", codes)
        cur.execute(_PSI_SQL.format(join=join, sale=_in(SALE_SERIES), adj=_in(ADJ_SERIES)),
                    d0, tenant_id, store_id)
        psi = _rows(cur, ["pc", "di", "sale", "to", "adj", "bills"])
        join = _codes_join(cur, "p", codes)
        cur.execute(_PURCHASE_SQL.format(join=join), d0, store_id, d0)
        pur = _rows(cur, ["pc", "di", "id", "series", "units", "sap"]).dropna(subset=["pc"])
        join = _codes_join(cur, "t", codes)
        cur.execute(_PT_SQL.format(join=join), store_id, d0)
        pt = _rows(cur, ["pc", "month", "open"])
        join = _codes_join(cur, "p", codes)
        cur.execute(_PRODUCTS_SQL.format(join=join), store_id)
        prod = _rows(cur, ["pc", "su", "ptype", "unit", "mrp", "price"])
        join = _codes_join(cur, "s", codes)
        cur.execute(_CUST_SQL.format(join=join, sale=_in(SALE_SERIES)), d0, tenant_id, store_id)
        cust = _rows(cur, ["pc", "di", "cust", "units"])
        return {"d0": d0, "psi": psi, "pur": pur, "pt": pt, "prod": prod, "cust": cust}

    @staticmethod
    def raw_codes(raw):
        return np.unique(np.concatenate([raw["psi"]["pc"].to_numpy(dtype="int64"),
                                         raw["pur"]["pc"].to_numpy(dtype="int64")]))

    @classmethod
    def build(cls, raw, today, is_wh, codes):
        """Matrices for ``codes`` only (keeps memory bounded per chunk)."""
        h = cls(codes, raw["d0"], today, is_wh)
        part = {k: raw[k][raw[k]["pc"].isin(h.codes)].copy() for k in ("psi", "pur", "pt", "prod")}
        h._fill(part["psi"], part["pur"], part["pt"], part["prod"])
        cust = raw.get("cust")
        if cust is not None and len(cust):
            h._fill_customers(cust[cust["pc"].isin(h.codes)])
        return h

    @classmethod
    def load(cls, cur, tenant_id, store_id, today, is_wh, codes=None, history_days=HISTORY_DAYS):
        raw = cls.load_raw(cur, tenant_id, store_id, today, codes, history_days)
        return cls.build(raw, today, is_wh, cls.raw_codes(raw) if codes is None else codes)

    def _add(self, m, pc, di, values):
        rows = self.codes.get_indexer(np.asarray(pc, dtype="int64"))
        di = np.asarray(di, dtype="int64")
        ok = (rows >= 0) & (di >= 0) & (di < self.n_days)
        np.add.at(m, (rows[ok], di[ok]), np.asarray(values, dtype=np.float32)[ok])

    def _fill(self, psi, pur, pt, prod):
        for col in ("sale", "to", "adj", "bills"):
            psi[col] = pd.to_numeric(psi[col], errors="coerce").fillna(0)
        pur["units"] = pd.to_numeric(pur["units"], errors="coerce").fillna(0)
        demand = psi["sale"] + (psi["to"] if self.is_wh else 0)
        self._add(self.D, psi["pc"], psi["di"], demand)
        self._add(self.B, psi["pc"], psi["di"], psi["bills"])
        receipts = pur[pur["series"] != "PR"]
        self._add(self.P, receipts["pc"], receipts["di"], receipts["units"])

        # Closing stock per day: month opening (ProductTrans) + movements.
        move = np.zeros_like(self.D)
        self._add(move, psi["pc"], psi["di"], psi["adj"] - psi["sale"] - psi["to"])
        self._add(move, pur["pc"], pur["di"], pur["units"])
        cm = _cum(move, np.float64)
        del move
        opens = {}
        if len(pt):
            pt = pt.dropna(subset=["open"])
            pt["mi"] = [(pd.Timestamp(m).to_pydatetime() - self.d0).days for m in pt["month"]]
            for mi, grp in pt.groupby("mi"):
                vec = np.full(len(self.codes), np.nan)
                rows = self.codes.get_indexer(grp["pc"].to_numpy(dtype="int64"))
                ok = rows >= 0
                vec[rows[ok]] = grp["open"].to_numpy(dtype=np.float64)[ok]
                opens[int(mi)] = vec
        prev_close = np.zeros(len(self.codes))
        m = self.d0
        while True:
            ms = (m - self.d0).days
            if ms >= self.n_days:
                break
            nxt = dt.datetime(m.year + (m.month == 12), m.month % 12 + 1, 1)
            me = min((nxt - self.d0).days, self.n_days)
            open_v = opens.get(ms)
            start = prev_close if open_v is None else np.where(np.isnan(open_v), prev_close, open_v)
            self.Z[:, ms:me] = start[:, None] + cm[:, ms + 1:me + 1] - cm[:, ms][:, None]
            prev_close = self.Z[:, me - 1].astype(np.float64)
            m = nxt
        del cm

        self.cs = _cum(self.D)
        self.cb = _cum(self.B)
        self.cp = _cum(self.P)
        self.ca = _cum((self.D > 0).astype(np.float32))
        self.co = _cum((self.Z <= 0).astype(np.float32))
        self.B = None   # only the running totals are needed from here on
        # Last sale day index up to each day (-1 = none yet).
        idx = np.where(self.D > 0, np.arange(self.n_days, dtype=np.int32)[None, :], -1)
        self.last_sale = np.maximum.accumulate(idx, axis=1)
        active = (self.D != 0) | (self.P != 0)
        self.first_day = np.where(active.any(axis=1), active.argmax(axis=1), self.n_days).astype(np.int64)

        prod = prod.drop_duplicates("pc").set_index("pc")
        a = prod.reindex(self.codes)
        self.attrs = {
            "su": np.maximum(pd.to_numeric(a["su"], errors="coerce").fillna(1).to_numpy(np.float64), 1),
            "ptype": pd.to_numeric(a["ptype"], errors="coerce").fillna(-1).to_numpy(np.float64),
            "unit": a["unit"].fillna("").astype(str).str.strip().str.upper().to_numpy(),
            "mrp": pd.to_numeric(a["mrp"], errors="coerce").fillna(0).to_numpy(np.float64),
            "price": pd.to_numeric(a["price"], errors="coerce").fillna(0).to_numpy(np.float64),
        }
        g = (receipts.sort_values("id").groupby(["pc", "di"], as_index=False)
             .agg(units=("units", "sum"), sap=("sap", "first")))
        g["pc"] = g["pc"].astype("int64")
        g["di"] = g["di"].astype("int64")
        self.grn = g.sort_values("di")

    def _fill_customers(self, cust):
        """Per (product, customer) with 3+ buy days: for k = buys before day t,
        whether the customer is monthly then, their gap, usual units and last buy."""
        cust = cust.assign(units=pd.to_numeric(cust["units"], errors="coerce").fillna(0))
        cust = cust[cust["units"] > 0]
        for (pc, _c), g in cust.groupby(["pc", "cust"], sort=False):
            if len(g) < MC_MIN_BUYS:
                continue
            row = self.codes.get_loc(int(pc)) if int(pc) in self.codes else -1
            if row < 0:
                continue
            g = g.sort_values("di")
            e = g["di"].to_numpy(dtype=np.int64)
            q = g["units"].to_numpy(dtype=np.float64)
            n = len(e)
            reg = np.zeros(n + 1, dtype=bool)
            gap = np.zeros(n + 1)
            qty = np.zeros(n + 1)
            last = np.full(n + 1, -10 ** 6, dtype=np.int64)
            for k in range(MC_MIN_BUYS, n + 1):
                lo = max(0, k - MC_RECENT - 1)
                days = e[lo:k]
                days = days[days >= e[k - 1] - 365]
                if len(days) < MC_MIN_BUYS:
                    continue
                gm = float(np.median(np.diff(days)))
                if MC_GAP[0] <= gm <= MC_GAP[1]:
                    reg[k], gap[k] = True, gm
                    qty[k] = float(np.median(q[max(0, k - MC_RECENT):k]))
                    last[k] = e[k - 1]
            if reg.any():
                self.mc.setdefault(row, []).append((e, reg, gap, qty, last))

    def _customers(self, i, t, h):
        """(mc_cust, mc_units, mc_due) for queries (i, t, h); buys before day t only."""
        n = len(i)
        cnt, units, due = np.zeros(n), np.zeros(n), np.zeros(n)
        if not self.mc:
            return cnt, units, due
        order = np.argsort(i, kind="mergesort")
        si = i[order]
        starts = np.searchsorted(si, list(self.mc.keys()), side="left")
        ends = np.searchsorted(si, list(self.mc.keys()), side="right")
        for (row, pairs), a, b in zip(self.mc.items(), starts, ends):
            if a == b:
                continue
            rows = order[a:b]
            tt, hh = t[rows], h[rows]
            for e, reg, gap, qty, last in pairs:
                k = np.searchsorted(e, tt, side="left")
                g = gap[k]
                # A customer twice their gap late has stopped coming.
                on = reg[k] & (tt - last[k] <= 2 * g)
                nxt = last[k] + g
                cnt[rows] += on
                units[rows] += np.where(on, qty[k] * 30.0 / np.where(g > 0, g, 30.0), 0.0)
                due[rows] += np.where(on & (nxt >= tt - MC_LATE) & (nxt < tt + 1 + hh), qty[k], 0.0)
        return cnt, units, due

    # -- features ---------------------------------------------------------
    def _w(self, cs, i, t, w):
        return cs[i, t] - cs[i, np.maximum(t - w, 0)]

    def _wmax(self, i, t, w):
        out = np.zeros(len(i))
        for a in range(0, len(i), _CHUNK):
            ii, tt = i[a:a + _CHUNK], t[a:a + _CHUNK]
            idx = tt[:, None] - 1 - np.arange(w)[None, :]
            vals = self.D[ii[:, None], np.clip(idx, 0, None)]
            out[a:a + _CHUNK] = np.where(idx >= 0, vals, 0).max(axis=1)
        return out

    def features(self, i, t, h, store_idx, unit_map, weekday, month, dom):
        i = np.asarray(i, dtype=np.int64)
        t = np.asarray(t, dtype=np.int64)
        h = np.asarray(h, dtype=np.int64)
        f = {"store_idx": np.full(len(i), float(store_idx)), "is_wh": np.full(len(i), float(self.is_wh)),
             "h": h.astype(np.float64), "weekday": weekday, "month": month, "dom": dom}
        f["su"] = self.attrs["su"][i]
        f["ptype"] = self.attrs["ptype"][i]
        f["unit_code"] = np.array([float(unit_map.get(u, 0)) for u in self.attrs["unit"][i]])
        f["mrp"] = self.attrs["mrp"][i]
        f["price"] = self.attrs["price"][i]
        for w in (1, 3, 7, 14, 28, 56, 91, 182, 364):
            f[f"s{w}"] = self._w(self.cs, i, t, w)
        for w in (7, 28, 91):
            f[f"b{w}"] = self._w(self.cb, i, t, w)
        f["ad28"] = self._w(self.ca, i, t, 28)
        f["ad91"] = self._w(self.ca, i, t, 91)
        f["mx28"] = self._wmax(i, t, 28)
        f["mx91"] = self._wmax(i, t, 91)
        a = t + 1 - 364
        n = self.cs.shape[1] - 1
        f["ly_h"] = np.where(a >= 0, self.cs[i, np.clip(a + h, 0, n)] - self.cs[i, np.clip(a, 0, n)], -1.0)
        b = t - 364 - 28
        f["ly_28"] = np.where(b >= 0, self.cs[i, np.clip(b + 28, 0, n)] - self.cs[i, np.clip(b, 0, n)], -1.0)
        ls = self.last_sale[i, np.maximum(t - 1, 0)]
        f["lsd_days"] = np.where((t > 0) & (ls >= 0), t - 1 - ls, 999).astype(np.float64)
        f["p28"] = self._w(self.cp, i, t, 28)
        f["p91"] = self._w(self.cp, i, t, 91)
        left = pd.DataFrame({"pc": self.codes.to_numpy()[i], "t": t, "row": np.arange(len(i))})
        grn = self.grn.rename(columns={"di": "t"}).assign(gt=lambda x: x["t"].astype(np.float64))
        m = pd.merge_asof(left.sort_values("t"), grn, on="t", by="pc",
                          allow_exact_matches=False, direction="backward").sort_values("row")
        gt = m["gt"].to_numpy(dtype=np.float64)
        f["grn_days"] = np.where(np.isnan(gt), 999.0, t - gt)
        f["grn_units"] = m["units"].fillna(-1).to_numpy(dtype=np.float64)
        f["grn_sap"] = pd.to_numeric(m["sap"], errors="coerce").fillna(-1).to_numpy(dtype=np.float64)
        f["oos28"] = self._w(self.co, i, t, 28)
        f["oos91"] = self._w(self.co, i, t, 91)
        f["hist_days"] = np.clip(t - self.first_day[i], 0, 400).astype(np.float64)
        f["mc_cust"], f["mc_units"], f["mc_due"] = self._customers(i, t, h)
        return pd.DataFrame(f)[FEATURES]

    def label(self, i, t, h):
        """Units sold on days [t+1, t+1+h); NaN when the window is not complete."""
        end = t + 1 + h
        ok = end <= self.today_i
        n = self.cs.shape[1] - 1
        y = self.cs[i, np.clip(end, 0, n)] - self.cs[i, np.clip(t + 1, 0, n)]
        return np.where(ok, y, np.nan)

    def stocked_out(self, i, t, h):
        """True where the shelf ran empty during [t+1, t+1+h)."""
        n = self.co.shape[1] - 1
        days = self.co[i, np.clip(t + 1 + h, 0, n)] - self.co[i, np.clip(t + 1, 0, n)]
        return days > 0

    def day_index(self, when):
        return (pd.Timestamp(when).normalize() - pd.Timestamp(self.d0)).days


# -- order lines ---------------------------------------------------------------
def order_id_for(ts):
    return int(ts.strftime("%Y%m%d%H%M%S"))


def load_lines(legacy_cur, store_name, since, current_order_id=None):
    """Backup lines of orders placed since ``since``, plus the current order's
    lines (flag is_current) when ``current_order_id`` is given."""
    params = (store_name, order_id_for(since), LEGACY_ORDER_ID_BELOW, since)
    legacy_cur.execute(_LINES_SQL.format(table="OrderManagementBackup", extra=""), *params)
    cols = [d[0] for d in legacy_cur.description]
    frames = [_rows(legacy_cur, cols).assign(is_current=False)]
    if current_order_id is not None:
        legacy_cur.execute(_LINES_SQL.format(table="OrderManagement", extra=" AND b.OrderId = ?"),
                           *params, int(current_order_id))
        frames.append(_rows(legacy_cur, cols).assign(is_current=True))
    lines = pd.concat(frames, ignore_index=True)
    if not len(lines):
        return lines
    ids = lines["OrderId"].astype("int64")
    lines["order_ts"] = pd.to_datetime(ids.astype(str), format="%Y%m%d%H%M%S", errors="coerce")
    legacy = ids < LEGACY_ORDER_ID_BELOW
    if legacy.any():
        at = pd.to_datetime(lines.loc[legacy, "OrderAt"], errors="coerce")
        lines.loc[legacy, "order_ts"] = at.groupby(ids[legacy]).transform("min")
    lines = lines[lines["order_ts"].notna()].copy()
    lines["pc"] = lines["pc"].astype("int64")
    return lines.sort_values(["pc", "order_ts", "is_current"], kind="mergesort").reset_index(drop=True)


def _num(s, default=0.0):
    return pd.to_numeric(s, errors="coerce").fillna(default).to_numpy(dtype=np.float64)


def _pending(hist, i, t, sent, units):
    """Units ordered but not received yet, per line: the receipts from each
    order's day on are matched to the open orders oldest first (as the
    Procurement pending panel does); an order older than PENDING_MAX_DAYS is
    not coming any more and takes no receipt. Stores order the same shortage
    again each day the supplier doesn't send it (NMS ordered Dolo 9 times in a
    week, got 2 boxes), so only the biggest open order counts as on the way.
    Lines must be sorted by product, then time."""
    out = np.zeros(len(i))
    last_day = hist.P.shape[1] - 1
    bounds = np.flatnonzero(np.diff(i)) + 1
    for a, b in zip(np.r_[0, bounds], np.r_[bounds, len(i)]):
        if not sent[a:b].any():
            continue
        p, open_, d = hist.P[i[a]], [], None
        for r in range(a, b):
            day = int(t[r])
            if open_:
                # Receipts up to and including the order day (stock on the line has them).
                while d <= min(day, last_day):
                    got = float(p[d])
                    for o in open_:
                        if got <= 0:
                            break
                        if o[0] <= d <= o[0] + PENDING_MAX_DAYS and o[1] > 0:
                            take = min(got, o[1])
                            o[1] -= take
                            got -= take
                    d += 1
                open_ = [o for o in open_ if o[1] > 0 and day - o[0] <= PENDING_MAX_DAYS]
                out[r] = max((o[1] for o in open_), default=0.0)
            if sent[r]:
                if not open_:
                    d = day if d is None else max(d, day)
                open_.append([day, float(units[r])])
    return out


def line_frame(hist, lines, store_idx, unit_map, is_wh):
    """Features + order facts (stock, pending, engine/PM qty, label) for order lines."""
    lines = lines[hist.codes.get_indexer(lines["pc"].to_numpy()) >= 0].copy()
    if not len(lines):
        return None
    ts = lines["order_ts"]
    i = hist.codes.get_indexer(lines["pc"].to_numpy())
    t = (ts.dt.normalize() - pd.Timestamp(hist.d0)).dt.days.to_numpy(dtype=np.int64)
    max_d = _num(lines["MaxDays"], np.nan)
    h = np.where(np.isnan(max_d) | (max_d <= 0), DEFAULT_DAYS[bool(is_wh)][1], max_d)
    # Fast-mover lines ("Fast Mover 7/11 Days") cover their own max days, not the order's.
    fast_d = _num(lines["WantedType"].astype(str).str.extract(r"Fast Mover\s*\d+\s*/\s*(\d+)", expand=False), np.nan)
    h = np.where(fast_d > 0, fast_d, h)
    h = np.clip(h, 1, 60).astype(np.int64)
    f = hist.features(i, t, h, store_idx, unit_map, ts.dt.weekday.to_numpy(np.float64),
                      ts.dt.month.to_numpy(np.float64), ts.dt.day.to_numpy(np.float64))
    f.index = lines.index
    su = np.maximum(_num(lines["SaleUnit"], 1.0), 1.0)
    f["line_su"] = su
    f["stock"] = _num(lines["TotalStock"])
    f["line_price"] = _num(lines["PurchasePrice"])
    f["org_units"] = _num(lines["OrgOrderQty"]) * su
    f["pm_units"] = _num(lines["OrderQty"]) * su

    # Pending: every order of the product that went to a supplier (Status 1;
    # a Status 2 line only carries an earlier order forward), less what has been
    # received since (as Procurement's "not received yet"); the biggest open one counts.
    qty = np.where(lines["OrQty"].notna(), _num(lines["OrQty"]), _num(lines["OrderQty"]))
    sent = ((lines["Status"].astype(str).str.strip() == "1").to_numpy()
            & lines["SkipReason"].isna().to_numpy()
            & (lines["OrSupplier"].fillna("").astype(str).str.strip() != "").to_numpy()
            & (qty > 0))
    f["pending"] = _pending(hist, i, t, sent, qty * su)

    f["y"] = hist.label(i, t, h)
    f["stocked_out"] = hist.stocked_out(i, t, h)
    f["pc"] = lines["pc"].to_numpy()
    f["order_id"] = lines["OrderId"].astype("int64").to_numpy()
    f["order_ts"] = ts.to_numpy()
    f["is_current"] = lines["is_current"].to_numpy(dtype=bool)
    return f
