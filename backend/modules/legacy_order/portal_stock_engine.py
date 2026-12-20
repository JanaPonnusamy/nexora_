"""Nightly supplier-portal stock harvest -> each tenant's dbo.SupplierStock.

Owner 2026-12-18: "one engine harvest supplier portal stock and store
supplierstock table each tenant separately, auto harvest one after another
supplier when HO free time or daily night 7-10.30, daily once".

Every SUPPLIER_HARVEST_CHECK_MINUTES (default 5) inside SUPPLIER_HARVEST_WINDOW
(default 19:00-22:30), for each tenant database this HO serves:
  * the portals come from dbo.OrderSuppliers (PortalUrl + login saved per
    store, see supplier_portal.py); one portal is read once per night however
    many stores saved it -- supplier stock is the same for every customer;
  * portals are read ONE AFTER ANOTHER, and only while the HO is free (no
    Order Process / stock job running on this HO); a busy HO is retried at the
    next check, so the night's list simply finishes later;
  * a portal is done for the day after one OK (or SKIPPED) run, or after
    SUPPLIER_HARVEST_MAX_TRIES failed tries.
The rows go through supplier_stock_harvest.harvest (all-or-nothing per supplier
and store: a failed or half read never wipes the old stock), into every active
store that has that supplier code. A list much smaller than the last one is
treated as a failed read.

Portals that serve several suppliers (srisaradha.in = Sri Saradha / Barathi /
D.S.V; Omkar = Omkar / Incamed) are split by dbo.SupplierPortalFirm:
  FirmKey 'company:<name>'   the portal's own company column (Omkar)
  FirmKey 'codeprefix:<d>'   the firm whose product codes start with <d>
                             (SupplierProductMatch); the portal line is given to
                             the firm whose product list has the same name, else
                             through our product's link to that firm's code.
Without firm rows everything is stored under the portal's own supplier.

dbo.SupplierStockStatus keeps one row per supplier product: in stock today,
last available date, unavailable since, and when it came back after how many
days -- the "how long not available / back in stock" view without a daily copy
of every list.

Env: SUPPLIER_HARVEST_ENABLED=1 turns the night run on (off by default),
SUPPLIER_HARVEST_WINDOW, SUPPLIER_HARVEST_TENANTS (comma list of tenant ids or
database names; empty = all), SUPPLIER_HARVEST_MAX_TRIES (default 2).
"""
from __future__ import annotations

import collections
import datetime
import logging
import os
import threading
import time

from modules.legacy_order import database, morning_order, portal_adapters as pa, service, supplier_portal, supplier_stock_harvest

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()          # one portal read at a time on this HO
_now_running = {"portal": None, "since": None}

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.SupplierPortalHarvestRun', 'U') IS NULL
    CREATE TABLE dbo.SupplierPortalHarvestRun (
        Id INT IDENTITY(1,1) PRIMARY KEY,
        RunDate DATE NOT NULL,
        PortalHost NVARCHAR(200) NOT NULL,
        SupplierCodes NVARCHAR(400) NULL,
        StartedAt DATETIME2(0) NOT NULL,
        FinishedAt DATETIME2(0) NULL,
        Status VARCHAR(16) NOT NULL,          -- RUNNING / OK / PARTIAL / FAILED / SKIPPED
        Products INT NULL,
        InStock INT NULL,
        Stores NVARCHAR(400) NULL,
        RunBy NVARCHAR(100) NULL,
        HoName NVARCHAR(100) NULL,
        Message NVARCHAR(2000) NULL
    );
IF OBJECT_ID('dbo.SupplierPortalFirm', 'U') IS NULL
    CREATE TABLE dbo.SupplierPortalFirm (
        PortalHost NVARCHAR(200) NOT NULL,
        FirmKey NVARCHAR(100) NOT NULL,
        SupplierCode NVARCHAR(50) NOT NULL,
        CONSTRAINT PK_SupplierPortalFirm PRIMARY KEY (PortalHost, FirmKey)
    );
