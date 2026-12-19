"""Supplier Offer List: rebuild offers, the central offer list and the missed offers.

Rules (owner 2026-12-18):
  * one store buys with an offer while another buys the same item (same MRP) without it -> missed offer;
  * items the warehouse (central supply) bought or sold in the last 3 months are left to the warehouse;
  * an offer whose lot (base + free) sells within 45 days across the group's stores goes on the central
    offer list: the warehouse buys the lot with the offer and sends it to the stores;
  * offers come from our own purchases, the supplier stock lists (web portals) and supplier offer files.
Works for any tenant; the warehouse is the store flagged is_warehouse.
"""
from __future__ import annotations

import re

import pandas as pd

from modules.legacy_order import database as legacy_database
from modules.supplier_offers import repository as repo


UMBRELLA = r"\bALL\b|\*\*\*|RS\.\s*1\b"   # one code for many sizes / prices: no fair rate to compare


def _df(rows):
    return pd.DataFrame(rows)


def _num(df, cols):
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0.0)
    return df


def _own(pattern):
    pattern = (pattern or "").strip()
    if not pattern:
        return lambda s: pd.Series(False, index=s.index)
    rx = re.compile(pattern, re.I)
    return lambda s: s.fillna("").map(lambda v: bool(rx.search(str(v))))


def _merge_batches(pu):
    """One line per item per GRN: a supplier that bills one offer over two batches (8+0 and 2+1 = a 10+1 offer) is
    one purchase, not a missed offer and a 2+1 offer. Net = total cost / packs received."""
    keys = ["store_code", "is_warehouse", "grn_no", "grn_date", "supplier_code", "product_code", "product_key", "mrp_r"]
    pu = pu.assign(cost=pu.net_rate * (pu.qty + pu.free))
    g = pu.groupby(keys, as_index=False, dropna=False, sort=False).agg(
        line_id=("line_id", "first"), product_name=("product_name", "first"), supplier_name=("supplier_name", "first"),
        qty=("qty", "sum"), free=("free", "sum"), cost=("cost", "sum"), ptr=("ptr", "max"), mrp=("mrp", "first"),
        batches=("line_id", "size"))
    g["net_rate"] = g.cost / (g.qty + g.free)
    return g.drop(columns="cost")


def _purchases(tenant_id, days):
    pu = _df(repo.purchase_lines(tenant_id, days))
    if pu.empty:
        return pu
    pu = _num(pu, ["qty", "free", "net_rate", "ptr", "mrp"])
    pu["product_key"] = pu.product_name.map(repo.product_key)
    pu["mrp_r"] = pu.mrp.round(1)
    pu = _merge_batches(pu)
    pu["ratio"] = pu.free / pu.qty
    pu["grn_date"] = pd.to_datetime(pu.grn_date)
    return pu[pu.product_key != ""]


