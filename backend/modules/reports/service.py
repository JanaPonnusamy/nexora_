"""Reports service — dispatches a report key to its repository query and shapes
the result into a uniform ``ReportResult`` (ordered columns with alignment/format
metadata + optional summary row) that the frontend renders with one generic grid.

Read-only. No business logic lives here beyond assembling totals rows that the
legacy WinForms reports showed.
"""

from decimal import Decimal

from fastapi import HTTPException

from modules.reports import repository as repo
from modules.reports import mock_data


# --- Column metadata ------------------------------------------------------
# Per-report: column_key -> (label, align, format). Columns not listed fall back
# to an inferred alignment. format: money (2dp) | int | date | None.
_MONEY = "money"
_INT = "int"
_DATE = "date"

_META = {
    "stock-adj": {
        "SNo": ("S.No", "center", None),
        "ProductName": ("Product", "left", None),
        "TotalQuantity": ("Qty", "right", _INT),
        "Expirydate": ("Expiry", "center", _DATE),
        "SaleUnit": ("Unit", "center", None),
        "PurchasePrice": ("PTR", "right", _MONEY),
        "MRP": ("MRP", "right", _MONEY),
        "Amount": ("Amount", "right", _MONEY),
        "SeriesName": ("Type", "left", None),
    },
    "sales-discount": {
        "Discount": ("Discount", "center", None),
        "Amount": ("Amount", "right", _MONEY),
        "Percentage": ("%", "right", _INT),
    },
    "margin": {
        "SeriesName": ("Series", "left", None),
        "TotalTransactionAmount": ("Sales", "right", _INT),
        "TotalItemCost": ("Cost", "right", _INT),
        "TotalQuantity": ("Qty", "right", _INT),
        "NumberOfBills": ("Bills", "right", _INT),
        "ProfitValue": ("Profit", "right", _INT),
        "MarginPercentage": ("Margin %", "right", _INT),
    },
    "daily-margin": {
        "ReportDate": ("Date", "left", None),
        "C_Bills": ("C", "right", _MONEY),
        "M_Bills": ("M", "right", _MONEY),
        "R_Bills": ("R", "right", _MONEY),
        "W_Bills": ("W", "right", _MONEY),
        "Other_Txn": ("Other", "right", _MONEY),
        "TransactionAmount": ("Sales", "right", _MONEY),
        "TotalItemCost": ("Cost", "right", _MONEY),
        "ProfitValue": ("Profit", "right", _MONEY),
        "C_Margin_Pct": ("C Margin %", "right", _MONEY),
    },
    "non-moving": {
        "SupplierName": ("Supplier", "left", None),
        "SubLocation": ("Location", "left", None),
        "ProductCode": ("Code", "left", None),
        "ProductName": ("Product", "left", None),
        "TotalStock": ("Stock", "right", _INT),
        "Batch_Stock": ("Batch Stk", "right", _INT),
        "StripQty": ("Strips", "right", _INT),
        "ExpiryDate": ("Expiry", "center", _DATE),
        "SaleUnit": ("Unit", "right", _INT),
        "PurchasePrice": ("PTR", "right", _MONEY),
        "MRP": ("MRP", "right", _MONEY),
        "UnitDesc": ("Desc", "left", None),
        "LastBillDate": ("Last Sale", "center", _DATE),
        "LastGRNDate": ("Last GRN", "center", _DATE),
        "SalesAge": ("Sale Age", "right", _INT),
        "PurAge": ("Pur Age", "right", _INT),
    },
    "expiry-pending-supplier": {
        "SupplierName": ("Supplier", "left", None),
        "Acks": ("Acks", "right", _INT),
        "GivenQty": ("Given Qty", "right", _INT),
        "ReceivedQty": ("Received Qty", "right", _INT),
        "PendingQty": ("Pending Qty", "right", _INT),
        "GivenValue": ("Given Value", "right", _MONEY),
        "ReceivedValue": ("Received Value", "right", _MONEY),
        "BalanceValue": ("Balance", "right", _MONEY),
    },
    "expiry-not-claimed": {
        "SupplierName": ("Supplier", "left", None),
        "ProductCode": ("Code", "left", None),
        "ProductName": ("Product", "left", None),
        "Batch": ("Batch", "left", None),
        "ExpiryDate": ("Expiry", "center", _DATE),
        "AckNumber": ("Ack No", "left", None),
        "AckDate": ("Ack Date", "center", _DATE),
        "Qty": ("Qty", "right", _INT),
        "Free": ("Free", "right", _INT),
        "Rate": ("Rate", "right", _MONEY),
        "MRP": ("MRP", "right", _MONEY),
        "Value": ("Value", "right", _MONEY),
        "DaysPending": ("Days", "right", _INT),
        "Remarks": ("Remarks", "left", None),
    },
}
_META["purchased-not-sold"] = _META["non-moving"]
_META["purchase-contribution"] = {
    "SerialNo": ("S.No", "center", _INT),
    "SuppName": ("Supplier", "left", None),
    "NoOfInv": ("Invoices", "right", _INT),
    "InvAmt": ("Invoice Amt", "right", _INT),
    "DiscAmt": ("Discount Amt", "right", _INT),
    "DiscPct": ("Disc %", "right", _INT),
    "SuppCon%": ("Contribution %", "right", _INT),
}

