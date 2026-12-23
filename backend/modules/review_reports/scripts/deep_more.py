"""Nathan deep analysis - second data step (owner review 20-12): offers again with the warehouse's offers never used as a
benchmark, customer-item sales over 365 days (customer-specific / new items), item sale totals and first purchase dates.
Reads the .73 head-office copy (read only).
usage: python deep_more.py DATA.pkl OUT.pkl"""
import os, sys, pickle, datetime as dt
import _env  # noqa: E402  (backend .env + backend on sys.path)
BACK = _env.BACKEND
os.chdir(BACK); sys.path.insert(0, BACK)
import pandas as pd
from config.database import get_connection
from modules.tenant_analysis import data, engine
from modules.supplier_offers import purchase_report as pr, repository as so_repo

D = pickle.load(open(sys.argv[1], "rb"))
OUT = sys.argv[2]
ASOF = D["asof"]
SARADHA_TXT = os.environ.get("NX_SARADHA_TXT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "saradha_offers.txt")   # Saradha offer list 18-12
OWN = r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)"
log = lambda m: print(dt.datetime.now().strftime("%H:%M:%S"), m, flush=True)

conn = get_connection(); cur = conn.cursor()
tid, code, name = data.tenant(cur, "NATHAN")
cb = data.regular_buyers(cur, tid, ASOF, days=365, min_visits=1, log=log)
tot = data.item_sales(cur, tid, ASOF, days=365, log=log)
first = data.first_purchase(cur, tid, log=log)
conn.close()

# offers: same as deep_data step 3, the warehouse's own offers are no benchmark (purchase_report rule 20-12)
sar = pd.read_csv(SARADHA_TXT, sep="\t", dtype=str).fillna("")
sar["ptr"] = pd.to_numeric(sar.PTR, errors="coerce")
sch = sar.Scheme.str.extract(r"(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)").astype(float)
sar["base"], sar["free"] = sch[0], sch[1]
sar = sar[(sar.base > 0) & (sar.free > 0) & (sar.free <= sar.base) & (sar.ptr > 0)]
sar["tk"] = sar["Item Name"].map(engine.name_key)
by_tk = {}
for n in D["ctx"]["p"].name.dropna().astype(str).unique():
    by_tk.setdefault(engine.name_key(n), set()).add(so_repo.product_key(n))
sar_rows = []
for r in sar.itertuples():
    for pk in by_tk.get(r.tk, ()):
        sar_rows.append(dict(offer_id=None, source="FILE", supplier_code="107", supplier_name="SRI SARADHA MEDICAL AGENCIES",
                             product_name=r._1, product_key=pk, store_code=None, product_code=None, mrp=None, ptr=r.ptr,
                             net_rate=r.ptr * r.base / (r.base + r.free), base_qty=r.base, free_qty=r.free, supplier_stock=None,
                             offer_date=dt.date(2026, 12, 18), valid_to=None, source_ref="Saradha offer list 18-12-2026"))
orig_list, orig_settings = so_repo.list_offers, so_repo.settings
so_repo.list_offers = lambda t, *a, **k: [r for r in orig_list(t, *a, **k) if r["source"] != "FILE"] + sar_rows
so_repo.settings = lambda t: dict(orig_settings(t), own_supplier_pattern=OWN)
offers = pr.build(tid, 90)
log(f"offers: loss {offers['summary'].get('loss', 0):,.0f}, store vs store {offers['summary'].get('store_vs_store_loss', 0):,.0f}")

pickle.dump(dict(cb=cb, tot=tot, first=first, offers=offers), open(OUT, "wb"))
log(f"saved {OUT}")
