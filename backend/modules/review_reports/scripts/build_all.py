"""Nathan Medicals review reports in one run: fresh data from the head-office copy, then every report and the review pack, into one folder.
Read only (sync.* on the HO database). The MediQ "Review reports" job runs this; it can also be run by hand.

usage: python build_all.py OUT_DIR [--date YYYY-MM-DD] [--month YYYY-MM] [--month-a YYYY-MM] [--month-b YYYY-MM] [--data DIR] [--skip-data]
  --date     review date (default today); --month  month for the salesman / supplier / RG pages (default the last full month)
  --month-a / --month-b   Monthly Sales Analysis compare months (default 2025-04 / --month)
  --data     where the data files go (default OUT_DIR/_data); --skip-data reuses them
Prints "STEP n/N name" lines and ends with "DONE <OUT_DIR>"; writes OUT_DIR/manifest.json (files, sizes, parameters, step times)."""
import os, sys, json, time, shutil, argparse, subprocess
import datetime as dt

HERE = os.path.dirname(os.path.abspath(__file__))
ap = argparse.ArgumentParser()
ap.add_argument("out")
ap.add_argument("--date", default=None)
ap.add_argument("--month", default=None)
ap.add_argument("--month-a", default="2025-04")
ap.add_argument("--month-b", default=None)
ap.add_argument("--data", default=None)
ap.add_argument("--skip-data", action="store_true")
A = ap.parse_args()

today = dt.date.fromisoformat(A.date) if A.date else dt.date.today()
month = A.month or (today.replace(day=1) - dt.timedelta(days=1)).strftime("%Y-%m")
month_b = A.month_b or month
env = dict(os.environ, NX_DATE=today.isoformat(), NX_MONTH=month, NX_MONTH_A=A.month_a, NX_MONTH_B=month_b, PYTHONIOENCODING="utf-8")
sys.path.insert(0, HERE)
os.environ.update({k: env[k] for k in ("NX_DATE", "NX_MONTH", "NX_MONTH_A", "NX_MONTH_B")})
import params                                                    # file names for these parameters
OUT = os.path.abspath(A.out)
DATA = os.path.abspath(A.data or os.path.join(OUT, "_data"))
WORK = os.path.join(OUT, "_work")
for d in (OUT, DATA, WORK):
    os.makedirs(d, exist_ok=True)
env["NX_SRC_DIR"] = env["NX_WORK_DIR"] = WORK            # source PDFs for the pack; page numbers and figures between the reports
PY = sys.executable
dp = lambda n: os.path.join(DATA, n)
wk = lambda n: os.path.join(WORK, n)
F = params.FILES
m_from = f"{month}-01"
m_to = ((dt.date.fromisoformat(m_from).replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)).isoformat()   # month end (inclusive)

data_steps = [("deep data (stock, nil, ageing, rates, offers)", ["deep_data.py", dp("deep.pkl")]),
              ("deep data, second step", ["deep_more.py", dp("deep.pkl"), dp("more.pkl")]),
              ("extra data (expiry returns, purchases, month-end stock)", ["deep_extra.py", dp("extra.pkl")]),
              ("purchase lines with stock at purchase", ["focus_data.py", dp("focus.pkl")]),
              ("Monthly Sales Analysis compare", ["compare_data.py", dp("compare.pkl"), "--from", A.month_a, "--to", month_b]),
              ("supplier and order data", ["findings_data.py", dp("find.pkl")]),
              ("salesman and purchase entry data", ["md_data.py", dp("md.pkl")]),
              ("expiry batches (120 days)", ["expiry_report.py", "-", "-", dp("exp.pkl")]),
              ("NMA / NMV bills by salesman (3 months)", ["pm_focus_data.py", dp("pmf.pkl"), "NMA,NMV"])]
