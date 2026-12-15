"""Tenant Analysis reports (pure pandas over the frames from data.load).

Rules (owner-agreed on the SMS / SUCCESS reports, Dec 2026):
- Product codes differ between stores, so the same item elsewhere is matched by
  name (spaces, pack size like 10'S, TAB/CAP words ignored).
- Own warehouses (settings.own_supplier_pattern) are shown but never counted as
  a loss or a supplier failure; warehouses are compared only with their own bills.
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

    sp = fr["suppliers"].drop_duplicates(["st", "sup"])
    sn = sp.set_index(["st", "sup"]).sname.astype(str).str.strip().str.lstrip("~").str.strip()
    pu = fr["purch"].copy()
    pu["ser"] = pu.ser.fillna("").str.strip().str.upper()
    pu["sname"] = [sn.get((a, b), "") or f"Supplier {b}" for a, b in zip(pu.st, pu.sup)]
    pu["own"] = pu.sname.str.contains(own)

    pr = fr["products"].copy()
    pr["name"] = pr.name.fillna("").str.strip().str.lstrip("*~").str.strip()
    pr["key"] = pr.name.map(name_key)
    pr["su"] = pr.su.where(pr.su > 0, 1).fillna(1)
    iv = pu[(pu.ser == "IV") & (pu.qty > 0) & (pu.cost > 0)].sort_values(["grndate", "id"])
    last = iv.groupby(["st", "pc"]).last()[["grndate", "sname", "cost"]].rename(columns=lambda c: "l_" + c)
    lastany = pu[pu.qty > 0].groupby(["st", "pc"]).grndate.max().rename("l_any")
    p = pr.merge(fr["sales"], on=["st", "pc"], how="left").merge(fr["pt_last"], on=["st", "pc"], how="left")
    p = p.join(last, on=["st", "pc"]).join(lastany, on=["st", "pc"])
    for c in ("q90", "b90", "q30", "amt90", "cost90"):
        p[c] = pd.to_numeric(p[c], errors="coerce").fillna(0)
    for c in ("last_sale", "last_bill", "last_grn", "l_grndate", "l_any"):
        p[c] = pd.to_datetime(p[c], errors="coerce")
    p["last_sold"] = p[["last_sale", "last_bill"]].max(axis=1)
    p["unit_cost"] = np.where(p.cost > 0, p.cost, p.l_cost) / p.su
    p["value"] = (p.stock.clip(lower=0) * p.unit_cost).fillna(0)
    k = p[p.key != ""].groupby(["st", "key"]).agg(k_stock=("stock", lambda s: s.clip(lower=0).sum()), k_q90=("q90", "sum"),
                                                  k_q30=("q30", "sum"), k_last=("last_sold", "max"))
    return dict(p=p, pu=pu, k=k, ks={s: g.droplevel(0) for s, g in k.groupby(level=0)}, blocks=blocks,
                wh=wh, retail=retail, asof=asof, fr=fr, own=own)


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
    n = n[n.last_sold >= asof - pd.Timedelta(days=recent_days)].copy()
    oth = [_others(ctx, s, kk) for s, kk in zip(n.st, n.key)]
    n["wh_stock"] = [[o for o in x if o[0] in wh] for x in oth]
    n["branches"] = [[o for o in x if o[0] not in wh] for x in oth]
    n["move"] = [[o for o in x if o[2] == 0] for x in n.branches]
    n["source"] = np.select([n.move.map(bool), n.wh_stock.map(bool), n.branches.map(bool)], [MOVE, WAREHOUSE, BRANCH], BUY)
    n["regular"] = n.b90 >= 26
    n["so"] = n.source.map({s: i for i, s in enumerate(SOURCE_ORDER)})
    return n.sort_values(["st", "so", "b90"], ascending=[True, True, False]), stopped


# ---------------------------------------------------------------- 2. stock ageing
def stock_ageing(ctx):
    p, asof, fr = ctx["p"], ctx["asof"], ctx["fr"]
    b = fr["batches"].copy()
    for c in ("exp", "last_sale"):
        b[c] = pd.to_datetime(b[c], errors="coerce")
    for c in ("stock", "su", "cost"):
        b[c] = pd.to_numeric(b[c], errors="coerce")
    b["su"] = b.su.where(b.su > 0, 1).fillna(1)
    b["val"] = b.stock / b.su * b.cost
    b["expd"] = b.exp < asof
    b["exp4"] = (b.exp >= asof) & (b.exp < asof + pd.DateOffset(months=4))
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
def rate_difference(ctx, days=90, low=0.6, high=1.6):
    pu, p, asof, wh = ctx["pu"], ctx["p"], ctx["asof"], ctx["wh"]
    r = pu[(pu.ser == "IV") & (pu.grndate > asof - pd.Timedelta(days=days)) & (pu.qty > 0) & (pu.cost > 0) & (pu.mrp > 0)].copy()
    r = r.merge(p[["st", "pc", "name", "key"]], on=["st", "pc"], how="left")
    r = r[r.key.fillna("") != ""]
    r["mrpk"] = (r.mrp * 2).round() / 2
    r["tier"] = np.where(r.st.isin(wh), "WH", "RT")
    r["med"] = r.groupby(["tier", "key", "mrpk"]).cost.transform("median")
    r["entry_err"] = (r.cost < low * r.med) | (r.cost > high * r.med)
    ok = r[~r.entry_err & ~r.own]
    best = ok.sort_values("cost").groupby(["tier", "key", "mrpk"]).first()[["cost", "st", "sname", "grndate"]].rename(columns=lambda c: "b_" + c)
    r = r.join(best, on=["tier", "key", "mrpk"])
    w = r[r.own & ~r.entry_err].sort_values("cost").groupby(["key", "mrpk"]).first()[["cost", "sname"]].rename(columns=lambda c: "w_" + c)
    r = r.join(w, on=["key", "mrpk"])
    r["extra_u"] = (r.cost - r.b_cost).clip(lower=0).where(~r.entry_err & ~r.own, 0).fillna(0)
    r.loc[r.extra_u < 0.01, "extra_u"] = 0
    r["extra"] = r.extra_u * r.qty
    r["v"] = r.qty * r.cost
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
    items = p[(p.amt90 > 0)].copy()
    items["gp"] = items.amt90 - items.cost90
    items["pct"] = items.gp / items.amt90 * 100
    below = items[items.gp < -0.5].sort_values("gp")
    lowm = items[(items.pct >= 0) & (items.pct < low_pct) & (items.amt90 >= 1000)].sort_values("amt90", ascending=False)
    top = items.sort_values("gp", ascending=False).head(200)
    no_amount = sorted(set(fr["sales"].st) - set(items.st))
    return dict(months=m, items=items, below=below, low=lowm, top=top, no_amount=no_amount)


# ---------------------------------------------------------------- 5. store summary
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


def run_all(frames, settings, asof, log=print):
    ctx = prepare(frames, settings, asof)
    for c, src, lo, hi in ctx["blocks"]:
        log(f"dropped {c} codes {lo}-{hi - 1}: stale copy of {src}")
    nil, stopped = nil_stock(ctx, settings.get("nil_min_bills", 3), settings.get("nil_recent_days", 30))
    ageing = stock_ageing(ctx)
    rate = rate_difference(ctx, settings.get("rate_days", 90))
    mg = margin(ctx)
    summ = summary(ctx, nil, ageing, rate, mg)
    log(f"nil {len(nil)}, ageing items {len(ageing)}, rate lines {len(rate)}, margin items {len(mg['items'])}")
    return dict(ctx=ctx, nil=nil, stopped=stopped, ageing=ageing, rate=rate, margin=mg, summary=summ)