_META["daily-sales"] = {
    "ReportDate": ("Date", "left", None), "Bills": ("Bills", "right", _INT), "Sales": ("Sales", "right", _MONEY),
    "Returns": ("Returns", "right", _MONEY), "Discount": ("Discount", "right", _MONEY), "Cash": ("Cash", "right", _MONEY),
    "Card": ("Card", "right", _MONEY), "Credit": ("Credit", "right", _MONEY),
    "CancelledBills": ("Cancelled", "right", _INT), "CancelledAmount": ("Cancelled Amt", "right", _MONEY),
    "NetSales": ("Net Sales", "right", _MONEY),
}
_META["userwise-sales"] = {
    "UserName": ("User", "left", None), "Bills": ("Bills", "right", _INT), "Qty": ("Qty", "right", _INT),
    "Sales": ("Sales", "right", _MONEY), "Discount": ("Discount", "right", _MONEY), "Cost": ("Cost", "right", _MONEY),
    "Profit": ("Profit", "right", _MONEY), "MarginPct": ("Margin %", "right", _MONEY),
}
_META["doctorwise-sales"] = {
    "Doctor": ("Doctor", "left", None), "Bills": ("Bills", "right", _INT), "Sales": ("Sales", "right", _MONEY),
    "Discount": ("Discount", "right", _MONEY), "Items": ("Items", "right", _INT),
}
_META["abc-analysis"] = {
    "Rank": ("#", "center", _INT), "ProductCode": ("Code", "left", None), "ProductName": ("Product", "left", None),
    "Qty": ("Qty", "right", _INT), "Value": ("Value", "right", _MONEY), "SharePct": ("Share %", "right", _MONEY),
    "CumulativePct": ("Cumulative %", "right", _MONEY), "Class": ("Class", "center", None),
}
_META["stock-out"] = {
    "ProductCode": ("Code", "left", None), "ProductName": ("Product", "left", None),
    "SupplierName": ("Supplier", "left", None), "SubLocation": ("Location", "left", None),
    "Stock": ("Stock", "right", _INT), "SoldQty": ("Sold Qty", "right", _INT), "LastSale": ("Last Sale", "center", _DATE),
}
_META["purchase-register"] = {
    "GrnDate": ("GRN Date", "left", None), "GrnNo": ("GRN No", "left", None), "Supplier": ("Supplier", "left", None),
    "InvoiceNo": ("Invoice", "left", None), "InvoiceDate": ("Inv Date", "left", None), "Items": ("Items", "right", _INT),
    "Gross": ("Gross", "right", _MONEY), "Discount": ("Discount", "right", _MONEY), "Tax": ("Tax", "right", _MONEY),
    "InvoiceAmount": ("Invoice Amt", "right", _MONEY), "MarginPct": ("Margin %", "right", _MONEY),
}

# key -> (procedure, kind, summed columns). kind: range = (tenant, store, from, to); days = (tenant, store, days)
_PROC_REPORTS = {
    "daily-sales": ("rpt.usp_DailySalesSummary", "range",
                    ["Bills", "Sales", "Returns", "Discount", "Cash", "Card", "Credit", "CancelledBills", "CancelledAmount", "NetSales"], "ReportDate"),
    "userwise-sales": ("rpt.usp_UserwiseSales", "range", ["Bills", "Qty", "Sales", "Discount", "Cost", "Profit"], "UserName"),
    "doctorwise-sales": ("rpt.usp_DoctorwiseSales", "range", ["Bills", "Sales", "Discount", "Items"], "Doctor"),
    "abc-analysis": ("rpt.usp_AbcAnalysis", "range", ["Qty", "Value"], "ProductName"),
    "purchase-register": ("rpt.usp_PurchaseRegister", "range", ["Items", "Gross", "Discount", "Tax", "InvoiceAmount"], "Supplier"),
    "stock-out": ("rpt.usp_StockOut", "days", ["SoldQty"], "ProductName"),
}


