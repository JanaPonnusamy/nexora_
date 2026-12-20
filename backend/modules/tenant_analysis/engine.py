"""Tenant Analysis reports (pure pandas over the frames from data.load).

Rules (owner-agreed on the SMS / SUCCESS reports, Dec 2026):
- Product codes differ between stores, so the same item elsewhere is matched by
  name (spaces, pack size like 10'S, TAB/CAP words ignored).
- Supply from the own warehouse (settings.own_supplier_pattern, plus TI transfers in) and
  from sister stores (settings.sister_supplier_pattern) is shown in its own rows; rate
  comparisons use outside suppliers only; warehouses are compared with their own bills.
- Purchase value = amount paid = net cost per received unit x (paid + free units).
  Supplier discount = PTR x paid units - amount paid (bill discount; free goods are their own benefit).
- Stock is moved from a branch only when that branch has not sold it in 90 days.
- A store's head-office copy can hold a stale duplicate of another store
  (seen: SMA held SMAG's 900000+ codes). Such code blocks are detected and dropped.
"""
from __future__ import annotations

import re

import numpy as np
import pandas as pd

MOVE, WAREHOUSE, BRANCH, BUY = ("Move from branch", "Warehouse has stock", "Branch has, selling", "Buy from supplier")
SOURCE_ORDER = [MOVE, WAREHOUSE, BRANCH, BUY]
BANDS = ["Slow (31-90 days)", "Non-moving (91-180 days)", "Dead (over 180 days)", "No sale on record",
         "Received in 90 days, not sold"]
CORE = BANDS[1:4]


def name_key(n):
    n = str(n or "").upper()
    n = re.sub(r"\b\d+\s*'?\s*S\b", " ", n)
    n = re.sub(r"\b(TABLETS?|TABS?|CAPSULES?|CAPS?|NOS)\b", " ", n)
    return re.sub(r"[^A-Z0-9]", "", n)


# ---------------------------------------------------------------- cleaning
def mirror_blocks(products, sales, min_rows=1000, min_sold=50, quiet_days=30):
    """[(copy_store, source_store, lo, hi)] code blocks (100,000 wide) that are a stale
    copy of another store (seen: SMA held SMAG's 900000+ codes, frozen on 22 Oct).
    Stores share one product master, so equal codes + names alone prove nothing. A copy
    is a block with the same code + name as the other store on 1000+ rows whose items
    sold (50+ of them) and then ALL stopped selling for 30+ days, while the same block
    in the other store still sells (50+ items in the last 30 days)."""
    p = products[["st", "pc", "name", "stock"]].copy()
    p["blk"] = p.pc // 100000
    s = sales[["st", "pc", "last_sale"]].copy()
    if s.empty:
        return []
    cut = s.last_sale.max() - pd.Timedelta(days=quiet_days)
    s["blk"] = s.pc // 100000
    sold = s.groupby(["st", "blk"]).pc.count()
    recent = s[s.last_sale >= cut].groupby(["st", "blk"]).pc.count()
    found = []
    stores = sorted(p.st.unique())
    for i, a in enumerate(stores):
        for b in stores[i + 1:]:
            m = p[p.st == a].merge(p[p.st == b], on="pc", suffixes=("", "_b"))
            m = m[m.name.fillna("") == m.name_b.fillna("")]
            for blk, g in m.groupby("blk"):
                if len(g) < min_rows:
                    continue
                for copy, src in ((a, b), (b, a)):
                    if (sold.get((copy, blk), 0) >= min_sold and recent.get((copy, blk), 0) == 0
                            and recent.get((src, blk), 0) >= min_sold):
                        held = g[(g.stock.fillna(0) != 0) | (g.stock_b.fillna(0) != 0)]
                        same = float((held.stock == held.stock_b).mean()) if len(held) else 0.0
                        found.append((copy, src, int(blk) * 100000, int(blk + 1) * 100000, same))
    # one source per copied block: the store whose stock it still matches best
    seen, out = set(), []
    for f in sorted(found, key=lambda f: -f[4]):
        if (f[0], f[2]) not in seen:
            seen.add((f[0], f[2]))
            out.append(f[:4])
    return out


def drop_blocks(frames, blocks):
    for copy, _src, lo, hi in blocks:
        for k in ("products", "sales", "pt_last", "purch", "batches"):
            f = frames[k]
            frames[k] = f[~((f.st == copy) & (f.pc >= lo) & (f.pc < hi))]
    return frames


def warehouses(series, settings):
    """Stores whose sales are mostly distribution bills (series D), unless set explicitly."""
    if settings.get("warehouses"):
        return [str(s).upper() for s in settings["warehouses"]]
    t = series.groupby("st").n.sum()
    d = series[series.ser.str.upper() == "D"].groupby("st").n.sum()
    return sorted(s for s in t.index if d.get(s, 0) >= 0.5 * t[s])


# ---------------------------------------------------------------- shared prep
def prepare(fr, settings, asof):
    asof = pd.Timestamp(asof)
    blocks = mirror_blocks(fr["products"], fr["sales"])
    fr = drop_blocks(fr, blocks)
    wh = warehouses(fr["series"], settings)
    retail = [s for s in sorted(fr["stores"].st) if s not in wh]
    own = re.compile(settings.get("own_supplier_pattern") or r"(?!x)x", re.I)
    sister = re.compile(settings.get("sister_supplier_pattern") or r"(?!x)x", re.I)

    sp = fr["suppliers"].drop_duplicates(["st", "sup"])
    sn = sp.set_index(["st", "sup"]).sname.astype(str).str.strip().str.lstrip("~").str.strip()
    pu = fr["purch"].copy()
    pu["ser"] = pu.ser.fillna("").str.strip().str.upper()
    pu["sname"] = [sn.get((a, b), "") or f"Supplier {b}" for a, b in zip(pu.st, pu.sup)]
    pu.loc[pu.ser == "TI", "sname"] = "Transfer in (own warehouse)"
    pu["own"] = pu.sname.str.contains(own) | (pu.ser == "TI")
    pu["sister"] = pu.sname.str.contains(sister) & ~pu.own
    for c in ("qty", "free", "cost"):
        pu[c] = pd.to_numeric(pu[c], errors="coerce").fillna(0)
    # itemcost is the net cost per received unit (discount and free goods spread over paid + free),
    # so the amount paid for a line is cost x (paid + free units).
    pu["units"] = pu.qty + pu.free.clip(lower=0)
    pu["v"] = pu.units * pu.cost

    pr = fr["products"].copy()
    pr["name"] = pr.name.fillna("").str.strip().str.lstrip("*~").str.strip()
    pr["key"] = pr.name.map(name_key)
    pr["su"] = pr.su.where(pr.su > 0, 1).fillna(1)
    iv = pu[(pu.ser == "IV") & (pu.qty > 0) & (pu.cost > 0)].sort_values(["grndate", "id"])
    last = iv.groupby(["st", "pc"]).last()[["grndate", "sname", "cost"]].rename(columns=lambda c: "l_" + c)
    lastany = pu[pu.qty > 0].groupby(["st", "pc"]).grndate.max().rename("l_any")
    p = pr.merge(fr["sales"], on=["st", "pc"], how="left").merge(fr["pt_last"], on=["st", "pc"], how="left")
    p = p.join(last, on=["st", "pc"]).join(lastany, on=["st", "pc"])
    if "mx90" not in p:
        p["mx90"] = 0
    for c in ("q90", "b90", "q30", "amt90", "cost90", "mx90"):
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0)
    for c in ("last_sale", "last_bill", "last_grn", "l_grndate", "l_any"):
        p[c] = pd.to_datetime(p[c], errors="coerce")
    p["last_sold"] = p[["last_sale", "last_bill"]].max(axis=1)
    p["unit_cost"] = np.where(p.cost > 0, p.cost, p.l_cost) / p.su
    p["value"] = (p.stock.clip(lower=0) * p.unit_cost).fillna(0)
    k = p[p.key != ""].groupby(["st", "key"]).agg(k_stock=("stock", lambda s: s.clip(lower=0).sum()), k_q90=("q90", "sum"),
                                                  k_q30=("q30", "sum"), k_last=("last_sold", "max"),
                                                  k_value=("value", "sum"))
    return dict(p=p, pu=pu, k=k, ks={s: g.droplevel(0) for s, g in k.groupby(level=0)}, blocks=blocks,
                wh=wh, retail=retail, asof=asof, fr=fr, own=own, sister=sister)


def _others(ctx, st, kk, stock_only=True):
    out = []
    for o in ctx["retail"] + ctx["wh"]:
        ks = ctx["ks"].get(o)
        if o == st or ks is None or kk not in ks.index:
            continue
        r = ks.loc[kk]
        if stock_only and r.k_stock <= 0:
            continue
        out.append((o, float(r.k_stock), float(r.k_q90), float(r.k_q30), r.k_last))
    return out


# ---------------------------------------------------------------- 1. nil stock
def nil_stock(ctx, min_bills=3, recent_days=30):
    p, asof, wh = ctx["p"], ctx["asof"], ctx["wh"]
    n = p[p.st.isin(ctx["retail"]) & (p.stock <= 0) & (p.b90 >= min_bills)].copy()
    n["dup"] = [ctx["k"].k_stock.get((s, kk), 0) > 0 for s, kk in zip(n.st, n.key)]
    n = n[~n.dup].sort_values(["st", "b90"], ascending=[True, False]).drop_duplicates(["st", "key"])
    stopped = n[n.last_sold < asof - pd.Timedelta(days=recent_days)].copy()
    kv = ctx["k"].k_value
    stopped["elsewhere"] = [_others(ctx, s, kk) for s, kk in zip(stopped.st, stopped.key)]
    stopped["grp_stock"] = [sum(o[1] for o in x) for x in stopped.elsewhere]
    stopped["grp_value"] = [sum(float(kv.get((o[0], kk), 0)) for o in x) for x, kk in zip(stopped.elsewhere, stopped.key)]
    n = n[n.last_sold >= asof - pd.Timedelta(days=recent_days)].copy()
    oth = [_others(ctx, s, kk) for s, kk in zip(n.st, n.key)]
    n["wh_stock"] = [[o for o in x if o[0] in wh] for x in oth]
    n["branches"] = [[o for o in x if o[0] not in wh] for x in oth]
    n["move"] = [[o for o in x if o[2] == 0] for x in n.branches]
    n["source"] = np.select([n.move.map(bool), n.wh_stock.map(bool), n.branches.map(bool)], [MOVE, WAREHOUSE, BRANCH], BUY)
    n["regular"] = n.b90 >= 26
    n["so"] = n.source.map({s: i for i, s in enumerate(SOURCE_ORDER)})
    return n.sort_values(["st", "so", "b90"], ascending=[True, True, False]), stopped


