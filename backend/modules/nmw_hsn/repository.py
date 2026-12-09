"""NMW HSN check: reads and fixes HSN codes in the NMW warehouse's own live
Shopaid database (not NEXORA_PLATFORM, not OrderNMC).

Why (2026-12-09): NMW e-invoice upload failed with "2311 : 6 digits HSN code
is mandatory" on bills carrying a product whose HSN is a 4-digit heading
padded with zeros (30010000, 30040000). The effective HSN Shopaid sends is
HSN.HSNNumber, or the first 8 characters of HSN.HSNCode when HSNNumber is
blank (tax-revision codes carry a 2-digit suffix).

Owner rule: the only tables ever written are dbo.Products (HSNId) and
dbo.ProductSaleInformation (SalHSNId). HSN, Tax and SaleInformation are read
only. Every write backs up the affected rows first and runs in one
transaction, guarded by the current value.
"""

import csv
from datetime import datetime
from pathlib import Path

import pyodbc

from config.database import get_connection
from modules.legacy_order.database import branch_connection_string
from modules.stock_integrity.repository import _live_store_config

STORE_CODE = "NMW"
BACKUP_DIR = Path(__file__).resolve().parents[3] / "backup" / "nmw_hsn"

# Effective HSN of an HSN row aliased h, and the "bad for e-invoice" test.
_EFF = "COALESCE(NULLIF(LTRIM(RTRIM(h.HSNNumber)),''), LEFT(LTRIM(RTRIM(h.HSNCode)),8))"


def _bad(expr):
    return (f"({expr} IS NULL OR LEN({expr}) < 6 OR {expr} LIKE '%[^0-9]%' OR {expr} LIKE '0000%'"
            f" OR {expr} LIKE '____0000' OR (LEN({expr}) = 6 AND {expr} LIKE '____00'))")


def is_bad_hsn(code):
    c = (code or "").strip()
    return (len(c) < 6 or not c.isdigit() or c.startswith("0000")
            or (len(c) == 8 and c.endswith("0000")) or (len(c) == 6 and c.endswith("00")))


def nmw_store():
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute("SELECT TOP 1 store_id, store_name, server_name, database_name FROM dbo.stores "
                    "WHERE store_code = ? AND is_active = 1", STORE_CODE)
        row = cur.fetchone()
    finally:
        conn.close()
    if not row:
        raise ValueError("NMW is not registered on this HO.")
    return {"store_id": str(row[0]), "store_name": row[1], "server_name": row[2], "database_name": row[3]}


def connect():
    cfg = _live_store_config(nmw_store()["store_id"])
    conn = pyodbc.connect(branch_connection_string(cfg["server_name"], cfg["database_name"],
                                                   cfg["username"], cfg["password"]), timeout=15)
    conn.timeout = 180
    return conn


def _rows(cur):
    cols = [d[0] for d in cur.description]
    return [dict(zip(cols, r)) for r in cur.fetchall()]


def _series_filter(series, alias="s"):
    if not series:
        return "", []
    return f" AND RTRIM({alias}.SeriesName) IN ({','.join('?' * len(series))})", list(series)


def status():
    store = nmw_store()
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute("SELECT @@SERVERNAME, DB_NAME()")
        server, db = cur.fetchone()
    finally:
        conn.close()
    return {**store, "connected_server": server, "connected_database": db}


