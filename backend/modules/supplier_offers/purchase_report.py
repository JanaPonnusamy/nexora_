"""Offer Purchase Report (Admin Reports, owner 2026-12-19).

For every purchase line of the period (all stores, the warehouse included) it answers "was this bought with the
offer that was available?":

  * With offer          -- the line got free goods at least as good as any offer known for the item;
  * Smaller offer       -- free goods, but another known offer gave more (loss = rate gap x packs received);
  * Missed offer        -- no free goods although an offer was known (loss = rate gap x packs received);
  * No offer known      -- nothing to compare with;
  * Via central supply  -- bought from the group's own supplier (warehouse transfer) of an item the warehouse
                           bought WITH an offer: counted as an offer purchase, never a loss;
  * Own group           -- bought from the group's own supplier, no warehouse offer behind it.

Offers known = every supplier, not only one: free goods any store got from an outside supplier in the period
("Our purchase") plus the schemes on the supplier stock lists ("Supplier list": web portals / mail) and the
supplier offer files ("Offer file") of the Supplier Offer List.
The warehouse's own offers are never a benchmark (owner 2026-12-20): it buys big lots with big schemes, does not get
them every time, and a store buying elsewhere while the warehouse is out of stock is no loss -- that scheme is an extra
gain. Free goods a store got still count as an offer for the warehouse's lines.

Batches of one item on one GRN are one line (8+0 and 2+1 on one bill = a 10+1 offer).
Same item = same product key and MRP (rounded to 0.1). A supplier-list offer without an MRP needs our PTR within
0.85-1.18x of its PTR. A gap where our net is over 1.5x the offer net is a different pack, not a saving.
Read only; works for any tenant (own-group suppliers = the tenant's own_supplier_pattern setting).
"""
from __future__ import annotations

import io

import pandas as pd

from modules.legacy_order import database as legacy_database
from modules.supplier_offers import repository as repo
from modules.supplier_offers.service import UMBRELLA, _df, _num, _own, _purchases

LOOKBACK = 120          # a warehouse offer purchase still covers its transfers this many days later
GUARD = 1.5             # our net over 1.5x the offer net = another pack
PTR_BAND = (0.85, 1.18)  # supplier-list offer without MRP: our PTR / its PTR must fall in this band
MAX_LINES = 5000
SOURCE_LABEL = {"PURCHASE": "Our purchase", "PORTAL": "Supplier list", "FILE": "Offer file"}
WITH, SMALLER, MISSED, NONE, CENTRAL, OWN = ("With offer", "Smaller offer", "Missed offer", "No offer known",
                                             "Via central supply", "Own group")


def _list_offers(tenant_id):
    """Supplier-list and offer-file offers kept in the Supplier Offer List. When the list has never been refreshed,
    the schemes are read straight from the supplier stock lists."""
    rows = [r for r in repo.list_offers(tenant_id) if r["source"] in ("PORTAL", "FILE")]
    if not any(r["source"] == "PORTAL" for r in rows):
        token = legacy_database.set_active_tenant(tenant_id)
        try:
            live = repo.portal_schemes(tenant_id)
        finally:
            legacy_database.reset_active_tenant(token)
        names = repo.supplier_names(tenant_id) if live else {}
        for r in live:
            code = str(r["supplier_code"] or "").strip()
            rows.append(dict(r, source="PORTAL", supplier_code=code, supplier_name=names.get(code, code),
                             product_key=repo.product_key(r["product_name"]), net_rate=None))
    off = _df(rows)
    if off.empty:
        return off
    off = _num(off, ["mrp", "ptr", "base_qty", "free_qty", "net_rate"])
    off = off[(off.base_qty > 0) & (off.free_qty > 0) & (off.free_qty <= off.base_qty) & (off.ptr > 0)].copy()
    off["net_rate"] = off.ptr * off.base_qty / (off.base_qty + off.free_qty)
    off["mrp_r"] = off.mrp.round(1)
    off["ratio"] = off.free_qty / off.base_qty
    off["o_source"] = off.source.map(SOURCE_LABEL)
    return off[~off.product_name.fillna("").str.contains(UMBRELLA, regex=True)]


