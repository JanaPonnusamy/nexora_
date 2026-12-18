# SMS offer loss (3 months)

Read-only analysis for the SMS group: offers that were available but purchases were made without them.

| Step | Script | Runs in | Output |
|---|---|---|---|
| 1 | `pull_saradha.py <out_dir>` | backend venv | `saradha_portal_<date>.json` (raw portal pull, ~17 min, 3 threads) |
| 2 | `extract.py <work_dir>` | backend venv | purchases / sales / products / supplier match pickles |
| 3 | `analyse.py <work_dir> <portal_json>` | backend venv | `results.pkl` |
| 4 | `report.py <work_dir> <out_dir>` | any venv with reportlab + openpyxl + pandas | `SMS Offer Loss 3 Months <dd-mm-yyyy> DRAFT.pdf/.xlsx` |

* Database credentials come from `backend/.env`; the Saradha portal login from `OrderSMS.dbo.OrderSuppliers` (supplier 107),
  decrypted with `store_agent/config/fernet.key`. Nothing secret is printed or written.
* `saradha_portal.py` is the `SaradhaPortal` reader copied from `feat/supplier-portal-harvest`
  (`backend/modules/legacy_order/portal_adapters.py`).
* Rules reused from `modules.supplier_offers` (product key, umbrella items, 1.5x pack guard, 45-day lot).
* Keep data files (json, pickles, reports) outside the repo.