D4 = [dp("deep.pkl"), dp("extra.pkl"), dp("more.pkl"), dp("focus.pkl")]
report_steps = [("expiry report", ["expiry_report.py", wk(F["exp"]), wk(F["exp"].replace(".pdf", ".xlsx"))]),
                ("all stores stock review", ["allstores.py", *D4, wk(F["all"]), wk(F["all"].replace(".pdf", ".xlsx")), dp("compare.pkl"), dp("exp.pkl")]),
                ("deep analysis (pass 1)", ["deep_pdf.py", dp("deep.pkl"), dp("extra.pkl"), wk(F["deep"]), dp("more.pkl")]),
                ("deep analysis (pass 2, page numbers)", ["deep_pdf.py", dp("deep.pkl"), dp("extra.pkl"), wk(F["deep"]), dp("more.pkl")]),
                ("deep analysis Excel", ["deep_xlsx.py", dp("deep.pkl"), dp("extra.pkl"), wk(F["deep"].replace(".pdf", ".xlsx")), dp("more.pkl")]),
                ("compare report", ["compare.py", dp("compare.pkl"), wk(F["compare"]), wk(F["compare"].replace(".pdf", ".xlsx"))]),
                ("supplier contribution", ["supplier_report.py", dp("find.pkl"), wk(F["sup"]), wk(F["sup"].replace(".pdf", ".xlsx"))]),
                ("buying findings", ["buying_findings.py", dp("deep.pkl"), dp("focus.pkl"), dp("find.pkl"), wk(F["buy"]), wk(F["buy"].replace(".pdf", ".xlsx"))]),
                ("NMA / NMV PM gaps and salesman review", ["pm_focus.py", dp("find.pkl"), dp("md.pkl"), dp("pmf.pkl"), wk(F["pm"]), wk(F["pm"].replace(".pdf", ".xlsx"))]),
                ("NMW supply to the stores", ["nmw_supply.py", dp("deep.pkl"), dp("find.pkl"), dp("focus.pkl"), wk(F["nmw"]), wk(F["nmw"].replace(".pdf", ".xlsx"))]),
                ("RG Life sales", ["rg_nov.py", m_from, m_to, WORK]),
                ("review pack (pass 1)", ["md_pack.py", dp("md.pkl"), wk(F["pack"]), wk(F["salesman"]), dp("compare.pkl"), A.month_a, month_b]),
                ("review pack (pass 2, page numbers)", ["md_pack.py", dp("md.pkl"), wk(F["pack"]), wk(F["salesman"]), dp("compare.pkl"), A.month_a, month_b])]
steps = ([] if A.skip_data else data_steps) + report_steps
log = open(os.path.join(OUT, "build.log"), "a", encoding="utf-8")
times = []
for i, (name, cmd) in enumerate(steps, 1):
    print(f"STEP {i}/{len(steps)} {name}", flush=True)
    t0 = time.time()
    log.write(f"\n===== {dt.datetime.now():%Y-%m-%d %H:%M:%S} {name}: {' '.join(cmd)}\n"); log.flush()
    r = subprocess.run([PY, os.path.join(HERE, cmd[0]), *cmd[1:]], cwd=HERE, env=env, stdout=log, stderr=subprocess.STDOUT)
    times.append({"step": name, "seconds": round(time.time() - t0), "ok": r.returncode == 0})
    if not times[-1]["ok"]:
        print(f"FAILED {name} (exit {r.returncode}); see {os.path.join(OUT, 'build.log')}", flush=True)
        sys.exit(1)

# ------------------------------------------------------------------ deliverables, numbered like the folder handed over on 20-12
order = [("01", F["pack"]), ("02", F["compare"]), ("03", F["all"]), ("04", F["sup"]), ("05", F["buy"]), ("06", F["exp"]), ("07", F["salesman_pdf"]), ("07", F["salesman"]), ("08", F["deep"]), ("10", F["pm"]), ("11", F["nmw"])]
files = []
for no, name in order:
    for n_ in ([name] if name.endswith(".xlsx") or name == F["salesman_pdf"] else [name, name.replace(".pdf", ".xlsx")]):
        if os.path.exists(wk(n_)):
            shutil.copy2(wk(n_), os.path.join(OUT, f"{no} {n_}"))
            files.append(f"{no} {n_}")
for n_ in sorted(os.listdir(WORK)):
    if n_.startswith("RG Life Sales"):
        shutil.copy2(wk(n_), os.path.join(OUT, f"09 {n_}"))
        files.append(f"09 {n_}")
manifest = {"tenant": params.TENANT, "date": today.isoformat(), "month": month, "month_a": A.month_a, "month_b": month_b,
            "built": dt.datetime.now().isoformat(timespec="seconds"), "files": [{"name": n_, "bytes": os.path.getsize(os.path.join(OUT, n_))} for n_ in files],
            "steps": times}
json.dump(manifest, open(os.path.join(OUT, "manifest.json"), "w"), indent=1)
print(f"DONE {OUT}", flush=True)