def stock_runs(mv, items, opening, since, end):
    """Zero-stock runs per store-item from the day movements (data.stock_moves), anchored every month on the billing
    software's own month figures (data.stock_open: OpeningStock / StockInHand), so a wrongly keyed line can never carry
    into another month. A day is nil when the stock at its end is 0 or below.
    A month counts as checked (ok) when opening + its movements = its closing stock (today's stock for this month),
    within one unit. A nil run is reliable (ok) when all its months are checked and nothing was sold while it lasted.
    items = st, pc, stock (today). Returns st, pc, start, end (inclusive days), known (began after `since`),
    refilled (stock came back), ok."""
    since = pd.Timestamp(since).to_period("M").start_time
    end = pd.Timestamp(end).normalize()
    cur_m = end.to_period("M")
    months = pd.period_range(since.to_period("M"), cur_m, freq="M")
    cols = ["st", "pc", "start", "end", "known", "refilled", "ok"]
    it = items[["st", "pc", "stock"]].drop_duplicates(["st", "pc"]).copy()
    it["stock"] = pd.to_numeric(it.stock, errors="coerce").fillna(0)
    op = opening.merge(it[["st", "pc"]], on=["st", "pc"]).copy()
    op["mon"] = pd.to_datetime(op.m).dt.to_period("M")
    for c in ("o", "c"):
        op[c] = pd.to_numeric(op[c], errors="coerce")
    prev = op.assign(mon=op.mon + 1).rename(columns={"c": "prev_c"})[["st", "pc", "mon", "prev_c"]]
    nxt = op.assign(mon=op.mon - 1).rename(columns={"o": "next_o"})[["st", "pc", "mon", "next_o"]]
    op = op[op.mon.isin(months)]
    m = mv.merge(it[["st", "pc"]], on=["st", "pc"])
    m = m[m.d >= since].copy()
    m["mon"] = m.d.dt.to_period("M")
    keys = pd.concat([op[["st", "pc"]], m[["st", "pc"]]]).drop_duplicates()
    # every item x month of the window (a month with no row and no movement keeps the stock it had)
    grid = keys.merge(pd.DataFrame({"mon": months}), how="cross")
    grid = grid.merge(op[["st", "pc", "mon", "o", "c"]], on=["st", "pc", "mon"], how="left")
    grid = grid.merge(prev, on=["st", "pc", "mon"], how="left").merge(nxt, on=["st", "pc", "mon"], how="left")
    msum = m.groupby(["st", "pc", "mon"]).q.sum().rename("msum")
    grid = grid.join(msum, on=["st", "pc", "mon"])
    grid["moved"] = grid.msum.notna()
    grid["msum"] = grid.msum.fillna(0)
    grid["o"] = grid.o.fillna(grid.prev_c)
    grid = grid.join(it.set_index(["st", "pc"]).stock, on=["st", "pc"])
    grid["target"] = np.where(grid.mon == cur_m, grid.stock, grid.c.fillna(grid.next_o))
    grid = grid.sort_values(["st", "pc", "mon"]).reset_index(drop=True)
    gk = grid.groupby(["st", "pc"], sort=False)
    # no row and no movement: the stock did not change -> carry the last known closing forward (then back for the first months)
    still = grid.o.isna() & ~grid.moved
    grid["close_known"] = grid.o + grid.msum
    carry = gk.close_known.ffill()
    carry = carry.fillna(carry.groupby([grid.st, grid.pc]).bfill())
    grid.loc[still, "o"] = carry[still]
    grid.loc[still & grid.target.isna(), "target"] = carry[still & grid.target.isna()]
    grid["close"] = grid.o + grid.msum
    grid["ok"] = grid.o.notna() & grid.target.notna() & ((grid.close - grid.target).abs() < 1)
    mstart = {x: max(x.start_time, since) for x in months}
    mend = {x: min(x.end_time.normalize(), end) for x in months}
    grid["ms"] = grid.mon.map(mstart)
    grid["me"] = grid.mon.map(mend)
    # segments: from the month start at the opening stock, then one per movement day
    m = m.merge(grid[["st", "pc", "mon", "o", "ok", "me"]], on=["st", "pc", "mon"]).sort_values(["st", "pc", "d"]).reset_index(drop=True)
    g = m.groupby(["st", "pc", "mon"], sort=False)
    m["s"] = m.o + g.q.cumsum()
    m["e"] = (g.d.shift(-1) - pd.Timedelta(days=1)).fillna(m.me)
    first = g.d.min().rename("d1")
    g0 = grid.join(first, on=["st", "pc", "mon"])
    g0["e"] = (g0.d1 - pd.Timedelta(days=1)).fillna(g0.me)
    seg0 = pd.DataFrame({"st": g0.st, "pc": g0.pc, "b": g0.ms, "e": g0.e, "s": g0.o, "ok": g0.ok, "q": 0.0})
    seg0 = seg0[(seg0.e >= seg0.b) & seg0.s.notna()]
    flat = it[~it.set_index(["st", "pc"]).index.isin(keys.set_index(["st", "pc"]).index)]
    seg_n = pd.DataFrame({"st": flat.st, "pc": flat.pc, "b": since, "e": end, "s": flat.stock, "ok": True, "q": 0.0})
    seg = pd.concat([seg0, m.rename(columns={"d": "b"})[["st", "pc", "b", "e", "s", "ok", "q"]], seg_n], ignore_index=True)
    seg = seg[seg.e >= seg.b].sort_values(["st", "pc", "b"]).reset_index(drop=True)
    if seg.empty:
        return pd.DataFrame(columns=cols)
    seg["nil"] = seg.s <= 0
    newp = (seg.st != seg.st.shift()) | (seg.pc != seg.pc.shift())
    seg["rid"] = (newp | (seg.nil != seg.nil.shift())).cumsum()
    seg["sold_in"] = (seg.q < 0) & (seg.rid == seg.rid.shift())     # a sale on a later day of a zero-stock run
    r = seg[seg.nil].groupby("rid").agg(st=("st", "first"), pc=("pc", "first"), start=("b", "min"), end=("e", "max"),
                                        ok=("ok", "all"), sold_in=("sold_in", "any")).reset_index(drop=True)
    r["ok"] = r.ok & ~r.sold_in
    r["known"] = r.start > since
    r["refilled"] = r.end < end
    return r[cols]


def _overlap(r, a, b):
    s = r.start.where(r.start > a, a)
    e = r.end.where(r.end < b, b)
    return ((e - s).dt.days + 1).clip(lower=0)


def nil_since(n, runs, asof, since):
    """Adds nil_from / nil_days (days at zero stock up to asof) to today's nil list. Runs that began before the movement
    window show the window start with nil_more = True ("more than")."""
    asof = pd.Timestamp(asof).normalize()
    op = runs[~runs.refilled & runs.ok].drop_duplicates(["st", "pc"], keep="last").set_index(["st", "pc"])
    st = [op.start.get((s, c)) for s, c in zip(n.st, n.pc)]
    n["nil_from"] = pd.to_datetime(pd.Series(st, index=n.index))
    n["nil_more"] = [bool(op.known.get((s, c)) is False) for s, c in zip(n.st, n.pc)]
    # no checked run (stock lines do not add up to the month stock): the last sale is when it ran out
    if "last_sold" in n:
        n["nil_from"] = n.nil_from.fillna(pd.to_datetime(n.last_sold).dt.normalize())
    n["nil_from"] = n.nil_from.fillna(pd.Timestamp(since))
    n["nil_days"] = (asof - n.nil_from).dt.days.clip(lower=0)
    return n


def sup_short(name):
    """Short supplier name for narrow columns: R.P.P.AGENCIES -> RPP, SRI MURUGAN MEDICAL AGENCIES -> Sri Murugan."""
    n = re.sub(r"\b(PVT|PRIVATE|LTD|LIMITED|THE|AND)\b", " ", str(name or "").upper())
    toks = [t for t in re.split(r"[\s.,()&/\-]+", n) if t]
    lead = []
    while toks and len(toks[0]) == 1:
        lead.append(toks.pop(0))
    if lead:
        return "".join(lead)
    if not toks:
        return ""
    w = toks[0]
    if w in ("SRI", "SHRI", "SREE", "NEW", "MS") and len(toks) > 1:
        w += " " + toks[1]
    return w if len(w) <= 4 else w.title()[:16]


def portal_offers(ctx, portal):
    """{name key: [(short supplier, stock), ...]} from the supplier stock lists (portal harvest / mail import),
    in stock only, own warehouse and sister stores left to their own columns. The same supplier read at several
    stores counts once (latest list, else the largest stock)."""
    if portal is None or portal.empty:
        return {}
    x = portal.merge(ctx["p"][["st", "pc", "key"]], on=["st", "pc"])
    x = x[(x.key != "") & (x.stock > 0)].copy()
    nm = x.sname.fillna("").astype(str)
    x = x[~nm.str.contains(ctx["own"]) & ~nm.str.contains(ctx.get("sister") or re.compile(r"(?!x)x"))].copy()
    if x.empty:
        return {}
    x["sup"] = [sup_short(a) or str(b) for a, b in zip(x.sname, x.sup)]
    x = x.sort_values(["upd", "stock"], ascending=[False, False], na_position="last").drop_duplicates(["key", "sup"])
    out = {}
    for r in x.sort_values("stock", ascending=False).itertuples():
        out.setdefault(r.key, []).append((r.sup, float(r.stock)))
    return out


def nil_period(ctx, runs, d_from, d_to, min_bills=6, min_days=2):
    """Store-days at zero stock in [d_from, d_to] for items that sell (min_bills bills in the 90 days to asof): the
    "sells often but is not kept in stock" list. Per item: nil days, times it ran out, average days to refill (runs
    that began and ended inside the movement window), estimated sale lost (nil days x sale per in-stock day of the
    90 days, on at least 30 in-stock days; capped at the 90 days' sale) and a suggested minimum stock (sale per day x
    (usual refill days + 50%)). Items whose day stock does not add up to the month stock are left out (attrs unchecked)."""
    p, asof = ctx["p"], pd.Timestamp(ctx["asof"]).normalize()
    a, b = pd.Timestamp(d_from).normalize(), pd.Timestamp(d_to).normalize()
    pop = p[p.st.isin(ctx["retail"]) & (p.b90 >= min_bills)].copy()
    pop["dup"] = [ctx["k"].k_stock.get((s, kk), 0) > 0 and st_ <= 0 for s, kk, st_ in zip(pop.st, pop.key, pop.stock)]
    pop = pop[~pop.dup]
    r = runs.merge(pop[["st", "pc"]], on=["st", "pc"])
    r["in_p"] = _overlap(r, a, b)
    # items whose day stock does not add up to the month stock in the period are left to the "not checked" count
    bad = r[~r.ok & (r.in_p > 0)][["st", "pc"]].drop_duplicates()
    unchecked = bad.merge(pop[[c for c in ("st", "pc", "name", "stock", "q90", "b90", "last_sold") if c in pop]], on=["st", "pc"])
    r = r[~r.set_index(["st", "pc"]).index.isin(bad.set_index(["st", "pc"]).index)]
    r["in_90"] = _overlap(r, asof - pd.Timedelta(days=89), asof)
    r["len"] = (r.end - r.start).dt.days + 1
    went = r[r.known & (r.start >= a) & (r.start <= b)]
    back = r[r.known & r.refilled & (r.end >= a) & (r.end <= b)]
    agg = r.groupby(["st", "pc"]).agg(nil_days=("in_p", "sum"), nil90=("in_90", "sum"))
    agg = agg.join(went.groupby(["st", "pc"]).size().rename("times")).join(back.groupby(["st", "pc"])["len"].mean().rename("refill_days"))
    agg = agg.join(r[~r.refilled].groupby(["st", "pc"]).start.max().rename("nil_from"))
    x = pop.join(agg, on=["st", "pc"], how="inner")
    x = x[x.nil_days >= max(1, min_days)].copy()
    days = (b - a).days + 1
    x["period_days"] = days
    x["nil_pct"] = x.nil_days / days * 100
    x["times"] = x.times.fillna(0).astype(int)
    x["per_day"] = x.q90 / (90 - x.nil90).clip(lower=30)          # sale per in-stock day (at least a month's base)
    x["unit_sale"] = np.where(x.q90 > 0, x.amt90 / x.q90.replace(0, np.nan), 0)
    x["lost_qty"] = np.minimum(x.nil_days * x.per_day, x.q90)       # never more than the 90 days' sale
    x["lost_value"] = (x.lost_qty * x.unit_sale).fillna(0)
    x["now_nil"] = x.nil_from.notna()
    x["keep_min"] = np.ceil(x.per_day * (x.refill_days.fillna(3) * 1.5).clip(lower=2))
    x["bills_missed"] = np.minimum(x.nil_days * x.b90 / (90 - x.nil90).clip(lower=30), x.b90)   # customers turned away (estimate)
    x["frequent"] = x.b90 >= 26
    x.attrs["unchecked"] = unchecked
    return x.sort_values(["st", "bills_missed", "lost_value"], ascending=[True, False, False])


def nil_period_summary(ctx, x, runs, d_from, d_to):
    """Per store: items, store-days at zero stock, frequent sellers among them, average refill days, sale lost."""
    a, b = pd.Timestamp(d_from).normalize(), pd.Timestamp(d_to).normalize()
    rows = []
    for s in ctx["retail"]:
        d = x[x.st == s]
        r = runs[(runs.st == s) & runs.known & runs.refilled & (runs.end >= a) & (runs.end <= b)].merge(d[["st", "pc"]], on=["st", "pc"])
        rows.append(dict(st=s, items=len(d), store_days=int(d.nil_days.sum()), frequent=int(d.frequent.sum()),
                         frequent_days=int(d[d.frequent].nil_days.sum()), times=int(d.times.sum()),
                         refill=float(((r.end - r.start).dt.days + 1).mean()) if len(r) else np.nan, refills=len(r),
                         now_nil=int(d.now_nil.sum()), lost=float(d.lost_value.sum())))
    return pd.DataFrame(rows)


# ---------------------------------------------------------------- 2. stock ageing
def stock_ageing(ctx, exp_months=4):
    p, asof, fr = ctx["p"], ctx["asof"], ctx["fr"]
    b = fr["batches"].copy()
    for c in ("exp", "last_sale"):
        b[c] = pd.to_datetime(b[c], errors="coerce")
    for c in ("stock", "su", "cost"):
        b[c] = pd.to_numeric(b[c], errors="coerce")
    b["su"] = b.su.where(b.su > 0, 1).fillna(1)
    b["val"] = b.stock / b.su * b.cost
    b["expd"] = b.exp < asof
    b["exp4"] = (b.exp >= asof) & (b.exp < asof + pd.DateOffset(months=int(exp_months)))
    b["v_exp"] = b.val.where(b.expd, 0)
    b["v_exp4"] = b.val.where(b.exp4, 0)
    bx = b.groupby(["st", "pc"]).agg(b_last=("last_sale", "max"), exp_min=("exp", "min"), exp_val=("v_exp", "sum"), exp4_val=("v_exp4", "sum"))
    d = p[p.stock > 0].join(bx, on=["st", "pc"])
    for c in ("b_last", "exp_min"):
        d[c] = pd.to_datetime(d[c], errors="coerce")
    d["last_sold"] = d[["last_sold", "b_last"]].max(axis=1)
    d["last_in"] = d[["l_any", "last_grn"]].max(axis=1)
    d["ds"] = (asof - d.last_sold).dt.days
    d["di"] = (asof - d.last_in).dt.days
    d["band"] = np.select([d.ds.isna(), d.ds > 180, d.ds > 90, d.ds > 30], ["No sale on record", BANDS[2], BANDS[1], BANDS[0]], "Moving")
    d.loc[d.band.isin(CORE) & (d.di <= 90), "band"] = BANDS[4]
    d["exp_val"] = d.exp_val.fillna(0)
    d["exp4_val"] = d.exp4_val.fillna(0)
    d["sells_at"] = [[o for o in _others(ctx, s, kk, stock_only=False) if o[3] > 0 and o[0] in ctx["retail"]] if kk else []
                     for s, kk in zip(d.st, d.key)]
    d["sell_q30"] = d.sells_at.map(lambda x: sum(o[3] for o in x))
    return d[d.value > 0]