# --- Report catalog -------------------------------------------------------

_CATALOG = [
    {"key": "stock-adj", "label": "Stock Adjustment", "group": "Sales", "needs_date_range": True},
    {"key": "sales-discount", "label": "Sales (Discount)", "group": "Sales", "needs_date_range": True},
    {"key": "monthly-sales", "label": "Monthly Sales", "group": "Sales", "needs_date_range": True},
    {"key": "margin", "label": "Margin", "group": "Margin", "needs_date_range": True},
    {"key": "daily-margin", "label": "Daily Margin", "group": "Margin", "needs_date_range": True},
    {"key": "non-moving", "label": "Non Moving", "group": "Stock", "needs_dwell_days": True, "needs_supplier": True},
    {"key": "purchased-not-sold", "label": "Purchased Not Sold", "group": "Stock", "needs_dwell_days": True, "needs_supplier": True},
    {"key": "purchase-contribution", "label": "Purchase Contribution", "group": "Purchase", "needs_date_range": True},
    {"key": "eyrus-7day", "label": "EYRUS (7-Day Sales)", "group": "Sales", "needs_division": True},
    {"key": "daily-sales", "label": "Daily Sales Summary", "group": "Sales", "needs_date_range": True},
    {"key": "userwise-sales", "label": "User-wise Sales", "group": "Sales", "needs_date_range": True},
    {"key": "doctorwise-sales", "label": "Doctor-wise Sales", "group": "Sales", "needs_date_range": True},
    {"key": "abc-analysis", "label": "ABC Analysis", "group": "Stock", "needs_date_range": True},
    {"key": "stock-out", "label": "Stock Out (sold, now nil)", "group": "Stock", "needs_dwell_days": True},
    {"key": "purchase-register", "label": "Purchase Register", "group": "Purchase", "needs_date_range": True},
    {"key": "expiry-pending-supplier", "label": "Expiry Pending (Supplier-wise)", "group": "Expiry", "needs_date_range": True, "needs_supplier": True},
    {"key": "expiry-not-claimed", "label": "Expiry Not Claimed (Product-wise)", "group": "Expiry", "needs_supplier": True},
]
_TITLES = {c["key"]: c["label"] for c in _CATALOG}


def catalog():
    return {"reports": _CATALOG}


def suppliers(tenant_id, store_id, query, limit=30):
    try:
        rows = repo.search_suppliers(tenant_id, store_id, query, limit)
    except Exception:
        rows = []
    if not rows:
        rows = mock_data.get_mock_suppliers(query, limit)
    return {"suppliers": rows}


def non_moving_highlights(tenant_id, store_id, dwell_days, min_pur_age, limit):
    try:
        cols, rows = repo.non_moving_highlights(tenant_id, store_id, dwell_days, min_pur_age, limit)
    except Exception:
        cols, rows = [], []
    if not rows:
        cols, rows = mock_data.get_mock_non_moving(dwell_days)
        rows = rows[:limit]
    return _result("non-moving", cols, rows, None)


def non_moving_totals(tenant_id, store_id, sales_age=90, grn_age=10):
    """Store non-moving / expiry valuation summary for the NM bar readout.
    Returns cost+tax value buckets and their share of total in-stock value."""
    try:
        row = repo.non_moving_totals(tenant_id, store_id, sales_age, grn_age)
    except Exception:
        row = {}
    stock = float(row.get("StockValue") or 0)
    nm = float(row.get("NmValue") or 0)
    ex = float(row.get("ExValue") or 0)
    pct = lambda part: round((part / stock) * 100, 1) if stock > 0 else 0.0
    return {
        "store_id": store_id,
        "stock_value": round(stock, 2),
        "nm_value": round(nm, 2),
        "ex_value": round(ex, 2),
        "nm_pct": pct(nm),
        "ex_pct": pct(ex),
        "nm_items": int(row.get("NmItems") or 0),
        "total_items": int(row.get("TotalItems") or 0),
    }


# --- Helpers --------------------------------------------------------------

def _num(v):
    if v is None:
        return 0
    if isinstance(v, Decimal):
        return v
    return v