IF OBJECT_ID('dbo.SupplierStockStatus', 'U') IS NULL
    CREATE TABLE dbo.SupplierStockStatus (
        SupplierCode NVARCHAR(50) NOT NULL,
        SupplierProductCode NVARCHAR(50) NOT NULL,
        ProductName NVARCHAR(200) NULL,
        Packing NVARCHAR(50) NULL,
        InStock BIT NOT NULL,
        Qty FLOAT NULL,
        Rate DECIMAL(12, 2) NULL,
        FirstSeen DATE NOT NULL,
        LastSeen DATE NOT NULL,
        LastAvailable DATE NULL,
        UnavailableSince DATE NULL,
        LastBackInStock DATE NULL,
        OutDaysBeforeBack INT NULL,
        CONSTRAINT PK_SupplierStockStatus PRIMARY KEY (SupplierCode, SupplierProductCode)
    );
"""


def _enabled():
    return os.getenv("SUPPLIER_HARVEST_ENABLED", "").strip().lower() in ("1", "true", "yes")


def _int_env(name, default):
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def window():
    raw = (os.getenv("SUPPLIER_HARVEST_WINDOW", "") or "19:00-22:30").strip()
    try:
        a, b = (datetime.datetime.strptime(x.strip(), "%H:%M").time() for x in raw.split("-"))
    except ValueError:
        a, b = datetime.time(19, 0), datetime.time(22, 30)
    return a, b


def in_window(now=None):
    a, b = window()
    t = (now or datetime.datetime.now()).time()
    return a <= t <= b if a <= b else (t >= a or t <= b)


def ho_busy():
    """True while any Order Process / stock job runs on this HO."""
    with service._lock:
        return any(j.get("status") == "running" for j in service._jobs.values())


def ensure_schema():
    with database.get_central_connection() as conn:
        conn.cursor().execute(_SCHEMA_SQL)
        conn.commit()


# ---- what to read ------------------------------------------------------------

def portals():
    """Saved portals of the active tenant, one entry per portal host:
    {host, family, url, code, name, logins: [(store, code)], stores}."""
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT RTRIM(o.storename), COALESCE(NULLIF(LTRIM(RTRIM(o.UnifiedSupplierCODE)), ''), RTRIM(o.suppliercode)), "
            "LTRIM(RTRIM(o.SupplierNAME)), LTRIM(RTRIM(o.PortalUrl)), "
            "CAST(CASE WHEN o.PortalPasswordEnc IS NULL THEN 0 ELSE 1 END AS BIT) "
            "FROM dbo.OrderSuppliers o JOIN dbo.Stores s ON s.StoreName = o.storename AND s.IsActive = 1 "
            "WHERE o.PortalUrl IS NOT NULL AND LTRIM(RTRIM(o.PortalUrl)) <> '' "
            "ORDER BY o.storename"
        ).fetchall()
    out = {}
    for store, code, name, url, has_pw in rows:
        h = pa.host(url)
        p = out.setdefault(h, {"host": h, "family": pa.family(url), "url": url, "codes": collections.Counter(),
                               "name": name, "logins": [], "stores": []})
        p["codes"][code] += 1
        p["stores"].append(store)
        if has_pw:
            p["logins"].append((store, code))
    for p in out.values():
        p["code"] = p.pop("codes").most_common(1)[0][0]
    return sorted(out.values(), key=lambda p: (p["family"] in (None, "retailorders"), p["host"]))


def firm_rules(h):
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT FirmKey, SupplierCode FROM dbo.SupplierPortalFirm WHERE PortalHost = ?", h).fetchall()
    return {k.strip(): c.strip() for k, c in rows}


def stores_with_supplier(code):
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT DISTINCT RTRIM(o.storename) FROM dbo.OrderSuppliers o "
            "JOIN dbo.Stores s ON s.StoreName = o.storename AND s.IsActive = 1 "
            "WHERE COALESCE(NULLIF(LTRIM(RTRIM(o.UnifiedSupplierCODE)), ''), RTRIM(o.suppliercode)) = ?", code).fetchall()
    return [r[0] for r in rows]


def bought_names(code, days=365):
    """Product names the tenant bought from this supplier lately (Shalimar reads only these)."""
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT DISTINCT LTRIM(RTRIM(pr.ProductName)) FROM dbo.PurchaseTrans p "
            "JOIN dbo.Products pr ON pr.ProductCode = p.ProductCode AND pr.StoreName = p.StoreName "
            "WHERE RTRIM(p.suppliercode) = ? AND p.grndate >= DATEADD(day, ?, GETDATE())", code, -days).fetchall()
    return sorted({r[0] for r in rows if r[0]})


# ---- multi-firm split (srisaradha.in) ------------------------------------------

def split_by_code_prefix(portal, lines, rules):
    """{supplier code: rows} for a portal that lists one line per firm and shows
    no firm. rules: {'1': '107', ...} -- firm by the first digit of its product
    code in SupplierProductMatch."""
    from modules.product_mapping.normalization import normalize_product_name as norm

    codes = list(rules.values())
    marks = ",".join("?" * len(codes))
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        spm = cur.execute(
            f"SELECT RTRIM(SupplierCode), LTRIM(RTRIM(SupplierProductCode)), SupplierProductName, ProductCode "
            f"FROM dbo.SupplierProductMatch WHERE RTRIM(SupplierCode) IN ({marks}) "
            f"AND LEN(LTRIM(RTRIM(SupplierProductCode))) >= 2", *codes).fetchall()
        ours = cur.execute("SELECT ProductCode, MAX(ProductName) FROM dbo.Products GROUP BY ProductCode").fetchall()
    by_name, by_product = collections.defaultdict(dict), collections.defaultdict(dict)
    for sup, spc, sname, pcode in spm:
        p = spc[:1]
        if rules.get(p) != sup:
            continue
        by_name[norm(sname or "")].setdefault(p, spc)
        if pcode is not None and str(pcode).strip().isdigit():
            by_product[int(pcode)].setdefault(p, spc)
    our_code = {}
    for pcode, name in ours:
        if str(pcode).strip().isdigit():
            our_code.setdefault(norm(name or ""), int(pcode))

    groups = collections.defaultdict(list)
    for ln in lines:
        groups[(norm(ln["name"]), norm(ln["packing"]))].append(ln)
    assigned, unknown, mixed = {}, 0, 0
    for key, g in groups.items():
        owners = by_name.get(key[0])
        if not owners:
            pc = our_code.get(key[0]) or our_code.get(norm(f"{g[0]['name']} {g[0]['packing']}"))
            owners = by_product.get(pc) if pc else None
        if not owners:
            unknown += 1
            continue
        stocked = [x for x in g if x["in_stock"]]
        if len(owners) > 1 and 0 < len(stocked) < len(g):
            mixed += 1      # two firms, one in stock: the portal does not say which
            continue
        assigned[key] = (g[0], owners, bool(stocked))
    # qty/rate lookups only for lines in stock: a few thousand calls, not all ~17k
    info = portal.details(list({(v[0]["name"], v[0]["packing"]) for v in assigned.values() if v[2]}))
    out = collections.defaultdict(list)
    for line, owners, stocked in assigned.values():
        d = info.get((line["name"], line["packing"])) or {}
        for p, spc in owners.items():
            out[rules[p]].append({"code": spc, "name": line["name"], "packing": line["packing"],
                                  "stock": (d.get("qty") or 0) if stocked else 0, "ptr": d.get("ptr"), "mrp": None,
                                  "scheme": d.get("scheme"), "free": d.get("free") or 0})
    note = f"{len(assigned)} of {len(groups)} products given to a firm; {unknown} no firm found, {mixed} shared with mixed stock"
    return dict(out), note


# ---- store ---------------------------------------------------------------------

def _previous_count(store, code):
    with database.get_central_connection() as conn:
        return conn.cursor().execute(
            "SELECT COUNT(*) FROM dbo.SupplierStock WHERE suppliercode = ? AND storename = ?", code, store).fetchone()[0]


def update_status(code, rows, qty_shown, full_list):
    """Fold today's list into dbo.SupplierStockStatus (one row per product)."""
    today = datetime.date.today()
    data = []
    seen = set()
    for r in rows:
        k = str(r.get("code") or "")[:50]
        if not k or k in seen:
            continue
        seen.add(k)
        stock = float(r.get("stock") or 0)
        data.append((k, (r.get("name") or "")[:200], (r.get("packing") or "")[:50] or None, 1 if stock > 0 else 0,
                     stock if qty_shown else None, r.get("ptr")))
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute("CREATE TABLE #h (code NVARCHAR(50) PRIMARY KEY, name NVARCHAR(200), pack NVARCHAR(50), "
                    "instock BIT, qty FLOAT, rate DECIMAL(12, 2))")
        cur.fast_executemany = True
        if data:
            cur.executemany("INSERT INTO #h VALUES (?, ?, ?, ?, ?, ?)", data)
        gone = ("WHEN NOT MATCHED BY SOURCE AND t.SupplierCode = @c AND t.InStock = 1 THEN UPDATE SET "
                "InStock = 0, UnavailableSince = COALESCE(t.UnavailableSince, @d)") if full_list else ""
        cur.execute(f"""
            DECLARE @d DATE = ?, @c NVARCHAR(50) = ?;
            MERGE dbo.SupplierStockStatus AS t
            USING #h AS s ON t.SupplierCode = @c AND t.SupplierProductCode = s.code
            WHEN MATCHED THEN UPDATE SET
                ProductName = s.name, Packing = s.pack, Qty = s.qty, Rate = s.rate, LastSeen = @d,
                LastBackInStock = CASE WHEN s.instock = 1 AND t.UnavailableSince IS NOT NULL THEN @d ELSE t.LastBackInStock END,
                OutDaysBeforeBack = CASE WHEN s.instock = 1 AND t.UnavailableSince IS NOT NULL
                                         THEN DATEDIFF(day, t.UnavailableSince, @d) ELSE t.OutDaysBeforeBack END,
                UnavailableSince = CASE WHEN s.instock = 1 THEN NULL ELSE COALESCE(t.UnavailableSince, @d) END,
                LastAvailable = CASE WHEN s.instock = 1 THEN @d ELSE t.LastAvailable END,
                InStock = s.instock
            WHEN NOT MATCHED BY TARGET THEN INSERT
                (SupplierCode, SupplierProductCode, ProductName, Packing, InStock, Qty, Rate, FirstSeen, LastSeen, LastAvailable, UnavailableSince)
                VALUES (@c, s.code, s.name, s.pack, s.instock, s.qty, s.rate, @d, @d,
                        CASE WHEN s.instock = 1 THEN @d END, CASE WHEN s.instock = 0 THEN @d END)
            {gone};
            DROP TABLE #h;""", today, code)
        conn.commit()


