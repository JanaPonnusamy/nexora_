"""MediQ Monthly Sales Analysis -> Compare Months, for the reports: the payload of the live backend ReportService.compare (what MediQ calls)
plus the screen's own derived figures (monthlySalesView.js compareRow / compareTotals / compareSummary, ported line for line), so a report page
shows exactly the numbers of MediQ's "Download report image (A4)".

fetch(svc, tenant, "2025-04", "2026-11") -> payload    (needs the backend imported; compare_data.py does it)
view(payload) -> {"network", "internal", "total", "summary", "growers", "best", "worst"}    (pure, no backend)"""
import calendar
import datetime as dt

INTERNAL_STORE_CODES = {"NMW"}          # monthlySalesView.js INTERNAL_STORE_CODES


def fetch(svc, tenant, month_a, month_b, source="NEXORA"):
    return svc.compare(tenant, month_a, month_b, source)


def effective_days(month):
    y, m = int(month[:4]), int(month[5:7])
    today = dt.date.today()
    if (y, m) == (today.year, today.month):
        return max(today.day, 1)
    return calendar.monthrange(y, m)[1]


def growth(a, b):
    a, b = float(a or 0), float(b or 0)
    if a == 0:
        return 0.0 if b == 0 else 100.0
    return (b - a) / abs(a) * 100


def paid_up_pct(stock, pending):
    s = float(stock or 0)
    return 0.0 if s == 0 else (s - float(pending or 0)) / s * 100


def _f(r, k):
    return float(r.get(k) or 0)


def compare_row(r, ma, mb):
    if r.get("Status") != "Success":
        return r
    avg_a, avg_b = _f(r, "SalesA") / effective_days(ma), _f(r, "SalesB") / effective_days(mb)
    return {**r, "AvgDailySalesA": avg_a, "AvgDailySalesB": avg_b, "AvgDailySalesGrowthPercent": growth(avg_a, avg_b),
            "SalesDelta": _f(r, "SalesB") - _f(r, "SalesA"), "StockDelta": _f(r, "StockB") - _f(r, "StockA"),
            "PendingDelta": _f(r, "PendingB") - _f(r, "PendingA"), "PaidUpDelta": _f(r, "PaidUpStockPercentB") - _f(r, "PaidUpStockPercentA")}


def compare_totals(rows, ma, mb):
    ok = [r for r in rows if r.get("Status") == "Success"]
    t = {k: sum(_f(r, k) for r in ok) for k in ("SalesA", "SalesB", "StockA", "StockB", "PendingA", "PendingB", "PendingNMWA", "PendingNMWB")}
    avg_a, avg_b = t["SalesA"] / effective_days(ma), t["SalesB"] / effective_days(mb)
    return {**t, "StoresIncluded": len(ok), "SalesDelta": t["SalesB"] - t["SalesA"], "SalesGrowthPercent": growth(t["SalesA"], t["SalesB"]),
            "AvgDailySalesA": avg_a, "AvgDailySalesB": avg_b, "AvgDailySalesGrowthPercent": growth(avg_a, avg_b),
            "StockDelta": t["StockB"] - t["StockA"], "StockGrowthPercent": growth(t["StockA"], t["StockB"]), "PendingDelta": t["PendingB"] - t["PendingA"],
            "PaidUpStockPercentA": paid_up_pct(t["StockA"], t["PendingA"]), "PaidUpStockPercentB": paid_up_pct(t["StockB"], t["PendingB"]),
            "PaidUpDelta": paid_up_pct(t["StockB"], t["PendingB"]) - paid_up_pct(t["StockA"], t["PendingA"]),
            "WorkingCapitalImpact": (t["StockB"] - t["StockA"]) + (t["PendingA"] - t["PendingB"])}


def compare_summary(network, internal):
    stores = [r for r in network if r.get("Status") == "Success"]
    wh = [r for r in internal if r.get("Status") == "Success"]

    def side(k):
        stock_stores, stock_wh = sum(_f(r, f"Stock{k}") for r in stores), sum(_f(r, f"Stock{k}") for r in wh)
        owed = sum(_f(r, f"PendingNMW{k}") for r in stores)
        pend_stores, pend_wh = sum(_f(r, f"Pending{k}") for r in stores) - owed, sum(_f(r, f"Pending{k}") for r in wh)
        return dict(stockStores=stock_stores, stockWh=stock_wh, stock=stock_stores + stock_wh, owedNmw=owed, pendStores=pend_stores, pendWh=pend_wh,
                    pending=pend_stores + pend_wh, net=stock_stores + stock_wh - pend_stores - pend_wh, sales=sum(_f(r, f"Sales{k}") for r in stores))

    a, b = side("A"), side("B")
    return {"a": a, "b": b, "profit": b["net"] - a["net"], "profitPercent": growth(a["net"], b["net"])}


# MonthlySalesPage.jsx SUMMARY_ROWS: (label, key, bold, bad = a rise is bad)
SUMMARY_ROWS = [("Closing stock - stores", "stockStores", False, False), ("Closing stock - warehouse (NMW)", "stockWh", False, False),
                ("Total stock", "stock", True, False), ("Supplier pending - stores (NMW dues treated as paid)", "pendStores", False, True),
                ("Supplier pending - warehouse (NMW)", "pendWh", False, True), ("Total supplier pending", "pending", True, True),
                ("Net position (stock - pending)", "net", True, False)]


def view(payload, sort="SalesGrowthPercent"):
    ma, mb = payload["month_a"], payload["month_b"]
    rows = [compare_row(r, ma, mb) for r in payload["stores"]]
    ok = [r for r in rows if r.get("Status") == "Success"]
    internal = lambda r: str(r.get("StoreCode") or "").strip().upper() in INTERNAL_STORE_CODES
    network = sorted([r for r in ok if not internal(r)], key=lambda r: -(r.get(sort) or 0))
    wh = [r for r in ok if internal(r)]
    return {"month_a": ma, "month_b": mb, "network": network, "internal": wh, "failed": [r for r in rows if r.get("Status") != "Success"],
            "total": compare_totals(network, ma, mb), "summary": compare_summary(network, wh),
            "growers": sum(1 for r in network if (r.get("SalesGrowthPercent") or 0) > 0),
            "best": network[0] if network else None, "worst": network[-1] if network else None}
