"""Nathan Medicals - expiry report (owner 20-12): batches already expired and still in the store (not returned to the supplier),
and batches expiring in the next 120 days (owner 21-12: 120 days, the non-moving rule) with what will not sell in time and what to do with it.
Every store and NMW, batch level, read only from the head-office copy. One topic per page; Excel with every batch.
usage: python expiry_report.py OUT.pdf OUT.xlsx [OUT.pkl]
OUT.pdf "-" = data only. OUT.pkl = the batch frames (E expired, N expiring with will-not-sell and action, er) for allstores.py's non-moving and expiry page."""
import os, sys, time
import _env  # noqa: E402  (backend .env + backend on sys.path)
import numpy as np, pandas as pd
from config.database import get_connection
import kit
from kit import *

T = "A7EB45BD-BDD7-4EE6-BD7B-61D1C7F4305D"
OUT_PDF, OUT_XLSX = sys.argv[1:3]
TODAY = pd.Timestamp.today().normalize()
M0 = TODAY.to_period("M")
HZ = 120                                                       # days ahead (owner 21-12: under 120 days of life = dead / expiry)
END = TODAY + pd.Timedelta(days=HZ)
MONTHS = list(pd.period_range(M0, END.to_period("M"), freq="M"))  # this month to the month of END
SALE_MONTHS = [M0 - 3, M0 - 2, M0 - 1]                         # last 3 full months
OWN = r"^~?NATHAN MEDICALS?\b(?!\s*AGENC)"
kit.FOOT = "Nathan Medicals · Expiry: expired in stock and expiring in 120 days · Nexora engine, head-office copy (read only)"
kit.PG_FILE = os.path.join(_env.WORK, "expiry_pages.json")
L = lambda v: lakh(v, 2)
pctf = lambda a, b: f"{a / b * 100:.0f}%" if b else "–"

conn = get_connection(); cur = conn.cursor()


def q(sql, *a):
    t = time.time(); cur.execute(sql, *a)
    df = pd.DataFrame.from_records(cur.fetchall(), columns=[d[0] for d in cur.description])
    print(f"{len(df):,} rows in {time.time() - t:.1f}s", flush=True)
    return df


J = "JOIN dbo.stores s ON s.store_id = x.store_id"
b = q(f"""SELECT s.store_code st, x.ProductCode pc, x.BatchCode bc, LTRIM(RTRIM(ISNULL(x.BatchDescription, ''))) batch, x.Stock stock,
                 ISNULL(NULLIF(x.SaleUnit, 0), 1) su, x.ItemCost cost, x.MRP mrp, CAST(x.ExpiryDate AS date) exp, CAST(x.GrnDate AS date) grn,
                 LTRIM(RTRIM(ISNULL(x.InvoiceNumber, ''))) inv, LTRIM(RTRIM(ISNULL(x.SupplierCode, ''))) sup, CAST(x.LastSaleDate AS date) last_sale
          FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.Stock > 0 AND x.ExpiryDate <= ?""", T, END.date().isoformat())
allb = q(f"""SELECT s.store_code st, x.ProductCode pc, CAST(x.ExpiryDate AS date) exp, SUM(x.Stock) stock
             FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.Stock > 0
             GROUP BY s.store_code, x.ProductCode, CAST(x.ExpiryDate AS date)""", T)
prod = q(f"""SELECT s.store_code st, x.ProductCode pc, LTRIM(RTRIM(x.ProductName)) name, x.ProductType ptype
             FROM sync.Products x {J} WHERE x.tenant_id = ? AND s.is_active = 1""", T)
sup = q(f"""SELECT s.store_code st, LTRIM(RTRIM(x.suppliercode)) sup, MAX(LTRIM(RTRIM(x.suppliername))) sname
            FROM sync.Suppliers x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, LTRIM(RTRIM(x.suppliercode))""", T)
sale = q(f"""SELECT s.store_code st, x.ProductCode pc, SUM(x.SaleQuantity) q3
             FROM sync.ProductTrans x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.MonthOfStatistics >= ? AND x.MonthOfStatistics < ?
             GROUP BY s.store_code, x.ProductCode""", T, SALE_MONTHS[0].to_timestamp().date().isoformat(), M0.to_timestamp().date().isoformat())