def _build_columns(report_key, col_names):
    """Ordered column meta; unlisted columns infer a right/left alignment."""
    meta = _META.get(report_key, {})
    out = []
    for name in col_names:
        if name in meta:
            label, align, fmt = meta[name]
        else:
            label, align, fmt = name, "left", None
        out.append({"key": name, "label": label, "align": align, "format": fmt})
    return out


def _sum(rows, key):
    total = Decimal(0)
    for r in rows:
        v = r.get(key)
        if v is not None:
            total += Decimal(str(v))
    return total


# --- Dispatch -------------------------------------------------------------

def run(report_key, tenant_id, store_id, from_date=None, to_date=None,
        dwell_days=None, supplier_code=None, division_code=None, live_only=False):
    if not tenant_id or not store_id:
        raise HTTPException(status_code=400, detail="tenant_id and store_id are required")

    if report_key in _PROC_REPORTS:
        proc, kind, sum_cols, label_col = _PROC_REPORTS[report_key]
        if kind == "range":
            if not (from_date and to_date):
                raise HTTPException(status_code=400, detail="from and to dates are required")
            params = (tenant_id, store_id, from_date, to_date)
        else:
            params = (tenant_id, store_id, int(dwell_days or 90))
        cols, rows = repo.exec_proc(proc, params)
        summary = None
        if rows and sum_cols:
            summary = {label_col: "Total", **{c: _sum(rows, c) for c in sum_cols}}
        return _result(report_key, cols, rows, summary)

    if report_key == "monthly-sales":
        return _monthly(tenant_id, store_id, from_date, to_date)

    if report_key in ("stock-adj", "sales-discount", "margin", "daily-margin"):
        if not (from_date and to_date):
            raise HTTPException(status_code=400, detail="from and to dates are required")
        fn = {
            "stock-adj": repo.stock_adj,
            "sales-discount": repo.sales_discount,
            "margin": repo.margin,
            "daily-margin": repo.daily_margin,
        }[report_key]
        try:
            cols, rows = fn(tenant_id, store_id, from_date, to_date)
        except Exception:
            cols, rows = [], []

        # Fallback to realistic mock data when database tables are empty
        if not rows and not live_only:
            mock_fn = {
                "stock-adj": mock_data.get_mock_stock_adj,
                "sales-discount": mock_data.get_mock_sales_discount,
                "margin": mock_data.get_mock_margin,
                "daily-margin": mock_data.get_mock_daily_margin,
            }[report_key]
            cols, rows = mock_fn(from_date, to_date)

        summary = _summary_for(report_key, rows)
        return _result(report_key, cols, rows, summary)

    if report_key in ("non-moving", "purchased-not-sold"):
        if dwell_days is None:
            raise HTTPException(status_code=400, detail="dwell_days is required")
        fn = repo.non_moving if report_key == "non-moving" else repo.purchased_not_sold
        try:
            cols, rows = fn(tenant_id, store_id, dwell_days, supplier_code or None)
        except Exception:
            cols, rows = [], []

        # Fallback to realistic mock data when empty
        if not rows and not live_only:
            mock_fn = mock_data.get_mock_non_moving if report_key == "non-moving" else mock_data.get_mock_purchased_not_sold
            cols, rows = mock_fn(dwell_days, supplier_code or None)

        return _result(report_key, cols, rows, None)

    if report_key in ("expiry-pending-supplier", "expiry-not-claimed"):
        # Date range is optional for both (defaults to all outstanding).
        fn = (repo.expiry_pending_supplier if report_key == "expiry-pending-supplier"
              else repo.expiry_not_claimed)
        try:
            cols, rows = fn(tenant_id, store_id, from_date, to_date, supplier_code or None)
        except Exception:
            cols, rows = [], []
        if not rows and not live_only:
            mock_fn = (mock_data.get_mock_expiry_pending_supplier
                       if report_key == "expiry-pending-supplier"
                       else mock_data.get_mock_expiry_not_claimed)
            cols, rows = mock_fn(supplier_code or None)
        summary = _summary_for(report_key, rows)
        return _result(report_key, cols, rows, summary)

    if report_key == "eyrus-7day":
        try:
            cols, rows = repo.eyrus_7day(tenant_id, store_id, (division_code or "").strip())
        except Exception:
            cols, rows = [], []

        if not rows and not live_only:
            cols, rows = mock_data.get_mock_eyrus_7day(division_code or "")

        return _result(report_key, cols, rows, None)

    if report_key == "purchase-contribution":
        if not (from_date and to_date):
            raise HTTPException(status_code=400, detail="from and to dates are required")
        cols, rows = repo.purchase_contribution(tenant_id, store_id, from_date, to_date)
        rows, summary = _contribution_rows(rows)
        return _result(report_key, ["SerialNo", "SuppName", "NoOfInv", "InvAmt", "DiscAmt", "DiscPct", "SuppCon%"],
                       rows, summary)

    raise HTTPException(status_code=404, detail=f"Unknown report '{report_key}'")