def store_rows(code, rows, qty_shown, full_list):
    """Write one supplier's list into every active store that has the supplier.
    Returns (stores written, failures)."""
    stores = stores_with_supplier(code)
    done, failed = [], []
    for st in stores:
        prev = _previous_count(st, code)
        if full_list and prev > 200 and len(rows) < prev * 0.4:
            failed.append(f"{st}: {len(rows)} rows vs {prev} last time - kept the old list")
            continue
        try:
            supplier_stock_harvest.harvest(st, code, rows, complete=True, actor="portal-harvest")
            done.append(st)
        except Exception as exc:
            failed.append(f"{st}: {exc}")
    if done:
        update_status(code, rows, qty_shown, full_list)
    return done, failed


# ---- one portal ----------------------------------------------------------------

def _start_run(h, trigger):
    import socket

    with database.get_central_connection() as conn:
        cur = conn.cursor()
        busy = cur.execute(
            "SELECT TOP 1 HoName FROM dbo.SupplierPortalHarvestRun WHERE PortalHost = ? AND Status = 'RUNNING' "
            "AND StartedAt >= DATEADD(hour, -3, SYSDATETIME())", h).fetchone()
        if busy:
            return None   # another HO (same database) is reading it now
        run_id = cur.execute(
            "INSERT INTO dbo.SupplierPortalHarvestRun (RunDate, PortalHost, StartedAt, Status, RunBy, HoName) "
            "OUTPUT INSERTED.Id VALUES (CAST(SYSDATETIME() AS DATE), ?, SYSDATETIME(), 'RUNNING', ?, ?)",
            h, trigger[:100], socket.gethostname()[:100]).fetchone()[0]
        conn.commit()
    return run_id