def _candidates(lines, got, listed):
    """Every known offer that could apply to each line: (line_id, o_*) rows."""
    cols = ["line_id", "o_source", "o_store", "o_supplier", "o_base", "o_free", "o_net", "o_ratio", "o_date", "o_ptr"]
    parts = []
    if not got.empty:
        h = got.rename(columns={"store_code": "o_store", "supplier_name": "o_supplier", "qty": "o_base", "free": "o_free",
                                "net_rate": "o_net", "ratio": "o_ratio", "grn_date": "o_date", "ptr": "o_ptr"})
        h = h.assign(o_source=SOURCE_LABEL["PURCHASE"])[["product_key", "mrp_r"] + cols[1:]]
        parts.append(lines[["line_id", "product_key", "mrp_r"]].merge(h, on=["product_key", "mrp_r"])[cols])
    if not listed.empty:
        lo = listed.rename(columns={"store_code": "o_store", "supplier_name": "o_supplier", "base_qty": "o_base", "free_qty": "o_free",
                                    "net_rate": "o_net", "ratio": "o_ratio", "offer_date": "o_date", "ptr": "o_ptr", "mrp_r": "o_mrp"})
        m = lines[["line_id", "product_key", "mrp_r", "ptr"]].merge(
            lo[["product_key", "o_mrp", "o_source", "o_store", "o_supplier", "o_base", "o_free", "o_net", "o_ratio", "o_date", "o_ptr"]],
            on="product_key")
        same_mrp = (m.o_mrp > 0) & ((m.o_mrp - m.mrp_r).abs() < 0.051)
        no_mrp = ~(m.o_mrp > 0) & (m.ptr / m.o_ptr).between(*PTR_BAND)
        parts.append(m[same_mrp | no_mrp][cols])
    return pd.concat(parts, ignore_index=True) if parts else pd.DataFrame(columns=cols)


