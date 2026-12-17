"""Read-only loader: one tenant's sync.* rows into pandas frames.

Every query is scoped by tenant_id and returns the store CODE as `st`, so the
engine never has to know store ids. Nothing here writes.
"""
from __future__ import annotations

import datetime as dt
import time

import pandas as pd

J = "JOIN dbo.stores s ON s.store_id = x.store_id"


def _df(cur, sql, *args):
    cur.execute(sql, *args)
    cols = [c[0] for c in cur.description]
    return pd.DataFrame.from_records(cur.fetchall(), columns=cols)


def tenant(cur, tenant_ref):
    """tenant_ref = tenant_id or tenant_code -> (tenant_id, tenant_code, tenant_name)."""
    cur.execute("SELECT CAST(tenant_id AS varchar(40)), tenant_code, tenant_name FROM dbo.tenants "
                "WHERE CAST(tenant_id AS varchar(40)) = ? OR tenant_code = ?", str(tenant_ref), str(tenant_ref))
    row = cur.fetchone()
    if not row:
        raise ValueError(f"Tenant not found: {tenant_ref}")
    return str(row[0]).upper(), row[1], row[2]


def stores(cur, tenant_id):
    return _df(cur, """SELECT store_code st, CAST(store_id AS varchar(40)) store_id, store_name, is_active
                       FROM dbo.stores WHERE tenant_id = ? ORDER BY store_code""", tenant_id)


def sync_status(cur, tenant_id):
    """Last finished sync per store (COMPLETED), plus any sync now running."""
    return _df(cur, """
        SELECT s.store_code st, CAST(s.store_id AS varchar(40)) store_id, s.store_name, s.is_active,
               (SELECT MAX(e.completed_at) FROM dbo.sync_execution e
                 WHERE e.store_id = s.store_id AND e.execution_status = 'COMPLETED') last_completed,
               (SELECT COUNT(*) FROM dbo.sync_execution e
                 WHERE e.store_id = s.store_id AND e.execution_status IN ('RUNNING', 'QUEUED', 'PENDING')
                   AND e.started_at >= DATEADD(hour, -2, GETDATE())) open_runs
        FROM dbo.stores s WHERE s.tenant_id = ? ORDER BY s.store_code""", tenant_id)


def below_cost_detail(cur, tenant_id, asof: dt.date, pairs, log=print):
    """Sale lines of the last 90 days, batches and the store's own change log (sync.EventLog, once synced) for the
    store-items that sold below cost. pairs = [(store_code, product_code), ...]. Read only."""
    a = asof.isoformat()
    by_st = {}
    for st, pc in pairs:
        by_st.setdefault(st, set()).add(int(pc))
    has_log = _df(cur, "SELECT OBJECT_ID('sync.EventLog') o").o.notna().all()
    lines, batches, events = [], [], []
    t = time.time()
    for st, pcs in by_st.items():
        inl = ",".join(str(x) for x in sorted(pcs))
        lines.append(_df(cur, f"""SELECT DISTINCT s.store_code st, x.ProductCode pc, x.TransactionDate d, x.Transactiontime t, RTRIM(x.SeriesName) ser,
                   x.Bnumber bn, x.Batchcode bc, x.Quantity qty, x.MRP mrp, x.DiscountPercentage dpct, x.Discountamount damt,
                   x.Transactionamount amt, x.Taxamount tax, x.CostOfSales cos, x.Itemcost ic, x.PurchasePrice pp, x.Username usr
            FROM sync.ProductSaleInformation x {J}
            WHERE x.tenant_id = ? AND s.store_code = ? AND x.ProductCode IN ({inl}) AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
              AND x.Quantity > 0 AND x.TransactionDate > DATEADD(day, -90, ?) AND x.TransactionDate <= ?""", tenant_id, st, a, a))
        batches.append(_df(cur, f"""SELECT s.store_code st, x.ProductCode pc, x.BatchCode bc, x.MRP b_mrp, x.ItemCost b_ic, x.PurchasePrice b_pp,
                   x.GrnDate b_grn, x.SaleUnit b_su
            FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.store_code = ? AND x.ProductCode IN ({inl})""", tenant_id, st))
        if has_log:
            codes = ",".join(f"'{x}'" for x in sorted(pcs))
            events.append(_df(cur, f"""SELECT s.store_code st, TRY_CAST(x.MasterCode AS int) pc, x.EventType etype, x.EventTime et, x.UserName usr,
                       CAST(x.Description AS varchar(600)) descr, x.TransNo tno, x.Status status
                FROM sync.EventLog x {J}
                WHERE x.tenant_id = ? AND s.store_code = ? AND x.MasterCode IN ({codes}) AND x.EventType IN ('3', '4', '10', '61', '65', '76', '94')
                  AND x.EventDate > DATEADD(day, -180, ?)""", tenant_id, st, a))
    cat = lambda f: pd.concat(f, ignore_index=True) if f else pd.DataFrame()
    out = dict(lines=cat(lines), batches=cat(batches), events=cat(events), has_log=bool(has_log))
    log(f"below-cost detail: {len(out['lines']):,} bill lines, {len(out['events']):,} change-log rows in {time.time() - t:.1f}s"
        + ("" if has_log else " (EventLog not synced yet)"))
    return out