er = q(f"""SELECT s.store_code st, MAX(CAST(x.TransactionDate AS date)) last_er,
                  SUM(CASE WHEN x.TransactionDate > DATEADD(day, -90, GETDATE()) THEN -x.Quantity * x.Itemcost / NULLIF(p.SaleUnit, 0) ELSE 0 END) er90
           FROM sync.ProductSaleInformation x {J}
           LEFT JOIN sync.Products p ON p.store_id = x.store_id AND p.ProductCode = x.ProductCode
           WHERE x.tenant_id = ? AND s.is_active = 1 AND RTRIM(x.SeriesName) = 'ER' AND x.TransactionValidity = 0 AND x.TransactionDate > DATEADD(year, -2, GETDATE())
           GROUP BY s.store_code""", T)
names = dict(q("SELECT store_code, store_name FROM dbo.stores WHERE tenant_id = ? AND is_active = 1", T).values)
conn.close()

for df, cols in ((b, ("stock", "su", "cost", "mrp")), (allb, ("stock",)), (sale, ("q3",)), (er, ("er90",))):
    for c in cols:
        df[c] = pd.to_numeric(df[c], errors="coerce").fillna(0)
for df, cols in ((b, ("exp", "grn", "last_sale")), (allb, ("exp",)), (er, ("last_er",))):
    for c in cols:
        df[c] = pd.to_datetime(df[c], errors="coerce")
STORES = sorted(set(b.st) | set(names), key=lambda s: (s == "NMW", s))
b = b.merge(prod, on=["st", "pc"], how="left").merge(sup, on=["st", "sup"], how="left")
b["name"] = b.name.fillna("Code " + b.pc.astype(str))
b["grp"] = np.where(b.ptype == 0, "Non-pharma", "Pharma")
b["sname"] = b.sname.fillna(b.sup.replace("", "–"))
b["own"] = b.sname.str.upper().str.contains(OWN, regex=True)
b["value"] = b.stock * b.cost / b.su
sale["pm"] = sale.q3 / 3
b = b.merge(sale[["st", "pc", "pm"]], on=["st", "pc"], how="left").fillna({"pm": 0})

# ------------------------------------------------------------------ expired, still in stock
E = b[b.exp < TODAY].copy()
E["months_ago"] = ((TODAY - E.exp).dt.days / 30.44)
AGE = ["Under 1 month", "1-3 months", "3-6 months", "6-12 months", "Over 12 months"]
E["age"] = pd.cut(E.months_ago, [-1, 1, 3, 6, 12, 1e9], labels=AGE).astype(str)
E["action"] = np.select([E.st == "NMW", E.own, E.months_ago > 12],
                        ["Return to the supplier (NMW)", "Send back to NMW / sister store", "Ask the supplier; else write-off (MD)"],
                        "Return to the supplier now")

# ------------------------------------------------------------------ expiring in the next 120 days: what will not sell in time (first expiry first out)
N = b[(b.exp >= TODAY) & (b.exp <= END)].copy()
N["month"] = N.exp.dt.to_period("M")
ab = allb[allb.exp >= TODAY].sort_values(["st", "pc", "exp"])
ab["before"] = ab.groupby(["st", "pc"]).stock.cumsum() - ab.stock           # stock of the same item that expires earlier (sells first)
N = N.merge(ab[["st", "pc", "exp", "before"]], on=["st", "pc", "exp"], how="left").fillna({"before": 0})
N["months_left"] = ((N.exp - TODAY).dt.days / 30.44).clip(lower=0)
N["can_sell"] = (N.pm * N.months_left - N.before).clip(lower=0)
N["unsold"] = (N.stock - N.can_sell).clip(lower=0)
N["risk_v"] = N.unsold * N.cost / N.su
# the stores that sell the item (for a transfer); store codes are per store, so match by product name
other = sale.merge(prod[["st", "pc", "name"]], on=["st", "pc"])
other = other[other.pm > 0].groupby("name").apply(lambda g: dict(zip(g.st, g.pm))).to_dict()


def best_other(r):
    d = {k: v for k, v in other.get(r["name"], {}).items() if k != r["st"] and k != "NMW"}
    return max(d, key=d.get) if d else ""


N["sells_at"] = [best_other(r) for r in N[["name", "st"]].to_dict("records")]
N["action"] = np.select([N.unsold <= 0, N.sells_at != "", N.own, N.pm > 0],
                        ["Will sell: keep in front", "Transfer to " + N.sells_at, "Send back to NMW", "Sell first, return the rest"],
                        "Return to the supplier now")
EXPS = sorted(N.month.unique())
if len(sys.argv) > 3:
    import pickle
    pickle.dump({"today": TODAY, "end": END, "hz": HZ, "E": E, "N": N, "er": er}, open(sys.argv[3], "wb"))
    if OUT_PDF == "-":                                                   # data only: python expiry_report.py - - OUT.pkl
        print(f"saved {sys.argv[3]}"); sys.exit(0)