def build(tenant_id, days=90):
    days = max(7, min(int(days or 90), 365))
    cfg = repo.settings(tenant_id)
    pu = _purchases(tenant_id, days + LOOKBACK)
    start = pd.Timestamp.today().normalize() - pd.Timedelta(days=days)
    empty = {"days": days, "since": start.date().isoformat(), "summary": {}, "lines": [], "store_vs_store": [],
             "central": [], "by_store": [], "by_supplier": [], "by_month": [], "by_source": [], "settings": cfg}
    if pu.empty:
        return empty
    pu = pu[~pu.product_name.fillna("").str.contains(UMBRELLA, regex=True)].copy()
    pu["own"] = _own(cfg["own_supplier_pattern"])(pu.supplier_name)
    pu["value"] = pu.qty * pu.net_rate
    period = pu[pu.grn_date >= start].copy()
    if period.empty:
        return empty

    # ---- outside suppliers: compare each line with the best known offer for the same item
    out = period[~period.own].copy()
    got = out[(out.free > 0) & (out.ratio <= 1) & (out.is_warehouse == 0)]
    cand = _candidates(out, got, _list_offers(tenant_id))
    cand = cand.merge(out[["line_id", "net_rate", "ratio"]], on="line_id")
    cand = cand[(cand.o_ratio > cand.ratio + 1e-9) & (cand.o_net < cand.net_rate - 0.005) & (cand.net_rate <= cand.o_net * GUARD)]
    best = cand.sort_values(["line_id", "o_net"]).drop_duplicates("line_id").drop(columns=["net_rate", "ratio"])
    out = out.merge(best, on="line_id", how="left")
    has = out.o_net.notna()
    out["status"] = NONE
    out.loc[out.free > 0, "status"] = WITH
    out.loc[has & (out.free > 0), "status"] = SMALLER
    out.loc[has & (out.free <= 0), "status"] = MISSED
    out["loss"] = ((out.net_rate - out.o_net) * (out.qty + out.free)).where(has, 0.0)
    out["other_store"] = has & (out.o_source == SOURCE_LABEL["PURCHASE"]) & (out.o_store != out.store_code)

    # ---- own-group lines: an item the warehouse bought with an offer counts as an offer purchase
    own = period[period.own].copy()      # warehouse transfers to the stores, and own-distributor purchases
    wh_off = pu[(pu.is_warehouse == 1) & ~pu.own & (pu.free > 0) & (pu.ratio <= 1)]
    own["status"] = OWN
    if not own.empty and not wh_off.empty:
        w = own[["line_id", "product_key", "grn_date"]].merge(
            wh_off[["product_key", "grn_date", "supplier_name", "qty", "free", "net_rate"]].rename(
                columns={"grn_date": "w_date", "supplier_name": "w_supplier", "qty": "w_base", "free": "w_free", "net_rate": "w_net"}),
            on="product_key")
        w = w[(w.w_date <= w.grn_date) & (w.w_date >= w.grn_date - pd.Timedelta(days=LOOKBACK))]
        w = w.sort_values("w_date").drop_duplicates("line_id", keep="last").drop(columns=["product_key", "grn_date"])
        own = own.merge(w, on="line_id", how="left")
        own.loc[own.w_net.notna() & (own.is_warehouse == 0), "status"] = CENTRAL
    own["loss"] = 0.0

    lines = pd.concat([out, own], ignore_index=True, sort=False)
    lines["month"] = lines.grn_date.dt.strftime("%Y-%m")
    lossy = out[out.status.isin([MISSED, SMALLER])].sort_values("loss", ascending=False)

    def count(df, status):
        return int((df.status == status).sum())

    # ---- tables
    by_store = []
    for code, g in lines.groupby("store_code"):
        o = g[~g.own]
        known = o[o.status != NONE]
        by_store.append({
            "store_code": code, "warehouse": bool(g.is_warehouse.max()), "lines": len(g), "value": float(g.value.sum()),
            "outside_lines": len(o), "with_offer": count(g, WITH), "central_offer": count(g, CENTRAL), "own_no_offer": count(g, OWN),
            "missed": count(g, MISSED), "smaller": count(g, SMALLER),
            "missed_loss": float(g.loss[g.status == MISSED].sum()), "smaller_loss": float(g.loss[g.status == SMALLER].sum()),
            "loss": float(g.loss.sum()),
            "offer_share": round(100.0 * (known.status == WITH).sum() / len(known), 1) if len(known) else None})
    by_supplier = [{"supplier_name": s, "lines": len(g), "products": int(g.product_key.nunique()), "loss": float(g.loss.sum()),
                    "value": float(g.value.sum()), "top_product": g.iloc[0].product_name}
                   for s, g in lossy.groupby("supplier_name")]
    by_supplier.sort(key=lambda r: -r["loss"])
    by_month = [{"month": m, "lines": len(g), "value": float(g.value.sum()), "with_offer": count(g, WITH), "central_offer": count(g, CENTRAL),
                 "missed": count(g, MISSED), "smaller": count(g, SMALLER), "loss": float(g.loss.sum())}
                for m, g in lines.groupby("month")]
    by_source = [{"source": s, "lines": len(g), "loss": float(g.loss.sum())} for s, g in lossy.groupby("o_source")]

    svs = []
    other = lossy[lossy.other_store]
    for (key, mrp), g in other.groupby(["product_key", "mrp_r"]):
        o = g.iloc[0]
        svs.append({"product_name": o.product_name, "mrp": float(o.mrp), "o_store": o.o_store, "o_supplier": o.o_supplier,
                    "o_base": float(o.o_base), "o_free": float(o.o_free), "o_net": float(o.o_net), "o_date": o.o_date,
                    "stores_without": ", ".join(sorted(set(g.store_code))), "lines": len(g), "qty": float((g.qty + g.free).sum()),
                    "avg_net": float(g.net_rate.mean()), "loss": float(g.loss.sum())})
    svs.sort(key=lambda r: -r["loss"])

    central = []
    c = lines[lines.status == CENTRAL]
    for (code, key), g in c.groupby(["store_code", "product_key"]):
        o = g.sort_values("grn_date").iloc[-1]
        central.append({"store_code": code, "product_name": o.product_name, "lines": len(g), "qty": float((g.qty + g.free).sum()),
                        "value": float(g.value.sum()), "net_rate": float(g.net_rate.mean()), "supplier_name": o.supplier_name,
                        "w_supplier": o.w_supplier, "w_base": float(o.w_base), "w_free": float(o.w_free), "w_net": float(o.w_net),
                        "w_date": o.w_date, "last_received": o.grn_date})
    central.sort(key=lambda r: -r["value"])

    cols = ["status", "store_code", "product_name", "grn_date", "grn_no", "supplier_name", "batches", "qty", "free", "ptr", "net_rate", "mrp",
            "o_source", "o_store", "o_supplier", "o_base", "o_free", "o_net", "o_date", "loss", "other_store"]
    items = [{k: (None if (not isinstance(v, (list, dict)) and pd.isna(v)) else v) for k, v in r.items()}
             for r in lossy.reindex(columns=cols).head(MAX_LINES).to_dict("records")]

    outside_known = out[out.status != NONE]
    summary = {
        "lines": len(lines), "value": float(lines.value.sum()), "outside_lines": len(out), "outside_value": float(out.value.sum()),
        "with_offer": count(out, WITH), "with_offer_value": float(out.value[out.status == WITH].sum()),
        "central_offer": count(own, CENTRAL), "central_offer_value": float(own.value[own.status == CENTRAL].sum()),
        "own_no_offer": count(own, OWN),
        "missed": count(out, MISSED), "missed_loss": float(out.loss[out.status == MISSED].sum()),
        "smaller": count(out, SMALLER), "smaller_loss": float(out.loss[out.status == SMALLER].sum()),
        "loss": float(out.loss.sum()), "loss_products": int(lossy.product_key.nunique()),
        "store_vs_store_loss": float(other.loss.sum()), "store_vs_store_products": len(svs),
        "offer_share": round(100.0 * (outside_known.status == WITH).sum() / len(outside_known), 1) if len(outside_known) else None,
        "lines_shown": len(items), "lines_total": len(lossy),
    }
    return {"days": days, "since": start.date().isoformat(), "summary": summary, "lines": items, "store_vs_store": svs,
            "central": central, "by_store": by_store, "by_supplier": by_supplier, "by_month": by_month, "by_source": by_source,
            "settings": cfg}