def low_margin_lines(cur, tenant_id, d_from, d_to, log=print):
    """Per store-item sales of a chosen period (bill lines, de-duplicated): value, cost, discounts used, MRPs billed,
    and lines whose batch cost looks keyed wrong (above PTR + 2% or at the MRP). Read only."""
    t = time.time()
    df = _df(cur, f"""SELECT st, pc, COUNT(*) lines, COUNT(DISTINCT CONCAT(ser, '|', bn)) bills, SUM(qty) qty, SUM(amt) amt, SUM(cost) cos,
            SUM(damt) disc_amt, MIN(dpct) dmin, MAX(dpct) dmax, COUNT(DISTINCT dpct) dn, MIN(mrp) mrp_min, MAX(mrp) mrp_max,
            MIN(d) first_sale, MAX(d) last_sale,
            SUM(CASE WHEN (pp > 0 AND ic > pp * 1.02) OR (mrp > 0 AND ic >= mrp * 0.97) THEN 1 ELSE 0 END) err_lines,
            SUM(CASE WHEN cost > amt + 0.005 THEN 1 ELSE 0 END) loss_lines
        FROM (SELECT DISTINCT s.store_code st, x.ProductCode pc, x.TransactionDate d, RTRIM(x.SeriesName) ser, x.Bnumber bn, x.Batchcode bc,
                     x.Quantity qty, x.Transactionamount amt, x.CostOfSales cost, x.Discountamount damt, x.DiscountPercentage dpct,
                     x.MRP mrp, x.Itemcost ic, x.PurchasePrice pp
              FROM sync.ProductSaleInformation x {J}
              WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1 AND x.Quantity > 0
                AND x.TransactionDate >= ? AND x.TransactionDate < DATEADD(day, 1, ?)) u
        GROUP BY st, pc""", tenant_id, d_from.isoformat(), d_to.isoformat())
    for c in ("first_sale", "last_sale"):
        df[c] = pd.to_datetime(df[c], errors="coerce")
    log(f"low-margin sales {d_from:%d-%m-%Y} to {d_to:%d-%m-%Y}: {len(df):,} store-items in {time.time() - t:.1f}s")
    return df


_SALE_SERIES = "'C','M','W','X','CR','D','R'"
_ADJ_SERIES = "'SA','ER','SEA'"


