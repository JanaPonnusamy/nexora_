"""Run a Tenant Analysis from the command line (same engine as the MediQ page).

    cd backend
    python -m modules.tenant_analysis.cli --tenant SUCCESS --out ..\\exports\\ta [--asof 2026-12-14] [--server 192.168.10.32]

--server points at another HO's NEXORA_PLATFORM (DB_SERVER / DB_USERNAME / DB_PASSWORD from the
environment otherwise, like the backend). Read only: no run row is written.
"""
from __future__ import annotations

import argparse
import datetime as dt
import json
import os


def main(argv=None):
    ap = argparse.ArgumentParser(prog="tenant_analysis")
    ap.add_argument("--tenant", required=True, help="tenant code or id")
    ap.add_argument("--out", required=True, help="folder for the PDF and Excel")
    ap.add_argument("--asof", help="analysis date YYYY-MM-DD (default today)")
    ap.add_argument("--server", help="SQL server of the HO platform DB (sets DB_SERVER)")
    ap.add_argument("--sections", help="comma list: nil,ageing,excess,month,salesman,suppliers,rate,margin,lowmargin,rg (default: tenant setting)")
    ap.add_argument("--lm-from", help="low margin period start YYYY-MM-DD")
    ap.add_argument("--lm-to", help="low margin period end YYYY-MM-DD")
    ap.add_argument("--lm-bands", help="comma list: neg,0-2,2-5,5-10 or below5 / upto10")
    a = ap.parse_args(argv)
    if a.server:
        os.environ["DB_SERVER"] = a.server
    from modules.tenant_analysis import service
    asof = dt.date.fromisoformat(a.asof) if a.asof else None
    secs = [x for x in (a.sections or "").split(",") if x.strip()] or None
    opts = {"lowmargin_from": a.lm_from, "lowmargin_to": a.lm_to,
            "lowmargin_bands": [x for x in (a.lm_bands or "").split(",") if x.strip()] or None}
    r = service.run_now(a.tenant, out_dir=a.out, asof=asof, sections=secs, options=opts,
                        log=lambda m: print(f"{dt.datetime.now():%H:%M:%S} {m}", flush=True))
    print("PDF  ", r["pdf"])
    print("Excel", r["xlsx"])
    s = r["summary"]
    print(json.dumps({k: s[k] for k in ("stock_value", "nonmoving", "dead", "nil_items", "above_best", "gp_pct", "per_store")})[:600])


if __name__ == "__main__":
    main()