# ------------------------------------------------------------------ PDF
doc = Doc(OUT_PDF)
doc.doc.title = "Nathan Medicals - expiry report"
LW = 492
RW = W - LW - 10
mlab = lambda m: m.strftime("%b %Y")


def body_h(title, sub, kpi=None):
    extra = [kpi, Spacer(1, 8)] if kpi is not None else []
    return H - doc.head_h(title, sub, extra) - 6


def side(found, improve, foot=None):
    items = [box("What we found", found, RW, "r"), box("How to improve", improve, RW, "g")]
    if foot:
        items.append(note(foot))
    return stack(items, RW)


def std_page(key, t, sub, k, head, rows, widths, right, found, improve, foot=None, top=None):
    bh = body_h(t, sub, k)
    parts = []
    if top is not None:
        parts += [top, Spacer(1, 6)]
        bh -= height(top, LW) + 6
    tb, n = fill_table(head, rows, widths, bh, right=right)
    doc.page(t, sub, [k, Spacer(1, 8), two_col(stack(parts + [tb], LW, gap=0) if parts else tb, side(found, improve, foot), LW, RW, 10)], key=key)
    return n


erd = er.set_index("st")
ER90 = er.er90.sum()

# ============================================================== 1 overview
rows = []
for s in STORES + ["Total"]:
    e_ = E if s == "Total" else E[E.st == s]
    n_ = N if s == "Total" else N[N.st == s]
    le = erd.last_er.get(s) if s != "Total" else None
    rows.append([s, num(len(e_)), L(e_.value.sum()), L(e_[e_.months_ago <= 3].value.sum()), L(e_[(e_.months_ago > 3) & (e_.months_ago <= 12)].value.sum()),
                 L(e_[e_.months_ago > 12].value.sum())] + [L(n_[n_.month == m].value.sum()) for m in MONTHS]
                + [L(n_.risk_v.sum()), d8(le) if le is not None and le == le else ("" if s == "Total" else "none"),
                   L(ER90 if s == "Total" else erd.er90.get(s, 0))])
quiet = [s for s in STORES if s != "NMW" and (s not in erd.index or erd.last_er[s] < TODAY - pd.Timedelta(days=60))]
t = "Expiry, every store: expired still in stock, and expiring in the next 120 days"
sub = (f"Batches in stock on {TODAY:%d-%m-%Y} (head-office copy). Expired = expiry date before today and still in stock, i.e. not yet returned to the "
       f"supplier (ER). Next 120 days = expiring {TODAY:%d-%m-%Y} to {END:%d-%m-%Y}. Will not sell = the part of a batch its store will not sell "
       "before expiry at the last 3 months' sale, earlier batches selling first. Values at cost.")
k = kpis([(L(E.value.sum()), f"expired, still in stock ({num(len(E))} batches)", "r"), (L(E[E.months_ago <= 3].value.sum()), "of it expired in the last 3 months", "c"),
          (L(N.value.sum()), f"expiring by {END:%d-%m-%Y} ({num(len(N))} batches)", "c"), (L(N.risk_v.sum()), "of it will not sell in time", "r"),
          (L(ER90), "returned as expiry (ER) in 90 days", "g")])
tb = table(["Store", "Expired batches", "Expired value", "Expired < 3 m", "3-12 m ago", "Over 12 m ago"] + [mlab(m) for m in MONTHS]
           + ["Will not sell", "Last ER", "ER 90 days"], rows, [44, 56, 62, 60, 58, 60] + [232 / len(MONTHS)] * len(MONTHS) + [62, 54, W - 688], right=tuple(range(1, 13)), bold_last=True)
by_type = []
for g in ("Pharma", "Non-pharma"):
    by_type.append([g, num(len(E[E.grp == g])), L(E[E.grp == g].value.sum()), num(len(N[N.grp == g])), L(N[N.grp == g].value.sum()), L(N[N.grp == g].risk_v.sum())])