# ------------------------------------------------------------------ rebuild PURCHASE + PORTAL offers
def refresh(tenant_id, user):
    cfg = repo.settings(tenant_id)
    pu = _purchases(tenant_id, cfg["purchase_days"])
    rows = []
    if not pu.empty:
        off = pu[(pu.free > 0) & (pu.ratio <= 1)]          # more free than bought = an entry slip, not an offer
        off = off.sort_values("grn_date").groupby(["product_key", "mrp_r", "supplier_code", "qty", "free"], as_index=False).agg(
            product_name=("product_name", "last"), supplier_name=("supplier_name", "last"), store_code=("store_code", "last"),
            product_code=("product_code", "last"), mrp=("mrp", "last"), ptr=("ptr", "last"), net_rate=("net_rate", "min"),
            offer_date=("grn_date", "max"), grn_no=("grn_no", "last"))
        for r in off.itertuples():
            rows.append(dict(supplier_code=str(r.supplier_code or "").strip(), supplier_name=r.supplier_name, product_name=r.product_name,
                             product_key=r.product_key, store_code=r.store_code, product_code=r.product_code, mrp=r.mrp, ptr=r.ptr,
                             net_rate=r.net_rate, base_qty=r.qty, free_qty=r.free, supplier_stock=None,
                             offer_date=r.offer_date.date(), valid_to=None, source_ref=f"GRN {r.grn_no} ({r.store_code})"))
    n_purchase = repo.replace_offers(tenant_id, "PURCHASE", rows, user)

    token = legacy_database.set_active_tenant(tenant_id)
    try:
        ps = _df(repo.portal_schemes(tenant_id))
    finally:
        legacy_database.reset_active_tenant(token)
    rows = []
    if not ps.empty:
        ps = _num(ps, ["mrp", "ptr", "base_qty", "free_qty", "supplier_stock"])
        ps = ps[(ps.free_qty <= ps.base_qty)]
        names = repo.supplier_names(tenant_id)
        ps["product_key"] = ps.product_name.map(repo.product_key)
        # the same supplier list is stored once per store: keep one row per supplier item
        ps = ps.sort_values("supplier_stock", ascending=False).drop_duplicates(["supplier_code", "product_key", "mrp", "base_qty", "free_qty"])
        for r in ps.itertuples():
            net = r.ptr * r.base_qty / (r.base_qty + r.free_qty) if r.ptr > 0 else None
            od = pd.to_datetime(r.offer_date, errors="coerce")
            rows.append(dict(supplier_code=str(r.supplier_code or "").strip(), supplier_name=names.get(str(r.supplier_code).strip(), r.supplier_code),
                             product_name=r.product_name, product_key=r.product_key, store_code=r.store_code, product_code=r.product_code,
                             mrp=r.mrp or None, ptr=r.ptr or None, net_rate=net, base_qty=r.base_qty, free_qty=r.free_qty,
                             supplier_stock=r.supplier_stock, offer_date=None if pd.isna(od) else od.date(), valid_to=None,
                             source_ref="Supplier stock list"))
    n_portal = repo.replace_offers(tenant_id, "PORTAL", rows, user)
    return {"purchase_offers": n_purchase, "portal_offers": n_portal, "counts": repo.offer_counts(tenant_id)}


# ------------------------------------------------------------------ central offer list + missed offers
def _warehouse_keys(tenant_id, pu, days):
    """Items the warehouse bought or sold within `days`: they stay with the warehouse."""
    keys = set()
    if not pu.empty:
        cut = pd.Timestamp.today().normalize() - pd.Timedelta(days=days)
        keys |= set(pu[(pu.is_warehouse == 1) & (pu.grn_date >= cut)].product_key)
    for r in repo.sale_packs(tenant_id, days):
        if r["is_warehouse"]:
            keys.add(repo.product_key(r["product_name"]))
    return keys