def _finish_run(run_id, status, codes="", products=None, in_stock=None, stores="", message=""):
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            "UPDATE dbo.SupplierPortalHarvestRun SET FinishedAt = SYSDATETIME(), Status = ?, SupplierCodes = ?, "
            "Products = ?, InStock = ?, Stores = ?, Message = ? WHERE Id = ?",
            status, codes[:400], products, in_stock, stores[:400], (message or "")[:2000], run_id)
        conn.commit()


def harvest_portal(p, trigger="night"):
    """Read one portal and store its list(s). Returns the run's status."""
    run_id = _start_run(p["host"], trigger)
    if run_id is None:
        return "BUSY"
    _now_running.update(portal=p["host"], since=datetime.datetime.now())
    fam = p["family"]
    try:
        if fam in (None, "retailorders"):
            _finish_run(run_id, "SKIPPED", p["code"], message="read by the Stock Client in a browser (this portal encrypts its data)"
                        if fam == "retailorders" else "portal type not known to the harvest engine")
            return "SKIPPED"
        login, last_err = None, None
        lists, qty_shown, full_list, note = {}, True, True, ""
        for store, code in p["logins"] or []:
            login = supplier_portal.get_login(store, code)
            if not login or not login.get("password"):
                last_err = f"{store}: no readable password"
                continue
            try:
                lists, qty_shown, full_list, note = _read(p, login)
                break
            except pa.PortalError as exc:
                last_err = f"{store} login {login.get('username')}: {exc}"
                lists = {}
        if not lists:
            _finish_run(run_id, "FAILED", p["code"], message=last_err or "no portal login saved with a password")
            return "FAILED"
        written, failures, products, in_stock = [], [], 0, 0
        for code, rows in lists.items():
            done, failed = store_rows(code, rows, qty_shown, full_list)
            written += [f"{code}->{','.join(done)}"] if done else []
            failures += failed
            products += len(rows)
            in_stock += sum(1 for r in rows if (r.get("stock") or 0) > 0)
        status = "OK" if not failures else ("PARTIAL" if written else "FAILED")
        _finish_run(run_id, status, ",".join(lists), products, in_stock, "; ".join(written),
                    "; ".join(x for x in [note] + failures if x))
        logger.info("[PORTAL_HARVEST] %s %s: %d products (%d in stock) %s", p["host"], status, products, in_stock, note)
        return status
    except Exception as exc:
        logger.exception("[PORTAL_HARVEST] %s failed", p["host"])
        _finish_run(run_id, "FAILED", p["code"], message=str(exc))
        return "FAILED"
    finally:
        _now_running.update(portal=None, since=None)


