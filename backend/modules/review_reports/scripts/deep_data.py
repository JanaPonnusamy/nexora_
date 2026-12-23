"""Nathan Medicals deep analysis - data step. Reads the .73 head-office copy (read only) through the Tenant Analysis
engine + the Offer Purchase Report, adds the Saradha offer list, and pickles everything for deep_pdf.py / deep_xlsx.py.
usage: python deep_data.py OUT.pkl"""
import os, sys, pickle, re, datetime as dt
import _env  # noqa: E402  (backend .env + backend on sys.path)
BACK = _env.BACKEND
os.chdir(BACK); sys.path.insert(0, BACK)
import pandas as pd
from config.database import get_connection
from modules.tenant_analysis import data, engine, service, repository as ta_repo
from modules.supplier_offers import purchase_report as pr, repository as so_repo

OUT = sys.argv[1]
ASOF = dt.date.today()
SARADHA_TXT = os.environ.get("NX_SARADHA_TXT") or os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "saradha_offers.txt")   # Saradha offer list 18-12
OWN = r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)"
log = lambda m: print(dt.datetime.now().strftime("%H:%M:%S"), m, flush=True)

# 1. the Tenant Analysis reports: nil today + nil days (90 days, refill), stock ageing, excess, rate difference
sections = ["nil", "ageing", "excess", "rate"]
so = {"nil": {"period": {"preset": "last_90_days"}, "top_n": 40, "top_n2": 40}}
run = service.run_now("NATHAN", sections=sections, options={"section_opts": so}, log=log, asof=ASOF,
                      out_dir=os.path.join(os.path.dirname(OUT), "ta"))
res = run["result"]
ctx = res["ctx"]
conn = get_connection(); cur = conn.cursor()
tid, code, name = data.tenant(cur, "NATHAN")

# 2. pharma / non-pharma, regular customers, discount gap
cats = engine.categories(ctx, res["ageing"], res["excess"])
log("categories done")
rb = data.regular_buyers(cur, tid, ASOF, days=180, min_visits=3, log=log)
conn.close()
unmet = engine.unmet_needs(ctx, rb)
log(f"unmet: {len(unmet['rows'])} customer-items short, {len(unmet['lapsed'])} lapsed")
disc = engine.discount_gap(res["rate"])
log(f"discount gap: {len(disc['items'])} items")

# 3. offers: our purchases (all stores), the supplier stock lists, and Saradha's offer list (18-12)
sar = pd.read_csv(SARADHA_TXT, sep="\t", dtype=str).fillna("")
sar["ptr"] = pd.to_numeric(sar.PTR, errors="coerce")
sch = sar.Scheme.str.extract(r"(\d+(?:\.\d+)?)\s*\+\s*(\d+(?:\.\d+)?)").astype(float)
sar["base"], sar["free"] = sch[0], sch[1]
sar = sar[(sar.base > 0) & (sar.free > 0) & (sar.free <= sar.base) & (sar.ptr > 0)]
sar["tk"] = sar["Item Name"].map(engine.name_key)
names = ctx["p"].name.dropna().astype(str).unique()
by_tk = {}
for n in names:
    by_tk.setdefault(engine.name_key(n), set()).add(so_repo.product_key(n))
sar_rows = []
for r in sar.itertuples():
    for pk in by_tk.get(r.tk, ()):
        sar_rows.append(dict(offer_id=None, source="FILE", supplier_code="107", supplier_name="SRI SARADHA MEDICAL AGENCIES",
                             product_name=r._1, product_key=pk, store_code=None, product_code=None, mrp=None, ptr=r.ptr,
                             net_rate=r.ptr * r.base / (r.base + r.free), base_qty=r.base, free_qty=r.free, supplier_stock=None,
                             offer_date=dt.date(2026, 12, 18), valid_to=None, source_ref="Saradha offer list 18-12-2026"))
log(f"Saradha: {len(sar)} offers, {len(sar_rows)} matched to our item names")
orig_list, orig_settings = so_repo.list_offers, so_repo.settings
so_repo.list_offers = lambda t, *a, **k: [r for r in orig_list(t, *a, **k) if r["source"] != "FILE"] + sar_rows
so_repo.settings = lambda t: dict(orig_settings(t), own_supplier_pattern=OWN)
offers = pr.build(tid, 90)
log(f"offers: loss {offers['summary'].get('loss', 0):,.0f}, store vs store {offers['summary'].get('store_vs_store_loss', 0):,.0f}")

out = dict(asof=ASOF, res={k: v for k, v in res.items() if k != "ctx"}, ctx={k: ctx[k] for k in ("p", "wh", "retail", "asof")},
           meta=dict(names={r.st: r.store_name for r in res["ctx"]["fr"]["stores"].itertuples()}, summary=run["summary"]),
           cats=cats, rb=rb, unmet=unmet, disc=disc, offers=offers, saradha=dict(offers=len(sar), matched=len(sar_rows)))
pickle.dump(out, open(OUT, "wb"))
log(f"saved {OUT}")
