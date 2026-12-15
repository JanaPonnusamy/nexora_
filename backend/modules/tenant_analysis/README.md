# Tenant Analysis

One run = every frequently-used analysis report for one tenant, from the HO's synced copy of the
stores (`sync.*`, read only), written as **one PDF + one Excel**. Use this instead of building
one-off report scripts.

| Report | What it shows |
|---|---|
| Store summary | stock at cost, non-moving, dead, expired, nil items, outside purchases, amount above the best rate, sales and margin per store / warehouse |
| Nil stock | items that sell (3+ bills in 90 days, sold in the last 30) at zero stock, with the best source: move from a branch that has not sold it in 90 days, a group warehouse, a branch that still sells it, or a supplier; plus "stopped selling" (re-coded items) |
| Dead & non-moving | stock by days since the last sale (31-90 / 91-180 / 180+ / no sale on record / received in 90 days, not sold), expiry, where the item still sells |
| Rate difference | supplier bill lines above the lowest outside rate for the same item + MRP; warehouses compared only with their own bills; own warehouses never counted |
| Margin | monthly sale value / cost of sales per store, items sold below cost, low-margin items |

## Run it
- **MediQ** > Admin Reports > *Tenant Analysis* (super admin): *Run now*, *Run after next sync* (waits until every
  store finished a sync started after the click), past runs with PDF / Excel, per-tenant settings, optional daily auto-run.
- **API** `/api/tenant-analysis/*` (see router.py).
- **CLI** (no run row written):
  `cd backend && python -m modules.tenant_analysis.cli --tenant SUCCESS --server 192.168.10.32 --out <folder>`

## Settings (per tenant, `dbo.tenant_analysis_settings`)
`own_supplier_pattern` (regex of own-group supplier names), `store_names`, `warehouses` (blank = stores whose
sales are mostly series D), `nil_min_bills`, `nil_recent_days`, `rate_days`, `auto_daily_time` (HH:MM),
`wait_timeout_minutes`. Starting values for SUCCESS and SMS are in repository.DEFAULTS.

## Data rules built in
- Product codes differ between stores: items are matched across stores by name (spaces, pack size, TAB/CAP ignored).
- Duplicate sale lines in a store's head-office copy (same bill line sent twice) are counted once and reported.
- A code block that is a stale copy of another store (sold, then stopped completely while the other store keeps
  selling the same block) is dropped and reported (SMA held SMAG's 900000+ codes in Dec 2026).
- Stock value = stock / sale unit x cost per pack (the billing software's own value).

## Adding a report
Add a pure function to engine.py (frames in, DataFrame out), call it from `run_all`, then add a section with the
`Template` helpers in render_pdf.py and a sheet in render_xlsx.py. Keep the PDF to the top rows; the Excel holds all rows.