by_type.append(["Total", num(len(E)), L(E.value.sum()), num(len(N)), L(N.value.sum()), L(N.risk_v.sum())])
acts = N.groupby(N.action.str.replace(r"^Transfer to .*", "Transfer to the store that sells it", regex=True)).agg(n=("value", "size"), v=("value", "sum"), r=("risk_v", "sum"))
act_rows = [[a, num(r.n), L(r.v), L(r.r)] for a, r in acts.sort_values("v", ascending=False).iterrows()] + [["Total", num(len(N)), L(N.value.sum()), L(N.risk_v.sum())]]
LW2 = W * 0.58; RW2 = W - LW2 - 10
tt = table(["Type", "Expired batches", "Expired value", "Batches 120 d", "Value 120 d", "Will not sell"], by_type, [70, 66, 70, 62, 66, LW2 - 334],
           right=(1, 2, 3, 4, 5), bold_last=True)
ta = table(["Next 120 days: action", "Batches", "Value", "Will not sell"], act_rows, [LW2 - 210, 60, 70, 80], right=(1, 2, 3), bold_last=True)
top5 = E.groupby("sname").agg(n=("value", "size"), v=("value", "sum"), st=("st", lambda x: ", ".join(sorted(set(x))))).sort_values("v", ascending=False)
tsup = table(["Supplier", "Stores", "Batches", "Value"], [[short(n_, 34), r.st, num(r.n), L(r.v)] for n_, r in top5.head(5).iterrows()]
             + [["All suppliers", "", num(len(E)), L(E.value.sum())]], [LW2 - 250, 110, 60, 80], right=(2, 3), bold_last=True)
worst = E.groupby("st").value.sum().idxmax() if len(E) else "–"
found = [f"{L(E.value.sum())} of expired stock ({num(len(E))} batches) is still on the shelves and not returned; most at {worst} "
         f"({L(E[E.st == worst].value.sum())}).",
         f"{L(E[E.months_ago > 12].value.sum())} expired over a year ago: most suppliers will no longer take it back.",
         f"{L(N.value.sum())} expires by {END:%d-%m-%Y}; at the present sale {L(N.risk_v.sum())} of it will not sell in time.",
         (f"No expiry return (ER) booked for 60+ days at {', '.join(quiet)}." if quiet else "Every store booked an expiry return in the last 60 days.")]
improve = ["Expired stock: pack and return to each supplier this week (page 2 list); book the ER the same day.",
           "Next 120 days: transfer to the store that sells it now; what nobody sells goes back to the supplier before expiry.",
           "Monthly: 3-month expiry list per store on the 1st; ER booked by the 10th; MD sees expired value per store.",
           "At GRN: refuse stock with under 6 months of life unless it sells in a month."]
doc.page(t, sub, [k, Spacer(1, 8), P("Every store", H3), tb, Spacer(1, 8),
                  two_col(stack([P("Pharma and non-pharma", H3), tt, Spacer(1, 6), P("Expiring in 120 days: what to do", H3), ta, Spacer(1, 6), P("Expired in stock: biggest suppliers to return to", H3), tsup], LW2, gap=0),
                          stack([box("What we found", found, RW2, "r"), box("What to do", improve, RW2, "g")], RW2), LW2, RW2, 10)], key="overview")

# ============================================================== 2 expired: return list by supplier
es = E.groupby("sname").agg(stores=("st", lambda x: "All 5 stores" if len(set(x) - {"NMW"}) >= 5 else ", ".join(sorted(set(x)))), batches=("value", "size"), items=("pc", "nunique"),
                            value=("value", "sum"), recent=("months_ago", lambda x: 0), newest=("exp", "max"), oldest=("exp", "min")).reset_index()
es["recent"] = es.sname.map(E[E.months_ago <= 3].groupby("sname").value.sum()).fillna(0)
es["old"] = es.sname.map(E[E.months_ago > 12].groupby("sname").value.sum()).fillna(0)
es = es.sort_values("value", ascending=False)
rows = [[short(r.sname, 30), short(r.stores, 22), num(r.batches), rs(r.value), rs(r.recent), rs(r.old), d8(r.newest), d8(r.oldest)] for r in es.itertuples()]
t = "Expired stock still in the stores: return list by supplier"
sub = ("Expired batches in stock, grouped by the supplier of the batch (as booked on the batch). Expired < 3 m = the part most suppliers still accept; "
       "over 12 m = usually past the supplier's return time. Every batch with its store, invoice and GRN date is in the Excel.")
own_v = E[E.own].value.sum()
k = kpis([(L(E.value.sum()), "expired, still in stock", "r"), (num(es.shape[0]), "suppliers to return to", "c"),
          (L(es.head(10).value.sum()), "with the top 10 suppliers", "c"), (L(own_v), "came from NMW / a sister store", "p"),
          (L(E[E.months_ago > 12].value.sum()), "expired over 12 months ago", "r")])