def _result(report_key, cols, rows, summary):
    return {
        "report": report_key,
        "title": _TITLES.get(report_key, report_key),
        "columns": _build_columns(report_key, cols),
        "rows": rows,
        "summary": summary,
    }


def _summary_for(report_key, rows):
    if not rows:
        return None
    if report_key == "stock-adj":
        return {"ProductName": "Total",
                "TotalQuantity": _sum(rows, "TotalQuantity"),
                "Amount": _sum(rows, "Amount")}
    if report_key == "margin":
        cost = _sum(rows, "TotalItemCost")
        profit = _sum(rows, "ProfitValue")
        return {"SeriesName": "Total",
                "TotalTransactionAmount": _sum(rows, "TotalTransactionAmount"),
                "TotalItemCost": cost,
                "TotalQuantity": _sum(rows, "TotalQuantity"),
                "NumberOfBills": _sum(rows, "NumberOfBills"),
                "ProfitValue": profit,
                "MarginPercentage": int((profit / cost * 100)) if cost else 0}
    if report_key == "daily-margin":
        cost = _sum(rows, "TotalItemCost")
        cbills = _sum(rows, "C_Bills")
        return {"ReportDate": "Total",
                "C_Bills": cbills, "M_Bills": _sum(rows, "M_Bills"),
                "R_Bills": _sum(rows, "R_Bills"), "W_Bills": _sum(rows, "W_Bills"),
                "Other_Txn": _sum(rows, "Other_Txn"),
                "TransactionAmount": _sum(rows, "TransactionAmount"),
                "TotalItemCost": cost, "ProfitValue": _sum(rows, "ProfitValue"),
                "C_Margin_Pct": round(float(cbills / cost * 100), 2) if cost else 0}
    if report_key == "expiry-pending-supplier":
        return {"SupplierName": "Total",
                "Acks": _sum(rows, "Acks"),
                "GivenQty": _sum(rows, "GivenQty"),
                "ReceivedQty": _sum(rows, "ReceivedQty"),
                "PendingQty": _sum(rows, "PendingQty"),
                "GivenValue": _sum(rows, "GivenValue"),
                "ReceivedValue": _sum(rows, "ReceivedValue"),
                "BalanceValue": _sum(rows, "BalanceValue")}
    if report_key == "expiry-not-claimed":
        return {"SupplierName": "Total",
                "Qty": _sum(rows, "Qty"),
                "Free": _sum(rows, "Free"),
                "Value": _sum(rows, "Value")}
    return None


# --- Monthly (dynamic pivot: day rows x series columns) -------------------

def _monthly(tenant_id, store_id, from_date, to_date):
    if not (from_date and to_date):
        raise HTTPException(status_code=400, detail="from and to dates are required")
    try:
        _, flat = repo.monthly_sales(tenant_id, store_id, from_date, to_date)
    except Exception:
        flat = []

    if not flat:
        _, flat = mock_data.get_mock_monthly_sales(from_date, to_date)

    # Distinct series (ordered) become columns; each date becomes a row.
    series = sorted({(r.get("SeriesName") or "").strip() for r in flat if r.get("SeriesName")})
    by_date = {}
    for r in flat:
        d = r.get("ReportDate")
        s = (r.get("SeriesName") or "").strip()
        amt = Decimal(str(r.get("Amount") or 0))
        row = by_date.setdefault(d, {})
        row[s] = row.get(s, Decimal(0)) + amt

    rows = []
    totals = {s: Decimal(0) for s in series}
    grand = Decimal(0)
    for d in sorted(k for k in by_date if k is not None):
        row = {"Date": d.strftime("%d.%m.%y") if hasattr(d, "strftime") else str(d)}
        line_total = Decimal(0)
        for s in series:
            v = by_date[d].get(s, Decimal(0))
            row[s] = v
            totals[s] += v
            line_total += v
        row["Total"] = line_total
        grand += line_total
        rows.append(row)

    summary = {"Date": "Total"}
    for s in series:
        summary[s] = totals[s]
    summary["Total"] = grand

    columns = [{"key": "Date", "label": "Date", "align": "left", "format": None}]
    for s in series:
        columns.append({"key": s, "label": s, "align": "right", "format": _MONEY})
    columns.append({"key": "Total", "label": "Total", "align": "right", "format": _MONEY})

    return {"report": "monthly-sales", "title": _TITLES["monthly-sales"],
            "columns": columns, "rows": rows, "summary": summary}


