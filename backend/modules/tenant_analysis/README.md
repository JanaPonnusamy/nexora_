# Tenant Analysis

One run = every frequently-used analysis report for one tenant, from the HO's synced copy of the
stores (`sync.*`, read only), written as **one PDF + one Excel**. Use this instead of building
one-off report scripts.

| Report | What it shows |
|---|---|
| Store summary | stock at cost, non-moving, dead, expired, nil items, outside purchases, amount above the best rate, sales and margin per store / warehouse |
| Nil stock today | items that sell (3+ bills in 90 days, sold in the last 30) at zero stock, how many days at zero, the best source (move from a branch that has not sold it in 90 days, a group warehouse, a branch that still sells it, or a supplier), suppliers whose stock list (portal harvest / mail import, order DB SupplierStock) shows it in stock; plus "stopped selling" (re-coded items) |
| Nil days in a period | items that sell often (default 6+ bills in 90 days) but were at zero stock on some days of a period (default last 31 days): store-days at zero, times it ran out, average days to refill, sale lost (days at zero x sale per in-stock day) and a suggested minimum (sale per day x (refill days + 50%)) for the order rule book. Day stock = today's stock walked back over every purchase / sale / transfer / adjustment line (data.stock_moves, same series rules as PurchaseTrans.StockAtPurchase; 98-99% equal to the month-end stock) |
| Dead & non-moving | stock by days since the last sale (31-90 / 91-180 / 180+ / no sale on record / received in 90 days, not sold), expiry, where the item still sells |
| Rate difference | outside supplier bill lines above the lowest outside rate for the same item + MRP in the same month; warehouses compared with their own bills; own-warehouse and sister-store supply in its own column |
| Rate change | same supplier (by name), same item + MRP, same store: net rate per pack changed between two bills; rate up with / without a PTR change, rate down, scheme (free goods) changes, 40%+ changes to check; impact = change x packs |
| Margin | monthly sale value / cost of sales per store, items sold below cost, low-margin items |
| Excess stock | stock above 30 days of need (largest of the 90-day average month, the last 30 days and the biggest single bill line), no-sale-in-90-days part, warehouses in their own table |
| Month comparison | sales, margin % and purchases per store, last 6 months (current month to date), last full month vs the one before |
| Salesman | bills / lines / products per salesman picked on the bill, last full month vs the one before; tables list salesmen with 10+ bills in either month, store totals cover every bill |
| Low margin | store items whose gross margin over a chosen period (run option lowmargin_from / lowmargin_to) falls in the chosen bands (neg, 0-2, 2-5, 5-10; presets below5 / upto10), with discounts used, MRPs billed, purchase-cost changes and the store's EventLog price / MRP / cost / discount edits |
| Suppliers | retail stores' purchases by supplier (merged across stores by name; own warehouse incl. transfers in and sister stores one row each): amount paid, PTR value of the paid qty, bill discount and %, share, value of items the high-discount suppliers (setting) also supply; every report title carries its date or period |
| RG Life Sciences | last full month, store summary + products, from the Reports module (tenants with a warehouse and RG products) |

Each run picks its reports (MediQ checkboxes / API `sections` / CLI `--sections`); the PDF and Excel hold only those, plus the
store summary page. Blank = the tenant setting `sections`, else nil, ageing, rate, margin.

## Run it
- **MediQ** > Admin Reports > *Tenant Analysis* (super admin): *Run now*, *Run after next sync* (waits until every
  store finished a sync started after the click), past runs with PDF / Excel, per-tenant settings, optional daily auto-run.
- **API** `/api/tenant-analysis/*` (see router.py).
- **CLI** (no run row written):
  `cd backend && python -m modules.tenant_analysis.cli --tenant SUCCESS --server 192.168.10.32 --out <folder>`

## Report settings and saved settings
Each report's options (engine.SECTION_FIELDS: period, rows in the PDF = the sample, rules, yes/no parts) plus `title`, `intro`
(wording) and `in_pdf` / `in_xlsx` (both on by default) go in the run's `options.section_opts`. A period is `{"from", "to"}` or
`{"preset": ...}` (engine.PRESETS: last_31_days, last_month, last_6_months, this_fy, ...), resolved on the run date, so a saved
profile keeps meaning "last month". Saved settings (`dbo.tenant_analysis_profiles`) are shared with the tenant or one user's own;
the tenant gets three starting ones on first use (repository.SEED_PROFILES; "Standard review" is the default).

## Settings (per tenant, `dbo.tenant_analysis_settings`)
`own_supplier_pattern` (regex of own-group supplier names), `store_names`, `warehouses` (blank = stores whose
sales are mostly series D), `nil_min_bills`, `nil_recent_days`, `rate_days`, `auto_daily_time` (HH:MM),
`wait_timeout_minutes`, `sections` (default reports), `high_discount_pattern`, `excess_keep_days`, `month_count`, `salesman_min_bills`, `supplier_days`, `supplier_top`. Starting values for SUCCESS, SMS and NATHAN are in repository.DEFAULTS.

## Data rules built in
- Product codes differ between stores: items are matched across stores by name (spaces, pack size, TAB/CAP ignored).
- Duplicate sale lines in a store's head-office copy (same bill line sent twice) are counted once and reported.
- A code block that is a stale copy of another store (sold, then stopped completely while the other store keeps
  selling the same block) is dropped and reported (SMA held SMAG's 900000+ codes in Dec 2026).
- Stock value = stock / sale unit x cost per pack (the billing software's own value).

## Adding a report
Add a pure function to engine.py (frames in, DataFrame out), call it from `run_all`, then add a section with the
`Template` helpers in render_pdf.py and a sheet in render_xlsx.py. Keep the PDF to the top rows; the Excel holds all rows.
