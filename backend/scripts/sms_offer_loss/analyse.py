"""SMS offer loss, last 3 months: (A) today's Saradha portal offers vs what SMS paid, (B) missed offers inside
SMS's own purchases, totals, top products and the 45-day central-supply profit list.

Rules reused from modules.supplier_offers (service.missed / service.central_list): product key, umbrella items,
free ratio <= 1 for a real offer, lot (base + free) sold within 45 days, 1.5x guard against pack mismatches.

usage: python analyse.py <work_dir> <saradha_portal_json>
Writes <work_dir>/results.pkl (a dict of DataFrames and figures) for report.py.
"""
from __future__ import annotations

import json
import re
import statistics
import sys
from pathlib import Path

import pandas as pd

BACKEND = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(BACKEND))
from modules.supplier_offers.repository import product_key  # noqa: E402
from modules.supplier_offers.service import UMBRELLA  # noqa: E402

STORES = {"SMA": "SMA Agraharam", "SMF": "SMF Four Roads", "SMG": "SMG Gugai", "SHP": "SHP Central supply"}
RETAIL = ("SMA", "SMF", "SMG")
FIRMS = {"1": ("107", "Sri Saradha"), "2": ("108", "Barathi"), "3": ("109", "D.S.V & Sons")}
OWN_CODES = {"292"}
SARADHA_CODES = {"107", "108", "109"}
OWN_NAMES = re.compile(r"WESTERN\s+MEDICARE|SHARA?DHA\s+HOSPITAL|SHARADA\s+HOSPITAL|SUCCESS\s+HEALTH\s*CARE", re.I)
GUARD = 1.5                          # our net over 1.5x the offer net = different pack, not a saving
PTR_OK = (0.85, 1.18)                # our PTR / portal PTR: same pack
PTR_CHECK = (1 / GUARD, GUARD)       # wider band: keep, marked "check"; outside: not the same product
FORM = {"TAB", "TABS", "TABLET", "TABLETS", "CAP", "CAPS", "CAPSULE", "CAPSULES", "SYP", "SYRUP", "SUSP", "SUSPENSION",
        "INJ", "INJECTION", "OINT", "OINTMENT", "MG", "MCG", "ML", "GM", "GMS", "G", "S", "IU", "W", "V", "WV", "NO", "NOS"}


