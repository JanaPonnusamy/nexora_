"""Tenant Analysis engine rules on small synthetic frames + API wiring."""
from __future__ import annotations

import datetime as dt

import pandas as pd
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from dependencies.store_scope import require_super_admin
from modules.tenant_analysis import engine, router, service

ASOF = pd.Timestamp("2026-12-14")


def _frames():
    stores = pd.DataFrame({"st": ["A", "B", "W"], "store_id": ["1", "2", "3"], "store_name": ["A", "B", "W"]})
    products = pd.DataFrame([
        # code, store, name, stock
        ("A", 1, "DOLO 650MG 15'S", 0), ("B", 1, "DOLO 650MG   15'S", 30), ("W", 1, "DOLO 650 TAB", 0),
        ("A", 2, "PAN 40", 0), ("B", 2, "PAN 40", 0), ("W", 2, "PAN 40", 100),
        ("A", 3, "RARE ITEM", 0), ("B", 3, "RARE ITEM", 0), ("W", 3, "RARE ITEM", 0),
        ("A", 4, "OLD STOCK", 50), ("B", 4, "OLD STOCK", 0), ("W", 4, "OLD STOCK", 0),
    ], columns=["st", "pc", "name", "stock"])
    products["mrp"], products["cost"], products["su"], products["ptype"], products["act"] = 100.0, 70.0, 1, 1, 1
    sales = pd.DataFrame([
        ("A", 1, ASOF - pd.Timedelta(days=2), 60, 30, 20, 6000, 5000),
        ("A", 2, ASOF - pd.Timedelta(days=5), 20, 10, 5, 2000, 2100),   # sold below cost
        ("A", 3, ASOF - pd.Timedelta(days=5), 3, 3, 1, 300, 200),
        ("B", 1, pd.Timestamp("2026-06-01"), 0, 0, 0, 0, 0),              # B holds DOLO, no sale in 90 days
        ("A", 4, pd.Timestamp("2026-05-01"), 0, 0, 0, 0, 0),              # A holds OLD STOCK, dead
    ], columns=["st", "pc", "last_sale", "q90", "b90", "q30", "amt90", "cost90"])
    purch = pd.DataFrame([
        ("A", 2, ASOF - pd.Timedelta(days=10), "IV", 1, "S1", 10, 0, 80.0, 100.0, 1),
        ("B", 2, ASOF - pd.Timedelta(days=12), "IV", 2, "S2", 10, 0, 70.0, 100.0, 2),
        ("A", 2, ASOF - pd.Timedelta(days=11), "IV", 3, "OWN", 10, 0, 60.0, 100.0, 3),
    ], columns=["st", "pc", "grndate", "ser", "grn", "sup", "qty", "free", "cost", "mrp", "id"])
    suppliers = pd.DataFrame({"st": ["A", "B", "A"], "sup": ["S1", "S2", "OWN"], "sname": ["ALPHA PHARMA", "BETA AGENCIES", "OUR WAREHOUSE"]})
    series = pd.DataFrame({"st": ["A", "B", "W"], "ser": ["C", "C", "D"], "n": [100, 100, 100]})
    return {"stores": stores, "products": products, "sales": sales, "purch": purch, "suppliers": suppliers, "series": series,
            "pt_last": pd.DataFrame(columns=["st", "pc", "last_bill", "last_grn"]),
            "batches": pd.DataFrame(columns=["st", "pc", "stock", "su", "cost", "exp", "last_sale"]),
            "months": pd.DataFrame({"st": ["A"], "m": [pd.Timestamp("2026-11-01")], "sale": [1000.0], "cost": [900.0]})}


def test_name_key_ignores_spacing_pack_and_form():
    assert engine.name_key("DOLO 650MG   15'S") == engine.name_key("DOLO 650MG 15'S") == "DOLO650MG"
    assert engine.name_key("PAN 40 TAB") == engine.name_key("PAN 40")


