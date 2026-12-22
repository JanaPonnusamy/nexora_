"""Stock Analysis order qty engine (owner 2026-12-22): orders follow store
sales, a non-moving product is never ordered, a fast mover never goes nil."""
from modules.supplier_purchase_analysis import qty_engine as Q


def store(code, stock, s30, s90, b30, b90, mx):
    return {"store_code": code, "stock": stock, "s30": s30, "s90": s90, "bills30": b30, "bills90": b90,
            "maxbill90": mx, "last_sale": None}


def test_classes():
    assert Q.store_class(20, 60, 5) == "FAST"
    assert Q.store_class(3, 8, 5) == "REGULAR"
    assert Q.store_class(0, 2, 5) == "SLOW"
    assert Q.store_class(0, 0, 5) == "NON_MOVING"
    assert Q.store_class(0, 0, 0) == "NO_SALE"


def test_bulk_bill_left_out_of_rate():
    # 10 bills of 2 and one of 200 in 90 days: rate from the regular sales.
    assert round(Q.daily_rate(10, 220, 5, 11, 200), 2) == round(max(10 / 30, 20 / 90), 2)


def test_non_moving_never_ordered():
    plan = Q.plan_product([store("NMA", 40, 0, 0, 0, 0, 0), store("NMC", 0, 0, 0, 0, 0, 0)], 0, 10)
    assert plan["order_qty"] == 0 and plan["class"] == "NON_MOVING"
    assert "not ordered" in plan["analysis"]


def test_fast_mover_never_nil_and_warehouse_first():
    # NMC sells 9 a day (30 bills), 5 left -> nil risk; 10-day cover = 90 -> need 85.
    plan = Q.plan_product([store("NMC", 5, 270, 810, 30, 90, 20), store("NMA", 30, 30, 90, 10, 30, 4)], 20, 10)
    nmc = next(r for r in plan["stores"] if r["store_code"] == "NMC")
    assert nmc["class"] == "FAST" and nmc["need"] == 85
    assert "NIL_RISK" in plan["flags"]
    # NMA regular, 1 a day, 15-day cover = 15, stock 30 -> 0. Warehouse 20 first.
    assert plan["total_need"] == 85 and plan["order_qty"] == 70  # 65 rounded up to packs of 10


def test_warehouse_covers():
    plan = Q.plan_product([store("NMS", 2, 30, 90, 10, 30, 3)], 100, 10)
    assert plan["order_qty"] == 0 and "WAREHOUSE_COVERS" in plan["flags"]


def test_slow_mover_keeps_one_biggest_bill():
    # 2 bills in 90 days, biggest 3, stock 1 -> target 3 (not more than 90-day sales 4).
    plan = Q.plan_product([store("NMG", 1, 0, 4, 0, 2, 3)], 0, 1)
    assert plan["stores"][0]["need"] == 2 and plan["order_qty"] == 2


def test_ordering_for_the_warehouse_covers_every_store_30_days():
    # This screen's rule: NMW's own (short) sales history is not used; every
    # selling store is covered 30 days from its sales, less NMW stock.
    # NMV sells 9.4 a day, holds 58 -> 282 - 58 = 224; NMA holds 63 days -> 0.
    stores = [store("NMA", 733, 762, 1640, 58, 122, 600), store("NMV", 58, 282, 846, 40, 120, 10)]
    wh = {"store_code": "NMW", "stock": 99, "s30": 0, "s90": 0, "bills30": 0, "bills90": 0, "maxbill90": 0}
    plan = Q.plan_product(stores, 0, 10, {"warehouse": 30}, wh)
    nmv = next(r for r in plan["stores"] if r["store_code"] == "NMV")
    assert nmv["cover_days"] == 30 and nmv["need"] == 224
    assert plan["order_qty"] == 130  # 224 - 99 = 125 -> 13 packs of 10
    assert "NMW stocks every store for 30 days" in plan["analysis"]


def test_warehouse_order_is_the_store_shortfall():
    wh = {"store_code": "NMW", "stock": 0, "s30": 0, "s90": 0, "bills30": 0, "bills90": 0, "maxbill90": 0}
    plan = Q.plan_product([store("NMS", 2, 30, 90, 10, 30, 3)], 0, 10, None, wh)
    assert plan["order_qty"] == 30  # 1 a day x 30 - 2 = 28 -> 3 packs


def test_warehouse_keeps_its_own_despatch_cover():
    # ACEFLAM-P (in strips): stores are stocked, NMW sends ~4.7 a day and
    # holds 99 -> 30 days = 141 -> order 42 (owner: "ACEFLAM-P still 0").
    stores = [store("NMG", 14.4, 18.7, 54, 21, 67, 3)]
    wh = {"store_code": "NMW", "stock": 99, "s30": 141, "s90": 300, "bills30": 20, "bills90": 40, "maxbill90": 10}
    plan = Q.plan_product(stores, 0, 1, {"warehouse": 30}, wh)
    assert plan["order_qty"] == 42 and plan["class"] == "FAST"


def test_no_sale_at_the_warehouse_is_new_not_non_moving():
    wh = {"store_code": "NMW", "stock": 20, "s30": 0, "s90": 0, "bills30": 0, "bills90": 0, "maxbill90": 0}
    plan = Q.plan_product([], 0, 1, {"warehouse": 30}, wh)
    assert plan["class"] == "NEW" and plan["order_qty"] == 0 and "NEW" in plan["flags"]
    assert "new product" in plan["analysis"]


def test_wholesale_box_qty():
    # owner: fast 42 -> 50, 124 -> 150; under 10 kept; slow/regular kept low.
    assert Q.box_round(42, True)[0] == 50
    assert Q.box_round(124, True)[0] == 150
    assert Q.box_round(124, False)[0] == 100
    assert Q.box_round(7, True)[0] == 7
    assert Q.box_round(12, False)[0] == 10
    # usual purchase lot 100: 85 fast -> 100; 42 fast stays a box of 50.
    assert Q.box_round(85, True, 100) == (100.0, "usual purchase lot 100")
    assert Q.box_round(42, True, 100)[0] == 50
    assert Q.box_round(110, False, 100)[0] == 100