def _read(p, login):
    """-> ({supplier code: rows}, qty_shown, full_list, note)"""
    url, user, pw = login["url"], login["username"], login["password"]
    fam, code = p["family"], p["code"]
    if fam == "saradha":
        portal = pa.SaradhaPortal(user, pw)
        lines = portal.list()
        rules = {k.split(":", 1)[1]: v for k, v in firm_rules(p["host"]).items() if k.startswith("codeprefix:")}
        if not rules:
            rows = [{"code": f"{ln['name']}|{ln['packing']}"[:50], "name": ln["name"], "packing": ln["packing"],
                     "stock": 1 if ln["in_stock"] else 0} for ln in lines]
            return {code: rows}, False, True, "no firm split set up"
        out, note = split_by_code_prefix(portal, lines, rules)
        return out, True, True, note
    if fam == "shalimar":
        read = pa.read_shalimar(url, user, pw, targets=bought_names(code))
        return {code: read.rows}, read.qty_shown, False, read.note
    read = pa.READERS[fam](url, user, pw)
    rules = {k.split(":", 1)[1].upper(): v for k, v in firm_rules(p["host"]).items() if k.startswith("company:")}
    if rules:
        out = collections.defaultdict(list)
        for r in read.rows:
            out[rules.get((r.get("firm") or "").upper(), code)].append(r)
        return dict(out), read.qty_shown, True, read.note
    return {code: read.rows}, read.qty_shown, True, read.note


# ---- night run -------------------------------------------------------------------

def _tenant_allowed(t):
    allowed = {x.strip().upper() for x in os.getenv("SUPPLIER_HARVEST_TENANTS", "").split(",") if x.strip()}
    return not allowed or (t.get("tenant_id") or "").upper() in allowed or (t.get("database") or "").upper() in allowed


def _done_today(h):
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT Status FROM dbo.SupplierPortalHarvestRun WHERE PortalHost = ? AND RunDate = CAST(SYSDATETIME() AS DATE)",
            h).fetchall()
    st = [r[0] for r in rows]
    return any(s in ("OK", "PARTIAL", "SKIPPED") for s in st) or st.count("FAILED") >= _int_env("SUPPLIER_HARVEST_MAX_TRIES", 2)


def tick(force=False, only_host=None, trigger="night", tenant_id=None):
    """Read every portal not yet done today, one after another, while the HO is
    free (and, unless force, inside the night window)."""
    if not _run_lock.acquire(blocking=False):
        return
    try:
        for t in morning_order.tenants():
            if tenant_id is not None and (t["tenant_id"] or "").upper() != (tenant_id or "").upper():
                continue
            if tenant_id is None and not _tenant_allowed(t):
                continue
            with morning_order._in_tenant(t["tenant_id"]):
                try:
                    ensure_schema()
                    for p in portals():
                        if only_host and p["host"] != only_host:
                            continue
                        if not force and (not in_window() or ho_busy()):
                            return
                        while ho_busy():
                            time.sleep(30)
                        if not force and _done_today(p["host"]):
                            continue
                        harvest_portal(p, trigger)
                except Exception:
                    logger.exception("[PORTAL_HARVEST] %s failed", t.get("database"))
    finally:
        _run_lock.release()