def test_run_all_rules():
    res = engine.run_all(_frames(), {"own_supplier_pattern": "OUR WAREHOUSE"}, ASOF, log=lambda m: None)
    assert res["ctx"]["wh"] == ["W"] and res["ctx"]["retail"] == ["A", "B"]
    nil = res["nil"].set_index("pc")
    assert nil.loc[1, "source"] == engine.MOVE            # B holds it and has not sold it in 90 days
    assert nil.loc[2, "source"] == engine.WAREHOUSE       # only the warehouse holds PAN 40
    assert nil.loc[3, "source"] == engine.BUY
    ageing = res["ageing"].set_index(["st", "pc"])
    assert ageing.loc[("A", 4), "band"] == engine.BANDS[2]
    rate = res["rate"]
    a = rate[(rate.st == "A") & (rate.sup == "S1")].iloc[0]
    assert a.b_cost == 70.0 and a.extra == pytest.approx(100.0)  # (80 - 70) x 10; own 60 is never the best rate
    assert rate[rate.own].extra.sum() == 0
    assert bool(a.wh_cheaper)
    assert list(res["margin"]["below"].pc) == [2]


def test_mirror_block_detected_only_when_copy_stops_selling():
    names = [f"ITEM {i}" for i in range(1200)]
    prods = pd.concat([pd.DataFrame({"st": s, "pc": range(900000, 901200), "name": names, "stock": 0}) for s in ("A", "B")])
    old, new = pd.Timestamp("2026-10-20"), ASOF
    sales = pd.concat([pd.DataFrame({"st": "A", "pc": range(900000, 900100), "last_sale": old}),
                       pd.DataFrame({"st": "B", "pc": range(900000, 900100), "last_sale": new})])
    assert engine.mirror_blocks(prods, sales) == [("A", "B", 900000, 1000000)]
    sales.loc[sales.st == "A", "last_sale"] = new                # both still sell: a shared master, not a copy
    assert engine.mirror_blocks(prods, sales) == []


def test_router_wiring(monkeypatch):
    app = FastAPI()
    app.include_router(router.router)
    app.dependency_overrides[require_super_admin] = lambda: {"username": "su", "is_super_admin": True, "role_names": ["SUPER_ADMIN"]}
    monkeypatch.setattr(router, "assert_tenant_access", lambda user, tid: None)
    seen = {}

    def fake_start(tid, user, wait, sections=None, options=None):
        seen["sections"] = sections
        return {"run_id": "R1", "status": "QUEUED", "tenant_id": tid}, True

    monkeypatch.setattr(service, "start", fake_start)
    monkeypatch.setattr(service, "get_run", lambda rid, with_paths=False: None)
    c = TestClient(app)
    r = c.post("/api/tenant-analysis/runs", json={"tenant_id": "T1", "wait_for_sync": True, "sections": ["nil", "salesman"]})
    assert r.status_code == 200 and r.json()["run"]["run_id"] == "R1" and r.json()["created"]
    assert seen["sections"] == ["nil", "salesman"]
    assert c.get("/api/tenant-analysis/runs/NOPE").status_code == 404
    assert c.get("/api/tenant-analysis/runs/NOPE/file/exe").status_code == 404


def test_pick_sections_keeps_chosen_order_and_defaults():
    assert engine.pick_sections(["margin", "NIL", "bogus", "margin"]) == ["margin", "nil"]
    assert engine.pick_sections(None) == engine.DEFAULT_SECTIONS


