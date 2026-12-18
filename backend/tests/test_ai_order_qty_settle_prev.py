import datetime as dt

import numpy as np
import pandas as pd

from modules.ai_order_qty import model as M
from modules.ai_order_qty import service as S


def _settle(skip_ok):
    # 2 loose packs, stock 30 covers the biggest day (5): the low-qty skip case.
    return M.settle([2.0], [2.0], [30.0], [0.0], [0.0], [1.0], [1.0], [5.0], [False], skip_ok)


def test_low_qty_skips_only_when_previous_decisions_agree():
    assert _settle([True])[0][0] == 0 and _settle([True])[1][0] == 3
    assert _settle([False])[0][0] == 2 and _settle([False])[1][0] == 0
    assert _settle(None)[0][0] == 0  # no decision data: old behaviour


def test_previous_decisions_counts_pm_orders_in_the_last_week():
    today = dt.datetime(2026, 12, 16)
    lines = pd.DataFrame({
        "pc": [1, 1, 2, 3, 1],
        "OrderId": [20261214120000, 20261215120000, 20261215120000, 20261201120000, 20261216120000],
        "order_ts": pd.to_datetime(["2026-12-14 12:00", "2026-12-15 12:00", "2026-12-15 12:00",
                                    "2026-12-01 12:00", "2026-12-16 12:00"]),
        "OrQty": [0, 3, 0, 5, 2],
        "OrSupplier": ["", "ABC", " ", "ABC", "ABC"],
        "is_current": [False, False, False, False, True],
    })
    prev = S._previous_decisions(lines, today, np.array([1, 2, 3, 4]))
    assert prev[0] == [2, 1, 0]   # in 2 orders, PM ordered once, 0 days ago (15th 12:00 vs 16th 00:00)
    assert prev[1] == [1, 0, -1]  # in 1 order, never ordered -> skip allowed
    assert prev[2] == [0, 0, -1]  # older than a week: nothing to go by
    assert prev[3] == [0, 0, -1]