# ------------------------------------------------------------------ Excel
def _sheet(rows, cols):
    df = pd.DataFrame(rows)
    if df.empty:
        return pd.DataFrame(columns=[c[1] for c in cols])
    return df.reindex(columns=[c[0] for c in cols]).rename(columns=dict(cols))


def to_excel(rep, tenant_label=""):
    s = rep["summary"]
    summary = pd.DataFrame([
        ("Tenant", tenant_label), ("Period", f"{rep['since']} to today ({rep['days']} days)"),
        ("Purchase lines (all stores)", s.get("lines")), ("Purchase value", round(s.get("value") or 0)),
        ("Bought from outside suppliers", s.get("outside_lines")), ("  with an offer", s.get("with_offer")),
        ("  smaller offer than known", s.get("smaller")), ("  missed offer", s.get("missed")),
        ("Via central supply with the warehouse's offer", s.get("central_offer")),
        ("Loss: missed offers", round(s.get("missed_loss") or 0)), ("Loss: smaller offers", round(s.get("smaller_loss") or 0)),
        ("Loss: total", round(s.get("loss") or 0)), ("  of it, another store had the offer", round(s.get("store_vs_store_loss") or 0)),
        ("Offer share where an offer was known (%)", s.get("offer_share")),
    ], columns=["Item", "Value"])
    sheets = [
        ("Summary", summary),
        ("Missed offers", _sheet(rep["lines"], [
            ("status", "Status"), ("store_code", "Store"), ("product_name", "Product"), ("grn_date", "GRN date"), ("grn_no", "GRN"),
            ("supplier_name", "Bought from"), ("batches", "Batches"), ("qty", "Qty"), ("free", "Free"), ("ptr", "PTR"), ("net_rate", "Our net"), ("mrp", "MRP"),
            ("o_source", "Offer seen on"), ("o_store", "Offer store"), ("o_supplier", "Offer supplier"), ("o_base", "Offer buy"),
            ("o_free", "Offer free"), ("o_net", "Offer net"), ("o_date", "Offer date"), ("loss", "Loss")])),
        ("Store vs store", _sheet(rep["store_vs_store"], [
            ("product_name", "Product"), ("mrp", "MRP"), ("o_store", "Store with offer"), ("o_supplier", "Offer supplier"),
            ("o_base", "Buy"), ("o_free", "Free"), ("o_net", "Offer net"), ("o_date", "Offer date"), ("stores_without", "Stores without offer"),
            ("lines", "Lines"), ("qty", "Packs"), ("avg_net", "Avg net paid"), ("loss", "Loss")])),
        ("Via central supply", _sheet(rep["central"], [
            ("store_code", "Store"), ("product_name", "Product"), ("lines", "Lines"), ("qty", "Packs"), ("value", "Value"),
            ("net_rate", "Transfer net"), ("supplier_name", "From"), ("w_supplier", "Warehouse bought from"), ("w_base", "Buy"),
            ("w_free", "Free"), ("w_net", "Warehouse net"), ("w_date", "Warehouse GRN"), ("last_received", "Last received")])),
        ("By store", _sheet(rep["by_store"], [
            ("store_code", "Store"), ("lines", "Lines"), ("value", "Value"), ("outside_lines", "Outside lines"), ("with_offer", "With offer"),
            ("central_offer", "Via central (offer)"), ("own_no_offer", "Own group"), ("missed", "Missed"), ("smaller", "Smaller"),
            ("missed_loss", "Missed loss"), ("smaller_loss", "Smaller loss"), ("loss", "Total loss"), ("offer_share", "Offer share %")])),
        ("By supplier", _sheet(rep["by_supplier"], [
            ("supplier_name", "Supplier"), ("lines", "Lines"), ("products", "Products"), ("value", "Value"), ("loss", "Loss"),
            ("top_product", "Biggest item")])),
        ("By month", _sheet(rep["by_month"], [
            ("month", "Month"), ("lines", "Lines"), ("value", "Value"), ("with_offer", "With offer"), ("central_offer", "Via central (offer)"),
            ("missed", "Missed"), ("smaller", "Smaller"), ("loss", "Loss")])),
    ]
    buf = io.BytesIO()
    with pd.ExcelWriter(buf, engine="openpyxl") as w:
        for name, df in sheets:
            df.to_excel(w, sheet_name=name, index=False)
            ws = w.book[name]
            ws.freeze_panes = "A2"
            ws.auto_filter.ref = ws.dimensions
            for col in ws.columns:
                width = max(len(str(c.value if c.value is not None else "")) for c in list(col)[:300])
                ws.column_dimensions[col[0].column_letter].width = min(max(width + 2, 8), 42)
    return buf.getvalue()