def central_list(tenant_id):
    cfg = repo.settings(tenant_id)
    offers = _df(repo.list_offers(tenant_id))
    if offers.empty:
        return {"settings": cfg, "items": [], "summary": {"items": 0, "gain": 0}}
    offers = _num(offers, ["base_qty", "free_qty", "net_rate", "mrp", "ptr"])
    offers["ratio"] = offers.free_qty / offers.base_qty.where(offers.base_qty > 0)
    offers["mrp_r"] = offers.mrp.round(1)
    offers = offers[~offers.product_name.fillna("").str.contains(UMBRELLA, regex=True)]
    best = offers.sort_values(["ratio", "net_rate"], ascending=[False, True]).drop_duplicates(["product_key", "mrp_r"])
    pu = _purchases(tenant_id, max(cfg["purchase_days"], cfg["exclude_days"]))
    wh = _warehouse_keys(tenant_id, pu, cfg["exclude_days"])
    sales = _df(repo.sale_packs(tenant_id, cfg["lot_days"]))
    if sales.empty:
        return {"settings": cfg, "items": [], "summary": {"items": 0, "gain": 0}}
    sales = _num(sales, ["packs"])
    sales = sales[sales.is_warehouse == 0]
    sales["product_key"] = sales.product_name.map(repo.product_key)
    g = sales.groupby("product_key").agg(packs=("packs", "sum"), stores=("store_code", "nunique"),
                                        store_list=("store_code", lambda s: ", ".join(sorted(set(s))))).reset_index()
    paid = pd.DataFrame(columns=["product_key", "mrp_r", "avg_net", "plain_lines"])
    if not pu.empty:
        plain = pu[(pu.is_warehouse == 0) & (pu.free == 0)]
        paid = plain.groupby(["product_key", "mrp_r"]).agg(avg_net=("net_rate", "mean"), plain_lines=("net_rate", "size")).reset_index()
    x = best.merge(g, on="product_key", how="inner").merge(paid, on=["product_key", "mrp_r"], how="left")
    x = x[~x.product_key.isin(wh)]
    x["lot"] = x.base_qty + x.free_qty
    x = x[(x.lot > 0) & (x.packs >= x.lot)]
    x["lots"] = (x.packs / x.lot).round(1)
    # same item + MRP only; a plain rate over 1.5x the offer rate is a different pack, not a saving
    gap = (x.avg_net - x.net_rate).where(x.avg_net <= x.net_rate * 1.5)
    x["gain"] = (gap.clip(lower=0) * x.packs).fillna(0)
    x = x.sort_values(["gain", "packs"], ascending=False).drop_duplicates("product_key")
    cols = ["product_name", "source", "supplier_code", "supplier_name", "mrp", "ptr", "net_rate", "base_qty", "free_qty", "lot",
            "supplier_stock", "packs", "lots", "stores", "store_list", "avg_net", "plain_lines", "gain", "offer_date", "source_ref"]
    items = [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in x.reindex(columns=cols).to_dict("records")]
    return {"settings": cfg, "items": items,
            "summary": {"items": len(items), "gain": float(x.gain.sum()), "warehouse_items_left_out": len(wh),
                        "offers_checked": int(len(best))}}


def missed(tenant_id):
    cfg = repo.settings(tenant_id)
    pu = _purchases(tenant_id, cfg["purchase_days"])
    if pu.empty:
        return {"settings": cfg, "items": [], "summary": {"lines": 0, "extra": 0}}
    wh = _warehouse_keys(tenant_id, pu, cfg["exclude_days"])
    own = _own(cfg["own_supplier_pattern"])
    st = pu[(pu.is_warehouse == 0) & ~pu.product_key.isin(wh) & ~own(pu.supplier_name) & ~pu.product_name.fillna("").str.contains(UMBRELLA, regex=True)]
    offers = st[(st.free > 0) & (st.ratio <= 1)]
    best = offers.sort_values(["ratio", "net_rate"], ascending=[False, True]).groupby(["product_key", "mrp_r"]).agg(
        o_store=("store_code", "first"), o_supplier=("supplier_name", "first"), o_base=("qty", "first"), o_free=("free", "first"),
        o_net=("net_rate", "first"), o_date=("grn_date", "first"), o_ratio=("ratio", "first")).reset_index()
    x = st.merge(best, on=["product_key", "mrp_r"], how="inner")
    x = x[(x.ratio < x.o_ratio - 1e-9) & (x.net_rate > x.o_net + 0.005)].copy()
    x["extra"] = (x.net_rate - x.o_net) * (x.qty + x.free)
    x["other_store"] = x.store_code != x.o_store
    x = x.sort_values("extra", ascending=False)
    cols = ["store_code", "product_name", "grn_date", "grn_no", "supplier_name", "qty", "free", "net_rate", "mrp",
            "o_store", "o_supplier", "o_base", "o_free", "o_net", "o_date", "extra", "other_store"]
    items = [{k: (None if pd.isna(v) else v) for k, v in r.items()} for r in x[cols].to_dict("records")]
    return {"settings": cfg, "items": items,
            "summary": {"lines": len(items), "items": int(x.product_key.nunique()), "extra": float(x.extra.sum()),
                        "other_store_extra": float(x[x.other_store].extra.sum()), "warehouse_items_left_out": len(wh)}}
