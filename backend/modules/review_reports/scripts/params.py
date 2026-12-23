"""Run parameters shared by the report scripts. build_all.py (and the MediQ report job) set them as environment variables, so the same
scripts rebuild the reports for another day or month without edits.

NX_DATE     review date (YYYY-MM-DD), default today
NX_MONTH    report month for salesman / supplier / purchase-entry pages (YYYY-MM), default the last full month
NX_MONTH_A  compare base month (YYYY-MM), default 2025-04; NX_MONTH_B compare month, default NX_MONTH
NX_TENANT   tenant id, default Nathan Medicals"""
import os
import datetime as dt
import pandas as pd

TENANT = os.environ.get("NX_TENANT") or "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
TODAY = pd.Timestamp(os.environ.get("NX_DATE") or dt.date.today()).normalize()
DSTR = TODAY.strftime("%d-%m-%Y")
MONTH = pd.Period(os.environ.get("NX_MONTH") or (TODAY.to_period("M") - 1), "M")
M_FROM, M_TO = MONTH.start_time.date().isoformat(), (MONTH + 1).start_time.date().isoformat()
MLAB = MONTH.strftime("%b %Y")
MONTH_A = os.environ.get("NX_MONTH_A") or "2025-04"
MONTH_B = os.environ.get("NX_MONTH_B") or str(MONTH)
RANGE = f"{pd.Period(MONTH_A, 'M').strftime('%b %Y')} - {pd.Period(MONTH_B, 'M').strftime('%b %Y')}"

# output file names (md_pack.py merges pages from these)
FILES = {"compare": f"Nathan Compare {RANGE}.pdf", "all": f"Nathan All Stores Stock Review {DSTR}.pdf",
         "deep": f"Nathan Medicals Deep Analysis {DSTR}.pdf", "exp": f"Nathan Expiry Report {DSTR}.pdf",
         "sup": f"Nathan Supplier Contribution {MLAB}.pdf", "buy": f"Nathan Buying Findings {DSTR}.pdf",
         "pack": f"Nathan Review Pack {DSTR}.pdf", "salesman": f"Nathan Salesman and Purchase Entry {MLAB}.xlsx",
         "salesman_pdf": f"Nathan Salesman and Bill Entry {MLAB}.pdf", "pm": f"Nathan NMA NMV PM and Salesman Review {DSTR}.pdf", "nmw": f"Nathan NMW Supply to Stores {DSTR}.pdf"}