def stock_moves(cur, tenant_id, stores, since, log=print):
    """Net stock movement per store-item and day since `since` (sale units), the same series rules as
    PurchaseTrans.StockAtPurchase (checked against the month-end stock: 97-99% equal):
    purchases +(qty + free) x sale unit (all series: IV, TI, PR returns < 0); sale lines C/M/W/X/CR/D/R -qty
    (R = sale return, already < 0), TO -qty, SA/ER/SEA +qty + free. Walking back from today's stock gives the
    stock at the end of every day. Read only."""
    if not stores:
        return pd.DataFrame(columns=["st", "pc", "d", "q"])
    t = time.time()
    inl = ",".join("?" for _ in stores)
    df = _df(cur, f"""SELECT st, pc, d, SUM(q) q FROM (
            SELECT s.store_code st, x.ProductCode pc, CAST(x.grndate AS date) d,
                   (ISNULL(x.stockreceived, 0) + ISNULL(x.FreeQty, 0)) * ISNULL(NULLIF(x.SaleUnit, 0), 1) q
            FROM sync.PurchaseTrans x {J}
            WHERE x.tenant_id = ? AND s.store_code IN ({inl}) AND x.grndate >= ? AND x.ProductCode IS NOT NULL
            UNION ALL
            SELECT s.store_code, x.ProductCode, CAST(x.TransactionDate AS date),
                   CASE WHEN RTRIM(x.SeriesName) IN ({_SALE_SERIES}, 'TO') THEN -ISNULL(x.Quantity, 0)
                        ELSE ISNULL(x.Quantity, 0) + ISNULL(x.Freequantity, 0) END
            FROM sync.ProductSaleInformation x {J}
            WHERE x.tenant_id = ? AND s.store_code IN ({inl}) AND x.TransactionDate >= ? AND ISNULL(x.TransactionValidity, 0) = 0
              AND x.ProductCode IS NOT NULL AND RTRIM(x.SeriesName) IN ({_SALE_SERIES}, {_ADJ_SERIES}, 'TO')) u
        GROUP BY st, pc, d HAVING ABS(SUM(q)) > 0.0001""", tenant_id, *stores, since.isoformat(), tenant_id, *stores, since.isoformat())
    df["d"] = pd.to_datetime(df.d)
    df["q"] = pd.to_numeric(df.q, errors="coerce").fillna(0)
    log(f"stock movements since {since:%d-%m-%Y}: {len(df):,} store-item-days in {time.time() - t:.1f}s")
    return df


def stock_open(cur, tenant_id, stores, since, log=print):
    """Month opening / closing stock per store-item (sync.ProductTrans OpeningStock / StockInHand, sale units) from the
    month before `since`: the anchors the day stock is rebuilt from. Read only."""
    if not stores:
        return pd.DataFrame(columns=["st", "pc", "m", "o", "c"])
    t = time.time()
    first = (pd.Timestamp(since).to_period("M") - 1).start_time.date().isoformat()
    inl = ",".join("?" for _ in stores)
    df = _df(cur, f"""SELECT s.store_code st, x.ProductCode pc, x.MonthOfStatistics m, x.OpeningStock o, x.StockInHand c
        FROM sync.ProductTrans x {J}
        WHERE x.tenant_id = ? AND s.store_code IN ({inl}) AND x.MonthOfStatistics >= ?""", tenant_id, *stores, first)
    df["m"] = pd.to_datetime(df.m)
    df = df.sort_values("m").drop_duplicates(["st", "pc", "m"], keep="last")
    log(f"month stock rows since {first}: {len(df):,} in {time.time() - t:.1f}s")
    return df


def portal_stock(tenant_id, log=print):
    """Supplier stock lists (portal harvest / mail import) in the tenant's order database: one row per store, supplier
    and supplier item linked to a store product code. Empty when the tenant has none. Read only."""
    try:
        from modules.legacy_order import database
        tok = database.set_active_tenant(tenant_id)
        try:
            with database.get_central_connection() as conn:
                cur = conn.cursor()
                df = _df(cur, """SELECT RTRIM(SS.storename) st, SS.StoreProductCode spc, RTRIM(SS.suppliercode) sup, SS.stock stock,
                        SS.transactiondate upd,
                        (SELECT TOP 1 os.SupplierNAME FROM OrderSuppliers os WHERE os.suppliercode = SS.suppliercode AND os.storename = SS.storename) sname
                    FROM SupplierStock SS WHERE ISNULL(SS.StoreProductCode, '') <> ''""")
        finally:
            database.reset_active_tenant(tok)
    except Exception as ex:          # no order database on this HO / tenant
        log(f"supplier stock lists not available: {ex}")
        return pd.DataFrame(columns=["st", "pc", "sup", "stock", "upd", "sname"])
    df["pc"] = pd.to_numeric(df.spc, errors="coerce")
    df["stock"] = pd.to_numeric(df.stock, errors="coerce").fillna(0)
    df = df[df.pc.notna()].drop(columns="spc")
    df["pc"] = df.pc.astype("int64")
    log(f"supplier stock lists: {len(df):,} linked lines")
    return df


