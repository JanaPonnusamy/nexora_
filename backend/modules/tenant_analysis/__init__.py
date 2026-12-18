"""Tenant Analysis: one run = every report for one tenant (nil stock, dead &
non-moving stock, rate difference, margin, store summary) from the HO's
synced copy of the stores (sync.*), written as one PDF and one Excel file.

data.py     loads the tenant's sync.* rows (read only)
engine.py   pure pandas: the reports
render_pdf.py / render_xlsx.py   the shared report template
repository.py  run + settings tables in NEXORA_PLATFORM
service.py  run orchestration (background thread, wait-for-sync)
router.py   /api/tenant-analysis
cli.py      python -m modules.tenant_analysis.cli --tenant CODE --out DIR
"""