def test_extra_sections():
    fr = _frames()
    fr["purch"]["pp"] = 100.0
    # sister-store transfer, and a free-goods bill: 6 paid + 3 free at net 20 per received unit = 180 paid, PTR 30 x 6 = 180 -> no discount
    fr["purch"] = pd.concat([fr["purch"], pd.DataFrame([
        ("A", 3, ASOF - pd.Timedelta(days=9), "IV", 4, "SIS", 5, 0, 50.0, 100.0, 4, 50.0),
        ("A", 3, ASOF - pd.Timedelta(days=8), "IV", 5, "S3", 6, 3, 20.0, 40.0, 5, 30.0)], columns=list(fr["purch"].columns))], ignore_index=True)
    fr["suppliers"] = pd.concat([fr["suppliers"], pd.DataFrame({"st": ["A", "A"], "sup": ["SIS", "S3"], "sname": ["GROUP STORE B", "GAMMA"]})], ignore_index=True)
    fr["salesman"] = pd.DataFrame([("A", "1", "2026-11", 30, 60, 20), ("A", "2", "2026-11", 5, 6, 4), ("A", "1", "2026-10", 20, 40, 15)],
                                  columns=["st", "rep", "m", "bills", "lines", "products"])
    fr["reps"] = pd.DataFrame({"st": ["A", "A"], "rep": ["1", "2"], "rname": ["RAVI", "KUMAR"]})
    res = engine.run_all(fr, {"own_supplier_pattern": "OUR WAREHOUSE", "high_discount_pattern": "^BETA", "sister_supplier_pattern": "^GROUP STORE"}, ASOF,
                         log=lambda m: None, sections=["excess", "salesman", "suppliers", "month"])
    ex = res["excess"].set_index(["st", "pc"])
    assert ex.loc[("A", 4), "status"].startswith("No sale")          # OLD STOCK: no sale in 90 days, all excess
    assert ex.loc[("A", 4), "excess_units"] == 50
    sm = res["salesman"]["table"].set_index("salesman")
    assert sm.loc["RAVI (1)", "bills_now"] == 30 and sm.loc["RAVI (1)", "change"] == 10
    assert not sm.loc["KUMAR (2)", "listed"]                           # under 10 bills in both months
    sp = res["suppliers"]["all"].set_index("supplier")
    assert sp.loc["ALPHA PHARMA", "discount"] == pytest.approx(200.0)  # base 100 x 10 - cost 80 x 10
    assert sp.loc["ALPHA PHARMA", "hd_value"] == pytest.approx(800.0)  # BETA (high discount) also supplies PAN 40
    own = res["suppliers"]["own_label"]
    assert bool(sp.loc[own, "own"]) and sp.loc[own, "hd_value"] == 0
    assert bool(sp.loc["Sister stores", "own"]) and sp.loc["Sister stores", "purchase"] == pytest.approx(250.0)
    assert sp.loc["GAMMA", "purchase"] == pytest.approx(180.0) and sp.loc["GAMMA", "discount"] == pytest.approx(0.0)
    assert set(res["month"].st) >= {"A"}


def test_below_cost_causes():
    fr = _frames()
    ctx = engine.prepare(fr, {}, ASOF)
    below = pd.DataFrame({"st": ["A", "A"], "pc": [2, 3], "name": ["X", "Y"], "gp": [-20.0, -5.0]})
    cols = ["st", "pc", "d", "t", "ser", "bn", "bc", "qty", "mrp", "dpct", "damt", "amt", "tax", "cos", "ic", "pp", "usr"]
    lines = pd.DataFrame([
        ("A", 2, ASOF, ASOF, "C", "C1", 10, 1, 129.0, 10.0, 12.9, 110.0, 2.8, 120.0, 120.0, 91.8, "RAVI"),   # cost 120 above PTR 91.8
        ("A", 3, ASOF, ASOF, "C", "C2", 11, 1, 29.0, 18.0, 5.2, 22.6, 0.6, 25.2, 25.2, 25.2, "KUMAR"),     # 18% off, margin allows ~8.6%
    ], columns=cols)
    batches = pd.DataFrame({"st": ["A", "A"], "pc": [2, 3], "bc": [10, 11], "b_mrp": [129.0, 29.0], "b_ic": [120.0, 25.2], "b_pp": [91.8, 25.2],
                            "b_grn": [ASOF, ASOF], "b_su": [1, 1]})
    events = pd.DataFrame([("A", 2, "4", ASOF - pd.Timedelta(seconds=15), "VINOTH", "1.DoNotCheckCostInBill-No:Yes;2.CashDiscountEligibility-No:Yes;", None, "2 Fields Modified")],
                          columns=["st", "pc", "etype", "et", "usr", "descr", "tno", "status"])
    out = engine.below_cost_causes(ctx, below, {"lines": lines, "batches": batches, "events": events, "has_log": True})
    it = out["items"].set_index("pc")
    assert it.loc[2, "cause"] == "Purchase cost entry error"
    assert it.loc[3, "cause"] == "Discount above the item's margin" and "18.0% given" in it.loc[3, "why"]
    assert it.loc[2, "cost_check"].endswith("by VINOTH, 15 s before this bill") and it.loc[3, "cost_check"] == ""