# ---------------------------------------------------------------- 3. rate difference
def rate_difference(ctx, days=90, low=0.6, high=1.6, d_from=None, d_to=None):
    pu, p, asof, wh = ctx["pu"], ctx["p"], ctx["asof"], ctx["wh"]
    if d_from is not None:
        win = (pu.grndate >= pd.Timestamp(d_from)) & (pu.grndate < pd.Timestamp(d_to) + pd.Timedelta(days=1))
    else:
        win = pu.grndate > asof - pd.Timedelta(days=days)
    r = pu[(pu.ser == "IV") & win & (pu.qty > 0) & (pu.cost > 0) & (pu.mrp > 0)].copy()
    r = r.merge(p[["st", "pc", "name", "key"]], on=["st", "pc"], how="left")
    r = r[r.key.fillna("") != ""]
    r["wh_own"] = r.own
    r["own"] = r.own | r.sister
    r["mon"] = pd.to_datetime(r.grndate).dt.to_period("M")
    r["mrpk"] = (r.mrp * 2).round() / 2
    r["tier"] = np.where(r.st.isin(wh), "WH", "RT")
    r["med"] = r.groupby(["tier", "key", "mrpk"]).cost.transform("median")
    r["entry_err"] = (r.cost < low * r.med) | (r.cost > high * r.med)
    ok = r[~r.entry_err & ~r.own]
    best = ok.sort_values("cost").groupby(["tier", "key", "mrpk", "mon"]).first()[["cost", "st", "sname", "grndate"]].rename(columns=lambda c: "b_" + c)
    r = r.join(best, on=["tier", "key", "mrpk", "mon"])
    w = r[r.wh_own & ~r.entry_err].sort_values("cost").groupby(["key", "mrpk"]).first()[["cost", "sname"]].rename(columns=lambda c: "w_" + c)
    r = r.join(w, on=["key", "mrpk"])
    r["extra_u"] = (r.cost - r.b_cost).clip(lower=0).where(~r.entry_err & ~r.own, 0).fillna(0)
    r.loc[r.extra_u < 0.01, "extra_u"] = 0
    r["extra"] = r.extra_u * r.units
    r["kind"] = np.select([r.extra == 0, r.b_sname == r.sname, r.b_st == r.st],
                          ["", "Same supplier, lower rate on another bill", "Same store, cheaper elsewhere"], "Another store bought cheaper")
    r["wh_cheaper"] = ~r.own & r.w_cost.notna() & (r.w_cost < r.cost - 0.01)
    return r


# ---------------------------------------------------------------- 4. margin
def margin(ctx, low_pct=5.0):
    fr, p = ctx["fr"], ctx["p"]
    m = fr["months"].copy()
    m = m[(m.sale.fillna(0) > 0)]
    m["gp"] = m.sale - m.cost
    m["pct"] = np.where(m.sale > 0, m.gp / m.sale * 100, np.nan)
    items = p[(p.amt90 > 0) & p.st.isin(ctx["retail"])].copy()          # stores; a warehouse supplies at cost
    items["gp"] = items.amt90 - items.cost90
    items["pct"] = items.gp / items.amt90 * 100
    below = items[items.gp < -0.5].sort_values("gp")
    lowm = items[(items.pct >= 0) & (items.pct < low_pct) & (items.amt90 >= 1000)].sort_values("amt90", ascending=False)
    top = items.sort_values("gp", ascending=False).head(200)
    no_amount = sorted(set(fr["sales"].st) & set(ctx["retail"]) - set(items.st))
    return dict(months=m, items=items, below=below, low=lowm, top=top, no_amount=no_amount)


def below_cost_causes(ctx, below, det):
    """Why each store-item sold below cost, from its bill lines (det = data.below_cost_detail).
    Per line, the first cause that fits:
      batch cost above PTR   -> cost entry error on the purchase (cost > PTR + 5%, or cost = MRP)
      sold under batch MRP   -> MRP / rate changed at billing
      discount > break-even  -> the discount given is larger than the item's margin
    plus the item's last purchase-cost change (purchase lines) and its change-log entries (EventLog)."""
    L = det.get("lines")
    if L is None or L.empty:
        return dict(lines=pd.DataFrame(), items=pd.DataFrame(), has_log=det.get("has_log", False))
    L = L.copy()
    for c in ("qty", "mrp", "dpct", "damt", "amt", "tax", "cos", "ic", "pp"):
        L[c] = pd.to_numeric(L[c], errors="coerce").fillna(0)
    L["d"] = pd.to_datetime(L.d)
    L["loss"] = L.cos - L.amt
    L = L[L.loss > 0.005].copy()
    b = det["batches"].copy()
    if len(b):
        b = b.drop_duplicates(["st", "pc", "bc"])
        L = L.merge(b, on=["st", "pc", "bc"], how="left")
    for c in ("b_mrp", "b_ic", "b_pp"):
        L[c] = pd.to_numeric(L.get(c), errors="coerce")
    full = L.amt / (1 - L.dpct.clip(upper=99) / 100)                 # line value at no discount, ex-GST
    L["breakeven"] = (1 - L.cos / full.replace(0, np.nan)) * 100
    cost_err = (L.ic > L.pp * 1.05) & (L.pp > 0)
    as_mrp = (L.ic >= L.mrp * 0.97) & (L.mrp > 0)
    under_mrp = L.b_mrp.notna() & (L.mrp < L.b_mrp * 0.98)
    L["cause"] = np.select(
        [cost_err | as_mrp, under_mrp, L.dpct > L.breakeven.fillna(100)],
        ["Purchase cost entry error", "Sold under the batch MRP", "Discount above the item's margin"], "Rate edited in billing / other")
    L["why"] = np.select(
        [as_mrp, cost_err, under_mrp, L.cause == "Discount above the item's margin"],
        ["batch cost " + L.ic.round(2).astype(str) + " = MRP " + L.mrp.round(2).astype(str) + " (PTR " + L.pp.round(2).astype(str) + ")",
         "batch cost " + L.ic.round(2).astype(str) + " above PTR " + L.pp.round(2).astype(str),
         "billed MRP " + L.mrp.round(2).astype(str) + ", batch MRP " + L.b_mrp.round(2).astype(str),
         L.dpct.round(1).astype(str) + "% given, margin allows " + L.breakeven.round(1).astype(str) + "%"], "")
    # last change of the purchase cost per pack before the item's last below-cost bill (purchase lines, own store)
    pu = ctx["pu"]
    pu = pu[(pu.qty > 0) & (pu.cost > 0)].merge(below[["st", "pc"]].drop_duplicates(), on=["st", "pc"]).sort_values("grndate")
    chg = {}
    for (s, c), g in pu.groupby(["st", "pc"]):
        cs = g.cost.round(2).tolist()
        for i in range(len(cs) - 1, 0, -1):
            if abs(cs[i] - cs[i - 1]) > 0.01:
                r_ = g.iloc[i]
                chg[(s, c)] = f"{cs[i - 1]:g} → {cs[i]:g} on {pd.Timestamp(r_.grndate):%d-%m-%Y} ({str(r_.sname).strip()[:28]})"
                break
    ev = det.get("events")
    evs, off = {}, {}
    if ev is not None and len(ev):
        ev = ev.sort_values("et")
        ev["et"] = pd.to_datetime(ev.et)
        # "DoNotCheckCostInBill-No:Yes" = the billing software's below-cost block switched off for the item
        for r in ev[ev.descr.fillna("").str.contains("DoNotCheckCostInBill-No:Yes", regex=False)].itertuples():
            off[(r.st, r.pc)] = (r.et, str(r.usr or "").strip())
        rest = ev[~ev.descr.fillna("").str.contains("DoNotCheckCostInBill", regex=False)]      # that one has its own column
        for (s, c), g in rest.groupby(["st", "pc"]):
            evs[(s, c)] = "; ".join(f"{pd.Timestamp(r.et):%d-%m-%Y} {str(r.usr or '').strip()}: {str(r.descr or '').strip()[:90]}" for r in g.tail(3).itertuples())
    def _off(r):
        o = off.get((r.st, r.pc))
        if not o:
            return ""
        when = pd.to_datetime(r.t, errors="coerce")
        gap = (when - o[0]).total_seconds() if pd.notna(when) else None
        near = f", {gap:.0f} s before this bill" if gap is not None and 0 <= gap <= 600 else ""
        return f"switched off {o[0]:%d-%m-%Y %H:%M} by {o[1]}{near}"
    L["cost_check"] = [_off(r) for r in L.itertuples()]
    L["cost_change"] = [chg.get((s, c), "") for s, c in zip(L.st, L.pc)]
    L["change_log"] = [evs.get((s, c), "") for s, c in zip(L.st, L.pc)]
    L = L.sort_values(["st", "pc", "d"])
    g = L.groupby(["st", "pc"])
    items = g.agg(bills=("bn", "nunique"), loss=("loss", "sum"), first=("d", "min"), last=("d", "max"),
                  users=("usr", lambda v: ", ".join(sorted({str(x).strip() for x in v if str(x).strip()}))),
                  disc=("dpct", lambda v: ", ".join(f"{x:g}%" for x in sorted(set(v.round(1))))),
                  cause=("cause", lambda v: v.value_counts().index[0]), why=("why", "last"), last_bill=("bn", "last"),
                  cost_change=("cost_change", "first"), change_log=("change_log", "first"),
                  cost_check=("cost_check", lambda v: next((x for x in v if "before this bill" in x), next((x for x in v if x), "")))).reset_index()
    items = items.merge(below[["st", "pc", "name", "gp"]], on=["st", "pc"], how="left").sort_values("gp")
    return dict(lines=L, items=items, has_log=det.get("has_log", False))


# ---------------------------------------------------------------- 4b. low margin products
LM_BANDS = [("neg", "Negative (below 0%)", -1e12, 0.0), ("0-2", "0 \u2013 2%", 0.0, 2.0), ("2-5", "2 \u2013 5%", 2.0, 5.0),
            ("5-10", "5 \u2013 10%", 5.0, 10.0)]
LM_PRESETS = {"below5": ["neg", "0-2", "2-5"], "upto10": ["neg", "0-2", "2-5", "5-10"]}


def lm_bands(keys):
    """Band keys in band order; presets (below5, upto10) expand; empty = below 5%."""
    want = set()
    for k in keys or ["below5"]:
        k = str(k).strip().lower()
        want.update(LM_PRESETS.get(k, [k]))
    return [b for b in LM_BANDS if b[0] in want] or [b for b in LM_BANDS if b[0] in LM_PRESETS["below5"]]


