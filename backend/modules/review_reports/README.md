# Review reports

MediQ **Admin Reports → Review Reports** (super admin) rebuilds the tenant review pack and every report behind it from fresh store data (HO `sync.*`, read only). It is written for Nathan Medicals (store codes, the NMW warehouse, own-group suppliers).

| Output | Script |
|---|---|
| 01 Review Pack (summary, store comparison, non-moving + expiry, excess, bought too much, marked stock-in-hand buying, expiry lists, rate / offer loss, buying habits, suppliers, salesman, NMA purchase entry, plan) | `md_pack.py` (merges pages of the others) |
| 02 Compare (MediQ Monthly Sales Analysis → Compare Months, month by month) | `compare_data.py` → `compare.py` |
| 03 All Stores Stock Review | `allstores.py` (+ `stock_classes.py`) |
| 04 Supplier Contribution | `findings_data.py` → `supplier_report.py` |
| 05 Buying Findings | `buying_findings.py` |
| 06 Expiry (120 days) | `expiry_report.py` |
| 07 Salesman and Purchase Entry (xlsx) | `md_data.py` → `md_pack.py` |
| 08 Deep Analysis | `deep_data.py`, `deep_extra.py`, `deep_more.py` → `deep_pdf.py`, `deep_xlsx.py` |
| 09 RG Life Sales | `rg_nov.py` |

`scripts/build_all.py OUT_DIR [--date] [--month] [--month-a] [--month-b]` runs everything (about 30–40 minutes; prints `STEP n/N`). Run parameters reach the scripts as `NX_*` environment variables (`params.py`); the backend and its `.env` come from `_env.py`.

Rules agreed with the owner (20–23 Dec 2026) live in the scripts' docstrings: sale / stock / margin as MediQ Compare Months shows them; idle stock = non-moving (120+ days of life) + dead / expiry + seasonal / occasional; excess only on items that sold in 90 days, with paid-up money and interest; "bought with stock in hand" mark; discount examples pharma only.

Environment: `REVIEW_REPORTS_PYTHON` (interpreter on a frozen HO build), `REVIEW_REPORTS_BACKEND` (run the scripts from another backend tree), `REVIEW_REPORTS_DIR` (output root, default `exports/review_reports`). Data files (~0.6 GB a run) are removed after a successful run; the PDFs / Excel files stay.