def test_low_margin_bands_and_changes():
    fr = _frames()
    ctx = engine.prepare(fr, {}, ASOF)
    lm = pd.DataFrame([
        ("A", 1, 10, 8, 50, 1000.0, 1010.0, 50.0, 10.0, 10.0, 1, 30.0, 30.0, ASOF, ASOF, 0, 2),   # -1% -> negative
        ("A", 2, 10, 8, 50, 1000.0, 985.0, 80.0, 5.0, 15.0, 2, 120.0, 130.0, ASOF, ASOF, 1, 0),   # 1.5% -> 0-2
        ("A", 3, 10, 8, 50, 1000.0, 960.0, 0.0, 0.0, 0.0, 1, 10.0, 10.0, ASOF, ASOF, 0, 0),       # 4% -> 2-5
        ("A", 4, 10, 8, 50, 1000.0, 920.0, 0.0, 0.0, 0.0, 1, 10.0, 10.0, ASOF, ASOF, 0, 0),       # 8% -> 5-10
        ("B", 1, 10, 8, 50, 100.0, 120.0, 0.0, 0.0, 0.0, 1, 10.0, 10.0, ASOF, ASOF, 0, 0),        # under the minimum sale
    ], columns=["st", "pc", "lines", "bills", "qty", "amt", "cos", "disc_amt", "dmin", "dmax", "dn", "mrp_min", "mrp_max",
                "first_sale", "last_sale", "err_lines", "loss_lines"])
    assert [b[0] for b in engine.lm_bands(["below5"])] == ["neg", "0-2", "2-5"]
    assert [b[0] for b in engine.lm_bands(["upto10"])] == ["neg", "0-2", "2-5", "5-10"]
    assert [b[0] for b in engine.lm_bands(["neg", "5-10"])] == ["neg", "5-10"]
    res = engine.low_margin(ctx, lm, engine.lm_bands(["neg", "0-2"]), ASOF - pd.Timedelta(days=30), ASOF, 500)
    it = res["items"].set_index("pc")
    assert set(it.index) == {1, 2}
    assert it.loc[1, "band"] == "neg" and it.loc[2, "band"] == "0-2"
    assert it.loc[2, "mrp_billed"].startswith("120.0") and "2 rates" in it.loc[2, "discounts"]
    ev = pd.DataFrame([("A", 2, "3", ASOF, "RAVI", "Sale Price-130->120,MRP-130->120,", None)], columns=["st", "pc", "etype", "et", "usr", "descr", "tno"])
    engine.attach_changes(res, ev)
    assert res["items"].set_index("pc").loc[2, "changes"] == 1


def test_rate_change_same_supplier_by_name():
    asof = pd.Timestamp("2026-12-14")
    pu = pd.DataFrame([
        # st, pc, date, grn, supplier name, qty, free, cost, mrp, ptr
        ("A", 1, "2026-10-01", 1, "ALPHA PHARMA", 10, 0, 70.0, 100.0, 76.2),
        ("A", 1, "2026-11-01", 2, "ALPHA PHARMA PVT LTD", 10, 0, 75.0, 100.0, 76.2),   # same supplier by name, same PTR, +5
        ("A", 1, "2026-12-01", 3, "ALPHA PHARMA", 5, 0, 74.0, 100.0, 76.2),            # down 1
        ("A", 1, "2026-12-05", 4, "BETA AGENCIES", 5, 0, 90.0, 100.0, 76.2),           # other supplier: no previous bill
        ("A", 2, "2026-11-01", 5, "ALPHA PHARMA", 10, 0, 50.0, 80.0, 60.0),
        ("A", 2, "2026-12-01", 6, "ALPHA PHARMA", 10, 2, 45.0, 80.0, 60.0),            # free goods -> scheme
    ], columns=["st", "pc", "grndate", "grn", "sname", "qty", "free", "cost", "mrp", "pp"])
    pu["grndate"] = pd.to_datetime(pu.grndate)
    pu["ser"], pu["own"], pu["sister"], pu["id"] = "IV", False, False, range(len(pu))
    pu["units"] = pu.qty + pu.free
    pu["v"] = pu.units * pu.cost
    p = pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "name": ["DOLO 650", "PAN 40"], "key": ["DOLO650", "PAN40"]})
    rc = engine.rate_change({"pu": pu, "p": p, "asof": asof}).set_index("grn")
    assert set(rc.index) == {2, 3, 6}
    assert rc.loc[2, "kind"] == "Rate up, same PTR" and rc.loc[2, "impact"] == pytest.approx(50.0)
    assert rc.loc[3, "kind"] == "Rate down" and rc.loc[3, "impact"] == pytest.approx(-5.0)
    assert rc.loc[6, "kind"] == "Scheme (free goods) changed"