def low_margin(ctx, lm, bands, d_from, d_to, min_sale=500.0):
    """Store-items whose gross margin over [d_from, d_to] falls in the chosen bands (retail stores; the warehouse
    supplies at cost), with what moved in the period: discounts used, MRPs billed, purchase-cost changes and lines
    whose batch cost looks keyed wrong. lm = data.low_margin_lines."""
    if lm is None or lm.empty:
        return dict(items=pd.DataFrame(), bands=bands, d_from=d_from, d_to=d_to, min_sale=min_sale)
    p, pu = ctx["p"], ctx["pu"]
    x = lm[lm.st.isin(ctx["retail"])].copy()
    for copy, _src, lo, hi in ctx.get("blocks") or []:              # a stale copy of another store's codes is not this store's
        x = x[~((x.st == copy) & (x.pc >= lo) & (x.pc < hi))]
    for c in ("lines", "bills", "qty", "amt", "cos", "disc_amt", "dmin", "dmax", "dn", "mrp_min", "mrp_max", "err_lines", "loss_lines"):
        x[c] = pd.to_numeric(x[c], errors="coerce").fillna(0)
    x = x[x.amt >= min_sale].copy()
    x["gp"] = x.amt - x.cos
    x["pct"] = x.gp / x.amt * 100
    x["band"] = None
    for key, label, lo, hi in bands:
        x.loc[(x.pct >= lo) & (x.pct < hi) & x.band.isna(), "band"] = key
    x = x[x.band.notna()].merge(p[["st", "pc", "name", "mrp", "cost", "su", "stock"]].rename(columns={"mrp": "mrp_now", "cost": "cost_now"}),
                                on=["st", "pc"], how="left")
    # purchase-cost movement of the item at that store in the period (cost per pack on its purchase lines)
    b = pu[(pu.qty > 0) & (pu.cost > 0) & (pu.grndate >= pd.Timestamp(d_from)) & (pu.grndate < pd.Timestamp(d_to) + pd.Timedelta(days=1))]
    b = b.merge(x[["st", "pc"]], on=["st", "pc"]).sort_values("grndate")
    moves = {}
    for (s, c), g in b.groupby(["st", "pc"]):
        cs = g.cost.round(2).tolist()
        ch = [(cs[i - 1], cs[i], g.iloc[i]) for i in range(1, len(cs)) if abs(cs[i] - cs[i - 1]) > 0.01]
        txt = f"{min(cs):g}\u2013{max(cs):g} over {len(cs)} purchases" if len(set(cs)) > 1 else f"{cs[0]:g} ({len(cs)} purchases)"
        if ch:
            a_, b_, r_ = ch[-1]
            txt += f"; last change {a_:g} \u2192 {b_:g} on {pd.Timestamp(r_.grndate):%d-%m-%Y} ({str(r_.sname).strip()[:26]})"
        moves[(s, c)] = (txt, len(ch))
    x["purchase_cost"] = [moves.get((s, c), ("no purchase in the period", 0))[0] for s, c in zip(x.st, x.pc)]
    x["cost_changes"] = [moves.get((s, c), ("", 0))[1] for s, c in zip(x.st, x.pc)]
    x["discounts"] = np.where(x.dn > 1, x.dmin.round(1).astype(str) + "\u2013" + x.dmax.round(1).astype(str) + "% (" + x.dn.astype(int).astype(str) + " rates)",
                              x.dmax.round(1).astype(str) + "%")
    x["mrp_billed"] = np.where(x.mrp_max - x.mrp_min > 0.01, x.mrp_min.round(2).astype(str) + " \u2192 " + x.mrp_max.round(2).astype(str),
                               x.mrp_max.round(2).astype(str))
    x["avg_disc_pct"] = x.disc_amt / (x.amt + x.disc_amt).replace(0, np.nan) * 100
    x["bo"] = x.band.map({k: i for i, (k, *_r) in enumerate(LM_BANDS)})
    x = x.sort_values(["bo", "amt"], ascending=[True, False])
    return dict(items=x, bands=bands, d_from=d_from, d_to=d_to, min_sale=min_sale)


def attach_changes(lmres, ev):
    """Adds the store change-log entries (sync.EventLog) of the period to each low-margin item."""
    it = lmres.get("items")
    if it is None or it.empty:
        return lmres
    ev = ev if ev is not None else pd.DataFrame()
    txt, n = {}, {}
    if len(ev):
        for (s, c), g in ev.sort_values("et").groupby(["st", "pc"]):
            n[(s, c)] = len(g)
            txt[(s, c)] = "; ".join(f"{pd.Timestamp(r.et):%d-%m-%Y} {str(r.usr or '').strip()}: {str(r.descr or '').strip()[:80]}" for r in g.tail(3).itertuples())
    it["changes"] = [n.get((s, c), 0) for s, c in zip(it.st, it.pc)]
    it["change_log"] = [txt.get((s, c), "") for s, c in zip(it.st, it.pc)]
    lmres["events"] = ev
    return lmres


# ---------------------------------------------------------------- 5. excess stock (30-day rule)
def excess_stock(ctx, keep_days=30):
    """Stock above keep_days of need. Need = the largest of the 90-day average month, the last 30 days' sale and the
    biggest single bill line of the 90 days, scaled to keep_days (the bill line is not scaled). No sale in 90 days = all
    of it is excess. Warehouses get their own table in the renderers."""
    p = ctx["p"]
    d = p[(p.stock > 0) & (p.value > 0)].copy()
    d["monthly_avg"] = d.q90 / 3
    d["keep"] = np.maximum(np.maximum(d.monthly_avg, d.q30) * keep_days / 30, d.mx90).round(0)
    d["excess_units"] = (d.stock - d.keep).clip(lower=0)
    d = d[d.excess_units > 0].copy()
    d["excess_value"] = d.excess_units / d.stock * d.value
    d["months_of_stock"] = np.where(d.monthly_avg > 0, d.stock / d.monthly_avg.replace(0, np.nan), np.nan)
    d["status"] = np.where(d.q90 <= 0, "No sale in 90 days (all excess)", "More than 30 days of stock")
    d["warehouse"] = d.st.isin(ctx["wh"])
    return d.sort_values("excess_value", ascending=False)


# ---------------------------------------------------------------- 5b. pharma / non-pharma
CATEGORIES = ["Pharma", "Non-pharma", "Surgical/devices", "Baby food"]
_BABY = re.compile(r"\b(NAN|LACTOGEN|APTAMIL|CERELAC|NESTUM|SIMILAC|ENFAMIL|ENFAGROW|DEXOLAC|FAREX|PEDIASURE|NUSOBEE|LACTODEX|ISOMIL|"
                   r"ZEROLAC|PRONAN|NANGROW|NUSOY|INFANT FORMULA)\b", re.I)
_SURG = re.compile(r"(BANDAGE|GAUZE|SYRINGE|CATHETER|CANNULA|GLOVE|MICROPORE|DRESSING|URO ?BAG|IV SET|NEEDLE|CREPE|LEUKO|SURGICAL|"
                   r"SCALP VEIN|COTTON ROLL|DYNAPLAST|KNEE CAP|ANKLE|WRIST|SPLINT|COLLAR|WALKER|STOCKING|NEBULI[SZ]ER|"
                   r"THERMOMETER|GLUCOMETER|\bSTRIPS?\b|LANCET|ADHESIVE TAPE|BP MONITOR)", re.I)


def category(name, ptype):
    """The billing software's product type (0 = non-pharma) with surgical items and baby food picked out by name."""
    n = str(name or "")
    if _BABY.search(n):
        return "Baby food"
    if _SURG.search(n):
        return "Surgical/devices"
    try:
        return "Non-pharma" if int(ptype) == 0 else "Pharma"
    except (TypeError, ValueError):
        return "Pharma"


def categories(ctx, ageing=None, excess=None):
    """Per store and category: items in stock, stock value, 90-day sale and margin, non-moving and excess stock.
    Also the items behind it (non-pharma side): best sellers and stock that has not sold in 90 days."""
    p = ctx["p"][ctx["p"].st.isin(ctx["retail"])].copy()
    p["cat"] = [category(a, b) for a, b in zip(p.name, p.get("ptype", pd.Series(1, index=p.index)))]
    cat = p.set_index(["st", "pc"]).cat
    p["gp90"] = p.amt90 - p.cost90
    g = p.groupby(["st", "cat"]).agg(items=("stock", lambda s: int((s > 0).sum())), stock_value=("value", "sum"),
                                     sold_items=("q90", lambda s: int((s > 0).sum())), sales90=("amt90", "sum"), gp90=("gp90", "sum"))
    if ageing is not None and len(ageing):
        a = ageing[ageing.band.isin(CORE)]
        g["nonmoving"] = a.groupby([a.st, [cat.get((s, c), "Pharma") for s, c in zip(a.st, a.pc)]]).value.sum()
    if excess is not None and len(excess):
        e = excess[~excess.warehouse]
        g["excess"] = e.groupby([e.st, [cat.get((s, c), "Pharma") for s, c in zip(e.st, e.pc)]]).excess_value.sum()
    g = g.reindex(columns=["items", "stock_value", "sold_items", "sales90", "gp90", "nonmoving", "excess"]).fillna(0).reset_index()
    g["gp_pct"] = np.where(g.sales90 > 0, g.gp90 / g.sales90.replace(0, np.nan) * 100, np.nan)
    g["days_cover"] = np.where(g.sales90 > 0, g.stock_value / (g.sales90 - g.gp90).replace(0, np.nan) * 90, np.nan)
    np_ = p[p.cat != "Pharma"]
    top = np_[np_.amt90 > 0].sort_values("amt90", ascending=False)
    idle = np_[(np_.value > 0) & (np_.q90 <= 0)].sort_values("value", ascending=False)
    return {"by_store": g, "top": top, "idle": idle, "items": p}


# ---------------------------------------------------------------- 5c. customer requirement not met
_GENERIC = {"CASH", "VET", "CUSTOMER", "CUS", "CUST", "WALK IN", "WALKIN", "PATIENT", "SELF", "OTHERS", "OTHER", "NA", "XXX", "CASH BILL",
            "MR", "MRS", "BABY", "SIR", "MADAM", "AMMA", "PARTY"}
_GENERIC_RX = re.compile(r"HAND ?BILL|COUNTER|WALK ?IN|^\W*$")


def unmet_needs(ctx, rb, own_pattern=None, bulk_qty=100):
    """Regular customers (same item, 3+ bills in 180 days at one store) whose usual quantity per visit is more than
    the store holds now. usual = average quantity per bill; gap = average days between their bills.
    Active = came back within twice their gap (30 days at least). Lapsed = a 4+ visit regular who has not come back
    for twice the gap + 15 days while the item is at zero now (likely lost to a stock-out). Bulk buyers (bulk_qty+ per
    bill: trade / institution orders, usually bought to order) are kept apart in "bulk"."""
    asof, p = ctx["asof"], ctx["p"]
    if rb is None or not len(rb):
        return {"rows": pd.DataFrame(), "items": pd.DataFrame(), "lapsed": pd.DataFrame(), "stores": pd.DataFrame(), "bulk": pd.DataFrame()}
    r = rb[rb.st.isin(ctx["retail"])].copy()
    r["cname"] = r.cname.fillna("").str.strip()
    named = r.ck.str.startswith("N")
    up = r.cname.str.upper().str.replace(r"^[^A-Z0-9]+", "", regex=True).str.strip(" .")
    r = r[~(up.isin(_GENERIC) | up.str.contains(_GENERIC_RX) | (named & (up.str.len() < 3)))]
    pats = [x for x in (own_pattern, ctx.get("own"), ctx.get("sister")) if x is not None]
    for pt in pats:
        rx = pt if hasattr(pt, "search") else re.compile(pt, re.I)
        r = r[~r.cname.map(lambda n: bool(rx.search(re.sub(r"^[^A-Za-z0-9]+", "", n))))]
    for c in ("visits", "qty", "mx", "mn", "amt"):
        r[c] = pd.to_numeric(r[c], errors="coerce").fillna(0)
    r["usual"] = np.ceil(r.qty / r.visits - 1e-9)
    r["gap"] = ((r.last_visit - r.first_visit).dt.days / (r.visits - 1).clip(lower=1)).clip(lower=1).round(0)
    r["since"] = (asof - r.last_visit).dt.days
    r["due_in"] = (r.gap - r.since).fillna(0).astype(int)
    r = r.merge(p[["st", "pc", "name", "stock", "q90", "b90", "amt90", "key", "last_sold"]], on=["st", "pc"], how="left")
    r["stock"] = pd.to_numeric(r.stock, errors="coerce").fillna(0)
    r["unit_price"] = np.where(r.qty > 0, r.amt / r.qty.replace(0, np.nan), 0)
    r["active"] = r.since <= np.maximum(2 * r.gap, 30)
    r["short"] = (r.usual - r.stock.clip(lower=0)).clip(lower=0)
    r["per_month"] = r.usual * 30 / r.gap
    r["risk_month"] = np.minimum(r.short, r.usual) * r.unit_price * np.minimum(30 / r.gap, 4)
    bulk = r[r.usual >= bulk_qty].copy()
    r = r[r.usual < bulk_qty]
    rows = r[r.active & (r.short > 0)].sort_values(["st", "risk_month"], ascending=[True, False])
    it = r[r.active].groupby(["st", "pc"]).agg(name=("name", "first"), customers=("ck", "size"), biggest=("usual", "max"),
                                                need_next=("usual", "sum"), need_month=("per_month", "sum"), stock=("stock", "first"),
                                                unit_price=("unit_price", "median")).reset_index()
    it["short_next"] = (it.need_next - it.stock.clip(lower=0)).clip(lower=0)
    it["cant_serve_one"] = it.stock.clip(lower=0) < it.biggest
    it["risk_month"] = (it.need_month - it.stock.clip(lower=0)).clip(lower=0).clip(upper=it.need_month) * it.unit_price
    it = it[it.short_next > 0].sort_values("risk_month", ascending=False)
    lapsed = r[(r.visits >= 4) & (r.since > 2 * r.gap + 15) & (r.stock <= 0)].copy()
    lapsed["lost_month"] = lapsed.per_month.clip(upper=lapsed.usual * 4) * lapsed.unit_price
    lapsed = lapsed.sort_values("lost_month", ascending=False)
    st = pd.DataFrame({"regulars": r[r.active].groupby("st").ck.nunique(),
                       "customer_items": r[r.active].groupby("st").size(),
                       "short_rows": rows.groupby("st").size(), "short_customers": rows.groupby("st").ck.nunique(),
                       "short_items": rows.groupby("st").pc.nunique(), "risk_month": rows.groupby("st").risk_month.sum(),
                       "lapsed": lapsed.groupby("st").size(), "lost_month": lapsed.groupby("st").lost_month.sum()}).fillna(0).reset_index()
    return {"rows": rows, "items": it, "lapsed": lapsed, "stores": st, "bulk": bulk}


