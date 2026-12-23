"""Nathan deep analysis - every number, table row and issue / improvement line the PDF and Excel show."""
import re, sys
import numpy as np, pandas as pd
import _env  # noqa: E402
from modules.tenant_analysis import engine
from kit import rs, lakh, num, short, d8

L = lambda v: lakh(v, 2)


def _f(v):
    return 0.0 if v is None or v != v else float(v)


def _others(lst, label="sold"):
    out = []
    for o in lst if isinstance(lst, list) else []:
        sold = o[3] if len(o) > 3 else 0
        out.append(f"{o[0]} {o[1]:g}" + (" (no sale 90d)" if (len(o) > 2 and o[2] == 0) else ""))
    return "; ".join(out)


def compute(D, X, M=None):
    M = M or {}
    res, p, asof = D["res"], D["ctx"]["p"], pd.Timestamp(D["asof"])
    retail, wh = list(D["ctx"]["retail"]), list(D["ctx"]["wh"])
    summ = res["summary"].set_index("st")
    C = {"stores": retail}
    p = p.copy()
    p["cat"] = [engine.category(a, b) for a, b in zip(p.name, p.ptype)]
    cat = p.set_index(["st", "pc"]).cat
    catof = lambda df: [cat.get((s, c), "Pharma") for s, c in zip(df.st, df.pc)]

    # ---------------------------------------------------------- nil today
    n = res["nil"].copy()
    n["where"] = [", ".join(x for x in (_others(a), _others(b)) if x) or "none in the group" for a, b in zip(n.wh_stock, n.branches)]
    n["portal_txt"] = [", ".join(f"{a} {b:g}" for a, b in x) if isinstance(x, list) and x else "–" for x in n.portal]
    n = n.sort_values(["regular", "b90"], ascending=False)
    nk = dict(items=len(n), regular=int(n.regular.sum()), move=int((n.source == engine.MOVE).sum()), wh=int((n.source == engine.WAREHOUSE).sum()),
              d7=int((n.nil_days >= 7).sum()), branch=int((n.source == engine.BRANCH).sum()), buy=int((n.source == engine.BUY).sum()),
              portal=int(n.portal.map(lambda x: isinstance(x, list) and len(x) > 0).sum()))
    bys = n.groupby("st").size()
    C["nil"] = dict(k=nk, rows=n, found=[
        f"{nk['items']} selling items are at zero today; {nk['regular']} of them sell 2+ times a week. By store: " + ", ".join(f"{s} {v}" for s, v in bys.items()) + ".",
        f"{nk['move']} could be filled today from a branch that has not sold them in 90 days, and {nk['wh']} from NMW stock.",
        f"{nk['d7']} items have been at zero for 7 days or more: the order either skipped them or the supplier did not deliver.",
        f"{nk['portal']} items show stock on a supplier's stock list right now; {nk['buy']} need a supplier with no group stock."],
        improve=["10 am and 4 pm nil list per store, regular sellers first, with the branch / NMW stock next to it (the Nexora nil list).",
                 "Move from a branch that has not sold the item in 90 days the same day; NMW issues before outside purchase.",
                 "Any regular seller at zero for 2 days goes to a second supplier from the stock lists (portal check).",
                 "Keep the 'Keep at least' quantity from the refill page as the minimum in the rule book for these items."])

    # ---------------------------------------------------------- nil days + refill
    npd = res["nil_period"]
    ps, pi = npd["summary"].copy(), npd["items"].copy()
    span = f"{pd.Timestamp(npd['d_from']):%d-%m-%Y} to {pd.Timestamp(npd['d_to']):%d-%m-%Y}"
    rows = [[r.st, num(r["items"]), num(r.store_days), num(r.frequent), num(r.times), f"{r.refill:.1f}" if r.refill == r.refill else "–",
             num(r.now_nil), rs(r.lost)] for _, r in ps.iterrows()]
    w_ref = (ps.refill * ps.refills).sum() / max(ps.refills.sum(), 1)
    rows.append(["All stores", num(ps["items"].sum()), num(ps.store_days.sum()), num(ps.frequent.sum()), num(ps.times.sum()), f"{w_ref:.1f}",
                 num(ps.now_nil.sum()), rs(ps.lost.sum())])
    pi = pi.sort_values(["frequent", "lost_value"], ascending=False)
    slow = ps.sort_values("refill", ascending=False).iloc[0]
    worst = ps.sort_values("store_days", ascending=False).iloc[0]
    fr = pi[pi.frequent]
    C["refill"] = dict(span=span, store_rows=rows, rows=pi, k=dict(store_days=int(ps.store_days.sum()), refill=w_ref, times=int(ps.times.sum()),
                                                                     lost=float(ps.lost.sum()), frequent=int(ps.frequent.sum())),
                       found=[f"{int(ps.store_days.sum()):,} store-days at zero on items that sell 6+ times in 90 days; {worst.st} has the most "
                              f"({int(worst.store_days):,}).",
                              f"It takes {w_ref:.1f} days on average to refill after zero; {slow.st} is slowest at {slow.refill:.1f} days.",
                              f"{int(ps.frequent.sum())} frequent sellers (2+ bills a week) ran out; they alone were at zero {int(fr.nil_days.sum()):,} store-days.",
                              f"Estimated sale lost while at zero: {rs(ps.lost.sum())} in 90 days (about {rs(ps.lost.sum() / 3)} a month)."],
                       improve=["Set the rule-book minimum of frequent sellers to 'Keep at least' (sale per day x 1.5 x refill days).",
                                "Order the same day an item reaches the minimum, not after it hits zero; evening order covers the gap.",
                                "Suppliers who take 3+ days to refill get a second supplier for those items.",
                                "Track 'days to refill' per store every week; target under 2 days for frequent sellers."])

    # ---------------------------------------------------------- non-moving
    ag = res["ageing"].copy()
    ag = ag[ag.st.isin(retail)]
    ag["band_s"] = ag.band.map({engine.BANDS[1]: "Non-moving", engine.BANDS[2]: "Dead", engine.BANDS[3]: "Never sold"}).fillna(ag.band)
    ag["sells_txt"] = [", ".join(f"{o[0]} sold {o[3]:g}" for o in x[:4]) if isinstance(x, list) and x else "–" for x in ag.sells_at]
    core = ag[ag.band.isin(engine.CORE)]
    slowb = ag[ag.band == engine.BANDS[0]]
    srows, tot = [], dict(slow=0, nm=0, dead=0, stock=0, mov=0)
    for s in retail:
        a_, c_ = ag[ag.st == s], core[core.st == s]
        nm = c_[c_.band == engine.BANDS[1]].value.sum(); dead = c_[c_.band.isin(engine.BANDS[2:4])].value.sum()
        sl = a_[a_.band == engine.BANDS[0]].value.sum(); stv = _f(summ.stock_value.get(s)); mov = c_[c_.sell_q30 > 0].value.sum()
        srows.append([s, L(sl), L(nm), L(dead), f"{(nm + dead) / stv * 100:.1f}%" if stv else "–", L(mov)])
        for k_, v_ in (("slow", sl), ("nm", nm), ("dead", dead), ("stock", stv), ("mov", mov)):
            tot[k_] += v_
    srows.append(["All stores", L(tot["slow"]), L(tot["nm"]), L(tot["dead"]), f"{(tot['nm'] + tot['dead']) / tot['stock'] * 100:.1f}%", L(tot["mov"])])
    ag_rows = core.sort_values("value", ascending=False)
    np_idle = core[[cat.get((s, c_), "Pharma") != "Pharma" for s, c_ in zip(core.st, core.pc)]].value.sum()
    old = core[core.band.isin(engine.BANDS[2:4])]
    C["ageing"] = dict(store_rows=srows, rows=ag_rows, k=dict(nonmoving=tot["nm"], dead=tot["dead"], movable=tot["mov"], slow=tot["slow"], items=len(core)),
                       found=[f"{L(tot['nm'] + tot['dead'])} ({(tot['nm'] + tot['dead']) / tot['stock'] * 100:.1f}% of store stock) has not sold in 90+ days; "
                              f"{L(tot['dead'])} of it for over 180 days or never.",
                              f"{L(tot['mov'])} of it sells at another branch in the last 30 days - a transfer turns it back into sale.",
                              f"{L(np_idle)} of the idle stock is non-pharma, surgical or baby food.",
                              f"{L(tot['slow'])} more is slow (31-90 days) and becomes non-moving next if nothing changes."],
                       improve=["Every Monday: transfer non-moving stock to the branch that sells it (list on this page, 'Sells at').",
                                "Return to supplier / exchange dead stock before it reaches the last 6 months of its expiry.",
                                "Block re-ordering of an item at a store until its non-moving stock is sold or moved.",
                                "New items: buy one pack first; second purchase only after the first sells (rule book 'first sale' gate)."])

    # ---------------------------------------------------------- expiry
    er = X["er"].copy()
    er = er[er.st.isin(retail)]
    er["real"] = er.exp.notna() & (er.exp <= er.d + pd.DateOffset(months=6))
    ere = er[er.real]
    close = X["close"]
    sale12 = close[(close.m > asof - pd.DateOffset(months=12))].groupby("st").sale.sum()
    ex = ag[(ag.exp_val + ag.exp4_val) > 0].copy()
    ex["risk"] = ex.exp_val + ex.exp4_val
    erows, t_ = [], dict(e=0, e4=0, er12=0, er3=0, sale=0)
    for s in retail:
        e_ = _f(summ.expired.get(s)); e4 = _f(summ.exp4.get(s)); r12 = ere[ere.st == s].cost.sum(); r3 = ere[(ere.st == s) & (ere.d > asof - pd.Timedelta(days=90))].cost.sum()
        sl = _f(sale12.get(s))
        erows.append([s, L(e_), L(e4), L(r12), L(r3), f"{r12 / sl * 100:.2f}%" if sl else "–"])
        for k_, v_ in (("e", e_), ("e4", e4), ("er12", r12), ("er3", r3), ("sale", sl)):
            t_[k_] += v_
    erows.append(["All stores", L(t_["e"]), L(t_["e4"]), L(t_["er12"]), L(t_["er3"]), f"{t_['er12'] / t_['sale'] * 100:.2f}%" if t_["sale"] else "–"])
    save = ex[(ex.exp4_val > 0) & (ex.sell_q30 > 0)].exp4_val.sum()
    er_np = ere[[cat.get((s, c_), "Pharma") != "Pharma" for s, c_ in zip(ere.st, ere.pc)]].cost.sum()
    top_er = ere.groupby("st").cost.sum().sort_values(ascending=False)
    ernot = er[~er.real].cost.sum()
    last_er = er.groupby("st").d.max()
    quiet = [f"{s_} (last {d8(last_er.get(s_))})" for s_ in retail if pd.isna(last_er.get(s_)) or last_er.get(s_) < asof - pd.Timedelta(days=60)]
    C["expiry"] = dict(store_rows=erows, rows=ex.sort_values("risk", ascending=False),
                       k=dict(expired=t_["e"], exp4=t_["e4"], er12=t_["er12"], er3=t_["er3"], save=save),
                       found=[f"{L(t_['e'])} of expired stock is still on the shelves and {L(t_['e4'])} expires within 4 months.",
                              f"{L(t_['er12'])} was returned as expiry (ER) in 12 months ({t_['er12'] / t_['sale'] * 100:.2f}% of sale); "
                              f"{top_er.index[0]} returned most ({L(top_er.iloc[0])}).",
                              f"{L(save)} of the stock expiring within 4 months still sells at another branch: move it now.",
                              (f"No expiry return booked for 60+ days at {', '.join(quiet)}: expired stock is building up on the shelf there. " if quiet else "")
                              + f"{L(er_np)} of the returns were non-pharma; {L(ernot)} more had 6+ months of life (returns, not expiry)."],
                       improve=["Monthly expiry list 4 months ahead: move to the branch that sells it, else return to the supplier in time.",
                                "Agree return / replacement terms with each supplier; short-expiry stock is refused at GRN (under 6 months).",
                                "First-expiry-first-out on the shelf; NMW issues the oldest batch first.",
                                "Slow items: buy for 30 days only (excess rule) so no batch outlives its sale."])

    # ---------------------------------------------------------- excess
    xs = res["excess"].copy()
    xs["cat"] = catof(xs)
    xr = xs[~xs.warehouse]
    xrows, tx = [], dict(st=0, ex=0, ns=0, np=0)
    for s in retail:
        g = xr[xr.st == s]; stv = _f(summ.stock_value.get(s)); exv = g.excess_value.sum()
        ns = g[g.q90 <= 0].excess_value.sum(); npx = g[g.cat != "Pharma"].excess_value.sum()
        xrows.append([s, L(stv), L(exv), f"{exv / stv * 100:.1f}%" if stv else "–", L(ns), L(npx)])
        for k_, v_ in (("st", stv), ("ex", exv), ("ns", ns), ("np", npx)):
            tx[k_] += v_
    xrows.append(["All stores", L(tx["st"]), L(tx["ex"]), f"{tx['ex'] / tx['st'] * 100:.1f}%", L(tx["ns"]), L(tx["np"])])
    whx = xs[xs.warehouse].excess_value.sum()
    sold = xr[xr.q90 > 0]
    C["excess"] = dict(store_rows=xrows, rows=sold.sort_values("excess_value", ascending=False),
                       k=dict(value=tx["ex"], nosale=tx["ns"], wh=whx, items=len(xr), months=float(sold.months_of_stock.median())),
                       found=[f"{L(tx['ex'])} ({tx['ex'] / tx['st'] * 100:.0f}% of store stock) is above 30 days of need; {L(tx['ns'])} of it did not sell at all in 90 days.",
                              f"Items that do sell carry a median {sold.months_of_stock.median():.1f} months of stock on the excess part: bought in bulk for offers or by habit.",
                              f"Non-pharma carries {L(tx['np'])} of the store excess.",
                              f"NMW warehouse holds {L(whx)} above 30 days of its issues to the stores."],
                       improve=["Order quantity = 30 days of need at most (rule book max days); offers only when the lot sells in 45 days.",
                                "Transfer excess to the branch that sells the item before buying it there.",
                                "Purchase manager approves any line above 60 days of stock (shown in the order screen).",
                                "Stop standing bulk orders on non-pharma; buy to the shelf space and the last month's sale."])

    # ---------------------------------------------------------- categories
    cb = D["cats"]["by_store"].copy()
    cb["grp"] = cb.cat.replace({"Surgical/devices": "Surgical & baby food", "Baby food": "Surgical & baby food"})
    g3 = cb.groupby(["st", "grp"])[["items", "stock_value", "sales90", "gp90", "nonmoving", "excess"]].sum().reset_index()
    order = ["Pharma", "Non-pharma", "Surgical & baby food"]

    def cover(stock, sales, gp):
        cos = sales - gp
        return stock / cos * 90 if cos > 0 else np.nan

    rows = []
    for s in retail:
        for gname in order:
            r = g3[(g3.st == s) & (g3.grp == gname)]
            if not len(r):
                continue
            r = r.iloc[0]
            rows.append([s if gname == "Pharma" else "", gname, num(r["items"]), L(r.stock_value), L(r.sales90),
                         f"{r.gp90 / r.sales90 * 100:.1f}%" if r.sales90 else "–",
                         f"{cover(r.stock_value, r.sales90, r.gp90):.0f}" if r.sales90 else "–", L(r.nonmoving), L(r.excess)])
    ctot = g3.groupby("grp")[["items", "stock_value", "sales90", "gp90", "nonmoving", "excess"]].sum()
    for gname in order:
        r = ctot.loc[gname]
        rows.append(["All stores" if gname == "Pharma" else "", gname + " ", num(r["items"]), L(r.stock_value), L(r.sales90),
                     f"{r.gp90 / r.sales90 * 100:.1f}%", f"{cover(r.stock_value, r.sales90, r.gp90):.0f}", L(r.nonmoving), L(r.excess)])
    npm = cb[cb.cat != "Pharma"][["stock_value", "sales90", "gp90", "nonmoving", "excess"]].sum()
    ph = cb[cb.cat == "Pharma"][["stock_value", "sales90", "gp90"]].sum()
    allv = cb[["stock_value", "sales90"]].sum()
    ck = dict(np_stock=npm.stock_value, np_stock_pct=npm.stock_value / allv.stock_value * 100, np_sales=npm.sales90,
              np_sales_pct=npm.sales90 / allv.sales90 * 100, np_gp=npm.gp90 / npm.sales90 * 100, ph_gp=ph.gp90 / ph.sales90 * 100,
              np_cover=cover(npm.stock_value, npm.sales90, npm.gp90), ph_cover=cover(ph.stock_value, ph.sales90, ph.gp90),
              np_idle=npm.nonmoving + npm.excess)
    npst = g3[g3.grp == "Non-pharma"].assign(cover_d=lambda d: [cover(a, b, c) for a, b, c in zip(d.stock_value, d.sales90, d.gp90)]).sort_values("cover_d", ascending=False)
    itn_all = D["cats"]["items"]
    itn_all = itn_all[(itn_all.cat != "Pharma") & itn_all.st.isin(retail) & (itn_all.value > 0)].copy()
    big_np = itn_all.groupby("key").agg(name=("name", "first"), stores=("st", lambda x: ", ".join(sorted(set(x)))), stock=("value", "sum"),
                                        cost90=("cost90", "sum"), sale=("amt90", "sum")).reset_index()
    big_np["cover"] = np.where(big_np.cost90 > 0, big_np.stock / big_np.cost90.replace(0, np.nan) * 90, np.nan)
    big_np = big_np.sort_values("stock", ascending=False)
    C["cat_big"] = [[short(r.name, 34), short(r.stores, 22), rs(r.stock), rs(r.sale), f"{r.cover:.0f}" if r.cover == r.cover else "no sale"]
                    for r in big_np.itertuples()]
    C["cat"] = dict(rows=rows, k=ck, found=[
        f"Non-pharma, surgical and baby food are {ck['np_stock_pct']:.0f}% of stock but {ck['np_sales_pct']:.0f}% of sales.",
        (f"Non-pharma carries {ck['np_cover']:.0f} days of stock against {ck['ph_cover']:.0f} for pharma"
         + (", more than pharma" if ck["np_cover"] > ck["ph_cover"] + 5 else ", about the same as pharma overall")
         + f"; but {npst.iloc[0].st} holds {npst.iloc[0].cover_d:.0f} days and {npst.iloc[-1].st} only {npst.iloc[-1].cover_d:.0f}: "
         "the stores do not follow one rule."),
        f"Non-pharma margin is {ck['np_gp']:.1f}% (pharma {ck['ph_gp']:.1f}%), but {L(ck['np_idle'])} of it is idle or excess.",
        "Surgical items and baby food sell steadily; their stock follows pharma more closely than general non-pharma."],
        improve=["Non-pharma target: 30 days of cover per store; anything above goes on the transfer / no-order list.",
                 "One buyer for non-pharma across the group (NMW), stores order from NMW only - no direct bulk buying.",
                 "Range review every quarter: drop items with no sale in 90 days, keep the best sellers always in stock.",
                 "Monthly non-pharma closing stock target per store, checked on the 1st (page §nporder)."])

    # ---------------------------------------------------------- non-pharma items
    top = D["cats"]["top"].copy(); idle = D["cats"]["idle"].copy()
    top = top[top.st.isin(retail)]; idle = idle[idle.st.isin(retail)]
    grp_sale = top.groupby("key").amt90.sum().sort_values(ascending=False)
    top50 = grp_sale.head(50).sum() / grp_sale.sum() * 100 if grp_sale.sum() else 0
    top_keys = set(grp_sale.head(100).index)
    nil_top = top[top.key.isin(top_keys) & (top.stock <= 0)]
    C["npitems"] = dict(top_rows=[[r.st, short(r.name, 24), rs(r.amt90), num(max(r.stock, 0))] for r in top.itertuples()],
                        idle_rows=[[r.st, short(r.name, 24), rs(r.value), d8(r.last_sold)] for r in idle.itertuples()],
                        k=dict(sold=int(top.pc.size), idle_items=len(idle), idle_value=idle.value.sum(), top50=top50, stores_nil=len(nil_top)),
                        found=[f"{len(idle):,} non-pharma items ({L(idle.value.sum())}) are in stock with no sale in 90 days.",
                               f"The top 50 non-pharma items make {top50:.0f}% of the non-pharma sale; the long tail sits on the shelf.",
                               f"{len(nil_top)} of the top 100 sellers are at zero in at least one store today.",
                               f"Biggest idle item: {short(idle.iloc[0]['name'], 34)} at {idle.iloc[0].st} ({rs(idle.iloc[0].value)})." if len(idle) else "No idle items."],
                        improve=["Keep the top 100 non-pharma items on an 'always in stock' list with a fixed minimum per store.",
                                 "Idle items: transfer to the store that sells them, else return / sell at a scheme before expiry.",
                                 "Do not list a new non-pharma item in all stores at once: one store first, roll out if it sells.",
                                 "Supplier schemes on non-pharma only when the full lot sells within 45 days."])

    # ---------------------------------------------------------- non-pharma ordering / closing stock
    pu = X["pur"].copy()
    pu = pu[pu.st.isin(retail) & (pu.d > asof - pd.Timedelta(days=90))]
    pu["v"] = (pu.qty + pu.free.clip(lower=0)) * pu.cost
    pu["cat"] = catof(pu)
    pun = pu[pu.cat != "Pharma"]
    items = D["cats"]["items"]
    itn = items[items.cat != "Pharma"]
    bns = itn[(itn.value > 0) & (itn.l_any >= asof - pd.Timedelta(days=90)) & (itn.l_any <= asof - pd.Timedelta(days=30))
              & (itn.last_sold.isna() | (itn.last_sold < itn.l_any))]
    srows, tt = [], dict(b=0, c=0, s=0, n=0)
    for s in retail:
        b = pun[pun.st == s].v.sum(); c_ = itn[itn.st == s].cost90.sum(); stv = itn[itn.st == s].value.sum(); nb = bns[bns.st == s].value.sum()
        srows.append([s, L(b), L(c_), f"{b / c_:.2f}x" if c_ else "–", L(stv), f"{stv / c_ * 90:.0f}" if c_ else "–", L(nb)])
        for k_, v_ in (("b", b), ("c", c_), ("s", stv), ("n", nb)):
            tt[k_] += v_
    srows.append(["All stores", L(tt["b"]), L(tt["c"]), f"{tt['b'] / tt['c']:.2f}x", L(tt["s"]), f"{tt['s'] / tt['c'] * 90:.0f}", L(tt["n"])])
    cl = close[(close.cat == "Non-pharma") & close.st.isin(retail)].copy()
    ms = sorted(cl.m.unique())[-12:]
    cl = cl[cl.m.isin(ms)]
    mlab = [pd.Timestamp(m).strftime("%b") for m in ms]
    mrows = []
    for s in retail:
        g = cl[cl.st == s].set_index("m").v
        mrows.append([s] + [f"{_f(g.get(m)) / 1e5:.2f}" for m in ms])
    tot_m = cl.groupby("m").v.sum()
    mrows.append(["All"] + [f"{_f(tot_m.get(m)) / 1e5:.2f}" for m in ms])
    v0, v1 = _f(tot_m.get(ms[0])), _f(tot_m.get(ms[-1]))
    ratio = tt["b"] / tt["c"] if tt["c"] else 0
    hi = sorted(srows[:-1], key=lambda r: -float(r[3].rstrip("x")) if r[3] != "–" else 0)[0]
    C["nporder"] = dict(store_rows=srows, months=mlab, month_rows=mrows,
                        bns_rows=[[r.st, short(r.name, 50), d8(r.l_any), rs(r.value), d8(r.last_sold)] for r in bns.sort_values("value", ascending=False).itertuples()],
                        k=dict(bought=tt["b"], sold_cost=tt["c"], ratio=ratio, close_chg=(v1 / v0 - 1) * 100 if v0 else 0, m0=mlab[0], m1=mlab[-1], bns=tt["n"]),
                        found=[f"In 90 days the stores received {L(tt['b'])} of non-pharma for {L(tt['c'])} sold at cost: {ratio:.2f}x "
                               f"({'stock building up' if ratio > 1.05 else 'in balance'}). {hi[0]} is highest at {hi[3]}.",
                               f"Month-end non-pharma stock went from {v0 / 1e5:.2f} L ({mlab[0]}) to {v1 / 1e5:.2f} L ({mlab[-1]}), {(v1 / v0 - 1) * 100:+.0f}%." if v0 else "No month-end data.",
                               f"{L(tt['n'])} of non-pharma received 30-90 days ago has not sold even once since it came in.",
                               f"The stores hold {tt['s'] / tt['c'] * 90:.0f} days of non-pharma stock at the current sale."],
                        improve=["Non-pharma order = last 30 days' sale minus stock (no fixed quantities); NMW fills store orders weekly.",
                                 "Closing stock target per store per month (e.g. 30 days of cover); over target = no new non-pharma orders that month.",
                                 "Every new non-pharma item gets a 60-day review: no sale = return or transfer.",
                                 "Purchase report every Monday: non-pharma bought vs sold per store, ratio above 1.1 needs the PM's reason."])

    # ---------------------------------------------------------- unmet requirement
    ctx2 = dict(D["ctx"], own=re.compile(r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)", re.I), sister=None)
    um = engine.unmet_needs(ctx2, D["rb"])
    bulk = um["bulk"]
    bulk_short = bulk[bulk.active & (bulk.short > 0)]
    ur = um["rows"].sort_values("risk_month", ascending=False)
    nsc = len(ur[["st", "ck"]].drop_duplicates())          # customer at a store (one person at two stores counts twice)
    us = um["stores"].set_index("st").reindex(retail).fillna(0)
    srows = [[s, num(r.regulars), num(r.short_customers), num(r.short_items), rs(r.risk_month), num(r.lapsed), rs(r.lost_month)] for s, r in us.iterrows()]
    srows.append(["All stores", num(us.regulars.sum()), num(nsc), num(ur[["st", "pc"]].drop_duplicates().shape[0]), rs(us.risk_month.sum()),
                  num(us.lapsed.sum()), rs(us.lost_month.sum())])
    due7 = int((ur.due_in <= 7).sum())
    big = ur.iloc[0] if len(ur) else None
    C["unmet"] = dict(store_rows=srows, rows=ur, k=dict(regulars=int(us.customer_items.sum()), short_customers=int(nsc),
                                                        short_items=int(ur[["st", "pc"]].drop_duplicates().shape[0]), risk=float(ur.risk_month.sum()), due7=due7),
                      found=[f"{int(us.customer_items.sum()):,} active regular customer-item pairs; for {len(ur)} of them the store holds less than one usual purchase.",
                             f"{nsc} customers would leave with part of their need, worth about {rs(ur.risk_month.sum())} of sale a month.",
                             f"{due7} of these customers are due within 7 days (or already overdue).",
                             (f"Example: {short(big.cname, 20)} buys {num(big.usual)} of {short(big['name'], 26)} every {num(big.gap)} days at {big.st}; "
                              f"stock today {num(max(big.stock, 0))}." if big is not None else "") +
                             f" Bulk buyers (100+ per bill, {bulk_short.ck.nunique()} short today) are listed apart in the Excel."],
                      improve=["Order rule: minimum stock of an item = the biggest regular customer's usual quantity (rule book 'max bill').",
                               "Daily 'due customers' list per store: regulars due in the next 3 days whose item is short.",
                               "Big regular needs (e.g. 60 a month): order for the customer in advance or keep a reserved quantity.",
                               "Capture the mobile number of every regular so the store can call when the stock arrives (page §followup)."])

    # ---------------------------------------------------------- lapsed
    lp = um["lapsed"]
    it = um["items"]
    C["lapsed"] = dict(rows=lp, k=dict(rows=len(lp), customers=int(lp.ck.nunique()), lost=float(lp.lost_month.sum()),
                                       items=int(lp[["st", "pc"]].drop_duplicates().shape[0]), cant_one=int(it.cant_serve_one.sum())),
                       found=[f"{lp.ck.nunique()} regular customers stopped buying {len(lp)} items that are at zero in their store today.",
                              f"Their usual purchase was worth {rs(lp.lost_month.sum())} a month at selling price.",
                              f"{int(it.cant_serve_one.sum())} store-items cannot cover even one regular customer's usual quantity right now.",
                              "A customer who finds the shelf empty twice usually moves to another shop for good."],
                       improve=["Call these customers (when the mobile number is known) once the item is back in stock.",
                                "Items with regular customers never go below the biggest regular's usual quantity.",
                                "Store manager reviews this list every Monday; the PM confirms the item is ordered.",
                                "Record 'customer asked, not available' at the counter (enquiry list) so the order sees the demand."])

    # ---------------------------------------------------------- offers
    o = M.get("offers") or D["offers"]
    os_ = pd.DataFrame(o["by_store"])
    os_ = os_[os_.store_code.isin(retail + wh)]
    srows = [[r.store_code, num(r.lines), num(r.with_offer), num(r.missed), num(r.smaller), rs(r.missed_loss), rs(r.smaller_loss), rs(r.loss)]
             for r in os_.itertuples()]
    srows.append(["All", num(os_.lines.sum()), num(os_.with_offer.sum()), num(os_.missed.sum()), num(os_.smaller.sum()), rs(os_.missed_loss.sum()),
                  rs(os_.smaller_loss.sum()), rs(os_.loss.sum())])
    ol = pd.DataFrame(o["lines"])
    ol["o_src"] = np.where(ol.o_source == "Offer file", "Saradha list", np.where(ol.o_source == "Supplier list", "Supplier list", ol.o_store.fillna("") + " purchase"))
    bysrc = {r["source"]: r for r in o["by_source"]}
    sar = _f(bysrc.get("Offer file", {}).get("loss"))
    sm = o["summary"]
    bysup = pd.DataFrame(o["by_supplier"])
    C["offers"] = dict(store_rows=srows, rows=ol.sort_values("loss", ascending=False), lines=ol,
                       k=dict(loss=sm["loss"], missed=sm["missed_loss"], smaller=sm["smaller_loss"], saradha=sar, share=sm["offer_share"]),
                       found=[f"{num(sm['missed'])} purchase lines in 90 days were bought without an offer that was available; {num(sm['smaller'])} took a smaller one.",
                              f"Loss {rs(sm['loss'])} in 90 days (about {rs(sm['loss'] / 3)} a month); offers were taken on only {sm['offer_share']:.0f}% of lines where one was known.",
                              f"Saradha's offer list (18-12) had a better offer on {num(bysrc.get('Offer file', {}).get('lines', 0))} lines: {rs(sar)}.",
                              f"Biggest supplier: {short(bysup.iloc[0].supplier_name, 30)} ({rs(bysup.iloc[0].loss)})." if len(bysup) else ""],
                       improve=["Load each supplier's offer list (Saradha txt, portals) into the Supplier Offer List every week.",
                                "Order screen shows the best known offer next to the qty; PM picks the offer when the lot sells in 45 days.",
                                "If one store gets an offer, NMW buys the lot for all stores and transfers (central purchase).",
                                "Monthly offer-loss report per PM (this page) - target: under 0.1% of purchases."])

    # ---------------------------------------------------------- store vs store
    sv = pd.DataFrame(o["store_vs_store"])
    other = ol[ol.other_store.astype(bool)]
    pairs = other.groupby(["o_store", "store_code"]).agg(items=("product_name", "nunique"), loss=("loss", "sum")).reset_index().sort_values("loss", ascending=False)
    prow = [[r.o_store, r.store_code, num(r["items"]), rs(r.loss)] for _, r in pairs.head(8).iterrows()]
    prow.append(["All pairs", "", num(other.product_name.nunique()), rs(other.loss.sum())])
    ts = other.groupby("store_code").loss.sum().sort_values(ascending=False)
    tsu = other.groupby("supplier_name").loss.sum().sort_values(ascending=False)
    C["svs"] = dict(rows=sv, pair_rows=prow, k=dict(loss=sm["store_vs_store_loss"], items=len(sv), lines=len(other),
                                                    top_store=ts.index[0] if len(ts) else "–", top_sup=short(tsu.index[0], 16) if len(tsu) else "–"),
                    found=[f"{len(sv)} items: one store bought with free goods while others bought the same item without in the same 90 days.",
                           f"That cost {rs(sm['store_vs_store_loss'])}: the offer was inside the group but not shared.",
                           f"{ts.index[0]} missed most ({rs(ts.iloc[0])}); the stores buy the same items from different suppliers on different days." if len(ts) else "",
                           f"Top supplier: {short(tsu.index[0], 30)} ({rs(tsu.iloc[0])})." if len(tsu) else ""],
                    improve=["When a store gets an offer, it goes on the group offer list the same day (Offer List module).",
                             "Same supplier, same offer for every store: the PM negotiates for the group, not per store.",
                             "Lots that one store cannot sell in 45 days: NMW buys the lot and transfers to the stores.",
                             "Weekly check of this page; repeat misses on the same supplier go to the purchase head."])

    # ---------------------------------------------------------- discount gap (stores only; lines not already in the offer loss)
    dl = engine.discount_gap(res["rate"])["lines"]
    keys = set(zip(ol.store_code, ol.grn_no.astype(str), ol.product_name.map(engine.name_key)))
    dl = dl[dl.st.isin(retail) & np.array([(a, str(b), engine.name_key(c)) not in keys for a, b, c in zip(dl.st, dl.grn, dl.name)], dtype=bool)].copy()
    dg = engine.discount_gap(dl)
    di, dsup, dby = dg["items"], dg["suppliers"], dg["stores"].set_index("st").reindex(retail).fillna(0)
    KN = list(engine.DISCOUNT_KINDS.values())
    kt = dl.groupby("why").extra.sum().reindex(KN).fillna(0)
    dsrows = [[s_, rs(r[KN[1]]), rs(r[KN[2]]), rs(r[KN[0]]), num(r["items"]), rs(r.loss)] for s_, r in dby.iterrows()]
    dsrows.append(["All stores", rs(kt.iloc[1]), rs(kt.iloc[2]), rs(kt.iloc[0]), num(dl.key.nunique()), rs(dl.extra.sum())])
    prow = [[short(r.sname, 26), short(r.b_sname, 26), r.stores.replace(", ", " "), f"{r.disc:.1f}%", f"{r.b_disc:.1f}%", num(r["items"]), rs(r.loss)]
            for _, r in dsup.head(60).iterrows()]
    prow.append(["All supplier pairs", "", "", "", "", num(dl[~dl.why.str.startswith("Same")].key.nunique()), rs(dsup.loss.sum())])
    gap = ((dl.b_disc - dl.disc) * dl.extra).sum() / dl.extra.sum() if dl.extra.sum() else 0
    worst = dl.groupby("st").extra.sum().sort_values(ascending=False)
    samples = {s_: dl[dl.st == s_].sort_values("extra", ascending=False) for s_ in retail}
    d0 = dsup.iloc[0] if len(dsup) else None
    C["disc"] = dict(rows=di, store_rows=dsrows, sup_rows=prow, lines=dl, samples=samples, sup=dsup, kinds=kt,
                     k=dict(loss=dl.extra.sum(), items=dl.key.nunique(), gap=gap, worst=f"{worst.index[0]} {rs(worst.iloc[0])}",
                            same_sup=kt.iloc[0], other_sup=kt.iloc[1] + kt.iloc[2]),
                     found=[f"{dl.key.nunique():,} items were bought at a lower discount than the group got the same month: {rs(dl.extra.sum())} in 90 days.",
                            (f"Another supplier gave more on the same item: {rs(kt.iloc[1] + kt.iloc[2])} ({rs(kt.iloc[1])} at the same store, "
                             f"{rs(kt.iloc[2])} at another store). Biggest pair: bought from {short(d0.sname, 24)} while {short(d0.b_sname, 26)} "
                             f"gave {d0.b_disc - d0.disc:.1f} points more.") if d0 is not None else "",
                            f"The same supplier gave another bill a better rate: {rs(kt.iloc[0])} (company price changes are not part of it).",
                            f"The gap averages {gap:.1f} discount points; {worst.index[0]} paid most above the best rate ({rs(worst.iloc[0])})."],
                     improve=["Order screen shows the group's best net rate and supplier this month next to each line; the PM picks it.",
                              "Auto-assign the supplier with the best net rate in the last 30 days (Procurement 'best rate').",
                              "One rate card per supplier for all stores: the same supplier never gives one store less.",
                              "Monthly review of the supplier pairs on this page; repeat pairs go to the purchase head."])

    # ---------------------------------------------------------- NMW warehouse stock above 30 days
    xw = xs[xs.warehouse].copy()
    wstock = _f(summ.stock_value.get(wh[0])) if wh else 0
    bands = [("1-2 months", (xw.q90 > 0) & (xw.months_of_stock <= 2)),
             ("2-3 months", (xw.q90 > 0) & (xw.months_of_stock > 2) & (xw.months_of_stock <= 3)),
             ("3-6 months", (xw.q90 > 0) & (xw.months_of_stock > 3) & (xw.months_of_stock <= 6)),
             ("Over 6 months", (xw.q90 > 0) & (xw.months_of_stock > 6)), ("No issue in 90 days", xw.q90 <= 0)]
    brows, bt = [], dict(items=0, stock=0, ex=0)
    wtot = max(xw.excess_value.sum(), 1)
    for lab, m in bands:
        g_ = xw[m]
        sv_ = g_.value.sum()
        brows.append([lab, num(len(g_)), L(sv_), L(g_.excess_value.sum()), f"{g_.excess_value.sum() / wtot * 100:.0f}%"])
        bt["items"] += len(g_); bt["stock"] += sv_; bt["ex"] += g_.excess_value.sum()
    brows.append(["All", num(bt["items"]), L(bt["stock"]), L(bt["ex"]), "100%"])
    xw["cat"] = catof(xw)
    w_np = xw[xw.cat != "Pharma"].excess_value.sum()
    w_dead = xw[xw.q90 <= 0].excess_value.sum()
    w3 = xw[(xw.q90 > 0) & (xw.months_of_stock > 3)].excess_value.sum()
    C["nmw"] = dict(band_rows=brows, rows=xw.sort_values("excess_value", ascending=False),
                    k=dict(stock=wstock, ex=xw.excess_value.sum(), items=len(xw), dead=w_dead, over3=w3),
                    found=[f"Yes: NMW holds {L(xw.excess_value.sum())} more than 30 days of its issues to the stores, on {len(xw):,} items "
                           f"(NMW stock {L(wstock)}).",
                           f"{L(w_dead)} of it is on items NMW did not issue at all in 90 days; {L(w3)} more covers over 3 months.",
                           f"{L(w_np)} of the NMW excess is non-pharma, surgical or baby food.",
                           "Part of it is offer lots bought on purpose; the part above 3 months is where the cash is stuck."],
                    improve=["NMW buys for 30 days of store issues (60 days on offer lots that sell in the stores).",
                             "Store orders show NMW stock first: NMW excess goes to the stores that sell it before they buy outside.",
                             "Items with no issue in 90 days: return to the supplier or exchange; stop re-buying.",
                             "Monthly NMW cover review: value above 2 months goes to the MD with a reason (offer, season, short supply)."])

    # ---------------------------------------------------------- generic rate check (about 250 items, NMW rate shown)
    gr = engine.generic_rates(res["rate"], p, retail, wh)
    gi, gs = gr["items"], gr["stores"].set_index("st").reindex(retail).fillna(0)
    grows = [[s_, num(r["items"]), num(r.lines), L(r.value), f"{r.at_low / r.lines * 100:.0f}%" if r.lines else "–", rs(r.loss), rs(r.wh_save)]
             for s_, r in gs.iterrows()]
    grows.append(["All stores", num(len(gi)), num(gs.lines.sum()), L(gs.value.sum()), f"{gs.at_low.sum() / max(gs.lines.sum(), 1) * 100:.0f}%",
                  rs(gs.loss.sum()), rs(gs.wh_save.sum())])
    gw = gi[gi.wh_cost.notna()]
    gcheap = gw[gw.wh_cost < gw.low_cost - 0.01]
    gtop = gs.loss.sort_values(ascending=False)
    nsup = gr["lines"].groupby(["key", "mrpk"]).sname.nunique()
    C["generic"] = dict(rows=gi, store_rows=grows, k=dict(items=len(gi), value=gs.value.sum(), loss=gs.loss.sum(), wh_items=len(gw),
                                                          wh_cheaper=len(gcheap), wh_save=gs.wh_save.sum()),
                        found=[f"{len(gi)} generic items (net rate 40% of MRP or less, bought by 2+ stores / NMW) worth {L(gs.value.sum())} were bought by the stores in 90 days.",
                               f"The stores paid {rs(gs.loss.sum())} above the lowest store rate on the same item; {gtop.index[0]} paid most ({rs(gtop.iloc[0])}).",
                               f"NMW bought {len(gw)} of them, and on {len(gcheap)} its rate was below every store's: buying those through NMW "
                               f"would save {rs(gs.wh_save.sum())} more (a gain on top, not a loss).",
                               f"One generic item comes from {nsup.median():.0f} suppliers (median, up to {nsup.max()}) at different rates: no fixed generic supplier."],
                        improve=["Fix one generic supplier per item (lowest net rate, reliable supply) for all stores; review monthly.",
                                 "Generic items NMW gets cheaper: stores order them from NMW, not outside.",
                                 "Rate card of the top 250 generics in the order screen; a store paying above it needs the PM's OK.",
                                 "Quarterly generic rate round between the generic suppliers using this list."])

    # ---------------------------------------------------------- customer-specific / new items (watch list)
    ctx2 = dict(D["ctx"], own=re.compile(r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)", re.I), sister=None)
    cr = engine.customer_items(ctx2, M["cb"], M["tot"], M.get("first"))["rows"] if "cb" in M else pd.DataFrame(columns=["st", "status", "value", "new", "pc"])
    SK = ["Customer stopped", "Watch: stock above 3 purchases", "In use"]
    crows = []
    for s_ in retail:
        g_ = cr[cr.st == s_]
        v_ = g_.groupby("status").value.sum().reindex(SK).fillna(0)
        n_ = g_.groupby("status").size().reindex(SK).fillna(0)
        crows.append([s_, num(n_.iloc[0]), L(v_.iloc[0]), num(n_.iloc[1]), L(v_.iloc[1]), num(n_.iloc[2]), L(v_.iloc[2]), num(int(g_.new.sum()))])
    vt = cr.groupby("status").value.sum().reindex(SK).fillna(0); nt = cr.groupby("status").size().reindex(SK).fillna(0)
    crows.append(["All stores", num(nt.iloc[0]), L(vt.iloc[0]), num(nt.iloc[1]), L(vt.iloc[1]), num(nt.iloc[2]), L(vt.iloc[2]), num(int(cr.new.sum()))])
    stop = cr[cr.status == SK[0]]
    C["custitems"] = dict(store_rows=crows, rows=cr.sort_values(["status", "value"], ascending=[True, False]),
                          watch=cr[cr.status != "In use"].sort_values("value", ascending=False),
                          k=dict(items=len(cr), value=cr.value.sum(), stopped=len(stop), stopped_v=stop.value.sum(), new=int(cr.new.sum()),
                                 watch=int(nt.iloc[1]), inuse_v=vt.iloc[2]),
                          found=[f"{len(cr):,} items in stock ({L(cr.value.sum())}) are kept for one customer: 60%+ of their sale in 12 months went to one "
                                 "person, brought in for them or bought by them again and again.",
                                 f"{len(stop):,} of them ({L(stop.value.sum())}) belong to customers who stopped coming: that stock is turning non-moving.",
                                 f"{int(cr.new.sum()):,} are new items first bought in the last 12 months, often a doctor's new prescription for one patient.",
                                 "No one follows these up today: the customer is not called, and the normal order keeps re-buying the item."],
                          improve=["Mark customer items in the product list (customer name + mobile) when the store brings one in.",
                                   "Buy only the customer's next need (one strip / one pack), not a full box, unless they pay an advance.",
                                   "Monthly call to customers of 'Customer stopped' items; if they have moved on, transfer or return the stock.",
                                   "Customer enquiries are now cross-checked across all stores before ordering, so one need is ordered once."])

    # ---------------------------------------------------------- follow-up
    cu = X["cust"]; cu = cu[cu.st.isin(retail)]
    srows = [[r.st, num(r.bills), num(r.with_code), f"{r.with_code / r.bills * 100:.0f}%", num(r.codes), num(r.names)] for r in cu.itertuples()]
    srows.append(["All stores", num(cu.bills.sum()), num(cu.with_code.sum()), f"{cu.with_code.sum() / cu.bills.sum() * 100:.0f}%", num(cu.codes.sum()), num(cu.names.sum())])
    due = um["rows"].copy()
    due = due[due.due_in.between(-7, 7)]
    C["due_rows"] = due.sort_values(["due_in", "risk_month"], ascending=[True, False])
    C["follow"] = dict(store_rows=srows, k=dict(bills=int(cu.bills.sum()), code_pct=cu.with_code.sum() / cu.bills.sum() * 100,
                                                name_pct=cu.with_name.sum() / cu.bills.sum() * 100, regulars=int(D["rb"].ck.nunique())),
                       found=[f"Only {cu.with_code.sum() / cu.bills.sum() * 100:.0f}% of bills carry a customer code; most carry a typed name only.",
                              "Names are typed freely (e.g. 'PRIYA'), so the same person can look like several, and different people like one.",
                              "No mobile number reaches the head office today, so the stores cannot call a customer when stock arrives.",
                              f"Even so, {D['rb'].ck.nunique():,} regular customers were found from codes and name + doctor."],
                       improve=["Know every regular customer: what they take, how much and how often (this report's lists).",
                                "Call or WhatsApp 2 days before a regular is due when the item is short, and when it arrives.",
                                "Count lost customers and win them back; measure repeat customers per store each month.",
                                "Use the due list to order for the customer in advance (customer advance orders)."],
                       plan=["Billing: mobile number made mandatory for every credit / regular customer; quick customer code on the counter.",
                             "Sync the customer master (code, name, mobile) to the head office with the bills (read only, like the other tables).",
                             "Nexora 'Customer follow-up' screen per store: regulars due in 3 days, item short / back in stock, lost customers. "
                             "Customer Enquiry now shows the same mobile's enquiries / orders at the other stores before saving (built 20-12).",
                             "WhatsApp message from the store number: 'your medicine is ready' / 'due this week' (customer opts in).",
                             "Weekly report: customers called, came back, sale recovered; target 80% of regulars with a mobile number in 3 months.",
                             "Doctor-wise view: regular patients of each doctor, so new prescriptions get stocked before the patient comes."])

    # ---------------------------------------------------------- summary + plan
    nps = res["nil_period"]["summary"].set_index("st")
    ost = os_.set_index("store_code").loss
    dst = dl.groupby("st").extra.sum()
    st_rows = []
    for s in retail + wh:
        r = summ.loc[s]
        is_wh = s in wh
        st_rows.append(dict(st=s, stock=r.stock_value, idle=r.nonmoving + r.dead, excess=xs[xs.st == s].excess_value.sum(),
                            exp_risk=r.expired + r.exp4, nil_today=np.nan if is_wh else int((n.st == s).sum()),
                            store_days=np.nan if is_wh else _f(nps.store_days.get(s)), refill=np.nan if is_wh else _f(nps.refill.get(s)),
                            short_customers=np.nan if is_wh else _f(us.short_customers.get(s)), offer_loss=_f(ost.get(s)), disc_loss=_f(dst.get(s))))
    stt = pd.DataFrame(st_rows)
    rt = stt[stt.st.isin(retail)]
    loss90 = sm["loss"] + dl.extra.sum()
    C["store_table"] = stt
    C["summary"] = dict(stock=rt.stock.sum(), idle=rt.idle.sum(), idle_pct=rt.idle.sum() / rt.stock.sum() * 100, excess=rt.excess.sum(),
                        expiry_risk=rt.exp_risk.sum(), loss90=loss90, short_customers=int(nsc), refill=w_ref)
    issues = [(rt.idle.sum(), f"<b>{L(rt.idle.sum())}</b> non-moving and dead stock in the stores; {L(tot['mov'])} of it sells at another branch (§nonmoving)."),
              (rt.excess.sum(), f"<b>{L(rt.excess.sum())}</b> excess above 30 days of need; {L(tx['ns'])} did not sell in 90 days (§excess)."),
              (t_["er12"] + t_["e"] + t_["e4"], f"<b>{L(t_['er12'])}</b> written off as expiry in 12 months, plus {L(t_['e'] + t_['e4'])} expired or expiring within 4 months (§expiry)."),
              (ck["np_idle"], f"<b>{L(ck['np_idle'])}</b> non-pharma idle or excess; non-pharma holds {ck['np_cover']:.0f} days of stock vs {ck['ph_cover']:.0f} for pharma (§category)."),
              (loss90 * 4, f"<b>{rs(loss90)}</b> purchase loss in 90 days: offers missed {rs(sm['loss'])}, lower discount than another supplier / store gave {rs(dl.extra.sum())} (§offers)."),
              (xw.excess_value.sum(), f"<b>{L(xw.excess_value.sum())}</b> NMW stock above 30 days of its issues; {L(w_dead)} on items not issued in 90 days (§nmw)."),
              (stop.value.sum(), f"<b>{L(stop.value.sum())}</b> kept for one customer who stopped coming: new / special items turning non-moving (§custitems)."),
              (ps.lost.sum() * 4, f"<b>{rs(ps.lost.sum())}</b> sale lost in 90 days while selling items were at zero; refill takes {w_ref:.1f} days (§refill)."),
              (ur.risk_month.sum() * 12, f"<b>{nsc}</b> regular customers cannot be served in full today ({rs(ur.risk_month.sum())} a month); {lp.ck.nunique()} already lost (§unmet).")]
    C["top_issues"] = [t for _, t in sorted(issues, key=lambda x: -x[0])][:8]
    C["plan"] = [
        ["Nil stock", f"{nk['items']} selling items at zero; {nk['move']} can move from a branch", "Nil list 10 am / 4 pm, transfer first, second supplier after 2 days", "Store mgr + PM", "Regular sellers at zero: under 20 per store"],
        ["Refill period", f"{w_ref:.1f} days to refill; {int(ps.store_days.sum()):,} store-days at zero", "Minimum = 'keep at least'; order at minimum, not at zero", "PM", "Refill under 2 days"],
        ["Non-moving", f"{L(tot['nm'] + tot['dead'])} idle ({(tot['nm'] + tot['dead']) / tot['stock'] * 100:.0f}% of stock)", "Monday transfers to the selling branch; block re-order until moved", "Store mgr", "Halve in 3 months"],
        ["Expiry", f"{L(t_['er12'])} ER in 12 months; {L(t_['e4'])} expires in 4 months", "4-month expiry list: move or return; refuse < 6 months at GRN", "Store mgr + NMW", "ER under 0.5% of sale"],
        ["Excess", f"{L(tx['ex'])} above 30 days of need", "Order max 30 days; offers only if the lot sells in 45 days; PM approves > 60 days", "PM", "Excess under 10% of stock"],
        ["Non-pharma stock", f"{ck['np_cover']:.0f} days of cover; {L(ck['np_idle'])} idle/excess", "30-day cover target per store; range review each quarter", "NMW buyer", "30 days of cover"],
        ["Non-pharma orders", f"bought {ratio:.2f}x what was sold in 90 days", "Order = last 30 days' sale minus stock; NMW only, weekly", "NMW buyer", "Bought/sold 0.9-1.1"],
        ["Closing stock", f"non-pharma month-end {(v1 / v0 - 1) * 100:+.0f}% in 12 months" if v0 else "-", "Monthly closing-stock target per store and category, checked on the 1st", "Accounts + MD", "No month above target"],
        ["Regular customers", f"{nsc} customers short; {rs(ur.risk_month.sum())} a month at risk", "Minimum = biggest regular's usual qty; daily due list", "Store mgr", "No regular short"],
        ["Lost customers", f"{lp.ck.nunique()} regulars lost while item at zero", "Call back when stock arrives; enquiry list at the counter", "Store mgr", "Win back half"],
        ["Offers", f"{rs(sm['loss'])} missed in 90 days (Saradha {rs(sar)})", "Weekly offer lists in the Offer List; offer shown in the order screen", "PM", "Under 0.1% of purchases"],
        ["Store vs store", f"{rs(sm['store_vs_store_loss'])} offer inside the group not shared", "Group offer list same day; NMW buys the lot for all", "PM + NMW", "Zero repeat misses"],
        ["Discount gap", f"{rs(dl.extra.sum())} above the best rate; other supplier gave more {rs(kt.iloc[1] + kt.iloc[2])}", "Best net rate + supplier on the order screen; auto-assign; one rate card", "PM", "Under ₹10,000 a quarter"],
        ["Generic rates", f"{len(gi)} generics; {rs(gs.loss.sum())} above the lowest store rate", "One generic supplier per item; NMW-cheaper items via NMW", "PM + NMW", "All stores at the lowest rate"],
        ["NMW stock", f"{L(xw.excess_value.sum())} above 30 days of issues", "Buy 30 days (60 on offers); push excess to stores; return no-issue items", "NMW buyer", "Under 2 months of cover"],
        ["Customer items", f"{L(stop.value.sum())} kept for customers who stopped", "Mark customer items; buy the next need only; monthly call", "Store mgr", "Halve in 3 months"],
        ["Customer follow-up", f"{cu.with_code.sum() / cu.bills.sum() * 100:.0f}% of bills have a customer code, no mobile", "Mobile for every regular; enquiry cross-check; follow-up screen", "IT + stores", "80% of regulars with mobile"],
    ]
    gp = float(summ.loc[retail].gp90.sum() / summ.loc[retail].sales90.sum())
    C["recover"] = [(rs(loss90 * 4), "purchase loss stopped per year (offers + discount)", "p"),
                    (L((tot["nm"] + tot["dead"]) / 2), "cash freed by halving non-moving + dead stock", "g"),
                    (L(max(tx["ex"] - 0.10 * tx["st"], 0)), "cash freed by bringing excess to 10% of stock", "g"),
                    (rs(ps.lost.sum() * 4 * gp), f"margin won back per year from fewer nil days (at {gp * 100:.0f}% margin)", "c"),
                    (L(max(t_["er12"] - 0.005 * t_["sale"], 0)), "expiry write-off saved per year at 0.5% of sale", "r")]
    C["do_first"] = [
        f"Move the {nk['move']} nil items that sit unsold at another branch, and the {L(save)} of expiring stock that sells elsewhere.",
        f"Load this week's offer lists (Saradha + portals) and stop buying the top missed-offer items without the offer.",
        f"Put the {nsc} short regular customers' items on today's order (biggest usual quantity as the minimum).",
        "Freeze non-pharma orders at stores above 45 days of non-pharma cover until the closing stock comes down."]
    C["controls"] = [
        ["Daily 10 am, 4 pm", "Nil list per store (regular sellers first) with branch / NMW stock and supplier stock lists; transfers before purchase.", "Store manager"],
        ["Daily", "Regular customers due in 3 days whose item is short; order or reserve. Customer enquiries not available go into the order.", "Store manager"],
        ["Daily (order time)", "Best known offer and the group's best net rate shown against each order line; above 60 days of stock needs PM approval.", "Purchase manager"],
        ["Monday", "Non-moving transfer list, excess list, 4-month expiry list; offer loss and discount gap of last week.", "Store mgr + PM"],
        ["Monday", "Non-pharma bought vs sold per store (target 0.9-1.1) and days of cover (target 30); NMW cover above 2 months.", "NMW buyer"],
        ["Monday", "Customer items whose customer stopped: call, transfer or return; generic rate card and supplier pairs check.", "Store mgr + PM"],
        ["1st of the month", "Closing stock per store and category against target; expiry returns of the month; regular customers lost / won back.", "MD + accounts"],
    ]
    return C