def _contribution_rows(rows):
    """Legacy rule: suppliers under 1% of purchases collapse into one
    "Others" row; Others' share is 100 - the listed suppliers' shares."""
    kept, others = [], {"NoOfInv": 0, "InvAmt": Decimal(0), "DiscAmt": Decimal(0), "DiscSum": Decimal(0), "n": 0}
    for r in rows:
        pct = Decimal(str(r.get("SuppContribPct") or 0))
        if pct > 1:
            kept.append({
                "SerialNo": r["SerialNo"], "SuppName": r["SuppName"], "NoOfInv": r["NoOfInv"],
                "InvAmt": round(Decimal(str(r["InvAmt"] or 0))), "DiscAmt": round(Decimal(str(r["DiscAmt"] or 0))),
                "DiscPct": round(Decimal(str(r["DiscPct"] or 0))), "SuppCon%": round(pct),
            })
        else:
            others["NoOfInv"] += int(r["NoOfInv"] or 0)
            others["InvAmt"] += Decimal(str(r["InvAmt"] or 0))
            others["DiscAmt"] += Decimal(str(r["DiscAmt"] or 0))
            others["DiscSum"] += Decimal(str(r["DiscPct"] or 0))
            others["n"] += 1
    if not rows:
        return [], None
    listed = sum(Decimal(str(k["SuppCon%"])) for k in kept)
    if others["n"]:
        kept.append({
            "SerialNo": 0, "SuppName": "Others", "NoOfInv": others["NoOfInv"],
            "InvAmt": round(others["InvAmt"]), "DiscAmt": round(others["DiscAmt"]),
            "DiscPct": round(others["DiscSum"] / others["n"]), "SuppCon%": 100 - listed,
        })
    summary = {
        "SuppName": "Total", "NoOfInv": sum(int(k["NoOfInv"]) for k in kept),
        "InvAmt": sum(k["InvAmt"] for k in kept), "DiscAmt": sum(k["DiscAmt"] for k in kept),
        "DiscPct": round(sum(Decimal(str(k["DiscPct"])) for k in kept) / len(kept)), "SuppCon%": 100,
    }
    return kept, summary


def _fy_start(to_date):
    """1 April of the financial year that `to_date` (YYYY-MM-DD) falls in."""
    from datetime import date
    try:
        d = date.fromisoformat(to_date)
    except ValueError:
        d = date.today()
    return date(d.year if d.month >= 4 else d.year - 1, 4, 1).isoformat()