# ---------------------------------------------------------------- 5d. discount gap between stores / suppliers
DISCOUNT_KINDS = {"Same supplier, lower rate on another bill": "Same supplier, better rate on another bill",
                  "Same store, cheaper elsewhere": "Another supplier gave more (same store)",
                  "Another store bought cheaper": "Another supplier gave more (another store)"}


def discount_gap(rate, kinds=tuple(DISCOUNT_KINDS)):
    """Purchase lines (outside suppliers, stores only -- the warehouse is never the benchmark) where the same item
    (same MRP, same month) was bought at a better net rate: the same supplier on another bill, another supplier at
    the same store, or another supplier at another store. Shown as discount on the PTR (net rate after free goods vs
    PTR). Loss = rate gap x units received. why = the kind in plain words. The same supplier's cheaper bill on an
    older (lower) PTR is a price revision, not a discount gap, and is left out."""
    r = rate[rate.kind.isin(kinds) & (rate.extra > 0)].copy()
    if not len(r):
        return {"lines": r, "items": pd.DataFrame(), "pairs": pd.DataFrame(), "suppliers": pd.DataFrame(), "stores": pd.DataFrame()}
    same = r.sname.map(supplier_key) == r.b_sname.map(supplier_key)          # one firm under two supplier names
    r.loc[same, "kind"] = "Same supplier, lower rate on another bill"
    if "pp" in rate and "tier" in rate and "b_pp" not in rate:      # not on lines this function already returned
        ok = rate[~rate.entry_err & ~rate.own].assign(pp=lambda x: pd.to_numeric(x.pp, errors="coerce"))
        bpp = ok.sort_values("cost").groupby(["tier", "key", "mrpk", "mon"]).pp.first().rename("b_pp")
        r = r.join(bpp, on=["tier", "key", "mrpk", "mon"])
        revised = (r.kind == "Same supplier, lower rate on another bill") & (r.b_pp < pd.to_numeric(r.pp, errors="coerce") - 0.01)
        r = r[~revised].copy()
    pp = pd.to_numeric(r.get("pp", np.nan), errors="coerce")
    r["disc"] = np.where(pp > 0, (1 - r.cost / pp) * 100, np.nan)
    r["b_disc"] = np.where(pp > 0, (1 - r.b_cost / pp) * 100, np.nan)
    r["why"] = r.kind.map(DISCOUNT_KINDS)
    it = r.groupby(["key", "mrpk"]).agg(name=("name", "first"), best_store=("b_st", "first"), best_supplier=("b_sname", "first"),
                                         best_rate=("b_cost", "min"), best_disc=("b_disc", "max"), stores=("st", lambda s: ", ".join(sorted(set(s)))),
                                         suppliers=("sname", lambda s: ", ".join(sorted(set(s)))[:120]), paid_rate=("cost", "mean"),
                                         disc=("disc", "mean"), units=("units", "sum"), loss=("extra", "sum"), lines=("st", "size")).reset_index()
    it = it.sort_values("loss", ascending=False)
    pairs = r.groupby(["b_st", "st"]).agg(lines=("extra", "size"), items=("key", "nunique"), loss=("extra", "sum")).reset_index()
    sup = r[~r.kind.eq("Same supplier, lower rate on another bill")].groupby(["sname", "b_sname"]).agg(
        lines=("extra", "size"), items=("key", "nunique"), stores=("st", lambda s: ", ".join(sorted(set(s)))),
        disc=("disc", "mean"), b_disc=("b_disc", "mean"), loss=("extra", "sum")).reset_index().sort_values("loss", ascending=False)
    by = r.pivot_table(index="st", columns="why", values="extra", aggfunc="sum", fill_value=0)
    by = by.reindex(columns=list(DISCOUNT_KINDS.values()), fill_value=0)
    by["loss"] = by.sum(axis=1)
    by["lines"] = r.groupby("st").size()
    by["items"] = r.groupby("st").key.nunique()
    return {"lines": r.sort_values("extra", ascending=False), "items": it, "pairs": pairs.sort_values("loss", ascending=False),
            "suppliers": sup, "stores": by.reset_index()}


# ---------------------------------------------------------------- 5e. generic rate check
def generic_rates(rate, p, retail, wh=(), max_ratio=0.4, top=250, min_places=2):
    """Generic range: pharma items (product type 1) whose net rate is at most max_ratio of the MRP (60%+ margin),
    bought by min_places+ stores / the warehouse in the rate period; the top `top` by purchase value. Per item and MRP:
    the lowest store rate (store, supplier, date), the warehouse's lowest rate (for reference -- never a loss benchmark),
    each store's average net rate, the extra the stores paid over the lowest store rate (loss) and over the warehouse
    rate (what central buying would save). Outside suppliers only, entry errors left out."""
    r = rate[~rate.entry_err & ~rate.own & (rate.units > 0) & (rate.cost > 0) & (rate.mrp > 0)].copy()
    r = r.merge(p[["st", "pc", "ptype"]], on=["st", "pc"], how="left")
    r = r[pd.to_numeric(r.ptype, errors="coerce") == 1].copy()
    r["ratio"] = r.cost / r.mrp
    r = r[r.groupby(["key", "mrpk"]).ratio.transform("median") <= max_ratio]
    it = r.groupby(["key", "mrpk"]).agg(name=("name", "first"), mrp=("mrp", "max"), places=("st", "nunique"), value=("v", "sum"),
                                         units=("units", "sum"), lines=("st", "size"), ratio=("ratio", "median")).reset_index()
    it = it[it.places >= min_places].sort_values("value", ascending=False).head(top)
    r = r.merge(it[["key", "mrpk"]], on=["key", "mrpk"])
    shop, ware = r[r.st.isin(retail)].copy(), r[r.st.isin(wh)]
    low = shop.sort_values("cost").groupby(["key", "mrpk"]).first()[["cost", "st", "sname", "grndate"]].rename(columns=lambda c: "low_" + c)
    wlow = ware.sort_values("cost").groupby(["key", "mrpk"]).first()[["cost", "sname"]].rename(columns=lambda c: "wh_" + c)
    it = it.join(low, on=["key", "mrpk"]).join(wlow, on=["key", "mrpk"])
    shop = shop.join(low, on=["key", "mrpk"]).join(wlow, on=["key", "mrpk"])
    shop["extra"] = ((shop.cost - shop.low_cost).clip(lower=0) * shop.units).fillna(0)
    shop["wh_save"] = ((shop.cost - shop.wh_cost).clip(lower=0) * shop.units).fillna(0)
    gs = shop.groupby(["key", "mrpk"])
    it = it.set_index(["key", "mrpk"])
    it["loss"] = gs.extra.sum()
    it["wh_save"] = gs.wh_save.sum()
    it["shop_units"] = gs.units.sum()
    sv = shop.groupby(["key", "mrpk", "st"])[["v", "units"]].sum()
    rates = (sv.v / sv.units).unstack("st")
    for s_ in retail:
        it[f"rate_{s_}"] = rates[s_] if s_ in rates else np.nan
    it["low_disc_pct"] = (1 - it.low_cost / it.mrp) * 100
    it = it.reset_index().fillna({"loss": 0, "wh_save": 0, "shop_units": 0}).sort_values("loss", ascending=False)
    by = shop.groupby("st").agg(lines=("extra", "size"), items=("key", "nunique"), value=("v", "sum"), loss=("extra", "sum"),
                                wh_save=("wh_save", "sum"), at_low=("extra", lambda x: int((x <= 0.005).sum()))).reset_index()
    return {"items": it, "lines": shop, "stores": by}


# ---------------------------------------------------------------- 5f. customer-specific items
def customer_items(ctx, cb, totals, firsts=None, own_pattern=None, share=0.6, max_customers=3, min_value=100, new_days=365):
    """Items a store keeps for one customer (new or special lines): in stock now (value >= min_value), one named
    customer bought share+ of the item's sale quantity in the period (cb = data.regular_buyers with min_visits=1,
    totals = data.item_sales), at most max_customers named buyers, and the customer either came back (2+ bills) or
    the store first received the item within 30 days before the customer's first bill (brought in for them). Status: "Customer stopped" = not back for
    twice their usual gap (60 days at least, or 60 days after a single bill) -> the stock turns non-moving;
    "Watch" = still buying but the stock covers more than 3 of their usual purchases; else "In use".
    New = first received at the store within new_days (firsts = data.first_purchase)."""
    asof, p = ctx["asof"], ctx["p"]
    if cb is None or not len(cb):
        return {"rows": pd.DataFrame(), "stores": pd.DataFrame()}
    r = cb[cb.st.isin(ctx["retail"])].copy()
    r["cname"] = r.cname.fillna("").str.strip()
    up = r.cname.str.upper().str.replace(r"^[^A-Z0-9]+", "", regex=True).str.strip(" .")
    r = r[~(up.isin(_GENERIC) | up.str.contains(_GENERIC_RX) | (r.ck.str.startswith("N") & (up.str.len() < 3)))]
    for pt in [x for x in (own_pattern, ctx.get("own"), ctx.get("sister")) if x is not None]:
        rx = pt if hasattr(pt, "search") else re.compile(pt, re.I)
        r = r[~r.cname.map(lambda n: bool(rx.search(re.sub(r"^[^A-Za-z0-9]+", "", n))))]
    for c in ("visits", "qty", "amt"):
        r[c] = pd.to_numeric(r[c], errors="coerce").fillna(0)
    r = r.sort_values("qty", ascending=False)
    n = r.groupby(["st", "pc"]).size().rename("buyers")
    top = r.drop_duplicates(["st", "pc"]).set_index(["st", "pc"]).join(n)
    top = top.join(totals.set_index(["st", "pc"])[["tot_qty", "tot_bills"]], how="left")
    top["share"] = top.qty / top.tot_qty.where(top.tot_qty > 0)
    top = top[(top.share >= share) & (top.buyers <= max_customers)].reset_index()
    top = top.merge(p[["st", "pc", "name", "stock", "value", "last_sold", "l_any", "ptype"]], on=["st", "pc"], how="inner")
    top = top[(top.stock > 0) & (top.value >= min_value)].copy()
    if firsts is not None and len(firsts):
        top = top.merge(firsts[["st", "pc", "first_in"]], on=["st", "pc"], how="left")
    else:
        top["first_in"] = pd.NaT
    top["new"] = top.first_in >= asof - pd.Timedelta(days=new_days)
    top["brought_in"] = (top.first_in >= top.first_visit - pd.Timedelta(days=30)) & (top.first_in <= top.first_visit + pd.Timedelta(days=3))
    top = top[(top.visits >= 2) | top.brought_in].copy()
    top["usual"] = np.ceil(top.qty / top.visits.clip(lower=1) - 1e-9)
    top["gap"] = np.where(top.visits > 1, ((top.last_visit - top.first_visit).dt.days / (top.visits - 1).clip(lower=1)).clip(lower=1), np.nan)
    top["since"] = (asof - top.last_visit).dt.days
    limit = np.where(top.visits > 1, np.maximum(2 * top.gap.fillna(0), 60), 60)
    top["covers"] = top.stock / top.usual.replace(0, np.nan)
    top["status"] = np.select([top.since > limit, top.covers > 3], ["Customer stopped", "Watch: stock above 3 purchases"], "In use")
    top = top.sort_values(["status", "value"], ascending=[True, False])
    by = top.pivot_table(index="st", columns="status", values="value", aggfunc=["size", "sum"], fill_value=0)
    return {"rows": top, "stores": by}


# ---------------------------------------------------------------- 6. month comparison
def month_compare(ctx, months=6, m_from=None, m_to=None):
    """Sale value, gross margin (monthly statistics) and purchases (bill lines, amount paid; own-warehouse part in its own column) per store and month."""
    fr, pu, asof = ctx["fr"], ctx["pu"], ctx["asof"]
    m = fr["months"].copy()
    m["m"] = pd.to_datetime(m.m).dt.to_period("M")
    m = m.groupby(["st", "m"])[["sale", "cost"]].sum()
    pm = fr.get("purch_m")
    if pm is not None and len(pm):
        # month totals read for a longer range than the purchase lines (data.load purch_m)
        b = pm.copy()
        b["m"] = pd.PeriodIndex(b.m.astype(str), freq="M")
        b["ser"] = b.ser.fillna("").str.strip().str.upper()
        b = b[b.ser != "PR"]
        sp = fr["suppliers"].drop_duplicates(["st", "sup"]).set_index(["st", "sup"]).sname.astype(str).str.strip().str.lstrip("~").str.strip()
        b["own"] = [bool(ctx["own"].search(sp.get((a_, c_), "") or "")) or r_ == "TI" for a_, c_, r_ in zip(b.st, b.sup, b.ser)]
    else:
        b = pu[(pu.ser != "PR") & (pu.qty > 0)].copy()
        b["m"] = pd.to_datetime(b.grndate).dt.to_period("M")
    pur = b.groupby(["st", "m"]).v.sum().rename("purchase")
    own = b[b.own].groupby(["st", "m"]).v.sum().rename("own_purchase")
    t = m.join(pur, how="outer").join(own, how="left").fillna(0).reset_index()
    last = asof.to_period("M")
    keep = sorted(x for x in t.m.unique() if x <= last)
    if m_from is not None or m_to is not None:
        keep = [x for x in keep if (m_from is None or x >= m_from) and (m_to is None or x <= m_to)]
    else:
        keep = keep[-months:]
    t = t[t.m.isin(keep)].copy()
    t["gp"] = t.sale - t.cost
    t["gp_pct"] = np.where(t.sale > 0, t.gp / t.sale.replace(0, np.nan) * 100, np.nan)
    t["partial"] = t.m == last
    return t.sort_values(["st", "m"])