found = [f"Top 10 suppliers hold {pctf(es.head(10).value.sum(), E.value.sum())} of the expired value: one return per supplier clears most of it.",
         f"Biggest: " + "; ".join(f"{short(r.sname, 24)} {rs(r.value)}" for r in es.head(3).itertuples()) + ".",
         f"{L(own_v)} came from NMW or a sister store: send it back to NMW, which returns it to the supplier.",
         f"{L(es.recent.sum())} expired in the last 3 months: still inside most return windows if sent now."]
improve = ["One expiry bag per supplier in each store; the rep collects it on the next visit against a credit note.",
           "Book the ER the day the stock leaves the store; the credit note is matched in accounts.",
           "Suppliers who refuse returns: buy smaller quantities from them, or none of the slow items.",
           "Over 12 months old: final call with the supplier, then a write-off list for the MD."]
std_page("supplier", t, sub, k, ["Supplier", "Stores", "Batches", "Value", "Expired < 3 m", "Over 12 m", "Newest", "Oldest"], rows,
         [128, 90, 40, 52, 52, 48, 40, LW - 450], (2, 3, 4, 5), found, improve,
         top=table(["", "Batches", "Value"], [["Total, all suppliers", num(len(E)), rs(E.value.sum())]], [LW - 140, 60, 80], right=(1, 2), bold_last=True))

# ============================================================== 3 expired: batch list
Eb = E.sort_values("value", ascending=False)
rows = [[r.st, short(r.name, 26), "NP" if r.grp != "Pharma" else "Ph", short(r.batch, 10), d8(r.exp), num(r.stock), rs(r.value), short(r.sname, 18),
         d8(r.last_sale)] for r in Eb.itertuples()]
t = "Expired stock still in the stores: the biggest batches"
sub = "Each expired batch in stock, biggest value first (all of them in the Excel, one sheet per store). Units are sale units; value at cost."
k = kpis([(L(E[E.st == s].value.sum()), f"{s} expired in stock", "r") for s in E.groupby("st").value.sum().sort_values(ascending=False).index[:5]])
found = [f"The 20 biggest batches hold {L(Eb.head(20).value.sum())} ({pctf(Eb.head(20).value.sum(), E.value.sum())} of the expired value).",
         f"{num(int((Eb.last_sale.isna() | (Eb.last_sale < Eb.exp - pd.Timedelta(days=180))).sum()))} expired batches had no sale in the last 6 months "
         "before expiry: they were dead long before they expired.",
         f"Non-pharma: {L(E[E.grp != 'Pharma'].value.sum())} of the expired value ({num(int((E.grp != 'Pharma').sum()))} batches)."]
improve = ["Store manager checks this list on the shelf this week: pull, pack, label with the supplier.",
           "A batch with no sale for 90 days and under 6 months of life goes on the transfer / return list then, not at expiry.",
           "Expired stock is kept in a separate locked rack, never on the selling shelf."]
std_page("expired", t, sub, k, ["Store", "Product", "Type", "Batch", "Expiry", "Units", "Value", "Supplier", "Last sold"], rows,
         [32, 126, 26, 48, 40, 34, 52, 92, LW - 450], (5, 6), found, improve)

# ============================================================== 4 next 120 days: store x month and supplier
rows = []
for s in STORES + ["Total"]:
    n_ = N if s == "Total" else N[N.st == s]
    rows.append([s, num(len(n_))] + [L(n_[n_.month == m].value.sum()) for m in MONTHS] + [L(n_.value.sum()), L(n_[n_.unsold <= 0].value.sum()),
                                                                                          L(n_.risk_v.sum()), pctf(n_.risk_v.sum(), n_.value.sum())])
top = table(["Store", "Batches"] + [mlab(m) for m in MONTHS] + ["Total", "Will sell", "Will not sell", "%"], rows,
            [42, 44] + [200 / len(MONTHS)] * len(MONTHS) + [54, 52, 58, LW - 450], right=tuple(range(1, len(MONTHS) + 6)), bold_last=True)
ns = N.groupby("sname").agg(stores=("st", lambda x: "All 5 stores" if len(set(x) - {"NMW"}) >= 5 else ", ".join(sorted(set(x)))), batches=("value", "size"), value=("value", "sum"), risk=("risk_v", "sum"),
                            first=("exp", "min")).reset_index().sort_values("risk", ascending=False)