def test_report_options_and_periods():
    from modules.tenant_analysis import service
    st = {"nil_min_bills": 4, "section_opts": {"nil": {"recent_days": 20}, "rate": {"period": {"from": "2026-10-01", "to": "2026-10-31"}},
                                               "month": {"period": {"from": "2026-11", "to": "2026-07"}}}}
    assert engine.sopt(st, "nil", "min_bills", 3) == 4 and engine.sopt(st, "nil", "recent_days", 30) == 20
    assert engine.period(st, "rate", ASOF) == (pd.Timestamp("2026-10-01").date(), pd.Timestamp("2026-10-31").date())
    f, t = engine.period({}, "rate", pd.Timestamp("2026-12-15"), 90)
    assert (t - f).days == 89
    assert engine.month_span(st, "month") == (pd.Period("2026-07", "M"), pd.Period("2026-11", "M"))
    clean = service.clean_section_opts({"nil": {"top_n": "12", "bogus": 1, "title": " Nil list "}, "lowmargin": {"bands": ["upto10"]},
                                        "unknown": {"x": 1}, "salesman": {"month_a": "2026-11-05"}})
    assert clean == {"nil": {"top_n": 12, "title": "Nil list"}, "lowmargin": {"bands": ["neg", "0-2", "2-5", "5-10"]},
                     "salesman": {"month_a": "2026-11"}}


def test_period_presets_and_clean():
    from modules.tenant_analysis import service
    a = pd.Timestamp("2026-12-17")
    assert engine.preset_range("last_31_days", a) == (pd.Timestamp("2026-11-17"), a)
    assert engine.preset_range("last_month", a) == (pd.Timestamp("2026-11-01"), pd.Timestamp("2026-11-30"))
    assert engine.preset_range("last_fy", pd.Timestamp("2026-02-10")) == (pd.Timestamp("2024-04-01"), pd.Timestamp("2025-03-31"))
    st = {"section_opts": {"month": {"period": {"preset": "last_3_months"}}}}
    assert engine.month_span(st, "month", a) == (pd.Period("2026-09", "M"), pd.Period("2026-11", "M"))
    assert engine.period({}, "nil", a, 31) == (pd.Timestamp("2026-11-17").date(), a.date())
    clean = service.clean_section_opts({"nil": {"period": {"preset": "last_month"}, "today": False, "in_xlsx": False, "in_pdf": True},
                                        "rate": {"period": {"preset": "bogus"}}})
    assert clean == {"nil": {"period": {"preset": "last_month"}, "today": False, "in_xlsx": False}}
    assert engine.shown_in(clean, "nil", "pdf") is True
    assert engine.shown_in({"section_opts": clean}, "nil", "xlsx") is False