# ---------------------------------------------------------------- 7. salesman bills and products
def salesman(fr, asof, min_bills=10, cur=None, prev=None):
    """Bills / lines / products per salesman (the salesman picked on the bill), last full month vs the one before.
    fr['salesman'] = st, rep, m (YYYY-MM), bills, lines, products; fr['reps'] = st, rep, rname."""
    s = fr.get("salesman")
    if s is None or s.empty:
        return None
    asof = pd.Timestamp(asof)
    cur = pd.Period(cur, "M") if cur is not None else asof.to_period("M") - 1
    prev = pd.Period(prev, "M") if prev is not None else cur - 1
    s = s.copy()
    s["m"] = pd.PeriodIndex(s.m.astype(str), freq="M")
    names = fr.get("reps")
    nmap = {} if names is None else {(r.st, str(r.rep).strip()): str(r.rname or "").strip() for r in names.itertuples()}
    s["rep"] = s.rep.astype(str).str.strip()
    s["salesman"] = [f"{nmap.get((a, b)) or 'Code'} ({b})" for a, b in zip(s.st, s.rep)]
    k = ["bills", "lines", "products"]
    a = s[s.m == cur].groupby(["st", "salesman"])[k].sum()
    b = s[s.m == prev].groupby(["st", "salesman"])[k].sum()
    t = a.join(b, how="outer", lsuffix="_now", rsuffix="_prev").fillna(0).reset_index()
    t["change"] = t.bills_now - t.bills_prev
    t["change_pct"] = np.where(t.bills_prev > 0, t.change / t.bills_prev.replace(0, np.nan) * 100, np.nan)
    t["share_pct"] = t.bills_now / t.groupby("st").bills_now.transform("sum").replace(0, np.nan) * 100
    t["listed"] = (t.bills_now >= min_bills) | (t.bills_prev >= min_bills)
    return dict(table=t.sort_values(["st", "bills_now"], ascending=[True, False]), cur=cur, prev=prev, min_bills=min_bills,
                store_products=fr.get("salesman_products"))


# ---------------------------------------------------------------- 8. suppliers, all stores together
def rate_change(ctx, days=90, lookback=180, min_pct=1.0, check_pct=40.0, d_from=None, d_to=None):
    """Net rate per pack changed between two bills of the SAME supplier (by name) for the same item and MRP at one
    store. Outside suppliers only, supplier invoices only. Each bill's rate is its value / (paid + free) units, so a
    scheme change shows as a rate change and is labelled as one. impact = change x units on the later bill
    (+ = paid more than at the previous rate)."""
    pu, p, asof = ctx["pu"], ctx["p"], ctx["asof"]
    a = pd.Timestamp(d_from) if d_from is not None else asof - pd.Timedelta(days=days - 1)
    b = pd.Timestamp(d_to) + pd.Timedelta(days=1) if d_to is not None else asof + pd.Timedelta(days=1)
    r = pu[(pu.ser == "IV") & ~pu.own & ~pu.sister & (pu.qty > 0) & (pu.cost > 0) & (pu.mrp > 0)
           & (pu.grndate >= a - pd.Timedelta(days=lookback - days)) & (pu.grndate < b)].copy()
    r = r.merge(p[["st", "pc", "name", "key"]], on=["st", "pc"], how="left")
    r = r[r.key.fillna("") != ""]
    if r.empty:
        return pd.DataFrame(columns=["st", "name", "sname", "kind", "impact", "chg", "pct"])
    r["skey"] = r.sname.map(supplier_key)
    r["mrpk"] = (r.mrp * 2).round() / 2
    r["pp"] = pd.to_numeric(r["pp"], errors="coerce") if "pp" in r else np.nan
    g = r.groupby(["st", "skey", "key", "mrpk", "grndate", "grn"], dropna=False).agg(
        name=("name", "first"), sname=("sname", "first"), mrp=("mrp", "first"), qty=("qty", "sum"), free=("free", "sum"),
        units=("units", "sum"), v=("v", "sum"), ptr=("pp", "max"), id=("id", "min")).reset_index()
    g["rate"] = g.v / g.units
    g = g.sort_values(["st", "skey", "key", "mrpk", "grndate", "id"])
    k = g.groupby(["st", "skey", "key", "mrpk"])
    for c in ("rate", "grndate", "free", "ptr", "grn"):
        g["prev_" + c] = k[c].shift()
    g = g[g.prev_rate.notna() & (g.grndate >= a) & (g.grndate < b)].copy()
    g["chg"] = g.rate - g.prev_rate
    g["pct"] = g.chg / g.prev_rate * 100
    g = g[(g.pct.abs() >= min_pct) & (g.chg.abs() >= 0.05)].copy()
    ptr_moved = g.ptr.notna() & g.prev_ptr.notna() & ((g.ptr - g.prev_ptr).abs() > 0.01)
    g["kind"] = np.select(
        [g.pct.abs() > check_pct, (g.free > 0) | (g.prev_free > 0), ptr_moved & (g.chg > 0), g.chg > 0],
        ["Check: entry or pack size", "Scheme (free goods) changed", "Rate up with the company price (PTR)", "Rate up, same PTR"],
        "Rate down")
    g["impact"] = g.chg * g.units
    return g.sort_values("impact", ascending=False)


def supplier_key(n):
    n = re.sub(r"\b(PVT|PRIVATE|LTD|LIMITED|THE|CO)\b", " ", str(n or "").upper())
    return re.sub(r"[^A-Z0-9]", "", n)


def suppliers(ctx, days=90, top=30, high_pattern="", d_from=None, d_to=None, stores=None):
    """Purchases of the retail stores by supplier (the same supplier at different stores merged by name; the own
    warehouse incl. transfers in and the sister stores as one row each). Purchase = amount paid. Discount = PTR value
    of the paid units minus the amount paid (the bill discount). Last column: how much of each supplier's items the
    high-discount suppliers (settings.high_discount_pattern) also supply to the stores. The warehouse's own buying is
    the goods it later supplies to the stores, so only the stores' purchases are added up."""
    pu, p, asof = ctx["pu"], ctx["p"], ctx["asof"]
    start = pd.Timestamp(d_from) - pd.Timedelta(days=1) if d_from is not None else asof - pd.Timedelta(days=days)
    end = pd.Timestamp(d_to) + pd.Timedelta(days=1) - pd.Timedelta(seconds=1) if d_to is not None else asof
    sts = [s for s in ctx["retail"] if not stores or s in stores]
    b = pu[(pu.ser != "PR") & (pu.qty > 0) & (pu.grndate > start) & (pu.grndate <= end) & pu.st.isin(sts)].copy()
    b = b.merge(p[["st", "pc", "key"]], on=["st", "pc"], how="left")
    pp = pd.to_numeric(b["pp"], errors="coerce").fillna(0) if "pp" in b else pd.Series(0.0, index=b.index)
    b["base"] = np.maximum(pp * b.qty, b.v)
    b["disc"] = b.base - b.v
    own_label = f"{' / '.join(ctx['wh'])} (own warehouse)" if ctx["wh"] else "Own warehouse"
    b["skey"] = b.sname.map(supplier_key)
    # the same firm keyed with a town or form suffix at another store (PURANI HOSPITAL SUPPLIES / ... ERODE)
    keys = sorted(set(b.skey), key=len)
    root = {}
    for k in keys:
        root[k] = next((r for r in keys if len(r) >= 10 and len(r) < len(k) and k.startswith(r)), k)
    b["skey"] = b.skey.map(root)
    disp = b.groupby("skey").sname.agg(lambda v: v.value_counts().index[0])
    b["supplier"] = np.select([b.own, b.sister], [own_label, "Sister stores"], b.skey.map(disp))
    hp = re.compile(high_pattern, re.I) if high_pattern else None
    b["is_hd"] = b.supplier.str.contains(hp) if hp else False
    hd_keys = set(pu[pu.sname.str.contains(hp)].merge(p[["st", "pc", "key"]], on=["st", "pc"]).key.dropna()) if hp else set()
    b["at_hd"] = b.key.isin(hd_keys) & ~b.is_hd & ~b.own & ~b.sister
    b["own"] = b.own | b.sister
    g = b.groupby("supplier").agg(stores=("st", "nunique"), lines=("v", "size"), purchase=("v", "sum"), base=("base", "sum"),
                                  discount=("disc", "sum"), own=("own", "max"), is_hd=("is_hd", "max"),
                                  hd_value=("v", lambda v: v[b.loc[v.index, "at_hd"]].sum()))
    g = g.sort_values("purchase", ascending=False).reset_index()
    tot = g.purchase.sum()
    g["disc_pct"] = np.where(g.base > 0, g.discount / g.base.replace(0, np.nan) * 100, 0)
    g["share_pct"] = g.purchase / tot * 100 if tot else 0
    g["hd_pct"] = np.where(g.purchase > 0, g.hd_value / g.purchase.replace(0, np.nan) * 100, 0)
    items = b[b.at_hd].merge(p[["st", "pc", "name"]], on=["st", "pc"], how="left").groupby(["supplier", "name"]).agg(
        stores=("st", lambda v: ", ".join(sorted(set(v)))), qty=("qty", "sum"), value=("v", "sum")).reset_index()
    hd_names = list(g[g.is_hd].supplier)
    return dict(all=g, top=top, total=tot, days=days, start=start + pd.Timedelta(days=1), end=end, high_pattern=high_pattern, stores=sts,
                hd_names=hd_names, own_label=own_label, hd_items=items.sort_values(["supplier", "value"], ascending=[True, False]))


# ---------------------------------------------------------------- last order cycle
OC_GOT, OC_NOT_IN, OC_NOT_ORDERED, OC_OUTSIDE = "Ordered, received", "Ordered, not received", "Not ordered", "Not ordered, received anyway"


def order_cycle(ctx, lines, portal, asof):
    """Per order line of the last order day: assigned (ordered) or not, received from that day to the day before the report
    (purchase lines, packs incl. free), at zero stock at order time and now, and for ordered lines a supplier stock list
    that offers the item in stock at a better discount than the chosen supplier (2+ points)."""
    if lines is None or lines.empty:
        return None
    pu, p = ctx["pu"], ctx["p"]
    L = lines[lines.st.isin(ctx["retail"] + ctx["wh"])].copy()
    if L.empty:
        return None
    L["ordered"] = (L.status == 1) & (L.qty > 0)
    # a product in several orders of the day: assigned wins, else its last line
    L = L.sort_values(["st", "pc", "ordered", "oid"]).drop_duplicates(["st", "pc"], keep="last")
    days = L.groupby("st").day.max()
    end = pd.Timestamp(asof).normalize() - pd.Timedelta(days=1)
    b = pu[(pu.ser != "PR") & (pu.qty > 0)].copy()
    b["day"] = b.st.map(days)
    b = b[b.day.notna() & (b.grndate >= b.day) & (b.grndate <= end + pd.Timedelta(hours=23, minutes=59))]
    pp = pd.to_numeric(b["pp"], errors="coerce").fillna(0) if "pp" in b else 0
    b["base"] = np.maximum(pp * b.qty, b.v)
    rec = b.groupby(["st", "pc"]).agg(rec_packs=("units", "sum"), rec_v=("v", "sum"), rec_base=("base", "sum"), rec_first=("grndate", "min"),
                                      rec_sup=("sname", lambda v: ", ".join(dict.fromkeys(str(x).strip() for x in v)))).reset_index()
    L = L.merge(rec, on=["st", "pc"], how="left").merge(p[["st", "pc", "name", "key", "stock", "q90", "b90", "amt90"]], on=["st", "pc"], how="left")
    L["name"] = L.name.fillna(L.oname)
    L["received"] = L.rec_packs.fillna(0) > 0
    L["cat"] = np.select([L.ordered & L.received, L.ordered, L.received], [OC_GOT, OC_NOT_IN, OC_OUTSIDE], OC_NOT_ORDERED)
    L["nil_at_order"] = L.stock_o <= 0
    L["nil_now"] = L.stock.fillna(0) <= 0
    L["rec_disc"] = np.where(L.rec_base > 0, (L.rec_base - L.rec_v) / L.rec_base.replace(0, np.nan) * 100, np.nan)
    # bought, not from the order list
    ordered_keys = set(zip(L.st, L.pc))
    out = b[np.array([k not in ordered_keys for k in zip(b.st, b.pc)], dtype=bool) & (b.ser != "TI").to_numpy()]
    outside = out.groupby("st").agg(lines=("pc", "nunique"), value=("v", "sum"))
    # better discount on another supplier's stock list
    L["better"] = None
    if portal is not None and len(portal):
        x = portal.merge(p[["st", "pc", "key"]], on=["st", "pc"])
        x = x[(x.stock > 0) & x.disc.notna() & (x.key != "")]
        nm_ = x.sname.fillna("").astype(str)
        x = x[~nm_.str.contains(ctx["own"]) & ~nm_.str.contains(ctx.get("sister") or re.compile(r"(?!x)x"))]
        x = x.assign(short=[sup_short(a) or str(c) for a, c in zip(x.sname, x.sup)])
        by_key = {k: g.sort_values("disc", ascending=False) for k, g in x.groupby("key")}
        chosen = {}
        for r in portal[portal.disc.notna()].itertuples():
            chosen[(r.st, str(r.sup).strip(), r.pc)] = float(r.disc)
        best = []
        for r in L.itertuples():
            g = by_key.get(r.key) if r.ordered and isinstance(r.key, str) else None
            if g is None:
                best.append(None)
                continue
            mine = chosen.get((r.st, str(r.osup_code or "").strip(), r.pc))
            if mine is None and pd.notna(r.rec_disc):
                mine = float(r.rec_disc)
            other = g[g.sup.astype(str).str.strip() != str(r.osup_code or "").strip()]
            if mine is None or other.empty or float(other.disc.iloc[0]) < mine + 2:
                best.append(None)
                continue
            o = other.iloc[0]
            best.append((o.short, float(o.disc), float(o.stock), mine))
        L["better"] = best
    offers = portal_offers(ctx, portal)
    L["portal"] = [offers.get(k, []) if isinstance(k, str) else [] for k in L.key]
    return dict(lines=L, days=days, end=end, outside=outside)


