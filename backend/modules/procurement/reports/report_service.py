import logging
from collections import defaultdict
from datetime import datetime
from calendar import monthrange

from fastapi import HTTPException

from modules.procurement.reports import repository
from modules.procurement.reports.aggregation_service import AggregationService

logger = logging.getLogger(__name__)


class ReportService:
    FALLBACK_SOURCE = "NEXORA"
    # The warehouse books its store despatches in the TO (transfer-out) series,
    # which ProductTrans keeps out of SaleValue. Its report counts them as sales
    # (GP is still sales - cost on the Control Report rule, TO excluded).
    WAREHOUSE_CODES = {"NMW"}

    @staticmethod
    def _normalize_source(source):
        normalized = (source or "NEXORA").strip().upper()
        return "STORE_DB" if normalized == "STORE_DB" else "NEXORA"

    @staticmethod
    def _days_in_month(month_key):
        year, month = (month_key or "").split("-")
        return monthrange(int(year), int(month))[1]

    def _run_with_store_fallback(self, store, operation, *args, source="NEXORA"):
        normalized_source = self._normalize_source(source)
        try:
            result = operation(*args, normalized_source)
            return result, normalized_source
        except Exception:
            if normalized_source != "STORE_DB":
                raise
            logger.warning(
                "Falling back to %s for store %s (%s)",
                self.FALLBACK_SOURCE,
                store.get("store_name"),
                store.get("store_code"),
                exc_info=True,
            )
            result = operation(*args, self.FALLBACK_SOURCE)
            return result, self.FALLBACK_SOURCE

    def build_store_monthly_report(self, tenant_id, store_id, from_month, to_month, source="NEXORA"):
        try:
            product_rows = repository.product_monthly_summary(
                tenant_id, store_id, from_month, to_month, source
            )
            supplier_rows = repository.supplier_monthly_summary(
                tenant_id, store_id, from_month, to_month, source
            )
            supplier_lookup = {row["MonthOfStatistics"]: row for row in supplier_rows}
            store = repository.store_by_id(tenant_id, store_id)
            is_warehouse = bool(store) and str(store.get("store_code") or "").strip().upper() in self.WAREHOUSE_CODES

            bill_totals = {}
            if is_warehouse:
                try:
                    bill_totals = repository.warehouse_bill_totals(tenant_id, store_id, from_month, to_month)
                except Exception:
                    logger.warning("Warehouse bill totals unavailable", exc_info=True)

            results = []
            for product_row in product_rows:
                month = product_row["MonthOfStatistics"]
                if is_warehouse:
                    product_row = dict(product_row)
                    transfer_out = AggregationService.safe_float(product_row.get("TransferOutValue"))
                    net_sales = AggregationService.safe_float(product_row.get("Sales"))
                    # Sales = bill totals (tax incl.) with the TO bills, as the
                    # third-party sales summary shows; GP keeps the net figure.
                    key = (month.year, month.month) if hasattr(month, "year") else (int(str(month)[:4]), int(str(month)[5:7]))
                    product_row["Sales"] = bill_totals.get(key, net_sales + transfer_out)
                    product_row["TOInSales"] = transfer_out
                    product_row["GPSales"] = net_sales
                final_row = AggregationService.merge_product_supplier(
                    product_row,
                    supplier_lookup.get(month),
                )
                final_row["MonthOfStatistics"] = month
                results.append(final_row)
            return results
        except Exception:
            logger.exception("Store monthly report failed")
            raise

    def build_store_summary(self, store, from_month, to_month, source="NEXORA"):
        try:
            rows, actual_source = self._run_with_store_fallback(
                store,
                self.build_store_monthly_report,
                store["tenant_id"],
                store["store_id"],
                from_month,
                to_month,
                source=source,
            )
            totals = AggregationService.calculate_totals(rows)
            totals["Store"] = store["store_name"]
            totals["StoreCode"] = store["store_code"]
            totals["StoreId"] = store["store_id"]
            totals["Status"] = "Success"
            totals["Source"] = actual_source
            return totals
        except Exception as exc:
            logger.exception("Store summary failed")
            return {
                "Store": store.get("store_name"),
                "StoreCode": store.get("store_code"),
                "StoreId": store.get("store_id"),
                "Status": "Failed",
                "Error": str(exc),
                "Sales": 0,
                "Purchase": 0,
                "PurchaseReturn": 0,
                "ClosingStock": 0,
                "PendingAmount": 0,
                "PendingInvoices": 0,
                "GP": 0,
                "GPPercent": 0,
                "PurchaseSalesRatio": 0,
                "StockPendingRatio": 0,
                "Source": self._normalize_source(source),
            }

    def build_multi_store_summary(self, tenant_id, from_month, to_month, source="NEXORA"):
        stores = repository.active_stores(tenant_id)
        return [self.build_store_summary(store, from_month, to_month, source) for store in stores]

    def build_dashboard_totals(self, store_summary_rows):
        totals = defaultdict(float)
        for row in store_summary_rows:
            totals["Sales"] += row.get("Sales", 0)
            totals["Purchase"] += row.get("Purchase", 0)
            totals["ClosingStock"] += row.get("ClosingStock", 0)
            totals["PendingAmount"] += row.get("PendingAmount", 0)
            totals["PendingInvoices"] += row.get("PendingInvoices", 0)
            totals["GP"] += row.get("GP", 0)
        sales = totals["Sales"]
        totals["GPPercent"] = 0 if sales == 0 else round((totals["GP"] / sales) * 100, 2)
        return dict(totals)

    def dashboard(self, tenant_id, from_month, to_month, source="NEXORA"):
        if not tenant_id:
            raise HTTPException(status_code=400, detail="tenant_id is required")
        if not from_month or not to_month:
            raise HTTPException(status_code=400, detail="from_month and to_month are required")
        normalized_source = self._normalize_source(source)
        summary = self.build_multi_store_summary(tenant_id, from_month, to_month, normalized_source)
        return {
            "success": True,
            "source": normalized_source,
            "kpi": self.build_dashboard_totals(summary),
            "stores": summary,
        }

    def build_store_compare(self, store, month_a, month_b, source="NEXORA"):
        try:
            rows_a, source_a = self._run_with_store_fallback(
                store,
                self.build_store_monthly_report,
                store["tenant_id"],
                store["store_id"],
                month_a,
                month_a,
                source=source,
            )
            rows_b, source_b = self._run_with_store_fallback(
                store,
                self.build_store_monthly_report,
                store["tenant_id"],
                store["store_id"],
                month_b,
                month_b,
                source=source,
            )
            totals_a = AggregationService.calculate_totals(rows_a)
            totals_b = AggregationService.calculate_totals(rows_b)
            compare = AggregationService.calculate_compare(totals_a, totals_b)
            compare["AvgDailySalesA"] = round(
                totals_a["Sales"] / max(self._days_in_month(month_a), 1), 2
            )
            compare["AvgDailySalesB"] = round(
                totals_b["Sales"] / max(self._days_in_month(month_b), 1), 2
            )
            compare["AvgDailySalesGrowthPercent"] = AggregationService.growth_percent(
                compare["AvgDailySalesA"],
                compare["AvgDailySalesB"],
            )
            compare["Store"] = store["store_name"]
            compare["StoreCode"] = store["store_code"]
            compare["StoreId"] = store["store_id"]
            compare["Status"] = "Success"
            compare["Source"] = source_a if source_a == source_b else self.FALLBACK_SOURCE
            return compare
        except Exception as exc:
            logger.exception("Store compare failed")
            return {
                "Store": store.get("store_name"),
                "StoreCode": store.get("store_code"),
                "StoreId": store.get("store_id"),
                "Status": "Failed",
                "Error": str(exc),
                "Source": self._normalize_source(source),
            }

    def _build_compare_summary(self, rows, month_a, month_b):
        totals = {
            "SalesA": 0.0,
            "SalesB": 0.0,
            "StockA": 0.0,
            "StockB": 0.0,
            "PendingA": 0.0,
            "PendingB": 0.0,
            "PendingNMWA": 0.0,
            "PendingNMWB": 0.0,
        }
        ok_rows = [row for row in rows if row.get("Status") == "Success"]
        for row in ok_rows:
            for key in totals:
                totals[key] += float(row.get(key) or 0)

        compare = AggregationService.calculate_compare(
            {"Sales": totals["SalesA"], "ClosingStock": totals["StockA"], "PendingAmount": totals["PendingA"], "PendingNMW": totals["PendingNMWA"]},
            {"Sales": totals["SalesB"], "ClosingStock": totals["StockB"], "PendingAmount": totals["PendingB"], "PendingNMW": totals["PendingNMWB"]},
        )
        compare["StoresIncluded"] = len(ok_rows)
        compare["AvgDailySalesA"] = round(totals["SalesA"] / max(self._days_in_month(month_a), 1), 2)
        compare["AvgDailySalesB"] = round(totals["SalesB"] / max(self._days_in_month(month_b), 1), 2)
        compare["AvgDailySalesGrowthPercent"] = AggregationService.growth_percent(
            compare["AvgDailySalesA"],
            compare["AvgDailySalesB"],
        )
        compare["WorkingCapitalImpact"] = round(
            (totals["StockB"] - totals["StockA"]) + (totals["PendingA"] - totals["PendingB"]),
            2,
        )
        return compare

    def compare(self, tenant_id, month_a, month_b, source="NEXORA"):
        if not tenant_id:
            raise HTTPException(status_code=400, detail="tenant_id is required")
        if not month_a or not month_b:
            raise HTTPException(status_code=400, detail="month_a and month_b are required")
        normalized_source = self._normalize_source(source)
        stores = repository.active_stores(tenant_id)
        rows = [self.build_store_compare(store, month_a, month_b, normalized_source) for store in stores]
        return {
            "success": True,
            "source": normalized_source,
            "month_a": month_a,
            "month_b": month_b,
            "stores": rows,
            "summary": self._build_compare_summary(rows, month_a, month_b),
            "generated_at": datetime.now().isoformat(),
        }

    def store_analysis(self, tenant_id, store_id, from_month, to_month, source="NEXORA"):
        if not tenant_id or not store_id:
            raise HTTPException(status_code=400, detail="tenant_id and store_id are required")
        store = repository.store_by_id(tenant_id, store_id)
        if not store:
            raise HTTPException(status_code=404, detail="Store not found")
        rows, actual_source = self._run_with_store_fallback(
            store,
            self.build_store_monthly_report,
            tenant_id,
            store_id,
            from_month,
            to_month,
            source=source,
        )
        return {
            "success": True,
            "source": actual_source,
            "store": store["store_name"],
            "store_name": store["store_name"],
            "store_code": store["store_code"],
            "store_id": store["store_id"],
            "rows": rows,
        }

    # ---- Monthly matrix (all stores x N months) -------------------------
    @staticmethod
    def _month_range(from_month, to_month):
        fy, fm = (int(x) for x in from_month.split("-"))
        ty, tm = (int(x) for x in to_month.split("-"))
        months = []
        while (fy, fm) <= (ty, tm) and len(months) < 36:
            months.append(f"{fy}-{str(fm).zfill(2)}")
            fm += 1
            if fm > 12:
                fy, fm = fy + 1, 1
        return months

    def _build_store_matrix(self, store, months, source):
        try:
            rows, actual = self._run_with_store_fallback(
                store, self.build_store_monthly_report,
                store["tenant_id"], store["store_id"], months[0], months[-1], source=source,
            )
        except Exception as exc:
            logger.exception("Store matrix failed")
            return {"Store": store["store_name"], "StoreCode": store["store_code"],
                    "StoreId": store["store_id"], "Status": "Failed", "Error": str(exc)}
        by_month = {str(r["MonthOfStatistics"])[:7]: r for r in rows}
        now = datetime.now()
        current_key = f"{now.year}-{str(now.month).zfill(2)}"
        cells, prev_sales = [], None
        for m in months:
            r = by_month.get(m) or {}
            sales = AggregationService.safe_float(r.get("Sales"))
            days = self._days_in_month(m)
            elapsed = now.day if m == current_key else days
            cells.append({
                "Month": m,
                "Sales": round(sales, 2),
                "Purchase": round(AggregationService.safe_float(r.get("Purchase")), 2),
                "GP": AggregationService.safe_float(r.get("GP")),
                "GPPercent": AggregationService.safe_float(r.get("GPPercent")),
                "ClosingStock": round(AggregationService.safe_float(r.get("ClosingStock")), 2),
                "PendingAmount": round(AggregationService.safe_float(r.get("PendingAmount")), 2),
                "AvgDailySales": round(sales / max(elapsed, 1), 2),
                "Projected": round(sales / max(elapsed, 1) * days, 2) if m == current_key else None,
                "MoMPercent": None if prev_sales is None else AggregationService.growth_percent(prev_sales, sales),
                "Partial": m == current_key,
                "HasData": bool(r),
            })
            prev_sales = sales
        full = [c for c in cells if c["HasData"] and not c["Partial"]]
        with_data = full or [c for c in cells if c["HasData"]]
        total_sales = sum(c["Sales"] for c in cells)
        best = max(with_data, key=lambda c: c["Sales"], default=None)
        worst = min(with_data, key=lambda c: c["Sales"], default=None)
        half = len(with_data) // 2
        first_avg = sum(c["Sales"] for c in with_data[:half]) / half if half else 0
        last_avg = sum(c["Sales"] for c in with_data[half:]) / max(len(with_data) - half, 1) if with_data else 0
        return {
            "Store": store["store_name"], "StoreCode": store["store_code"], "StoreId": store["store_id"],
            "Status": "Success", "Source": actual, "Months": cells,
            "TotalSales": round(total_sales, 2),
            "TotalPurchase": round(sum(c["Purchase"] for c in cells), 2),
            "TotalGP": round(sum(c["GP"] for c in cells), 2),
            "AvgMonthlySales": round(sum(c["Sales"] for c in with_data) / max(len(with_data), 1), 2),
            "BestMonth": best and {"Month": best["Month"], "Sales": best["Sales"]},
            "WorstMonth": worst and {"Month": worst["Month"], "Sales": worst["Sales"]},
            "TrendPercent": AggregationService.growth_percent(first_avg, last_avg) if half else 0.0,
            "LatestStock": cells[-1]["ClosingStock"] if cells else 0,
        }

    def matrix(self, tenant_id, from_month, to_month, source="NEXORA"):
        from concurrent.futures import ThreadPoolExecutor
        if not tenant_id:
            raise HTTPException(status_code=400, detail="tenant_id is required")
        try:
            months = self._month_range(from_month, to_month)
        except Exception:
            raise HTTPException(status_code=400, detail="from_month/to_month must be YYYY-MM")
        if not months:
            raise HTTPException(status_code=400, detail="Empty month range")
        src = self._normalize_source(source)
        stores = repository.active_stores(tenant_id)
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows = list(pool.map(lambda s: self._build_store_matrix(s, months, src), stores))
        ok = [r for r in rows if r.get("Status") == "Success"]
        grand = sum(r["TotalSales"] for r in ok)
        for r in ok:
            r["SharePercent"] = round(r["TotalSales"] / grand * 100, 2) if grand else 0.0
        totals = []
        for i, m in enumerate(months):
            cs = [r["Months"][i] for r in ok]
            sales = round(sum(c["Sales"] for c in cs), 2)
            gp = sum(c["GP"] for c in cs)
            totals.append({
                "Month": m, "Sales": sales,
                "Purchase": round(sum(c["Purchase"] for c in cs), 2), "GP": round(gp, 2),
                "GPPercent": round(gp / sales * 100, 2) if sales else 0.0,
                "ClosingStock": round(sum(c["ClosingStock"] for c in cs), 2),
                "PendingAmount": round(sum(c["PendingAmount"] for c in cs), 2),
                "AvgDailySales": round(sum(c["AvgDailySales"] for c in cs), 2),
                "Partial": any(c["Partial"] for c in cs),
                "MoMPercent": None if i == 0 else AggregationService.growth_percent(totals[i - 1]["Sales"], sales),
            })
        movers = sorted(ok, key=lambda r: r["TrendPercent"])
        return {
            "success": True, "source": src, "months": months, "stores": rows, "totals": totals,
            "summary": {
                "StoresIncluded": len(ok), "TotalSales": round(grand, 2),
                "TopGrowers": [{"Store": r["Store"], "TrendPercent": r["TrendPercent"]} for r in movers[::-1][:3]],
                "TopDecliners": [{"Store": r["Store"], "TrendPercent": r["TrendPercent"]} for r in movers[:3]],
            },
            "generated_at": datetime.now().isoformat(),
        }

    # ---- Daily summary (previous-day sales, series split, stock correction)
    STOCK_CORRECTION_SERIES = "SA"
    EXCLUDED_SERIES = {"N", "ER"}

    def daily_summary(self, tenant_id, day=None):
        from datetime import date, timedelta
        if not tenant_id:
            raise HTTPException(status_code=400, detail="tenant_id is required")
        now = datetime.now()
        if day:
            try:
                target = date.fromisoformat(day)
            except ValueError:
                raise HTTPException(status_code=400, detail="date must be YYYY-MM-DD")
        else:
            target = now.date() - timedelta(days=1)
        prev, week = target - timedelta(days=1), target - timedelta(days=7)
        raw = repository.daily_series_summary(
            tenant_id, [target.isoformat(), prev.isoformat(), week.isoformat()]
        )
        stores = repository.active_stores(tenant_id)
        known = {str(s["store_id"]) for s in stores}
        per = {}
        for r in raw:
            sid = str(r["store_id"])
            if sid not in known:
                continue
            series = (r["SeriesName"] or "").strip().upper()
            d = r["ReportDate"].isoformat() if hasattr(r["ReportDate"], "isoformat") else str(r["ReportDate"])[:10]
            slot = per.setdefault(sid, {}).setdefault(d, {"series": {}, "correction": None})
            amt = AggregationService.safe_float(r["Amount"])
            cost = AggregationService.safe_float(r["Cost"])
            if series == self.STOCK_CORRECTION_SERIES:
                slot["correction"] = {
                    "Value": round(amt, 2), "Cost": round(cost, 2),
                    "Qty": round(AggregationService.safe_float(r["Qty"]), 2),
                    "Lines": int(r["Bills"] or 0),
                }
            elif series not in self.EXCLUDED_SERIES:
                slot["series"][series or "-"] = {
                    "Amount": round(amt, 2), "Cost": round(cost, 2),
                    "Bills": int(r["Bills"] or 0),
                }

        def total(slot, key="Amount"):
            if not slot:
                return 0.0
            return round(sum(v[key] for v in slot["series"].values()), 2)

        all_series = set()
        rows = []
        for s in stores:
            sid = str(s["store_id"])
            days = per.get(sid, {})
            cur = days.get(target.isoformat())
            sales = total(cur)
            cost = total(cur, "Cost")
            bills = sum(v["Bills"] for v in cur["series"].values()) if cur else 0
            p_sales = total(days.get(prev.isoformat()))
            w_sales = total(days.get(week.isoformat()))
            corr = (cur or {}).get("correction") or {"Value": 0.0, "Cost": 0.0, "Qty": 0.0, "Lines": 0}
            cur_series = cur["series"] if cur else {}
            all_series.update(cur_series.keys())
            rows.append({
                "Store": s["store_name"], "StoreCode": s["store_code"], "StoreId": sid,
                "HasData": bool(cur and (cur["series"] or cur["correction"])),
                "Series": cur_series,
                "Sales": sales, "Cost": cost, "GP": round(sales - cost, 2),
                "GPPercent": round((sales - cost) / sales * 100, 2) if sales else 0.0,
                "Bills": bills, "AvgBill": round(sales / bills, 2) if bills else 0.0,
                "PrevSales": p_sales, "WeekSales": w_sales,
                "VsPrevPercent": AggregationService.growth_percent(p_sales, sales),
                "VsWeekPercent": AggregationService.growth_percent(w_sales, sales),
                "Correction": corr,
            })
        ordered = sorted(all_series)
        grand = sum(r["Sales"] for r in rows)
        for r in rows:
            r["SharePercent"] = round(r["Sales"] / grand * 100, 2) if grand else 0.0
        series_totals = {
            k: {
                "Amount": round(sum(r["Series"].get(k, {}).get("Amount", 0) for r in rows), 2),
                "Bills": sum(r["Series"].get(k, {}).get("Bills", 0) for r in rows),
            } for k in ordered
        }
        summary = {
            "Sales": round(grand, 2),
            "GP": round(sum(r["GP"] for r in rows), 2),
            "Bills": sum(r["Bills"] for r in rows),
            "PrevSales": round(sum(r["PrevSales"] for r in rows), 2),
            "WeekSales": round(sum(r["WeekSales"] for r in rows), 2),
            "CorrectionValue": round(sum(r["Correction"]["Value"] for r in rows), 2),
            "CorrectionCost": round(sum(r["Correction"]["Cost"] for r in rows), 2),
            "StoresReporting": sum(1 for r in rows if r["HasData"]),
            "StoresTotal": len(rows),
        }
        summary["GPPercent"] = round(summary["GP"] / grand * 100, 2) if grand else 0.0
        summary["VsPrevPercent"] = AggregationService.growth_percent(summary["PrevSales"], grand)
        summary["VsWeekPercent"] = AggregationService.growth_percent(summary["WeekSales"], grand)
        publish_at = now.replace(hour=9, minute=30, second=0, microsecond=0)
        is_final = target < now.date() - timedelta(days=1) or (target < now.date() and now >= publish_at)
        return {
            "success": True, "date": target.isoformat(), "prev_date": prev.isoformat(),
            "week_date": week.isoformat(), "series": ordered, "stores": rows,
            "series_totals": series_totals, "summary": summary,
            "final": is_final, "publish_time": "09:30", "generated_at": now.isoformat(),
        }