def supplier_overview(tenant_id, store_id, from_date, to_date, nm_days=90, expiry_days=90):
    """Key report: supplier-wise stock, sales, margin on sale, plus stock aging
    (non-moving, expiring within N days, already expired). Values at cost;
    stock also at MRP. Expiry returns to the supplier for the financial year
    to date: given / received at cost and MRP, loss = given - received at cost."""
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id is required")
    if not (from_date and to_date):
        raise HTTPException(status_code=400, detail="from and to dates are required")
    expiry_from = _fy_start(to_date)
    _, raw = repo.supplier_overview(tenant_id, store_id or None, from_date, to_date, nm_days, expiry_days,
                                    expiry_from=expiry_from, expiry_to=to_date)
    f = lambda v: float(v or 0)
    pct = lambda part, whole: round(part / whole * 100, 2) if whole else 0.0
    rows = []
    for r in raw:
        stock, sales, cost = f(r["StockValue"]), f(r["Sales"]), f(r["SalesCost"])
        nm, soon, gone = f(r["NonMovingValue"]), f(r["ExpiringValue"]), f(r["ExpiredValue"])
        out = f(r["Outstanding"])
        eg_c, eg_m = f(r.get("ExpiryGivenCost")), f(r.get("ExpiryGivenMrp"))
        er_c, er_m = f(r.get("ExpiryReceivedCost")), f(r.get("ExpiryReceivedMrp"))
        if not (stock or sales or out or eg_c):
            continue
        rows.append({
            "Supplier": r["Supplier"], "Items": int(r["Items"] or 0),
            "StockValue": round(stock, 2), "StockMrpValue": round(f(r.get("StockMrpValue")), 2),
            "Sales": round(sales, 2),
            "Margin": round(sales - cost, 2), "MarginPercent": pct(sales - cost, sales),
            "NonMovingValue": round(nm, 2), "NonMovingPercent": pct(nm, stock),
            "ExpiryGivenCost": round(eg_c, 2), "ExpiryGivenMrp": round(eg_m, 2),
            "ExpiryReceivedCost": round(er_c, 2), "ExpiryReceivedMrp": round(er_m, 2),
            "ExpiryLossCost": round(eg_c - er_c, 2),
            "ExpiringValue": round(soon, 2), "ExpiringPercent": pct(soon, stock),
            "ExpiredValue": round(gone, 2), "ExpiredPercent": pct(gone, stock),
            "AtRiskValue": round(nm + soon + gone, 2), "AtRiskPercent": pct(nm + soon + gone, stock),
            "Outstanding": round(out, 2), "PendingInvoices": int(r["PendingInvoices"] or 0),
            "PaidUpStock": round(stock - out, 2),
            "StockToSalesDays": round(stock / sales * ((_days_between(from_date, to_date))), 1) if sales else None,
        })
    rows.sort(key=lambda x: x["StockValue"], reverse=True)
    t = lambda k: round(sum(x[k] for x in rows), 2)
    stock_t, sales_t, margin_t = t("StockValue"), t("Sales"), t("Margin")
    totals = {
        "Supplier": "Total", "Items": sum(x["Items"] for x in rows),
        "StockValue": stock_t, "StockMrpValue": t("StockMrpValue"),
        "Sales": sales_t, "Margin": margin_t, "MarginPercent": pct(margin_t, sales_t),
        "ExpiryGivenCost": t("ExpiryGivenCost"), "ExpiryGivenMrp": t("ExpiryGivenMrp"),
        "ExpiryReceivedCost": t("ExpiryReceivedCost"), "ExpiryReceivedMrp": t("ExpiryReceivedMrp"),
        "ExpiryLossCost": t("ExpiryLossCost"),
        "NonMovingValue": t("NonMovingValue"), "NonMovingPercent": pct(t("NonMovingValue"), stock_t),
        "ExpiringValue": t("ExpiringValue"), "ExpiringPercent": pct(t("ExpiringValue"), stock_t),
        "ExpiredValue": t("ExpiredValue"), "ExpiredPercent": pct(t("ExpiredValue"), stock_t),
        "AtRiskValue": t("AtRiskValue"), "AtRiskPercent": pct(t("AtRiskValue"), stock_t),
        "Outstanding": t("Outstanding"), "PendingInvoices": sum(x["PendingInvoices"] for x in rows),
        "PaidUpStock": t("PaidUpStock"),
    }
    return {
        "success": True, "scope": "store" if store_id else "all-stores",
        "from": from_date, "to": to_date, "nm_days": int(nm_days), "expiry_days": int(expiry_days),
        "expiry_from": expiry_from, "expiry_to": to_date,
        "rows": rows, "totals": totals,
    }


def _days_between(from_date, to_date):
    from datetime import date
    try:
        return max((date.fromisoformat(to_date) - date.fromisoformat(from_date)).days + 1, 1)
    except ValueError:
        return 1


# ---------------------------------------------------------------------------
# Supplier Stock & Sales  (stock value, sales, margin, sales contribution)
# ---------------------------------------------------------------------------

_OTHERS_MIN_SHARE = 1.0   # % of sales at/below which a supplier folds into "Others"


def _sss_row(name, items, stock, sales, cost, total_sales):
    return {
        "Supplier": name, "Items": int(items),
        "StockValue": round(stock, 2), "Sales": round(sales, 2),
        "Margin": round(sales - cost, 2),
        "MarginPercent": round((sales - cost) / sales * 100, 2) if sales else 0.0,
        "SalesShare": round(sales / total_sales * 100, 2) if total_sales else 0.0,
    }