# ---------------------------------------------------------------- order rule book example
def rulebook_example(ctx, rules):
    """One frequent item of the first store, worked through the rule book with its real figures:
    gross = MAX(sale per day x max days, biggest bill line, average bill qty), order = gross - stock, packs = ceil(units / sale unit)."""
    p = ctx["p"]
    if rules is None or rules.empty:
        return None
    for st in [s for s in ctx["retail"] if s in set(rules.st)]:
        rr = rules[rules.st == st].iloc[0]
        x = p[(p.st == st) & (p.b90 >= 30) & (p.q90 > 0) & (p.su > 1) & (p.stock >= 0)].copy()
        if x.empty:
            continue
        x["per_day"] = x.q90 / int(rr.window or 90)
        x["cover"] = x.per_day * int(rr.max_days or 18)
        x["avg_bill"] = x.q90 / x.b90
        x["gross"] = np.ceil(np.maximum(np.maximum(x.cover, x.mx90), x.avg_bill))
        x = x[(x.gross > x.stock) & (x.cover >= x.mx90)].sort_values("b90", ascending=False)
        if x.empty:
            continue
        r = x.iloc[0]
        need = r.gross - r.stock
        return dict(st=st, name=r["name"], su=float(r.su), q90=float(r.q90), b90=int(r.b90), window=int(rr.window or 90),
                    min_days=int(rr.min_days or 13), max_days=int(rr.max_days or 18), recency=int(rr.recency or 15),
                    per_day=float(r.per_day), cover=float(r.cover), mx=float(r.mx90), avg_bill=float(r.avg_bill), gross=float(r.gross),
                    stock=float(r.stock), need=float(need), packs=int(np.ceil(need / r.su)))
    return None


# ---------------------------------------------------------------- 9. store summary
def summary(ctx, nil, ageing, rate, mg):
    rows = []
    for s in ctx["retail"] + ctx["wh"]:
        a = ageing[ageing.st == s]
        n = nil[nil.st == s]
        r = rate[rate.st == s]
        it = mg["items"][mg["items"].st == s]
        rows.append(dict(
            st=s, kind="Warehouse" if s in ctx["wh"] else "Store",
            stock_value=a.value.sum(), nonmoving=a[a.band == BANDS[1]].value.sum(), dead=a[a.band.isin(BANDS[2:4])].value.sum(),
            expired=a.exp_val.sum(), exp4=a.exp4_val.sum(), nil_items=len(n), nil_move=int((n.source == MOVE).sum()),
            purchases=r[~r.own].v.sum(), own_purchases=r[r.own].v.sum(), above_best=r.extra.sum(),
            sales90=it.amt90.sum(), gp90=(it.amt90 - it.cost90).sum()))
    s = pd.DataFrame(rows)
    s["gp_pct"] = np.where(s.sales90 > 0, s.gp90 / s.sales90 * 100, np.nan)
    return s


# Report sections a run can include (the MediQ page shows one checkbox each). The store summary page is
# always written; the core four feed it, so they are always computed and written only when picked.
# ---------------------------------------------------------------- sister-store buys
def sister_buys(ctx, d_from, d_to, idle_days=60, min_value=500.0, exp_days=120, exp_lookback=180):
    """Supplier buys of a store while a sister (retail) store held the same item (name key) unsold for idle_days+
    or never sold, worth min_value+ at cost (owner 2026-12-20: "other stores have stock but they want their own store
    sale so they buy again"). Transferable = the smaller of the amount bought and the sister's idle value. Second
    table: idle stock expiring within exp_days at one store while a sister bought the same item from suppliers in
    the last exp_lookback days -- the stock that became expiry. Supplier = not the own warehouse, not a sister store."""
    p, pu, retail, asof = ctx["p"], ctx["pu"], ctx["retail"], ctx["asof"]
    keys = p[["st", "pc", "key", "name"]]
    sup = pu[pu.st.isin(retail) & (pu.ser == "IV") & (pu.qty > 0) & ~pu.own & ~pu.sister].merge(keys, on=["st", "pc"], how="left")
    sup = sup[sup.key.fillna("") != ""]
    sup = sup.assign(grndate=pd.to_datetime(sup.grndate))
    bt = ctx["fr"]["batches"].merge(keys[["st", "pc", "key"]], on=["st", "pc"], how="left")
    bt["exp"] = pd.to_datetime(bt.exp, errors="coerce")
    bt["val"] = (bt.stock / bt.su.where(bt.su > 0, 1)).clip(lower=0) * bt.cost
    bt["near_val"] = bt.val.where(bt.exp <= asof + pd.Timedelta(days=exp_days), 0)
    kb = bt[bt.key.fillna("") != ""].groupby(["st", "key"])[["near_val"]].sum()
    pk = p[(p.key != "") & p.st.isin(retail)].assign(stock=lambda x: x.stock.clip(lower=0))
    pk = pk.groupby(["st", "key"]).agg(stock=("stock", "sum"), value=("value", "sum"), last_sold=("last_sold", "max")).join(kb)
    pk["near_val"] = pk.near_val.fillna(0)
    pk["idle_days"] = (asof - pk.last_sold).dt.days
    pk["idle"] = pk.last_sold.isna() | (pk.idle_days >= idle_days)
    held = pk[(pk.stock > 0) & pk.idle & (pk.value >= min_value)].reset_index().rename(columns={"st": "other"})
    b = sup[(sup.grndate >= pd.Timestamp(d_from)) & (sup.grndate <= pd.Timestamp(d_to))]
    by = b.groupby(["st", "key"]).agg(name=("name", "first"), buys=("v", "size"), buy_val=("v", "sum"), units=("units", "sum"),
                                      first_buy=("grndate", "min"), last_buy=("grndate", "max"),
                                      sup=("sname", lambda x: ", ".join(sorted(set(x)))[:60])).reset_index()
    m = by.merge(held, on="key")
    m = m[m.st != m.other]
    cols = ["st", "key", "name", "buys", "buy_val", "units", "first_buy", "last_buy", "sup", "idle_val", "idle_near", "others", "idle_days", "transfer"]
    if m.empty:
        items = pd.DataFrame(columns=cols)
    else:
        m = m.assign(o_txt=[f"{o} {v:,.0f} ({'never sold' if pd.isna(d) else f'{int(d)} d'})" for o, v, d in zip(m.other, m.value, m.idle_days)])
        items = m.groupby(["st", "key"]).agg(name=("name", "first"), buys=("buys", "first"), buy_val=("buy_val", "first"), units=("units", "first"),
                                             first_buy=("first_buy", "first"), last_buy=("last_buy", "first"), sup=("sup", "first"),
                                             idle_val=("value", "sum"), idle_near=("near_val", "sum"), others=("o_txt", "; ".join),
                                             idle_days=("idle_days", "max")).reset_index()
        items["transfer"] = items[["buy_val", "idle_val"]].min(axis=1)
        items = items.sort_values("transfer", ascending=False)[cols]
    distinct_idle = float(m.drop_duplicates(["other", "key"]).value.sum()) if len(m) else 0.0
    b2 = sup[sup.grndate >= asof - pd.Timedelta(days=exp_lookback)].groupby(["st", "key"]).agg(n=("v", "size"), v=("v", "sum")).reset_index()
    ex = pk[(pk.near_val > 0) & pk.idle].reset_index()[["st", "key", "near_val", "idle_days"]]
    h = ex.merge(b2.rename(columns={"st": "buyer"}), on="key")
    h = h[h.st != h.buyer]
    names = p[p.key != ""].drop_duplicates(["st", "key"]).set_index(["st", "key"])["name"]
    if h.empty:
        expiry = pd.DataFrame(columns=["st", "key", "name", "near_val", "idle_days", "buyers", "buys", "buy_val"])
    else:
        h = h.assign(b_txt=[f"{x} {int(n)}x {v:,.0f}" for x, n, v in zip(h.buyer, h.n, h.v)])
        expiry = h.groupby(["st", "key"]).agg(near_val=("near_val", "first"), idle_days=("idle_days", "first"), buyers=("b_txt", "; ".join),
                                              buys=("n", "sum"), buy_val=("v", "sum")).reset_index()
        expiry.insert(2, "name", [names.get((a, k), k) for a, k in zip(expiry.st, expiry.key)])
        expiry = expiry.sort_values("near_val", ascending=False)
    return dict(items=items, expiry=expiry, distinct_idle=distinct_idle, d_from=d_from, d_to=d_to,
                idle_days=idle_days, min_value=min_value, exp_days=exp_days, exp_lookback=exp_lookback)


SECTIONS = [
    ("nil", "Nil stock"),
    ("ageing", "Dead & non-moving stock"),
    ("excess", "Excess stock (30-day rule)"),
    ("month", "Month comparison"),
    ("salesman", "Salesman bills & products"),
    ("suppliers", "Suppliers - all stores"),
    ("rate", "Rate difference"),
    ("ratechange", "Rate change (same supplier)"),
    ("margin", "Margin"),
    ("lowmargin", "Low margin products"),
    ("rg", "RG Life Sciences sales"),
    ("ordercycle", "Last order cycle (ordered, received, nil)"),
    ("rulebook", "Order rule book (how order qty is set)"),
    ("aiqty", "AI order qty (how it works)"),
    ("sisterbuy", "Bought while a sister store holds it unsold"),
]
SECTION_KEYS = [k for k, _ in SECTIONS]
DEFAULT_SECTIONS = ["nil", "ageing", "rate", "margin"]


# What a run or a saved report profile can set per report (MediQ builds the form from this). Every report also takes
# "title" and "intro" (the wording on its first page) and "in_pdf" / "in_xlsx" (both on by default).
# kind: int | text | bool | date_range | month_range | month | bands. A range is {"from", "to"} or {"preset": PRESETS key},
# so a saved profile keeps meaning "last 31 days" instead of fixed dates.
SECTION_FIELDS = {
    "common": [("period", "Period for every report", "date_range", None), ("stores", "Stores", "stores", None)],
    "nil": [("today", "Show today's nil stock list", "bool", True),
            ("min_bills", "Item sells on at least (bills in 90 days)", "int", 3), ("recent_days", "Sold within the last (days)", "int", 30),
            ("min_nil_days", "At zero stock for at least (days)", "int", 0),
            ("top_n", "Items per store in the PDF (sample)", "int", 25),
            ("by_period", "Show nil days in a period", "bool", True),
            ("period", "Period", "date_range", {"preset": "last_31_days"}),
            ("freq_bills", "Item sells on at least (bills in 90 days)", "int", 6),
            ("min_days", "At zero stock for at least (days)", "int", 2),
            ("top_n2", "Items per store in the PDF (sample)", "int", 30)],
    "ageing": [("min_days", "List items with no sale for at least (days)", "int", 91), ("min_value", "Item value at least (\u20b9)", "int", 0),
               ("expiry_months", "Expiry warning: expires within (months)", "int", 4), ("top_n", "Items per store in the PDF (sample)", "int", 25)],
    "excess": [("top_n", "Items in the PDF (sample)", "int", 30), ("keep_days", "Days of stock to keep", "int", 30)],
    "sisterbuy": [("period", "Supplier bills", "date_range", {"preset": "last_90_days"}),
                  ("idle_days", "Sister store has not sold it for at least (days)", "int", 60),
                  ("min_value", "Sister store's unsold stock at least (₹ at cost)", "int", 500),
                  ("top_n", "Items in the PDF (sample)", "int", 12)],
    "month": [("period", "Months to compare", "month_range", {"preset": "last_6_months"})],
    "salesman": [("month_a", "Month", "month", None), ("month_b", "Compared with", "month", None),
                 ("min_bills", "List salesmen with at least (bills)", "int", 10)],
    "suppliers": [("period", "Purchase dates", "date_range", {"preset": "last_90_days"}),
                  ("top", "Suppliers listed by name (the rest = Other suppliers)", "int", 22)],
    "rate": [("period", "Bill dates", "date_range", {"preset": "last_90_days"}), ("top_n", "Lines in the PDF (sample)", "int", 50)],
    "ratechange": [("period", "Bill dates", "date_range", {"preset": "last_90_days"}), ("top_n", "Lines in the PDF (sample)", "int", 40)],
    "margin": [("period", "Months in the table", "month_range", {"preset": "last_6_months"}), ("top_n", "Items below cost in the PDF (sample)", "int", 30)],
    "lowmargin": [("period", "Sale dates", "date_range", {"preset": "last_90_days"}), ("bands", "Margin bands", "bands", ["neg", "0-2", "2-5"]),
                  ("min_sale", "Min sale in the period (\u20b9)", "int", 500), ("top_n", "Items per band in the PDF (sample)", "int", 40)],
    "rg": [("period", "Sale dates", "date_range", {"preset": "last_month"})],
    "ordercycle": [("gap_days", "Order day = days before the report (received up to yesterday)", "int", 2),
                   ("top_n", "Lines per list in the PDF (sample)", "int", 25)],
    "rulebook": [],
    "aiqty": [],
}
COMMON_FIELDS = ("title", "intro", "in_pdf", "in_xlsx", "stores")
# every report also takes "stores" (blank = the common choice, else all); a report's blank period uses the common period
for _k, _f in SECTION_FIELDS.items():
    if _k != "common":
        _f.append(("stores", "Stores in this report", "stores", None))