def test_stock_runs_and_nil_period():
    d = pd.Timestamp
    # today's stock 0; sold out on 05-12, refilled 09-12 (+10), sold out again 14-12 (-10)
    mv = pd.DataFrame({"st": ["A"] * 4, "pc": [1] * 4, "d": [d("2026-12-01"), d("2026-12-05"), d("2026-12-09"), d("2026-12-14")],
                       "q": [-2.0, -3.0, 10.0, -10.0]})
    items = pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "stock": [0, 0]})
    # month anchors: Nov opening 5 / closing 5 (no Nov movement), Dec opening 5 / closing = today's 0
    op = pd.DataFrame({"st": ["A", "A"], "pc": [1, 1], "m": [d("2026-11-01"), d("2026-12-01")], "o": [5.0, 5.0], "c": [5.0, 0.0]})
    runs = engine.stock_runs(mv, items, op, d("2026-11-20"), d("2026-12-17"))
    r1 = runs[runs.pc == 1].reset_index(drop=True)
    assert list(r1.start) == [d("2026-12-05"), d("2026-12-14")] and list(r1.end) == [d("2026-12-08"), d("2026-12-17")]
    assert list(r1.refilled) == [True, False] and r1.known.all() and r1.ok.all()
    r2 = runs[runs.pc == 2].iloc[0]            # no movement and no stock: at zero for the whole window, start unknown
    assert r2.start == d("2026-11-01") and not r2.known
    # a purchase keyed in loose units: Dec lines no longer give the month's closing stock -> the run is not checked
    bad = engine.stock_runs(mv.assign(q=[-2.0, -3.0, 100.0, -10.0]), items, op, d("2026-11-20"), d("2026-12-17"))
    assert not bad[bad.pc == 1].ok.any() if len(bad[bad.pc == 1]) else True
    p = pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "name": ["X", "Y"], "key": ["X", "Y"], "stock": [0, 0], "b90": [30, 2],
                      "q90": [90.0, 2.0], "amt90": [900.0, 20.0]})
    ctx = {"p": p, "asof": d("2026-12-17"), "retail": ["A"], "k": pd.DataFrame({"k_stock": [0, 0]}, index=pd.MultiIndex.from_tuples([("A", "X"), ("A", "Y")]))}
    x = engine.nil_period(ctx, runs, d("2026-12-01"), d("2026-12-17"), min_bills=6, min_days=1).set_index("pc")
    assert x.attrs["unchecked"].empty
    assert list(x.index) == [1]                # item 2 sells too rarely
    assert x.loc[1, "nil_days"] == 4 + 4 and x.loc[1, "times"] == 2 and x.loc[1, "refill_days"] == 4
    assert x.loc[1, "frequent"] and x.loc[1, "now_nil"] and x.loc[1, "lost_value"] > 0
    n = engine.nil_since(pd.DataFrame({"st": ["A"], "pc": [1]}), runs, d("2026-12-17"), d("2026-11-20"))
    assert n.nil_days.iloc[0] == 3 and not n.nil_more.iloc[0]
    assert engine.sup_short("R.P.P.AGENCIES") == "RPP" and engine.sup_short("SRI MURUGAN MEDICAL AGENCIES") == "Sri Murugan"


def test_category_regular_customers_and_discount_gap():
    assert engine.category("NAN PRO 2 500G", 1) == "Baby food"
    assert engine.category("BANDAGE 10CM", 1) == "Surgical/devices"
    assert engine.category("CHANDRIKA SOAP", 0) == "Non-pharma"
    assert engine.category("DOLO 650", 1) == "Pharma"
    res = engine.run_all(_frames(), {"own_supplier_pattern": "OUR WAREHOUSE"}, ASOF, log=lambda m: None)
    ctx = res["ctx"]
    cats = engine.categories(ctx, res["ageing"])
    assert set(cats["by_store"].cat) == {"Pharma"}
    d = lambda n: ASOF - pd.Timedelta(days=n)
    rb = pd.DataFrame([
        ("A", 1, "C11", "RAVI", "", 4, 240, 60, 60, 2400.0, d(70), d(10)),          # 60 every 20 days, A holds 0
        ("A", 1, "NCASH|", "CASH", "", 9, 90, 10, 10, 900.0, d(80), d(5)),          # generic name
        ("A", 1, "C12", "NATHAN MEDICALS S", "", 5, 50, 10, 10, 500.0, d(80), d(5)),  # own group
        ("A", 2, "C13", "BIG HOSPITAL", "", 3, 900, 300, 300, 9000.0, d(60), d(4)),  # bulk buyer
        ("A", 3, "NMEENA|DR X", "MEENA", "DR X", 5, 10, 2, 2, 300.0, d(170), d(120)),  # lapsed while at zero
    ], columns=["st", "pc", "ck", "cname", "dname", "visits", "qty", "mx", "mn", "amt", "first_visit", "last_visit"])
    um = engine.unmet_needs(dict(ctx, own=__import__("re").compile(r"^NATHAN MEDICALS?\b", 2)), rb)
    assert list(um["rows"].ck) == ["C11"] and um["rows"].iloc[0].usual == 60 and um["rows"].iloc[0].gap == 20
    assert list(um["bulk"].ck) == ["C13"] and list(um["lapsed"].ck) == ["NMEENA|DR X"]
    dg = engine.discount_gap(res["rate"].assign(pp=100.0))
    assert dg["items"].loss.sum() == pytest.approx(100.0) and dg["items"].iloc[0].best_disc == pytest.approx(30.0)