def _sss_view(key, label, acc, with_stores=None):
    """acc: {supplier: [items, stock, sales, cost]} -> ranked rows + totals."""
    total_sales = sum(v[2] for v in acc.values())
    rows = []
    for name, (items, stock, sales, cost) in acc.items():
        r = _sss_row(name, items, stock, sales, cost, total_sales)
        if with_stores is not None:
            r["stores"] = with_stores.get(name, [])
        rows.append(r)
    rows.sort(key=lambda r: (r["Sales"], r["StockValue"]), reverse=True)
    for i, r in enumerate(rows, 1):
        r["Rank"] = i
    totals = _sss_row("Total", sum(v[0] for v in acc.values()), sum(v[1] for v in acc.values()),
                      total_sales, sum(v[3] for v in acc.values()), total_sales)
    totals["SalesShare"] = 100.0 if total_sales else 0.0
    return {"key": key, "label": label, "totals": totals, "rows": rows}


def group_others(rows, top_n=30, show_all=False):
    """Fold suppliers outside the top N, or at/below 1% of sales, into one
    'Others (n suppliers)' row. show_all keeps every supplier on its own row."""
    if show_all:
        return rows
    keep = [r for r in rows if r["Rank"] <= top_n and r["SalesShare"] > _OTHERS_MIN_SHARE]
    rest = [r for r in rows if r not in keep]
    if not rest:
        return keep
    f = lambda k: sum(r[k] for r in rest)
    sales, margin = f("Sales"), f("Margin")
    return keep + [{
        "Supplier": f"Others ({len(rest)} suppliers)", "Items": int(f("Items")),
        "StockValue": round(f("StockValue"), 2), "Sales": round(sales, 2), "Margin": round(margin, 2),
        "MarginPercent": round(margin / sales * 100, 2) if sales else 0.0,
        "SalesShare": round(f("SalesShare"), 2), "Rank": None, "IsOthers": True, "members": rest,
    }]


def supplier_stock_sales(tenant_id, store_id, from_date, to_date, scope="whole", mode="abstract"):
    """scope: store (one store) | whole (all stores combined) | both (whole + each store).
    mode: abstract (supplier rows) | details (adds the per-store split on every
    supplier of the whole view). Rows come back fully ranked; callers fold the
    tail into Others with group_others()."""
    if not tenant_id:
        raise HTTPException(status_code=400, detail="tenant_id is required")
    if not (from_date and to_date):
        raise HTTPException(status_code=400, detail="from and to dates are required")
    if scope == "store" and not store_id:
        raise HTTPException(status_code=400, detail="store_id is required for store scope")
    _, raw = repo.supplier_stock_sales(tenant_id, store_id if scope == "store" else None, from_date, to_date)

    from services.store_service import StoreService
    names = {str(s.store_id).upper(): (s.store_code, s.store_name) for s in StoreService().get_by_tenant(tenant_id)}
    f = lambda v: float(v or 0)

    per_store, whole, by_supplier = {}, {}, {}
    for r in raw:
        sid = str(r["StoreId"]).upper()
        items, stock, sales, cost = int(r["Items"] or 0), f(r["StockValue"]), f(r["Sales"]), f(r["SalesCost"])
        if not (stock or sales):
            continue
        for acc in (per_store.setdefault(sid, {}), whole):
            a = acc.setdefault(r["Supplier"], [0, 0.0, 0.0, 0.0])
            a[0] += items; a[1] += stock; a[2] += sales; a[3] += cost
        by_supplier.setdefault(r["Supplier"], []).append((sid, items, stock, sales, cost))

    store_sales = {sid: sum(v[2] for v in acc.values()) for sid, acc in per_store.items()}
    split = None
    if mode == "details" and scope != "store":
        split = {
            sup: sorted(
                (dict(_sss_row(names.get(sid, (sid, sid))[0], items, stock, sales, cost, store_sales[sid]), StoreId=sid)
                 for sid, items, stock, sales, cost in lst),
                key=lambda x: x["Sales"], reverse=True)
            for sup, lst in by_supplier.items()
        }

    views = []
    if scope in ("whole", "both"):
        views.append(_sss_view("whole", "Whole tenant (all stores)", whole, split))
    if scope in ("store", "both"):
        for sid in sorted(per_store, key=lambda s: names.get(s, (s, s))[0]):
            code, nm = names.get(sid, (sid, sid))
            views.append(_sss_view(sid, f"{code} - {nm}" if nm and nm != code else code, per_store[sid]))
    return {
        "success": True, "scope": scope, "mode": mode, "from": from_date, "to": to_date,
        "top_n": 30, "others_min_share": _OTHERS_MIN_SHARE, "views": views,
    }