# Sub-headings in the settings form; a group's first yes/no field switches the group on or off.
FIELD_GROUPS = {"nil": {"today": "Nil stock today", "min_bills": "Nil stock today", "recent_days": "Nil stock today", "top_n": "Nil stock today", "min_nil_days": "Nil stock today",
                        "by_period": "Nil days in a period – sells often, not kept in stock", "period": "Nil days in a period – sells often, not kept in stock",
                        "freq_bills": "Nil days in a period – sells often, not kept in stock", "min_days": "Nil days in a period – sells often, not kept in stock",
                        "top_n2": "Nil days in a period – sells often, not kept in stock"}}
_LEGACY = {("nil", "min_bills"): "nil_min_bills", ("nil", "recent_days"): "nil_recent_days", ("excess", "keep_days"): "excess_keep_days",
           ("salesman", "min_bills"): "salesman_min_bills", ("suppliers", "top"): "supplier_top", ("lowmargin", "bands"): "lowmargin_bands",
           ("lowmargin", "min_sale"): "lowmargin_min_sale"}

# Relative periods a range can be saved as (resolved against the run's date). Indian financial year = April-March.
PRESETS = {
    "today": "Today", "yesterday": "Yesterday", "last_7_days": "Last 7 days", "last_30_days": "Last 30 days",
    "last_31_days": "Last 31 days", "last_90_days": "Last 90 days", "this_month": "This month (to date)", "last_month": "Last month",
    "last_3_months": "Last 3 full months", "last_6_months": "Last 6 full months", "last_12_months": "Last 12 full months",
    "this_year": "This year (to date)", "last_year": "Last calendar year", "this_fy": "This financial year (Apr\u2013)",
    "last_fy": "Last financial year",
}


def preset_range(key, asof):
    """(from, to) Timestamps of a preset, relative to asof."""
    t = pd.Timestamp(asof).normalize()
    m0 = t.to_period("M")
    fy = t.year if t.month >= 4 else t.year - 1
    days = {"today": 1, "last_7_days": 7, "last_30_days": 30, "last_31_days": 31, "last_90_days": 90}
    if key in days:
        return t - pd.Timedelta(days=days[key] - 1), t
    if key == "yesterday":
        return t - pd.Timedelta(days=1), t - pd.Timedelta(days=1)
    if key == "this_month":
        return m0.start_time, t
    full = {"last_month": 1, "last_3_months": 3, "last_6_months": 6, "last_12_months": 12}
    if key in full:
        return (m0 - full[key]).start_time, (m0 - 1).end_time.normalize()
    if key == "this_year":
        return pd.Timestamp(t.year, 1, 1), t
    if key == "last_year":
        return pd.Timestamp(t.year - 1, 1, 1), pd.Timestamp(t.year - 1, 12, 31)
    if key == "this_fy":
        return pd.Timestamp(fy, 4, 1), t
    if key == "last_fy":
        return pd.Timestamp(fy - 1, 4, 1), pd.Timestamp(fy, 3, 31)
    raise KeyError(key)


def _field_default(key, name):
    return next((d for n, _l, _k, d in SECTION_FIELDS.get(key, []) if n == name), None)


def sopt(settings, key, name, default=None):
    """A report option: the run's / profile's section_opts first, then the tenant's older flat setting, then the default."""
    so = (settings or {}).get("section_opts") or {}
    v = (so.get(key) or {}).get(name)
    if v in (None, "", [], {}) and name in ("period", "stores") and key != "common":
        v = (so.get("common") or {}).get(name)          # the common card of the report settings
    if v in (None, "", [], {}):
        lk = _LEGACY.get((key, name))
        v = (settings or {}).get(lk) if lk else None
    return default if v in (None, "", [], {}) else v


def period(settings, key, asof, days=90, name="period"):
    """(from, to) dates of a report's date range: saved dates, a saved preset, else the field's default preset,
    else the `days` days up to asof."""
    p = sopt(settings, key, name) or _field_default(key, name) or {}
    if p.get("preset") in PRESETS:
        fr, to = preset_range(p["preset"], asof)
        return fr.date(), to.date()
    to = pd.Timestamp(p.get("to") or asof).normalize()
    fr = pd.Timestamp(p["from"]).normalize() if p.get("from") else to - pd.Timedelta(days=days - 1)
    return (min(fr, to).date(), max(fr, to).date())


def month_span(settings, key, asof=None):
    """(from, to) months of a report's month range: saved months, a saved preset, else the field's default preset."""
    p = sopt(settings, key, "period") or _field_default(key, "period") or {}
    if p.get("preset") in PRESETS:
        fr, to = preset_range(p["preset"], asof if asof is not None else pd.Timestamp.today())
        return fr.to_period("M"), to.to_period("M")
    f = pd.Period(str(p["from"])[:7], "M") if p.get("from") else None
    t = pd.Period(str(p["to"])[:7], "M") if p.get("to") else None
    if f is not None and t is not None and f > t:
        f, t = t, f
    return f, t


def shown_in(settings, key, out):
    """Whether a picked report goes into the PDF (out = 'pdf') or the Excel ('xlsx'); both by default."""
    return sopt(settings, key, "in_" + out, True) not in (False, 0, "0", "false")


def report_stores(settings, key, ctx):
    """Store codes a report shows: its own choice, else the common one, else every store (None)."""
    sel = sopt(settings, key, "stores")
    if not sel:
        return None
    sel = [str(x).upper() for x in sel]
    return [x for x in ctx["retail"] + ctx["wh"] if x.upper() in sel] or None


def _cut(v, sel):
    if isinstance(v, pd.DataFrame) and "st" in v.columns:
        return v[v.st.isin(sel)]
    if isinstance(v, dict):
        return {k: _cut(x, sel) for k, x in v.items()}
    return v


def view(res, key):
    """The run result as one report shows it: its stores only (store choice), its list filters applied."""
    rset = res.get("settings") or {}
    sel = report_stores(rset, key, res["ctx"])
    out = dict(res)
    if sel:
        for k, v in res.items():
            if k not in ("ctx", "settings", "sections", "periods", "suppliers", "rg"):
                out[k] = _cut(v, sel)
        ctx = dict(res["ctx"])
        ctx["retail"] = [x for x in ctx["retail"] if x in sel]
        ctx["wh"] = [x for x in ctx["wh"] if x in sel]
        out["ctx"] = ctx
    if key == "nil" and "nil_days" in out["nil"]:
        md = int(sopt(rset, "nil", "min_nil_days", 0) or 0)
        if md:
            out["nil"] = out["nil"][out["nil"].nil_days >= md]
    out["stores_sel"] = sel
    return out


def pick_sections(sections):
    """Valid keys in the order given (the report order the user set); None / empty = the default set."""
    out = []
    for x in sections or []:
        k = str(x).strip().lower()
        if k in SECTION_KEYS and k not in out:
            out.append(k)
    return out or list(DEFAULT_SECTIONS)


def run_all(frames, settings, asof, log=print, sections=None):
    sections = pick_sections(sections)
    ctx = prepare(frames, settings, asof)
    for c, src, lo, hi in ctx["blocks"]:
        log(f"dropped {c} codes {lo}-{hi - 1}: stale copy of {src}")
    nil, stopped = nil_stock(ctx, int(sopt(settings, "nil", "min_bills", 3)), int(sopt(settings, "nil", "recent_days", 30)))
    ageing = stock_ageing(ctx, int(sopt(settings, "ageing", "expiry_months", 4) or 4))
    r_from, r_to = period(settings, "rate", asof, int(settings.get("rate_days") or 90))
    rate = rate_difference(ctx, d_from=r_from, d_to=r_to)
    mg = margin(ctx)
    summ = summary(ctx, nil, ageing, rate, mg)
    log(f"nil {len(nil)}, ageing items {len(ageing)}, rate lines {len(rate)}, margin items {len(mg['items'])}")
    res = dict(ctx=ctx, nil=nil, stopped=stopped, ageing=ageing, rate=rate, margin=mg, summary=summ, sections=sections,
               settings=settings, periods={"rate": (r_from, r_to)})
    if "nil" in sections:
        mv = frames.get("moves")
        offers = portal_offers(ctx, frames.get("portal"))
        nil["portal"] = [offers.get(k, []) for k in nil.key]
        if mv is not None:
            since = pd.Timestamp(frames.get("moves_since") or mv.d.min())
            end = max(pd.Timestamp(asof).normalize(), mv.d.max() if len(mv) else pd.Timestamp(asof))
            opening = frames.get("opening")
            if opening is None:
                opening = pd.DataFrame(columns=["st", "pc", "m", "o", "c"])
            runs = stock_runs(mv, ctx["p"][ctx["p"].st.isin(ctx["retail"])], opening, since, end)
            nil_since(nil, runs, asof, since)
            if sopt(settings, "nil", "by_period", True) not in (False, 0, "0", "false"):
                n_from, n_to = period(settings, "nil", asof, 31)
                npd = nil_period(ctx, runs, n_from, n_to, int(sopt(settings, "nil", "freq_bills", 6)), int(sopt(settings, "nil", "min_days", 2)))
                npd["portal"] = [offers.get(k, []) for k in npd.key]
                res["nil_period"] = dict(items=npd, summary=nil_period_summary(ctx, npd, runs[runs.ok], n_from, n_to), d_from=n_from, d_to=n_to,
                                         since=since, offers=bool(offers), unchecked=npd.attrs.get("unchecked"))
                res["periods"]["nil"] = (n_from, n_to)
                log(f"nil days {n_from:%d-%m-%Y} to {n_to:%d-%m-%Y}: {len(npd)} items, {int(npd.nil_days.sum())} store-days")
    if "ordercycle" in sections:
        res["ordercycle"] = order_cycle(ctx, frames.get("order_lines"), frames.get("portal"), asof)
    if "sisterbuy" in sections:
        s_from, s_to = period(settings, "sisterbuy", asof, 90)
        res["sisterbuy"] = sister_buys(ctx, s_from, s_to, int(sopt(settings, "sisterbuy", "idle_days", 60)),
                                       float(sopt(settings, "sisterbuy", "min_value", 500)))
        res["periods"]["sisterbuy"] = (s_from, s_to)
        log(f"sister buys {len(res['sisterbuy']['items'])} items")
    if "excess" in sections:
        res["excess"] = excess_stock(ctx, int(sopt(settings, "excess", "keep_days", 30)))
        log(f"excess items {len(res['excess'])}")
    if "month" in sections:
        m_from, m_to = month_span(settings, "month", asof)
        res["month"] = month_compare(ctx, int(settings.get("month_count") or 6), m_from, m_to)
    if "salesman" in sections:
        res["salesman"] = salesman(frames, asof, int(sopt(settings, "salesman", "min_bills", 10)),
                                   sopt(settings, "salesman", "month_a"), sopt(settings, "salesman", "month_b"))
    if "ratechange" in sections:
        c_from, c_to = period(settings, "ratechange", asof, int(settings.get("rate_days") or 90))
        res["ratechange"] = rate_change(ctx, d_from=c_from, d_to=c_to)
        res["periods"]["ratechange"] = (c_from, c_to)
        log(f"rate changes {len(res['ratechange'])}")
    if "suppliers" in sections:
        s_from, s_to = period(settings, "suppliers", asof, int(settings.get("supplier_days") or 90))
        res["suppliers"] = suppliers(ctx, top=int(sopt(settings, "suppliers", "top", 30)),
                                     high_pattern=settings.get("high_discount_pattern", ""), d_from=s_from, d_to=s_to,
                                     stores=sopt(settings, "suppliers", "stores"))
    return res