def change_events(cur, tenant_id, pairs, d_from, d_to, log=print):
    """The store's own change log (sync.EventLog) for these store-items in the period: price / MRP changes, master and
    purchase corrections (cost, discount limits, cost check), rate edits in billing. Empty until EventLog is synced."""
    if not pairs or _df(cur, "SELECT OBJECT_ID('sync.EventLog') o").o.isna().all():
        return pd.DataFrame(columns=["st", "pc", "etype", "et", "usr", "descr", "tno"])
    by_st = {}
    for st, pc in pairs:
        by_st.setdefault(st, set()).add(str(int(pc)))
    out = []
    for st, pcs in by_st.items():
        pcs = sorted(pcs)
        for i in range(0, len(pcs), 400):
            codes = ",".join(f"'{x}'" for x in pcs[i:i + 400])
            out.append(_df(cur, f"""SELECT s.store_code st, TRY_CAST(x.MasterCode AS int) pc, x.EventType etype, x.EventTime et, x.UserName usr,
                       CAST(x.Description AS varchar(600)) descr, x.TransNo tno
                FROM sync.EventLog x {J}
                WHERE x.tenant_id = ? AND s.store_code = ? AND x.MasterCode IN ({codes})
                  AND x.EventType IN ('3', '4', '10', '12', '61', '63', '65', '72', '73', '76', '94')
                  AND x.EventDate >= ? AND x.EventDate < DATEADD(day, 1, ?)""", tenant_id, st, d_from.isoformat(), d_to.isoformat()))
    ev = pd.concat(out, ignore_index=True) if out else pd.DataFrame()
    if len(ev):
        ev["et"] = pd.to_datetime(ev.et, errors="coerce")
        # master corrections that touch nothing price-related (names, locations, ...) are left to the store's own log
        keep = ev.etype.astype(str).str.strip() != "4"
        keep |= ev.descr.fillna("").str.contains(r"Cost|Price|MRP|Rate|Disc|Margin", case=False, regex=True)
        ev = ev[keep]
    log(f"change log rows for low-margin items: {len(ev):,}")
    return ev


