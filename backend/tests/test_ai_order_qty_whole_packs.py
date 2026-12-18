import numpy as np

from modules.ai_order_qty import model as M


def test_topup_uses_whole_pack_median():
    # GALACT POWDER at NMV 2026-12-18: stock 2 lasts 22 days, the last bills
    # were 1 and 2 (median 1.5) -> the top-up is 2, never 1.5.
    qty, rule, _ = M.stock_topup(np.array([4.0]), np.array([0.09]), np.array([2.0]), np.array([0.0]),
                                 np.array([1.0]), np.array([0.0]), np.array([1.5]), np.array([2.0]))
    assert qty[0] == 2.0
    assert float(qty[0]).is_integer()


def test_topup_median_below_half_keeps_one():
    qty, rule, _ = M.stock_topup(np.array([4.0]), np.array([0.09]), np.array([2.0]), np.array([0.0]),
                                 np.array([1.0]), np.array([0.0]), np.array([0.5]), np.array([1.0]))
    assert qty[0] == 1.0 and rule[0] == 1