def test_discount_kinds_generic_rates_and_customer_items():
    d = lambda n: ASOF - pd.Timedelta(days=n)
    row = lambda st, pc, sname, cost, mrp=100.0, pp=50.0, units=10: dict(
        st=st, pc=pc, name="GEN TAB", key="GENTAB", mrpk=mrp, mrp=mrp, mon=d(5).to_period("M"), tier="WH" if st == "W" else "RT",
        sname=sname, cost=cost, pp=pp, units=units, qty=units, free=0, v=cost * units, grn=1, grndate=d(5), entry_err=False, own=False)
    rate = pd.DataFrame([row("A", 1, "SUP ONE", 30.0), row("B", 1, "SUP TWO", 25.0), row("A", 1, "SUP TWO PVT LTD", 28.0), row("W", 1, "SUP W", 20.0)])
    best = rate[rate.tier == "RT"].sort_values("cost").iloc[0]
    rate["b_cost"], rate["b_st"], rate["b_sname"] = best.cost, best.st, best.sname
    rate["extra"] = ((rate.cost - rate.b_cost).clip(lower=0) * rate.units).where(rate.tier == "RT", 0)
    rate["kind"] = ["Another store bought cheaper", "", "Same store, cheaper elsewhere", ""]
    dg = engine.discount_gap(rate)
    # SUP TWO PVT LTD = SUP TWO: one firm under two names counts as the same supplier
    assert sorted(dg["lines"].why) == ["Another supplier gave more (another store)", "Same supplier, better rate on another bill"]
    assert dg["lines"].extra.sum() == pytest.approx(80.0)
    p = pd.DataFrame({"st": ["A", "B", "W"], "pc": [1, 1, 1], "ptype": [1, 1, 1]})
    g = engine.generic_rates(rate, p, ["A", "B"], ["W"])
    it = g["items"].iloc[0]
    assert it.low_cost == 25.0 and it.low_st == "B" and it.wh_cost == 20.0
    assert it.loss == pytest.approx(80.0) and it.wh_save == pytest.approx(100 + 50 + 80)
    ctx = {"asof": ASOF, "retail": ["A"], "p": pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "name": ["RARE INJ", "DOLO"], "stock": [5, 50],
                                                              "value": [900.0, 500.0], "last_sold": [d(100), d(1)], "l_any": [d(200), d(3)], "ptype": [1, 1]})}
    cb = pd.DataFrame([("A", 1, "C1", "RAVI", "DR X", 3, 6, 600.0, d(220), d(130)), ("A", 2, "C2", "MEENA", "", 2, 4, 40.0, d(20), d(2))],
                      columns=["st", "pc", "ck", "cname", "dname", "visits", "qty", "amt", "first_visit", "last_visit"])
    tot = pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "tot_qty": [6, 400], "tot_bills": [3, 300]})
    first = pd.DataFrame({"st": ["A", "A"], "pc": [1, 2], "first_in": [d(225), d(900)]})
    ci = engine.customer_items(ctx, cb, tot, first)["rows"]
    assert list(ci.pc) == [1] and ci.iloc[0].status == "Customer stopped" and ci.iloc[0].brought_in