ns = ns[ns.risk > 0]
rows = [[short(r.sname, 30), short(r.stores, 24), num(r.batches), rs(r.value), rs(r.risk), d8(r.first)] for r in ns.itertuples()]
t = f"Expiring in the next 120 days (to {END:%d-%m-%Y}): by store, month and supplier"
sub = (f"Batches in stock that expire from today to {END:%d-%m-%Y} (120 days). Will not sell = the part the store will not sell before expiry at its last "
       "3 months' sale (earlier batches of the item sell first). Supplier table: the value that will not sell, by the supplier of the batch - the return list.")
k = kpis([(L(N.value.sum()), f"expiring by {END:%d-%m-%Y}", "c"), (L(N[N.unsold <= 0].value.sum()), "will sell in time", "g"),
          (L(N.risk_v.sum()), "will not sell in time", "r"), (L(N[N.action.str.startswith("Transfer")].risk_v.sum()), "another store sells it: transfer", "p"),
          (L(N[N.month == M0].risk_v.sum() + N[N.month == M0 + 1].risk_v.sum()), f"will not sell, expiring by {(M0 + 1).to_timestamp(how='end'):%d-%m-%Y}", "r")])
found = [f"{L(N.value.sum())} expires by {END:%d-%m-%Y}; {L(N.risk_v.sum())} of it ({pctf(N.risk_v.sum(), N.value.sum())}) will not sell in time at the present sale.",
         f"{L(N[N.action.str.startswith('Transfer')].risk_v.sum())} of that sells at another store: a transfer this week saves it.",
         f"{L(N[N.action.str.startswith('Return')].risk_v.sum())} has no sale anywhere in the group: return to the supplier before it expires.",
         f"Most at risk: " + ", ".join(f"{s} {L(N[N.st == s].risk_v.sum())}" for s in N.groupby('st').risk_v.sum().sort_values(ascending=False).index[:3]) + "."]
improve = ["This week: transfers to the selling store (page 5 list), then returns for the rest.",
           "Batches expiring next month go to the front of the shelf and the counter offers them first.",
           "Supplier returns before the expiry month (most suppliers refuse after the expiry).",
           "Monthly 3-month expiry list on the 1st, checked by the store manager and the PM."]
std_page("next", t, sub, k, ["Supplier", "Stores", "Batches", "Value", "Will not sell", "First expiry"], rows, [150, 110, 44, 62, 62, LW - 428], (2, 3, 4),
         found, improve, top=top)

# ============================================================== 5 next 120 days: batches that will not sell
Nb = N[N.risk_v > 0].sort_values("risk_v", ascending=False)
rows = [[r.st, short(r.name, 24), short(r.batch, 12), d8(r.exp), num(r.stock), f"{r.pm:.1f}", num(r.unsold), rs(r.risk_v), short(r.action, 30)]
        for r in Nb.itertuples()]
t = "Expiring in 120 days and will not sell in time: what to do with each batch"
sub = (f"Batches expiring by {END:%d-%m-%Y} (120 days) that the store will not sell in time, biggest value first. Sale / month = the store's average of the "
       "last 3 months. Transfer to = the store that sells it most. Every batch, including those that will sell, is in the Excel.")
k = kpis([(num(len(Nb)), "batches that will not sell in time", "r"), (L(Nb.risk_v.sum()), "value that will not sell", "r"),
          (L(Nb[Nb.action.str.startswith("Transfer")].risk_v.sum()), "transfer to a selling store", "p"),
          (L(Nb[Nb.action.str.startswith("Return")].risk_v.sum()), "return to the supplier", "c"),
          (L(Nb[Nb.action.str.startswith(("Sell", "Send"))].risk_v.sum()), "sell first / back to NMW", "g")])
found = [f"{num(int((Nb.pm == 0).sum()))} of these batches had no sale at their store in 3 months: they were bought or sent in without demand.",
         f"The 20 biggest hold {L(Nb.head(20).risk_v.sum())} ({pctf(Nb.head(20).risk_v.sum(), Nb.risk_v.sum())}).",
         f"Non-pharma: {L(Nb[Nb.grp != 'Pharma'].risk_v.sum())} of the value that will not sell."]
improve = ["Store manager acts on each line this week: transfer, counter-first or return.",
           "NMW collects the transfer list on its next delivery round (no courier cost).",
           "Do not re-order an item while a batch of it is on this list."]
std_page("batches", t, sub, k, ["Store", "Product", "Batch", "Expiry", "Units", "Sale / month", "Will not sell", "Value", "What to do"], rows,
         [30, 104, 56, 40, 30, 38, 42, 46, LW - 386], (4, 5, 6, 7), found, improve)