def report(date_from, date_to, series):
    """Sale lines in the range on a bad HSN, the products behind them with a
    suggested HSN, pending (no IRN) bills whose line HSN differs from the
    product master, and the IRN count for the range."""
    sf, sp = _series_filter(series)
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            SELECT RTRIM(s.SeriesName) AS series, s.BNumber AS bill_number, s.Transactiondate AS bill_date,
                   s.Productcode AS product_code, p.ProductName AS product_name,
                   s.Salestaxcode AS tax_code, t.Description AS tax_name,
                   s.SalHSNId AS line_hsn_id, {_EFF} AS line_hsn,
                   p.HSNId AS product_hsn_id, p.SalesTaxCode AS product_tax_code,
                   CASE WHEN ISNULL(si.IRNNumber,'') = '' THEN 0 ELSE 1 END AS has_irn,
                   COUNT(*) AS lines
            FROM dbo.ProductSaleInformation s
            LEFT JOIN dbo.HSN h ON h.HSNId = s.SalHSNId
            LEFT JOIN dbo.Products p ON p.ProductCode = s.Productcode
            LEFT JOIN dbo.Tax t ON t.Taxcode = s.Salestaxcode
            LEFT JOIN dbo.SaleInformation si ON si.BNumber = s.BNumber AND si.SeriesName = s.SeriesName
            WHERE s.Transactiondate >= ? AND s.Transactiondate < DATEADD(day, 1, ?) {sf}
              AND {_bad(_EFF)}
            GROUP BY s.SeriesName, s.BNumber, s.Transactiondate, s.Productcode, p.ProductName, s.Salestaxcode,
                     t.Description, s.SalHSNId, h.HSNNumber, h.HSNCode, p.HSNId, p.SalesTaxCode, si.IRNNumber
            ORDER BY s.Transactiondate, s.BNumber""", [date_from, date_to] + sp)
        bad_lines = _rows(cur)

        # Pending bills whose (valid) line HSN is not the product's current HSN.
        cur.execute(f"""
            SELECT RTRIM(s.SeriesName) AS series, s.BNumber AS bill_number, s.Transactiondate AS bill_date,
                   s.Productcode AS product_code, p.ProductName AS product_name,
                   s.SalHSNId AS line_hsn_id, {_EFF} AS line_hsn,
                   p.HSNId AS product_hsn_id, COUNT(*) AS lines
            FROM dbo.ProductSaleInformation s
            JOIN dbo.Products p ON p.ProductCode = s.Productcode
            LEFT JOIN dbo.HSN h ON h.HSNId = s.SalHSNId
            LEFT JOIN dbo.HSN ph ON ph.HSNId = p.HSNId
            JOIN dbo.SaleInformation si ON si.BNumber = s.BNumber AND si.SeriesName = s.SeriesName
            WHERE s.Transactiondate >= ? AND s.Transactiondate < DATEADD(day, 1, ?) {sf}
              AND ISNULL(si.IRNNumber,'') = '' AND s.SalHSNId <> p.HSNId AND NOT {_bad(_EFF)}
              AND {_EFF} <> {_EFF.replace('h.', 'ph.')} AND NOT {_bad(_EFF.replace('h.', 'ph.'))}
            GROUP BY s.SeriesName, s.BNumber, s.Transactiondate, s.Productcode, p.ProductName,
                     s.SalHSNId, h.HSNNumber, h.HSNCode, p.HSNId
            ORDER BY s.Transactiondate, s.BNumber""", [date_from, date_to] + sp)
        mismatch = _rows(cur)

        codes = sorted({r["product_code"] for r in bad_lines + mismatch if r["product_code"] is not None})
        products, hsn_ids = {}, set()
        for i in range(0, len(codes), 500):
            chunk = codes[i:i + 500]
            cur.execute(f"""
                SELECT p.ProductCode AS product_code, p.ProductName AS product_name, p.HSNId AS hsn_id,
                       {_EFF} AS hsn, p.SalesTaxCode AS tax_code, t.Description AS tax_name, p.isActive AS is_active
                FROM dbo.Products p LEFT JOIN dbo.HSN h ON h.HSNId = p.HSNId LEFT JOIN dbo.Tax t ON t.Taxcode = p.SalesTaxCode
                WHERE p.ProductCode IN ({','.join('?' * len(chunk))})""", chunk)
            for r in _rows(cur):
                products[r["product_code"]] = r
            # Last valid HSN each product was billed with = the suggestion when the master is bad too.
            cur.execute(f"""
                SELECT x.Productcode, x.SalHSNId FROM (
                    SELECT s.Productcode, s.SalHSNId,
                           ROW_NUMBER() OVER (PARTITION BY s.Productcode ORDER BY s.Transactiondate DESC) rn
                    FROM dbo.ProductSaleInformation s JOIN dbo.HSN h ON h.HSNId = s.SalHSNId
                    WHERE s.Productcode IN ({','.join('?' * len(chunk))}) AND NOT {_bad(_EFF)}) x
                WHERE x.rn = 1""", chunk)
            for code, hid in cur.fetchall():
                products[code]["last_good_hsn_id"] = hid
                hsn_ids.add(hid)
        hsn_ids |= {p["hsn_id"] for p in products.values() if p["hsn_id"] is not None}

        cur.execute(f"""
            SELECT COUNT(*) AS bills, SUM(CASE WHEN ISNULL(si.IRNNumber,'') = '' THEN 1 ELSE 0 END) AS no_irn
            FROM dbo.SaleInformation si
            WHERE si.BillDate >= ? AND si.BillDate < DATEADD(day, 1, ?) {_series_filter(series, 'si')[0]}""",
                    [date_from, date_to] + sp)
        bills, no_irn = cur.fetchone()
        hsn = hsn_lookup(cur, hsn_ids)
    finally:
        conn.close()
    return bad_lines, mismatch, products, hsn, {"bills": bills or 0, "no_irn": no_irn or 0}


def hsn_lookup(cur, ids):
    ids = [i for i in ids if i is not None]
    if not ids:
        return {}
    cur.execute(f"SELECT h.HSNId AS hsn_id, {_EFF} AS hsn, h.HSNCode AS hsn_code, h.HSNDescription AS description "
                f"FROM dbo.HSN h WHERE h.HSNId IN ({','.join('?' * len(ids))})", ids)
    return {r["hsn_id"]: r for r in _rows(cur)}


def search_hsn(q, limit=40):
    """Valid, active HSN rows matching q, most used first."""
    like = f"%{(q or '').strip()}%"
    conn = connect()
    try:
        cur = conn.cursor()
        cur.execute(f"""
            SELECT TOP {int(limit)} h.HSNId AS hsn_id, {_EFF} AS hsn, h.HSNCode AS hsn_code, h.HSNDescription AS description,
                   (SELECT COUNT(*) FROM dbo.Products p WHERE p.HSNId = h.HSNId AND p.isActive = 1) AS products
            FROM dbo.HSN h
            WHERE ISNULL(h.isactive, 1) = 1 AND NOT {_bad(_EFF)}
              AND (h.HSNCode LIKE ? OR h.HSNNumber LIKE ? OR h.HSNDescription LIKE ? OR CAST(h.HSNId AS VARCHAR(20)) = ?)
            ORDER BY products DESC, h.HSNId""", [like, like, like, (q or "").strip()])
        return _rows(cur)
    finally:
        conn.close()


def _backup(cur, name, sql, params, stamp):
    cur.execute(sql, params)
    cols = [d[0] for d in cur.description]
    rows = cur.fetchall()
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    path = BACKUP_DIR / f"{name}_{stamp}.csv"
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(cols)
        w.writerows(rows)
    return str(path), len(rows)


def apply_fix(items, date_from, date_to, series, actor):
    """items: [{product_code, from_hsn_id, to_hsn_id, update_product}].
    Sale lines change only inside the date range/series, only where they still
    carry from_hsn_id, and never on a bill that already has an IRN."""
    sf, sp = _series_filter(series)
    line_where = (f"s.Productcode = ? AND ISNULL(s.SalHSNId, -1) = ISNULL(?, -1) AND s.Transactiondate >= ? "
                  f"AND s.Transactiondate < DATEADD(day, 1, ?) {sf} AND NOT EXISTS ("
                  "SELECT 1 FROM dbo.SaleInformation si WHERE si.BNumber = s.BNumber "
                  "AND si.SeriesName = s.SeriesName AND ISNULL(si.IRNNumber,'') <> '')")
    stamp = f"{datetime.now():%Y%m%d_%H%M%S}"
    conn = connect()
    conn.autocommit = False
    try:
        cur = conn.cursor()
        targets = hsn_lookup(cur, {i["to_hsn_id"] for i in items})
        for i in items:
            t = targets.get(i["to_hsn_id"])
            if not t or is_bad_hsn(t["hsn"]):
                raise ValueError(f"HSN {i['to_hsn_id']} is not a valid 6+ digit HSN.")

        codes = sorted({i["product_code"] for i in items})
        backups = [_backup(cur, "Products", f"SELECT * FROM dbo.Products WHERE ProductCode IN ({','.join('?' * len(codes))})",
                           codes, stamp)]
        any_line = " OR ".join(f"({line_where})" for _ in items)
        line_params = [x for i in items for x in [i["product_code"], i["from_hsn_id"], date_from, date_to] + sp]
        backups.append(_backup(cur, "ProductSaleInformation", f"SELECT s.* FROM dbo.ProductSaleInformation s WHERE {any_line}",
                               line_params, stamp))

        results = []
        for i in items:
            products = 0
            if i.get("update_product"):
                cur.execute("UPDATE dbo.Products SET HSNId = ? WHERE ProductCode = ? AND ISNULL(HSNId, -1) = ISNULL(?, -1)",
                            i["to_hsn_id"], i["product_code"], i["from_hsn_id"])
                products = cur.rowcount
            cur.execute(f"UPDATE s SET s.SalHSNId = ? FROM dbo.ProductSaleInformation s WHERE {line_where}",
                        [i["to_hsn_id"], i["product_code"], i["from_hsn_id"], date_from, date_to] + sp)
            results.append({**i, "products_updated": products, "lines_updated": cur.rowcount})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
    _log(stamp, actor, date_from, date_to, series, results)
    return results, [{"path": p, "rows": n} for p, n in backups]


def _log(stamp, actor, date_from, date_to, series, results):
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    with open(BACKUP_DIR / "changes.log", "a", encoding="utf-8") as f:
        for r in results:
            f.write(f"{stamp}\t{actor}\t{date_from}..{date_to}\t{','.join(series) or 'ALL'}\t{r['product_code']}\t"
                    f"{r['from_hsn_id']}->{r['to_hsn_id']}\tproducts={r['products_updated']}\tlines={r['lines_updated']}\n")