# ------------------------------------------------------------------ packs and names
def pack_info(text):
    """('N', count) | ('ML', vol) | ('GM', weight) | None, from a pack text like 10'S, 1X15, 150ML, 30GM."""
    t = str(text or "").upper()
    m = re.search(r"(\d+)\s*X\s*(\d+)", t)
    if m:
        return ("N", float(m.group(1)) * float(m.group(2)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*ML\b", t)
    if m:
        return ("ML", float(m.group(1)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*(?:GM|GMS|G|GRAM|GRAMS)\b", t)
    if m:
        return ("GM", float(m.group(1)))
    m = re.search(r"(\d+)\s*'?\s*S\b", t)
    if m:
        return ("N", float(m.group(1)))
    m = re.search(r"(\d+(?:\.\d+)?)\s*KG\b", t)
    if m:
        return ("GM", float(m.group(1)) * 1000)
    return None


_PACK_RX = re.compile(r"\d+\s*X\s*\d+|\d+(?:\.\d+)?\s*(?:ML|GM|GMS|G|KG)\b|\d+\s*'\s*S\b|\b\d+S\b", re.I)


def strip_pack(name):
    return _PACK_RX.sub(" ", str(name or "").upper())


def core(name):
    """(brand/variant words, strength numbers) with form words and pack text removed."""
    t = strip_pack(name).replace("-", " ")
    words = tuple(w for w in re.findall(r"[A-Z]+", t) if w not in FORM)
    nums = frozenset(float(n) for n in re.findall(r"\d*\.\d+|\d+", t))
    return words, nums


FORMS = {"SOLID": {"TAB", "TABS", "TABLET", "TABLETS", "CAP", "CAPS", "CAPSULE", "CAPSULES", "SOFTGEL"},
         "LIQUID": {"SYP", "SYRUP", "SUSP", "SUSPENSION", "DROPS", "DROP", "INJ", "INJECTION", "SOL", "SOLUTION", "LIQ", "LIQUID",
                    "RESPULES", "RESP", "NEB", "INHALER", "SPRAY", "LOTION"},
         "TOPICAL": {"GEL", "CREAM", "OINT", "OINTMENT", "POWDER", "POW", "SOAP"}}


def form_of(text):
    words = set(re.findall(r"[A-Z]+", str(text or "").upper()))
    found = {k for k, v in FORMS.items() if words & v}
    return found.pop() if len(found) == 1 else None


def pack_conflict(portal_name, portal_pack, our_name, sale_unit):
    """True when the portal line is clearly another pack, size or dosage form than our product."""
    f1, f2 = form_of(f"{portal_name} {portal_pack}"), form_of(our_name)
    if f1 and f2 and f1 != f2:
        return True
    pp = pack_info(portal_pack) or pack_info(portal_name)
    if not pp:
        return False
    kind, val = pp
    ours = None
    for seg in _PACK_RX.findall(str(our_name or "").upper()):
        ours = pack_info(seg)
    if ours and (ours[0] != kind or abs(ours[1] - val) > 1e-6):
        return True                      # other size, or ml / gm against a count of tablets
    if kind == "N" and sale_unit and float(sale_unit) > 1 and abs(float(sale_unit) - val) > 1e-6:
        return True
    if kind in ("ML", "GM") and sale_unit and float(sale_unit) > 1 and form_of(our_name) == "SOLID":
        return True                      # a bottle / tube is not a strip of tablets
    return False


def ptr_band(our_ptr, portal_ptr):
    if not our_ptr or not portal_ptr or our_ptr != our_ptr:
        return "check"
    r = our_ptr / portal_ptr
    if PTR_OK[0] <= r <= PTR_OK[1]:
        return "ok"
    if PTR_CHECK[0] <= r <= PTR_CHECK[1]:
        return "check"
    return "reject"


# ------------------------------------------------------------------ portal
def load_portal(path):
    d = json.loads(Path(path).read_text(encoding="utf-8"))
    p = pd.DataFrame(d["rows"])
    for c in ("ptr", "available"):
        p[c] = pd.to_numeric(p.get(c), errors="coerce")
    p["buy"] = pd.to_numeric(p.get("buy"), errors="coerce")
    p["free"] = pd.to_numeric(p.get("free"), errors="coerce").fillna(0)
    # one line per name + pack (the portal can list a name once per group firm: keep the in-stock one)
    p = p.sort_values("in_stock", ascending=False).drop_duplicates(["name", "packing"]).reset_index(drop=True)
    p["has_offer"] = p.in_stock & (p.buy > 0) & (p.free > 0) & (p.ptr > 0)
    p["offer_net"] = (p.ptr * p.buy / (p.buy + p.free)).where(p.has_offer)
    p["offer_ratio"] = (p.free / p.buy).where(p.has_offer)
    p["scheme"] = p.apply(lambda r: f"{int(r.buy)}+{int(r.free)}" if r.has_offer else "", axis=1)
    p["pk"] = p.name.map(product_key)
    p["pkp"] = (p.name + " " + p.packing.fillna("")).map(product_key)
    p["core"] = p.name.map(core)
    meta = {k: d.get(k) for k in ("pulled_at", "site", "lines", "in_stock")}
    return p, meta


# ------------------------------------------------------------------ product <-> portal line
def build_matches(pu, sales, products, spm, portal):
    """One row per (store, product code) we bought or sold: the portal line it is, how it was matched, ok/check."""
    by_pk, by_pkp, by_core = {}, {}, {}
    for i, r in portal.iterrows():
        by_pk.setdefault(r.pk, []).append(i)
        by_pkp.setdefault(r.pkp, []).append(i)
        if r.core[0]:
            by_core.setdefault(r.core, []).append(i)

    items = pd.concat([pu[["store_code", "product_code"]], sales[["store_code", "product_code"]]]).drop_duplicates()
    prod = products.drop_duplicates(["store_code", "product_code"]).set_index(["store_code", "product_code"])
    items = items.join(prod[["product_name", "sale_unit"]], on=["store_code", "product_code"])
    our_ptr = pu.groupby(["store_code", "product_code"]).ptr.median()
    spm = spm.copy()
    spm["product_code"] = spm.product_code.astype(str)
    spm_by = {k: g for k, g in spm.groupby(["store_code", "product_code"])}

    def choose(cands, name, su, optr, method, base_status, want_pack=None, firm=None):
        cands = [i for i in dict.fromkeys(cands)]
        if want_pack is not None:
            cands = [i for i in cands if product_key(portal.at[i, "packing"]) == want_pack]
        cands = [i for i in cands if not pack_conflict(portal.at[i, "name"], portal.at[i, "packing"], name, su)]
        if not cands:
            return None
        status = base_status
        if len({portal.at[i, "packing"] for i in cands}) > 1:      # same name, several packs: closest PTR, check
            status = "check"
            if optr and optr == optr:
                cands.sort(key=lambda i: abs((portal.at[i, "ptr"] or 0) - optr))
        else:
            cands.sort(key=lambda i: not portal.at[i, "in_stock"])
        i = cands[0]
        band = ptr_band(optr, portal.at[i, "ptr"])
        if band == "reject":
            return None
        if band == "check":
            status = "check"
        return {"portal_idx": i, "method": method, "match": status, "firm": firm}

    out = []
    for r in items.itertuples(index=False):
        name, su = r.product_name, r.sale_unit
        optr = our_ptr.get((r.store_code, r.product_code))
        res = None
        for s in (spm_by.get((r.store_code, r.product_code)).itertuples() if (r.store_code, r.product_code) in spm_by else []):
            segs = re.split(r"\s{2,}", str(s.firm_name).strip())
            nm, pk_pack = segs[0], (product_key(segs[-1]) if len(segs) > 1 else None)
            firm = FIRMS.get(str(s.firm_code)[:1], (s.supplier_code, ""))
            cands = by_pk.get(product_key(nm), []) + by_pkp.get(product_key(s.firm_name), [])
            res = choose(cands, name, su, optr, f"Supplier match {s.firm_code}", "ok", pk_pack, firm)
            if res:
                break
        if not res and name:
            k = product_key(name)
            cands = by_pkp.get(k, []) + by_pk.get(k, []) + by_pk.get(product_key(strip_pack(name)), [])
            res = choose(cands, name, su, optr, "Name + pack", "ok")
        if not res and name:
            c = core(name)
            if c[0]:
                res = choose(by_core.get(c, []), name, su, optr, "Name + strength (careful)", "check")
        if res:
            out.append({"store_code": r.store_code, "product_code": r.product_code, "product_name": name, "sale_unit": su,
                        "our_ptr": optr, **res})
    m = pd.DataFrame(out)
    if m.empty:
        return m
    # a product name settled by the supplier match in one store settles the same name in the other stores
    m["name_key"] = m.product_name.map(product_key)
    spm_ok = m[m.method.str.startswith("Supplier")].drop_duplicates("name_key").set_index("name_key")
    fix = ~m.method.str.startswith("Supplier") & m.name_key.isin(spm_ok.index)
    for i in m[fix].index:
        src = spm_ok.loc[m.at[i, "name_key"]]
        if src.portal_idx != m.at[i, "portal_idx"]:
            m.at[i, "portal_idx"], m.at[i, "method"], m.at[i, "firm"] = src.portal_idx, "Supplier match (other store)", src.firm
            m.at[i, "match"] = src.match
    pcols = ["name", "packing", "in_stock", "has_offer", "ptr", "available", "buy", "free", "scheme", "offer_net", "offer_ratio", "offers"]
    m = m.join(portal[pcols].add_prefix("portal_"), on="portal_idx")
    m["firm_name"] = m.firm.map(lambda f: f[1] if isinstance(f, tuple) and f[1] else "Saradha group")
    return m


# ------------------------------------------------------------------ analysis
def month_label(d, since, until):
    lab = d.strftime("%b %Y")
    if d.year == since.year and d.month == since.month and since.day > 1:
        lab += f" (from {since.day:02d})"
    if d.year == until.year and d.month == until.month:
        lab += f" (to {until.day:02d})"
    return lab


def run(work, portal_json):
    work = Path(work)
    since, today, sale_days = (work / "period.txt").read_text().split()
    since, today = pd.Timestamp(since), pd.Timestamp(today)
    pu = pd.read_pickle(work / "purchases.pkl")
    sales = pd.read_pickle(work / "sales45.pkl")
    products = pd.read_pickle(work / "products.pkl")
    spm = pd.read_pickle(work / "supplier_match.pkl")
    portal, pmeta = load_portal(portal_json)

    for c in ("qty", "free", "net_rate", "ptr", "mrp", "sale_unit"):
        pu[c] = pd.to_numeric(pu[c], errors="coerce").fillna(0.0)
    pu = pu.drop_duplicates(["store_code", "line_id"])
    pu["grn_date"] = pd.to_datetime(pu.grn_date)
    pu["product_key"] = pu.product_name.map(product_key)
    pu = pu[pu.product_key != ""].copy()
    pu["mrp_r"] = pu.mrp.round(1)
    pu["ratio"] = pu.free / pu.qty
    pu["packs"] = pu.qty + pu.free
    pu["paid"] = pu.net_rate * pu.packs
    pu["own"] = pu.supplier_code.isin(OWN_CODES) | pu.supplier_name.fillna("").str.contains(OWN_NAMES)
    pu["umbrella"] = pu.product_name.fillna("").str.contains(UMBRELLA, regex=True)
    last_data = pu.grn_date.max()
    sales["packs"] = pd.to_numeric(sales.packs, errors="coerce").fillna(0.0)

    sales3m = pd.read_pickle(work / "sales3m.pkl")
    sales3m["packs"] = pd.to_numeric(sales3m.packs, errors="coerce").fillna(0.0)
    m = build_matches(pu, pd.concat([sales, sales3m]), products, spm, portal)
    key = ["store_code", "product_code"]
    real = pu[~pu.own & ~pu.umbrella].copy()

    # ---- A: today's Saradha offer vs what we paid
    offer_map = m[m.portal_has_offer.fillna(False).astype(bool)]
    a = real.merge(offer_map, on=key, how="inner", suffixes=("", "_m"))
    a = a[(a.ratio < a.portal_offer_ratio - 1e-9) & (a.net_rate > a.portal_offer_net + 0.005)
          & (a.net_rate <= a.portal_offer_net * GUARD)].copy()
    a["loss_a"] = (a.net_rate - a.portal_offer_net) * a.packs
    a = a.sort_values("loss_a", ascending=False)

    # ---- B: missed offers inside our own purchases (service.missed rules, all 4 stores, 1.5x guard)
    offers = real[(real.free > 0) & (real.ratio <= 1)]
    best = offers.sort_values(["ratio", "net_rate"], ascending=[False, True]).groupby(["product_key", "mrp_r"]).agg(
        o_store=("store_code", "first"), o_supplier=("supplier_name", "first"), o_base=("qty", "first"), o_free=("free", "first"),
        o_net=("net_rate", "first"), o_date=("grn_date", "first"), o_ratio=("ratio", "first"), o_grn=("grn_no", "first")).reset_index()
    b = real.merge(best, on=["product_key", "mrp_r"], how="inner")
    b = b[(b.ratio < b.o_ratio - 1e-9) & (b.net_rate > b.o_net + 0.005) & (b.net_rate <= b.o_net * GUARD)].copy()
    b["loss_b"] = (b.net_rate - b.o_net) * b.packs
    b["other_store"] = b.store_code != b.o_store
    b = b.sort_values("loss_b", ascending=False)

    # ---- combined, one loss per purchase line (the larger of A and B: no double count)
    lk = ["store_code", "line_id"]
    comb = real.set_index(lk).join(a.set_index(lk)[["loss_a"]]).join(b.set_index(lk)[["loss_b"]])
    comb = comb[comb.loss_a.notna() | comb.loss_b.notna()].reset_index()
    comb[["loss_a", "loss_b"]] = comb[["loss_a", "loss_b"]].fillna(0.0)
    comb["loss"] = comb[["loss_a", "loss_b"]].max(axis=1)
    comb["basis"] = (comb.loss_a >= comb.loss_b).map({True: "A", False: "B"})
    comb["month"] = comb.grn_date.dt.to_period("M")
    comb["store"] = comb.store_code.map(STORES)

    months = sorted(comb.month.unique())
    mlabel = {p: month_label(p.to_timestamp(), since, last_data) for p in months}
    sm = comb.pivot_table(index="store", columns="month", values="loss", aggfunc="sum", fill_value=0.0)
    sm = sm.reindex([STORES[s] for s in STORES]).fillna(0.0)
    sm.columns = [mlabel[c] for c in sm.columns]
    sm["Total"] = sm.sum(axis=1)
    sm.loc["All stores"] = sm.sum()
    by_store = comb.groupby("store").agg(lines=("loss", "size"), A=("loss_a", "sum"), B=("loss_b", "sum"), loss=("loss", "sum"),
                                         paid=("paid", "sum")).reindex([STORES[s] for s in STORES]).fillna(0).reset_index()
    by_month = comb.groupby("month").agg(lines=("loss", "size"), A=("loss_a", "sum"), B=("loss_b", "sum"), loss=("loss", "sum")).reset_index()
    by_month["month"] = by_month.month.map(mlabel)
    by_supplier = comb.groupby("supplier_name").agg(lines=("loss", "size"), products=("product_key", "nunique"), A=("loss_a", "sum"),
                                                     B=("loss_b", "sum"), loss=("loss", "sum")).reset_index().sort_values("loss", ascending=False)
    by_company = comb.assign(company=comb.company.replace("", "(none)")).groupby("company").agg(
        lines=("loss", "size"), products=("product_key", "nunique"), A=("loss_a", "sum"), B=("loss_b", "sum"),
        loss=("loss", "sum")).reset_index().sort_values("loss", ascending=False)
    top = comb.groupby("product_key").agg(product=("product_name", lambda s: s.value_counts().index[0]), mrp=("mrp", "max"),
                                         lines=("loss", "size"), packs=("packs", "sum"), stores=("store_code", lambda s: ", ".join(sorted(set(s)))),
                                         suppliers=("supplier_name", "nunique"), avg_net=("net_rate", "mean"),
                                         A=("loss_a", "sum"), B=("loss_b", "sum"), loss=("loss", "sum")).reset_index()
    top = top.sort_values("loss", ascending=False)
    best_offer = pd.concat([
        a.groupby("product_key").apply(lambda g: f"{g.portal_scheme.iloc[0]} Saradha today @ {g.portal_offer_net.iloc[0]:.2f}",
                                       include_groups=False).rename("offer_ref"),
    ]) if not a.empty else pd.Series(dtype=str)
    b_ref = b.drop_duplicates("product_key").set_index("product_key").apply(
        lambda r: f"{int(r.o_base)}+{int(r.o_free)} {r.o_supplier} {r.o_date:%d-%m} @ {r.o_net:.2f}", axis=1) if not b.empty else pd.Series(dtype=str)
    top["offer_ref"] = top.product_key.map(best_offer).fillna(top.product_key.map(b_ref))

    # ---- 45-day central-supply profit list
    m_item = m.set_index(key).portal_idx if not m.empty else pd.Series(dtype=float)
    def item_id(df):
        pidx = df.set_index(key).index.map(lambda k: m_item.get(k))
        return pd.Series([f"P{int(p)}" if p == p and p is not None else f"K{k}" for p, k in zip(pidx, df.product_name.map(product_key))],
                         index=df.index)
    sales["item_id"] = item_id(sales)
    real["item_id"] = item_id(real)
    rs = sales[sales.store_code.isin(RETAIL)]
    sold = rs.groupby("item_id").agg(packs45=("packs", "sum"), stores=("store_code", "nunique"),
                                     store_list=("store_code", lambda s: ", ".join(sorted(set(s)))),
                                     sold_name=("product_name", lambda s: s.value_counts().index[0])).reset_index()
    plain = real[real.store_code.isin(RETAIL) & (real.free == 0)].groupby("item_id").agg(
        avg_net=("net_rate", "mean"), plain_lines=("net_rate", "size"), plain_packs=("packs", "sum")).reset_index()
    shp_items = set(real[real.store_code == "SHP"].item_id)
    cand = []
    po = portal[portal.has_offer]
    for i, r in po.iterrows():
        cand.append({"item_id": f"P{i}", "source": "Saradha portal (today)", "supplier": None, "scheme": r.scheme, "base": r.buy,
                     "free": r.free, "offer_net": r.offer_net, "offer_ptr": r.ptr, "ratio": r.offer_ratio, "offer_ref": f"{r['name']} {r.packing}",
                     "supplier_stock": r.available})
    for r in offers.itertuples():
        cand.append({"item_id": real.at[r.Index, "item_id"], "source": "Own purchase", "supplier": r.supplier_name,
                     "scheme": f"{int(r.qty)}+{int(r.free)}", "base": r.qty, "free": r.free, "offer_net": r.net_rate, "offer_ptr": r.ptr,
                     "ratio": r.ratio, "offer_ref": f"GRN {r.grn_no} {r.store_code} {r.grn_date:%d-%m-%Y}", "supplier_stock": None})
    c = pd.DataFrame(cand)
    firm_of = m.dropna(subset=["portal_idx"]).assign(item_id=lambda d: "P" + d.portal_idx.astype(int).astype(str)).drop_duplicates("item_id")
    c["supplier"] = c.supplier.fillna(c.item_id.map(firm_of.set_index("item_id").firm_name)).fillna("Saradha group")
    c["match"] = c.item_id.map(firm_of.set_index("item_id").match)
    x = c.merge(sold, on="item_id", how="inner").merge(plain, on="item_id", how="left")
    x["lot"] = x.base + x.free
    x = x[(x.lot > 0) & (x.packs45 >= x.lot) & ~x.sold_name.fillna("").str.contains(UMBRELLA, regex=True)].copy()
    x["lots45"] = (x.packs45 / x.lot).round(1)
    gap = (x.avg_net - x.offer_net).where(x.avg_net <= x.offer_net * GUARD)
    x["gain45"] = (gap.clip(lower=0) * x.packs45).fillna(0)
    x["shp_buys"] = x.item_id.isin(shp_items).map({True: "Yes", False: ""})
    x = x[x.gain45 > 0].sort_values(["gain45", "ratio"], ascending=False).drop_duplicates("item_id")

    # ---- Saradha offer utilisation: offer products SMS sells -- bought with the offer, from Saradha without it, or elsewhere?
    sales3m["item_id"] = item_id(sales3m)
    pu["item_id"] = item_id(pu)
    po_ids = {f"P{i}" for i in portal.index[portal.has_offer]}
    s3 = sales3m[sales3m.store_code.isin(RETAIL) & sales3m.item_id.isin(po_ids)]
    sold3 = s3.groupby("item_id").agg(product=("product_name", lambda s: s.value_counts().index[0]), sold3m=("packs", "sum"),
                                     sold_stores=("store_code", lambda s: ", ".join(sorted(set(s))))).reset_index()
    pp = pu[pu.item_id.isin(po_ids)].copy()
    pp["o_ratio"] = pp.item_id.map(lambda s: portal.at[int(s[1:]), "offer_ratio"])
    saradha = pp.supplier_code.isin(SARADHA_CODES)
    pp["how"] = "other_plain"
    pp.loc[~pp.own & ~saradha & (pp.free > 0), "how"] = "other_free"
    pp.loc[~pp.own & saradha & (pp.ratio >= pp.o_ratio - 1e-9), "how"] = "sar_offer"
    pp.loc[~pp.own & saradha & (pp.ratio < pp.o_ratio - 1e-9), "how"] = "sar_plain"
    pp.loc[pp.own, "how"] = "own_group"
    hows = ["sar_offer", "sar_plain", "other_free", "other_plain", "own_group"]
    piv = pp.pivot_table(index="item_id", columns="how", values="packs", aggfunc="sum", fill_value=0.0).reindex(columns=hows, fill_value=0.0)
    g_out = pp[~pp.own]
    outside_net = (g_out.net_rate * g_out.packs).groupby(g_out.item_id).sum() / g_out.packs.groupby(g_out.item_id).sum()
    a_item = a.assign(item_id="P" + a.portal_idx.astype(int).astype(str)).groupby("item_id").loss_a.sum() if not a.empty else pd.Series(dtype=float)
    u = sold3.set_index("item_id").join(piv).join(outside_net.rename("avg_net_outside")).join(a_item.rename("loss_a"))
    u[hows] = u[hows].fillna(0.0)
    u["loss_a"] = u.loss_a.fillna(0.0)
    pi = u.index.map(lambda s: int(s[1:]))
    u["portal_product"] = [f"{portal.at[i, 'name']} {portal.at[i, 'packing']}" for i in pi]
    u["scheme"] = [portal.at[i, "scheme"] for i in pi]
    u["offer_ptr"] = [portal.at[i, "ptr"] for i in pi]
    u["offer_net"] = [portal.at[i, "offer_net"] for i in pi]
    u["saradha_stock"] = [portal.at[i, "available"] for i in pi]
    fm = firm_of.set_index("item_id")
    u["firm"] = u.index.map(fm.firm_name).fillna("Saradha group")
    u["match"] = u.index.map(fm.match)
    u["sold_value"] = u.sold3m * u.offer_net
    outside = u[["sar_offer", "sar_plain", "other_free", "other_plain"]]

    def verdict(r):
        o = r[["sar_offer", "sar_plain", "other_free", "other_plain"]]
        if o.sum() <= 0:
            return "Only via own group" if r.own_group > 0 else "Not bought in 3 months"
        return {"sar_offer": "Offer used", "sar_plain": "Saradha, without offer", "other_free": "Other supplier, with free",
                "other_plain": "Other supplier, no free"}[o.astype(float).idxmax()]
    u["verdict"] = u.apply(verdict, axis=1)
    u["offer_use_pct"] = (u.sar_offer / outside.sum(axis=1).where(outside.sum(axis=1) > 0) * 100).round(0)
    util = u.reset_index().sort_values(["loss_a", "sold_value"], ascending=False)
    util_summary = util.groupby("verdict").agg(products=("item_id", "size"), sold3m=("sold3m", "sum"), loss_a=("loss_a", "sum"),
                                               sar_offer=("sar_offer", "sum"), sar_plain=("sar_plain", "sum"), other_free=("other_free", "sum"),
                                               other_plain=("other_plain", "sum"), own_group=("own_group", "sum")).reset_index()

    # ---- match table for the method page / Excel
    used = set(a.portal_idx.dropna().astype(int)) | set(int(s[1:]) for s in x.item_id if s.startswith("P"))
    mt = m[m.portal_has_offer.fillna(False).astype(bool)].copy()
    mt["used_in_report"] = mt.portal_idx.isin(used).map({True: "Yes", False: ""})

    totals = {
        "since": since, "today": today, "last_data": last_data, "sale_days": int(sale_days),
        "loss": float(comb.loss.sum()), "loss_a": float(a.loss_a.sum()), "loss_b": float(b.loss_b.sum()),
        "lines": int(len(comb)), "products": int(comb.product_key.nunique()), "lines_a": int(len(a)), "lines_b": int(len(b)),
        "products_a": int(a.product_key.nunique()), "products_b": int(b.product_key.nunique()),
        "overlap_lines": int(((comb.loss_a > 0) & (comb.loss_b > 0)).sum()),
        "purchase_lines": int(len(real)), "purchase_value": float(real.paid.sum()), "own_lines": int(pu.own.sum()),
        "gain45": float(x.gain45.sum()), "items45": int(len(x)),
        "a_check_loss": float(a[a.match == "check"].loss_a.sum()), "a_check_lines": int((a.match == "check").sum()),
        "portal": pmeta, "portal_offers": int(portal.has_offer.sum()), "portal_in_stock": int(portal.in_stock.sum()),
        "portal_lines": int(len(portal)), "portal_errors": int(portal.get("error", pd.Series(dtype=object)).notna().sum()),
        "matched_offer_products": int(len(mt)), "matched_offer_check": int((mt.match == "check").sum()),
    }
    res = {"totals": totals, "A": a, "B": b, "combined": comb, "store_month": sm, "by_store": by_store, "by_month": by_month,
           "by_supplier": by_supplier, "by_company": by_company, "top": top, "list45": x, "matches": mt,
           "util": util, "util_summary": util_summary}
    totals["util_products"] = int(len(util))
    pd.to_pickle(res, work / "results.pkl")
    return res


if __name__ == "__main__":
    r = run(sys.argv[1], sys.argv[2])
    t = r["totals"]
    print({k: (round(v, 2) if isinstance(v, float) else v) for k, v in t.items() if k != "portal"})