# ============================================================== 6 plan
plan = [["Expired in stock", f"{L(E.value.sum())} in {num(len(E))} batches not returned; most {worst}",
         "Pack per supplier and return this week; ER booked the same day", "Store mgr", "Nil expired stock in the store by the 10th"],
        ["Expired over 12 months", f"{L(E[E.months_ago > 12].value.sum())}", "Last call with the supplier, then write-off list", "Store mgr + MD", "Cleared in 1 month"],
        ["Next 120 days, sells elsewhere", f"{L(N[N.action.str.startswith('Transfer')].risk_v.sum())} will not sell at its store",
         "Transfer to the store that sells it, this week", "Store mgr + NMW", "Transferred by month end"],
        ["Next 120 days, no sale anywhere", f"{L(N[N.action.str.startswith('Return')].risk_v.sum())}", "Return to the supplier before the expiry month",
         "Store mgr", "Returned before expiry"],
        ["ER booking", ("No ER for 60+ days at " + ", ".join(quiet)) if quiet else "ER booked at every store",
         "ER booked monthly by the 10th; accounts matches the credit notes", "Accounts", "Every store every month"],
        ["Buying", "Short-dated stock and slow items bought in bulk", "Refuse under 6 months of life at GRN; slow items in small quantities", "PM", "No new expiry from new GRN"]]
t = "Expiry: what to do, who and the target"
sub = "One line per expiry topic. The store manager reports the expired and 3-month lists every Monday; the MD sees the value per store on the 1st."
k = kpis([(L(E.value.sum()), "expired to return now", "r"), (L(N.risk_v.sum()), "will expire unsold in 120 days", "r"),
          (L(N[N.action.str.startswith("Transfer")].risk_v.sum()), "saved by transfers", "g"), (L(ER90), "ER booked in 90 days", "c"),
          (L(E.value.sum() + N.risk_v.sum()), "expiry value to clear", "p")])
BIG = S(size=9.8, lead=13.2); BIGB = S(font="UIB", size=9.8, lead=13.2)
tb = table(["Topic", "Issue today", "What to do", "Who", "Target"], [[P(a, BIGB), P(esc(b_), BIG), P(esc(c), BIG), P(d, BIG), P(e, BIG)] for a, b_, c, d, e in plan],
           [130, 210, 260, 96, W - 696], extra=[("VALIGN", (0, 0), (-1, -1), "TOP"), ("TOPPADDING", (0, 1), (-1, -1), 6), ("BOTTOMPADDING", (0, 1), (-1, -1), 6)])
ctrl = [["1st of the month", "3-month expiry list per store (this report); transfers and returns decided.", "Store mgr + PM"],
        ["Every Monday", "Expired-in-stock list per store; packed per supplier; ER booked.", "Store manager"],
        ["By the 10th", "All expired stock returned and ER booked; credit notes matched.", "Accounts"],
        ["At every GRN", "Expiry date checked: under 6 months of life refused unless it sells in a month.", "GRN staff"]]
tw = table(["When", "Control", "Who"], [[P(a, BIGB), P(b_, BIG), P(c, BIG)] for a, b_, c in ctrl], [120, W - 300, 180])
doc.page(t, sub, [k, Spacer(1, 10), tb, Spacer(1, 12), P("Monthly and weekly controls", H3), tw], key="plan")
doc.build()

# ------------------------------------------------------------------ Excel
from openpyxl.styles import Font, PatternFill, Alignment
from openpyxl.utils import get_column_letter

ec = {"st": "Store", "pc": "Code", "name": "Product", "grp": "Type", "batch": "Batch", "exp": "Expiry", "stock": "Units", "su": "Units per pack",
      "cost": "Cost per pack", "mrp": "MRP", "value": "Value at cost", "sname": "Supplier", "inv": "Invoice", "grn": "GRN date", "last_sale": "Last sold",
      "age": "Expired", "action": "What to do"}
nc = {**{k_: v for k_, v in ec.items() if k_ != "age"}, "pm": "Sale / month (3 m)", "months_left": "Months left", "unsold": "Will not sell (units)",
      "risk_v": "Will not sell (value)", "sells_at": "Sells most at"}
nc = {k_: nc[k_] for k_ in ["st", "pc", "name", "grp", "batch", "exp", "stock", "su", "cost", "mrp", "value", "pm", "months_left", "unsold", "risk_v",
                            "sname", "inv", "grn", "last_sale", "sells_at", "action"]}