def load(cur, tenant_id, asof: dt.date, log=print, sections=(), salesman_months=(), months_from=None):
    """All frames the engine needs. asof = analysis date (sales windows end here).
    sections adds the frames only some reports need (salesman). months_from = first month a month table needs
    (month comparison / margin over a longer range than the usual 13 months)."""
    a = asof.isoformat()
    m13 = (pd.Timestamp(asof).to_period("M") - 12).start_time.date()
    mfrom = min(m13, pd.Timestamp(months_from).date()) if months_from is not None else m13
    out = {}

    def q(name, sql, *args):
        t = time.time()
        out[name] = _df(cur, sql, *args)
        log(f"loaded {name}: {len(out[name]):,} rows in {time.time() - t:.1f}s")

    q("stores", "SELECT store_code st, CAST(store_id AS varchar(40)) store_id, store_name FROM dbo.stores "
                "WHERE tenant_id = ? AND is_active = 1", tenant_id)
    has_cc = _df(cur, "SELECT COL_LENGTH('sync.Products', 'DoNotCheckCostInBill') n").n.notna().all()
    q("products", f"""SELECT s.store_code st, x.ProductCode pc, x.ProductName name, x.MRP mrp, x.TotalStock stock,
                             x.ItemCost cost, x.SaleUnit su, x.ProductType ptype, x.isActive act
                             {", CAST(x.DoNotCheckCostInBill AS int) nocost" if has_cc else ""}
                      FROM sync.Products x {J} WHERE x.tenant_id = ? AND s.is_active = 1""", tenant_id)
    # A store's head-office copy can hold the same bill line twice under new IDs (SMGH, Dec 2026:
    # ~29% of Nov lines), so sale lines are de-duplicated on their content first.
    lines = f"""SELECT DISTINCT s.store_code st, x.ProductCode pc, x.TransactionDate d, RTRIM(x.SeriesName) ser, x.Bnumber bn,
                       x.Batchcode bc, x.Quantity qty, x.Transactionamount amt, x.CostOfSales cost
                FROM sync.ProductSaleInformation x {J}
                WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
                  AND x.Quantity > 0 AND x.TransactionDate <= ?"""
    q("sales", f"""SELECT st, pc, MAX(d) last_sale,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN qty ELSE 0 END) q90,
        COUNT(DISTINCT CASE WHEN d > DATEADD(day, -90, ?) THEN CONCAT(ser, '|', bn) END) b90,
        SUM(CASE WHEN d > DATEADD(day, -30, ?) THEN qty ELSE 0 END) q30,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN amt ELSE 0 END) amt90,
        SUM(CASE WHEN d > DATEADD(day, -90, ?) THEN cost ELSE 0 END) cost90,
        MAX(CASE WHEN d > DATEADD(day, -90, ?) THEN qty ELSE 0 END) mx90
        FROM ({lines}) u GROUP BY st, pc""", a, a, a, a, a, a, tenant_id, a)
    q("dupes", f"""SELECT s.store_code st, COUNT(*) n FROM sync.ProductSaleInformation x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
          AND x.Quantity > 0 AND x.TransactionDate > DATEADD(day, -90, ?) AND x.TransactionDate <= ? GROUP BY s.store_code""",
      tenant_id, a, a)
    q("distinct", f"""SELECT st, COUNT(*) n FROM ({lines} AND x.TransactionDate > DATEADD(day, -90, ?)) u GROUP BY st""", tenant_id, a, a)
    q("series", f"""SELECT s.store_code st, RTRIM(x.SeriesName) ser, COUNT(*) n
        FROM sync.ProductSaleInformation x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionValidity = 0 AND x.SeriesTransID = 1
          AND x.TransactionDate > DATEADD(day, -90, ?) GROUP BY s.store_code, RTRIM(x.SeriesName)""", tenant_id, a)
    q("pt_last", f"""SELECT s.store_code st, x.ProductCode pc, MAX(x.LastBillDate) last_bill, MAX(x.LastGrnDate) last_grn
        FROM sync.ProductTrans x {J} WHERE x.tenant_id = ? AND s.is_active = 1 GROUP BY s.store_code, x.ProductCode""", tenant_id)
    q("months", f"""SELECT s.store_code st, x.MonthOfStatistics m, SUM(x.SaleValue) sale, SUM(x.CostOfSales) cost
        FROM sync.ProductTrans x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.MonthOfStatistics >= ? AND x.MonthOfStatistics <= ?
        GROUP BY s.store_code, x.MonthOfStatistics""", tenant_id, mfrom.isoformat(), a)
    if "month" in sections and mfrom < m13:
        # purchases per month for a range longer than the purchase lines read below (12 months)
        q("purch_m", f"""SELECT s.store_code st, CONVERT(char(7), x.grndate, 120) m, LTRIM(RTRIM(x.SupplierCode)) sup, RTRIM(x.InvoiceSeries) ser,
                SUM((ISNULL(x.stockreceived, 0) + CASE WHEN x.FreeQty > 0 THEN x.FreeQty ELSE 0 END) * ISNULL(x.itemcost, 0)) v
            FROM sync.PurchaseTrans x {J}
            WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate >= ? AND x.grndate <= ? AND x.stockreceived > 0
            GROUP BY s.store_code, CONVERT(char(7), x.grndate, 120), LTRIM(RTRIM(x.SupplierCode)), RTRIM(x.InvoiceSeries)""",
          tenant_id, mfrom.isoformat(), a)
    q("purch", f"""SELECT s.store_code st, x.ProductCode pc, x.grndate, RTRIM(x.InvoiceSeries) ser, x.Grnnumber grn,
                          LTRIM(RTRIM(x.SupplierCode)) sup, x.stockreceived qty, x.FreeQty free, x.itemcost cost,
                          x.mrp, x.ID id, x.purchaseprice pp
        FROM sync.PurchaseTrans x {J}
        WHERE x.tenant_id = ? AND s.is_active = 1 AND x.grndate > DATEADD(day, -365, ?) AND x.grndate <= ?""",
      tenant_id, a, a)
    q("batches", f"""SELECT s.store_code st, x.ProductCode pc, x.Stock stock, x.SaleUnit su, x.ItemCost cost,
                            x.ExpiryDate exp, x.LastSaleDate last_sale
        FROM sync.Batches x {J} WHERE x.tenant_id = ? AND s.is_active = 1 AND x.Stock > 0""", tenant_id)
    q("suppliers", f"""SELECT s.store_code st, LTRIM(RTRIM(x.suppliercode)) sup, LTRIM(RTRIM(x.suppliername)) sname
        FROM sync.Suppliers x {J} WHERE x.tenant_id = ?""", tenant_id)
    if "salesman" in sections:
        # The salesman picked on the bill (DeliverySalesRep in the head-office copy). Lines are de-duplicated on
        # their content like the sales frame; return / adjustment series are left out.
        months = [pd.Period(str(m)[:7], "M") for m in salesman_months if m] or [pd.Timestamp(asof).to_period("M") - 2]
        first = (min(months + [pd.Timestamp(asof).to_period("M") - 2])).to_timestamp().date().isoformat()
        q("salesman", f"""SELECT st, rep, m, COUNT(DISTINCT bk) bills, COUNT(*) lines, COUNT(DISTINCT pc) products FROM (
              SELECT DISTINCT s.store_code st, LTRIM(RTRIM(CAST(h.DeliverySalesRep AS varchar(20)))) rep,
                     CONVERT(char(7), h.BillDate, 120) m, CONCAT(RTRIM(h.SeriesName), '|', h.BNumber) bk,
                     x.ProductCode pc, x.Batchcode bc, x.Quantity qty
              FROM sync.SaleInformation h JOIN dbo.stores s ON s.store_id = h.store_id
              JOIN sync.ProductSaleInformation x ON x.tenant_id = h.tenant_id AND x.store_id = h.store_id
                   AND x.Bnumber = h.BNumber AND CAST(x.TransactionDate AS date) = CAST(h.BillDate AS date)
              WHERE h.tenant_id = ? AND s.is_active = 1 AND h.BillDate >= ? AND h.BillDate <= ?
                AND x.TransactionValidity = 0 AND x.Quantity > 0
                AND RTRIM(h.SeriesName) NOT IN ('SA', 'ER', 'SEA', 'R', 'N', 'PR')) u
            GROUP BY st, rep, m""", tenant_id, first, a)
        q("reps", f"""SELECT s.store_code st, LTRIM(RTRIM(CAST(x.Salesmancode AS varchar(20)))) rep, MAX(x.Salesmanname) rname
            FROM sync.SalesRep x {J} WHERE x.tenant_id = ? GROUP BY s.store_code, x.Salesmancode""", tenant_id)
        q("salesman_products", f"""SELECT s.store_code st, CONVERT(char(7), x.TransactionDate, 120) m, COUNT(DISTINCT x.ProductCode) products
            FROM sync.ProductSaleInformation x {J}
            WHERE x.tenant_id = ? AND s.is_active = 1 AND x.TransactionDate >= ? AND x.TransactionDate <= ?
              AND x.TransactionValidity = 0 AND x.Quantity > 0 AND RTRIM(x.SeriesName) NOT IN ('SA', 'ER', 'SEA', 'R', 'N', 'PR')
            GROUP BY s.store_code, CONVERT(char(7), x.TransactionDate, 120)""", tenant_id, first, a)
    for k in ("sales", "pt_last", "purch", "batches"):
        for c in ("last_sale", "last_bill", "last_grn", "grndate", "exp"):
            if c in out[k]:
                out[k][c] = pd.to_datetime(out[k][c], errors="coerce")
    out["months"]["m"] = pd.to_datetime(out["months"]["m"], errors="coerce")
    return out
