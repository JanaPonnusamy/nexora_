"""RG LIFESCIENCES sales for a period, all Nathan retail stores: store summary, daily and product-wise (PNG each + one Excel).
Uses the live report code (modules.reports.rg_sales), read only.
usage: python rg_nov.py FROM TO OUT_DIR"""
import os, sys
import _env  # noqa: E402  (backend .env + backend on sys.path)
import pandas as pd
from modules.reports import rg_sales

T = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
FROM, TO, OUT = sys.argv[1:4]
tag = f"{pd.Timestamp(FROM):%b %Y}"
res = {}
for view, measure in (("summary", "value"), ("daily", "value"), ("products", "value"), ("products", "qty")):
    r = rg_sales.sales_report(T, FROM, TO, view=view, measure=measure)
    res[(view, measure)] = r
    if measure == "value":
        open(os.path.join(OUT, f"RG Life Sales {tag} - {view}.png"), "wb").write(rg_sales.sales_render(r))
    print(view, measure, len(r["rows"]), rg_sales.sales_caption(r))

with pd.ExcelWriter(os.path.join(OUT, f"RG Life Sales {tag}.xlsx"), engine="openpyxl") as w:
    for (view, measure), r in res.items():
        cols = r["columns"]
        body = r["rows"] + ([r["summary"]] if r["summary"] else [])
        df = pd.DataFrame([{c["label"]: row.get(c["key"]) for c in cols} for row in body])
        name = {"summary": "Store summary", "daily": "Daily (value)", "products": "Products"}[view] + (" (qty)" if measure == "qty" else "")
        if view == "products":
            name = "Products (value)" if measure == "value" else "Products (qty)"
        df.to_excel(w, sheet_name=name, index=False, startrow=1)
        w.book[name]["A1"] = f"RG LIFESCIENCES sales {FROM} to {TO}, all retail stores. Margin = sale value - cost of sales. Last row = total."
print("done")
