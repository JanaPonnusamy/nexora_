"""Idle stock classes (owner 21-12): stock with no sale for 91+ days (incl. dead and never sold; items received in the last 90 days are not idle)
split at batch level into
  Dead / expiry      - expired, or expiring within 4 months (120 days): it will not sell in time;
  Seasonal / occas.  - the rest of an item that sells now and then: seasonal = a non-pharma item sold in the same 3 months a year ago, at most 1 month with a sale
                       in the 9 months since, and the stock is within that season's sale; occasional = sold in 2-4 different months of the last 12
                       (not a regular seller) and the stock is within those 12 months' sale (air bed, water bed). A regular seller (5+ months) that
                       stopped is non-moving: its customer stopped (so is a medicine sold only last season).
  Non-moving         - the rest.
Expired / under-120-day stock of items that still sell is kept apart (exp_sell), it is not idle.

classify(ageing, ms, asof, dead=None) -> ageing rows with v_nm, v_dx, v_so, v_exp_sell, idle (bool), cls (biggest class of the item), season / occasional flags
dead = optional value per (st, pc) from expiry_report.py's batches: expired + the part expiring within 120 days that will not sell in time at the
last 3 months' sale (earlier batches first). With it, dead / expiry of an item that still sells = that value (v_exp_sell); without it, the
ageing's expired + under-4-months value is used.
ms = monthly sale per store x item (st, pc, m, sq in units), at least the 12 full months before asof."""
import numpy as np, pandas as pd

CORE = ("Non-moving (91-180 days)", "Dead (over 180 days)", "No sale on record")
NM, DX, SO = "Non-moving", "Dead / expiry", "Seasonal / occasional"


def _key(st, pc):
    return pd.MultiIndex.from_arrays([pd.Index(st).astype(str).str.strip(), pd.Index(pc).astype(str).str.strip()])


def classify(ageing, ms, asof, dead=None):
    asof = pd.Timestamp(asof)
    a = ageing.copy()
    m0 = asof.to_period("M").to_timestamp()                                   # running month
    ms = ms.assign(m=pd.to_datetime(ms.m).values.astype("datetime64[M]"), sq=pd.to_numeric(ms.sq, errors="coerce").fillna(0))
    ms = ms[ms.sq > 0]
    last12 = ms[(ms.m >= m0 - pd.DateOffset(months=12)) & (ms.m < m0)]
    season = ms[(ms.m >= m0 - pd.DateOffset(months=12)) & (ms.m < m0 - pd.DateOffset(months=9))]   # the coming 3 months, a year ago
    g12 = last12.groupby(["st", "pc"]).agg(months12=("m", "nunique"), q12=("sq", "sum"))
    off = ms[(ms.m >= m0 - pd.DateOffset(months=9)) & (ms.m < m0)]
    gs = season.groupby(["st", "pc"]).agg(q_season=("sq", "sum"))
    go = off.groupby(["st", "pc"]).agg(months_off=("m", "nunique"))
    a = a.join(g12, on=["st", "pc"]).join(gs, on=["st", "pc"]).join(go, on=["st", "pc"])
    a[["months12", "q12", "q_season", "months_off"]] = a[["months12", "q12", "q_season", "months_off"]].fillna(0)
    a["idle"] = a.band.isin(CORE)
    a["seasonal"] = a.idle & (pd.to_numeric(a.ptype, errors="coerce") == 0) & (a.q_season > 0) & (a.months_off <= 1) & (a.stock <= a.q_season)
    a["occasional"] = a.idle & ~a.seasonal & a.months12.between(2, 4) & (a.stock <= a.q12)
    if dead is not None:
        dd = pd.Series(dead.values, index=_key(dead.index.get_level_values(0), dead.index.get_level_values(1))).groupby(level=[0, 1]).sum()
        dx = pd.Series(dd.reindex(_key(a.st, a.pc)).fillna(0).values, index=a.index).clip(upper=a.value)
    else:
        dx = (a.exp_val + a.exp4_val).clip(upper=a.value)
    a["v_dx"] = np.where(a.idle, dx, 0.0)
    rest = np.where(a.idle, a.value - dx, 0.0)
    so = a.seasonal | a.occasional
    a["v_so"] = np.where(so, rest, 0.0)
    a["v_nm"] = np.where(a.idle & ~so, rest, 0.0)
    a["v_exp_sell"] = np.where(~a.idle, dx if dead is not None else a.exp_val, 0.0)    # dead / expiry on items that still sell
    a["v_exp4_sell"] = np.where(~a.idle & (dead is None), a.exp4_val, 0.0)            # under 4 months on items that sell (no batch data only)
    a["v_idle"] = a.v_nm + a.v_dx + a.v_so
    a["cls"] = np.select([~a.idle, a.v_dx >= np.maximum(a.v_nm, a.v_so), so], ["", DX, SO], NM)
    a["why_so"] = np.select([a.seasonal, a.occasional], ["sold last season", "sells now and then"], "")
    return a