def run_now(store_name, host=None, user=None):
    """Start reading the store's tenant portals now (outside the window too)."""
    tenant = database.platform_tenant_id_by_store_name(store_name) or database.active_tenant()
    if _run_lock.locked():
        return {"started": False, "message": f"already reading {_now_running['portal'] or 'a portal'}"}
    threading.Thread(target=tick, kwargs={"force": True, "only_host": host, "trigger": f"manual {user or ''}".strip(),
                                          "tenant_id": tenant}, name="portal-harvest-now", daemon=True).start()
    return {"started": True, "message": f"reading {host or 'every saved portal'} one after another"}


def status(days=7):
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        runs = cur.execute(
            "SELECT Id, RunDate, PortalHost, SupplierCodes, StartedAt, FinishedAt, Status, Products, InStock, Stores, RunBy, HoName, Message "
            "FROM dbo.SupplierPortalHarvestRun WHERE RunDate >= DATEADD(day, ?, CAST(SYSDATETIME() AS DATE)) ORDER BY Id DESC",
            -days).fetchall()
        cols = [d[0] for d in cur.description]
    a, b = window()
    return {
        "enabled": _enabled(), "window": f"{a:%H:%M}-{b:%H:%M}", "running": _now_running["portal"],
        "portals": [dict({k: v for k, v in p.items() if k != "logins"}, has_login=bool(p["logins"])) for p in portals()],
        "runs": [dict(zip(cols, r)) for r in runs],
    }


def availability(min_days=7, supplier=None, limit=2000):
    """Products a supplier has not had for min_days+ days, and products back in
    stock after being out min_days+ days (most recent first)."""
    ensure_schema()
    args = [min_days]
    flt = ""
    if supplier:
        flt = " AND SupplierCode = ?"
        args.append(supplier)
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        out_rows = cur.execute(
            f"SELECT TOP {int(limit)} SupplierCode, SupplierProductCode, ProductName, Packing, UnavailableSince, LastAvailable, "
            f"DATEDIFF(day, UnavailableSince, CAST(SYSDATETIME() AS DATE)) AS DaysOut FROM dbo.SupplierStockStatus "
            f"WHERE InStock = 0 AND UnavailableSince IS NOT NULL AND DATEDIFF(day, UnavailableSince, CAST(SYSDATETIME() AS DATE)) >= ?{flt} "
            f"ORDER BY DaysOut DESC", *args).fetchall()
        back = cur.execute(
            f"SELECT TOP {int(limit)} SupplierCode, SupplierProductCode, ProductName, Packing, LastBackInStock, OutDaysBeforeBack, Qty, Rate "
            f"FROM dbo.SupplierStockStatus WHERE InStock = 1 AND LastBackInStock IS NOT NULL AND OutDaysBeforeBack >= ?{flt} "
            f"ORDER BY LastBackInStock DESC, OutDaysBeforeBack DESC", *args).fetchall()
    keys_out = ["supplier_code", "product_code", "name", "packing", "unavailable_since", "last_available", "days_out"]
    keys_back = ["supplier_code", "product_code", "name", "packing", "back_on", "was_out_days", "qty", "rate"]
    return {"not_available": [dict(zip(keys_out, r)) for r in out_rows], "back_in_stock": [dict(zip(keys_back, r)) for r in back]}


def _loop():
    time.sleep(240)   # let the backend and the agents settle first
    minutes = max(1, _int_env("SUPPLIER_HARVEST_CHECK_MINUTES", 5))
    while True:
        try:
            if in_window() and not ho_busy():
                tick()
        except Exception:
            logger.exception("[PORTAL_HARVEST] check failed")
        time.sleep(minutes * 60)


def start_background_loop():
    global _started
    if not _enabled():
        return False
    with _start_lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="portal-harvest", daemon=True).start()
    a, b = window()
    print(f"[PORTAL_HARVEST] nightly supplier portal harvest started ({a:%H:%M}-{b:%H:%M})")
    return True
