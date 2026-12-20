from datetime import date, timedelta

import pandas as pd

from modules.legacy_order import sister_stock_guard as G
from modules.legacy_order import supplier_portal as SP
from modules.procurement import nonmoving_network as N
from modules.tenant_analysis import engine as E


def _holding(**kw):
    row = {"can_give": True, "class": "NON_MOVING", "free_qty": 30.0, "stock": 30.0, "cost_value": 600.0}
    row.update(kw)
    return row


def test_gives_needs_not_moving_a_whole_pack_and_value():
    assert G.gives(_holding(), 10)
    assert not G.gives(_holding(**{"class": "OVERSTOCK"}), 10)  # still sells there
    assert not G.gives(_holding(free_qty=8.0), 10)  # less than one pack spare
    assert not G.gives(_holding(cost_value=150.0), 10)  # Rs150 of spare stock < MIN_VALUE
    assert not G.gives(_holding(can_give=False), 10)


def test_guard_days_lets_very_slow_stock_give():
    today = date.today()
    facts = [{"store_id": "S1", "product_code": "11", "product_name": "X", "stock": 3,
              "window_sales_qty": 3, "last_sale_date": today - timedelta(days=75),
              "last_purchase_date": today - timedelta(days=200)}]
    meta = {"S1": {"store_code": "NMS", "store_name": "NMS"}}
    plain = N._holding_rows(facts, {}, {}, meta, 18)
    guard = N._holding_rows(facts, {}, {}, meta, 18, guard_days=60)
    assert plain[0]["class"] == "VERY_SLOW" and not plain[0]["can_give"]
    assert guard[0]["can_give"] and guard[0]["free_qty"] == 2.0


def test_blocked_message_names_the_store_and_days():
    info = {"product_name": "STATOR 10MG", "stores": [
        {"store_code": "NMV", "free_packs": 3, "days_since_sale": 280},
        {"store_code": "NMA", "free_packs": 1, "days_since_sale": None}]}
    msg = G.blocked_message(info)
    assert "NMV 3 packs (280 days no sale)" in msg and "NMA 1 pack (never sold)" in msg


def test_override_needs_a_known_reason():
    info = {"stores": [], "tenant_id": None, "order_id": 1, "product_code": 1, "product_name": "X",
            "order_packs": 1, "sale_unit": 1}
    for bad in ("", "MAYBE"):
        try:
            G.record_override("NMC", info, "9", "SUP", bad, "", "pm")
        except ValueError:
            continue
        raise AssertionError("an unknown reason must be refused")
    try:
        G.record_override("NMC", info, "9", "SUP", "OTHER", "no", "pm")
    except ValueError as exc:
        assert "reason" in str(exc)
    else:
        raise AssertionError("OTHER needs a written reason")


def test_whatsapp_number_cleaning_and_firm_key():
    assert SP.clean_whatsapp("+91 98426 83539") == "9842683539"
    assert SP.clean_whatsapp("098426 83539") == "9842683539"
    assert SP.clean_whatsapp("") == ""
    try:
        SP.clean_whatsapp("12345")
    except ValueError:
        pass
    else:
        raise AssertionError("a short number must be refused")
    assert SP.name_key("~S.K. Agency") == SP.name_key("SK AGENCY")


def test_sister_buys_counts_only_idle_sister_stock():
    asof = pd.Timestamp("2026-12-17")
    p = pd.DataFrame([
        # NMC buys DOLO; NMS holds it unsold 120 days (Rs1,800); NMA sells it (not counted)
        {"st": "NMC", "pc": 1, "key": "DOLO650", "name": "DOLO 650", "stock": 0, "value": 0.0, "last_sold": asof},
        {"st": "NMS", "pc": 7, "key": "DOLO650", "name": "DOLO 650", "stock": 60, "value": 1800.0, "last_sold": asof - pd.Timedelta(days=120)},
        {"st": "NMA", "pc": 3, "key": "DOLO650", "name": "DOLO 650", "stock": 60, "value": 1800.0, "last_sold": asof - pd.Timedelta(days=2)},
    ])
    pu = pd.DataFrame([{"st": "NMC", "pc": 1, "ser": "IV", "qty": 100, "own": False, "sister": False,
                        "grndate": asof - pd.Timedelta(days=10), "v": 3000.0, "units": 100, "sname": "SUP A"}])
    batches = pd.DataFrame([{"st": "NMS", "pc": 7, "stock": 60, "su": 1, "cost": 30.0, "exp": asof + pd.Timedelta(days=60)}])
    ctx = {"p": p, "pu": pu, "retail": ["NMA", "NMC", "NMS"], "asof": asof, "fr": {"batches": batches}}
    out = E.sister_buys(ctx, (asof - pd.Timedelta(days=89)).date(), asof.date(), 60, 500)
    it = out["items"]
    assert len(it) == 1 and it.iloc[0].st == "NMC"
    assert it.iloc[0].transfer == 1800.0 and "NMS" in it.iloc[0].others and "NMA" not in it.iloc[0].others
    ex = out["expiry"]
    assert len(ex) == 1 and ex.iloc[0].st == "NMS" and ex.iloc[0].near_val == 1800.0


def test_switched_off_by_default_nothing_moves_or_blocks(monkeypatch):
    monkeypatch.setattr(G, "get_settings", lambda: {"auto_transfer": False, "block_assign": False})
    monkeypatch.setattr(G.service, "is_warehouse_store", lambda store: False)
    monkeypatch.setattr(G, "get_run", lambda store: {"status": None, "enabled": False})
    started = []
    monkeypatch.setattr(G.threading, "Thread", lambda *a, **k: started.append(k))
    assert not G.auto_transfer_on() and not G.block_assign_on()
    assert G.start_run("NMC")["enabled"] is False
    G.after_order_generated("NMC")
    assert started == []
    assert G.blocked_codes("NMC", [1, 2]) == set()


def test_unreadable_settings_count_as_off(monkeypatch):
    def boom():
        raise RuntimeError("db down")
    monkeypatch.setattr(G, "get_settings", boom)
    assert G.auto_transfer_on() is False and G.block_assign_on() is False