summ = pd.DataFrame([dict(Store=s, **{"Expired batches": int((E.st == s).sum()), "Expired value": E[E.st == s].value.sum(),
                                      "Expired < 3 m": E[(E.st == s) & (E.months_ago <= 3)].value.sum(),
                                      "Expired over 12 m": E[(E.st == s) & (E.months_ago > 12)].value.sum(),
                                      **{f"Expiring {mlab(m)}": N[(N.st == s) & (N.month == m)].value.sum() for m in MONTHS},
                                      "Will not sell": N[N.st == s].risk_v.sum(), "ER 90 days": erd.er90.get(s, 0)}) for s in STORES])
sheets = [("Summary", summ, f"Every store, {TODAY:%d-%m-%Y}. Values at cost."),
          ("Expired by supplier", es.drop(columns=["recent"]).assign(recent=es.recent)[["sname", "stores", "batches", "items", "value", "recent", "old", "newest", "oldest"]]
           .rename(columns={"sname": "Supplier", "stores": "Stores", "batches": "Batches", "items": "Items", "value": "Value", "recent": "Expired < 3 m",
                            "old": "Expired over 12 m", "newest": "Newest expiry", "oldest": "Oldest expiry"}), "Return list: expired batches in stock by supplier."),
          ("Expired batches", E.sort_values(["st", "sname", "value"], ascending=[True, True, False])[list(ec)].rename(columns=ec), "Every expired batch in stock."),
          ("Next 120 days by supplier", ns.rename(columns={"sname": "Supplier", "stores": "Stores", "batches": "Batches", "value": "Value", "risk": "Will not sell",
                                                           "first": "First expiry"}), "Value that will not sell in time, by supplier."),
          ("Next 120 days batches", N.sort_values(["st", "exp", "risk_v"], ascending=[True, True, False])[list(nc)].rename(columns=nc),
           f"Every batch expiring {TODAY:%d-%m-%Y} to {END:%d-%m-%Y}.")]
for s in STORES:
    e_ = E[E.st == s].assign(status="Expired")
    n_ = N[N.st == s].assign(status="Expiring by " + END.strftime("%d-%m-%Y"))
    df = pd.concat([e_, n_]).sort_values(["status", "exp", "value"], ascending=[True, True, False])
    cols = {"status": "Status", **{k_: v for k_, v in nc.items() if k_ != "st"}}
    sheets.append((s, df.reindex(columns=list(cols)).rename(columns=cols), f"{s} ({names.get(s, s)}): expired in stock and expiring in 120 days."))
NOSUM = {"Code", "Units per pack", "Cost per pack", "MRP", "Sale / month (3 m)", "Months left"}
HEAD_ = PatternFill("solid", fgColor="1E5B45")
with pd.ExcelWriter(OUT_XLSX, engine="openpyxl") as w:
    for name, df, note_ in sheets:
        df = df.reset_index(drop=True).replace([np.inf, -np.inf], np.nan)
        for c in df.columns:
            if isinstance(df[c].dtype, pd.PeriodDtype):
                df[c] = df[c].astype(str)
        num_cols = [c for c in df.columns if pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]) and c not in NOSUM]
        if num_cols and len(df):
            tot_ = {c: df[c].sum() for c in num_cols}
            tot_[df.columns[0]] = "Total"
            df = pd.concat([df, pd.DataFrame([tot_])], ignore_index=True)
        df.to_excel(w, sheet_name=name[:31], index=False, startrow=1)
        ws = w.book[name[:31]]
        ws["A1"] = note_
        ws["A1"].font = Font(italic=True, size=9, color="5E6B63")
        for c in ws[2]:
            c.fill, c.font = HEAD_, Font(bold=True, color="FFFFFF", size=9)
            c.alignment = Alignment(wrap_text=True, vertical="center")
        if num_cols and len(df) > 1:
            for c in ws[ws.max_row]:
                c.font = Font(bold=True, size=9)
        ws.freeze_panes = "B3"
        ws.auto_filter.ref = f"A2:{get_column_letter(ws.max_column)}{ws.max_row - (1 if num_cols else 0)}"
        for i, col in enumerate(df.columns, 1):
            width = max([len(str(col))] + [len(str(v_)) for v_ in df[col].head(200)])
            ws.column_dimensions[get_column_letter(i)].width = min(max(width + 2, 8), 44)
            if pd.api.types.is_float_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "#,##0.00" if col in NOSUM else "#,##0"
            if pd.api.types.is_datetime64_any_dtype(df[col]):
                for row in ws.iter_rows(min_row=3, min_col=i, max_col=i):
                    row[0].number_format = "dd-mm-yyyy"
print(OUT_XLSX)
