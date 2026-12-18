"""Fast-mover cover rule for Order Process (owner request 2026-11-29).

A store normally orders 13/18 days of cover. Everyday products (Dolo 650 and
the like) sell so steadily that 18 days of them is mostly money sitting on the
shelf, so the store can hold them on a shorter 8/10-day plan instead.

Which products are fast movers (per store):
  * the top N products by number of bills in the last 90 days (default 100), plus
  * products pinned FAST for the store; a product pinned NEVER is never fast.

What the rule does, per order line, after either engine (legacy SQL or rule
book) has calculated it -- the same 90-day average both use:
    fast max = MIN(normal max, MAX(avgDaily * fastMaxDays, largest single bill))
    fast min = MIN(normal min, avgDaily * fastMinDays)
    stock already covers fast min -> the product is left out of the order, else
    fast qty = CEILING((fast max - stock) / SaleUnit), never above the normal qty
Both quantities are kept in dbo.OrderLineCover, so the PM can switch any line
between 13/18 and 8/10 during review without recalculating the order.

It is optional, per store (dbo.OrderFastMoverSettings): one switch for manual
runs and one for automatic runs (morning / evening / Saturday / auto order
entry), and a manual run can override it once. When it is off the lines are
still worked out (rule NORMAL), so a PM can still switch single lines to 8/10.
Warehouse stores never use it. Any failure here is logged and the order goes
ahead unchanged -- this step must never stop an order.

Everything lives in its own tables in central OrderNMC: OrderManagement's
columns are untouched (its backup copies it with SELECT *, and the legacy
desktop app still reads it).
"""
from __future__ import annotations

import datetime
import decimal
import logging
import math
import threading

from modules.legacy_order import database

logger = logging.getLogger(__name__)

WINDOW_DAYS = 90
RULE_FAST = "FAST"
RULE_NORMAL = "NORMAL"
PIN_FAST = "FAST"
PIN_NEVER = "NEVER"
DEFAULTS = {"enabled": False, "auto_enabled": False, "min_days": 8, "max_days": 10, "top_n": 100}
MAX_DAYS_LIMIT = 60
# An order with more than this many Min days is an HO order (owner ruling
# 2026-12-03, same cut-off as OrderHeaderDetails.OrderType): the fast rule is
# for regular store orders only, so an HO order never uses it (2026-12-10).
HO_ORDER_MIN_DAYS = 25
TOP_N_LIMIT = 2000

# Lines the rule never touches: special legacy rows and rare movers.
_SKIP_WANTED = {"additional row", "rare moment", "once sold last 90 days"}

_SCHEMA_SQL = """
IF OBJECT_ID('dbo.OrderFastMoverSettings', 'U') IS NULL
    CREATE TABLE dbo.OrderFastMoverSettings (
        StoreName NVARCHAR(100) NOT NULL PRIMARY KEY,
        Enabled BIT NOT NULL DEFAULT 0,
        AutoEnabled BIT NOT NULL DEFAULT 0,
        MinDays INT NOT NULL DEFAULT 8,
        MaxDays INT NOT NULL DEFAULT 10,
        TopN INT NOT NULL DEFAULT 100,
        UpdatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        UpdatedBy NVARCHAR(128) NULL
    );
IF OBJECT_ID('dbo.OrderFastMoverPins', 'U') IS NULL
    CREATE TABLE dbo.OrderFastMoverPins (
        StoreName NVARCHAR(100) NOT NULL,
        ProductCode INT NOT NULL,
        Pin VARCHAR(8) NOT NULL,
        ProductName NVARCHAR(300) NULL,
        UpdatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        UpdatedBy NVARCHAR(128) NULL,
        CONSTRAINT PK_OrderFastMoverPins PRIMARY KEY (StoreName, ProductCode),
        CONSTRAINT CK_OrderFastMoverPins_Pin CHECK (Pin IN ('FAST', 'NEVER'))
    );
IF OBJECT_ID('dbo.OrderLineCover', 'U') IS NULL
    CREATE TABLE dbo.OrderLineCover (
        StoreName NVARCHAR(100) NOT NULL,
        ProductCode INT NOT NULL,
        OrderId BIGINT NOT NULL,
        Reason VARCHAR(8) NOT NULL,
        BillsRank INT NULL,
        Bills INT NULL,
        RuleApplied VARCHAR(8) NOT NULL,
        NormalQty INT NOT NULL,
        FastQty INT NOT NULL,
        NormalMinQty FLOAT NULL,
        NormalMaxQty FLOAT NULL,
        FastMinQty FLOAT NULL,
        FastMaxQty FLOAT NULL,
        NormalWanted NVARCHAR(100) NULL,
        FastDays VARCHAR(16) NULL,
        UpdatedAt DATETIME2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
        UpdatedBy NVARCHAR(128) NULL,
        CONSTRAINT PK_OrderLineCover PRIMARY KEY (StoreName, ProductCode)
    );
IF COL_LENGTH('dbo.OrderLineCover', 'NormalDays') IS NULL
    ALTER TABLE dbo.OrderLineCover ADD NormalDays VARCHAR(16) NULL;
"""

_schema_ready = False
_schema_lock = threading.Lock()

# One manual run's override (start_order_process -> run_order_process), keyed
# by store. Only one Order Process runs per store at a time.
_run_override = {}
_override_lock = threading.Lock()


def ensure_schema():
    global _schema_ready
    if _schema_ready:
        return
    with _schema_lock:
        if _schema_ready:
            return
        with database.get_central_connection() as conn:
            conn.cursor().execute(_SCHEMA_SQL)
            conn.commit()
        _schema_ready = True


def fast_wanted(settings):
    return f"Fast Mover {settings['min_days']}/{settings['max_days']} Days"


# ---- settings and pins --------------------------------------------------------

def get_settings(store_name):
    ensure_schema()
    with database.get_central_connection() as conn:
        row = conn.cursor().execute(
            "SELECT Enabled, AutoEnabled, MinDays, MaxDays, TopN, UpdatedAt, UpdatedBy "
            "FROM dbo.OrderFastMoverSettings WHERE StoreName = ?",
            store_name,
        ).fetchone()
    if not row:
        return {"store_name": store_name, **DEFAULTS, "saved": False}
    return {
        "store_name": store_name,
        "enabled": bool(row[0]),
        "auto_enabled": bool(row[1]),
        "min_days": int(row[2]),
        "max_days": int(row[3]),
        "top_n": int(row[4]),
        "saved": True,
        "updated_at": row[5].isoformat() if row[5] else None,
        "updated_by": row[6],
    }


def save_settings(store_name, enabled, auto_enabled, min_days, max_days, top_n, actor=None):
    min_days, max_days, top_n = int(min_days), int(max_days), int(top_n)
    if not (1 <= min_days <= max_days <= MAX_DAYS_LIMIT):
        raise ValueError(f"Fast-mover days must be 1-{MAX_DAYS_LIMIT}, min not above max.")
    if not (1 <= top_n <= TOP_N_LIMIT):
        raise ValueError(f"Top products must be 1-{TOP_N_LIMIT}.")
    ensure_schema()
    with database.get_central_connection() as conn:
        conn.cursor().execute(
            "MERGE dbo.OrderFastMoverSettings AS t USING (SELECT ? AS StoreName) AS s "
            "ON t.StoreName = s.StoreName "
            "WHEN MATCHED THEN UPDATE SET Enabled = ?, AutoEnabled = ?, MinDays = ?, MaxDays = ?, TopN = ?, "
            "UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
            "WHEN NOT MATCHED THEN INSERT (StoreName, Enabled, AutoEnabled, MinDays, MaxDays, TopN, UpdatedBy) "
            "VALUES (?, ?, ?, ?, ?, ?, ?);",
            store_name, 1 if enabled else 0, 1 if auto_enabled else 0, min_days, max_days, top_n, actor,
            store_name, 1 if enabled else 0, 1 if auto_enabled else 0, min_days, max_days, top_n, actor,
        )
        conn.commit()
    return get_settings(store_name)


def list_pins(store_name):
    ensure_schema()
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT ProductCode, Pin, ProductName, UpdatedAt, UpdatedBy FROM dbo.OrderFastMoverPins "
            "WHERE StoreName = ? ORDER BY ProductName, ProductCode",
            store_name,
        ).fetchall()
    return [{"product_code": int(r[0]), "pin": r[1], "product_name": r[2],
             "updated_at": r[3].isoformat() if r[3] else None, "updated_by": r[4]} for r in rows]


def set_pin(store_name, product_code, pin, product_name=None, actor=None):
    """pin = FAST / NEVER, or None to remove the pin."""
    code = int(product_code)
    pin = (pin or "").strip().upper() or None
    if pin not in (None, PIN_FAST, PIN_NEVER):
        raise ValueError("Pin must be FAST, NEVER or empty.")
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        if pin is None:
            cur.execute("DELETE FROM dbo.OrderFastMoverPins WHERE StoreName = ? AND ProductCode = ?", store_name, code)
        else:
            if not product_name:
                hit = cur.execute(
                    "SELECT TOP 1 ProductName FROM Products WHERE StoreName = ? AND ProductCode = ?",
                    store_name, code,
                ).fetchone()
                product_name = hit[0] if hit else None
            cur.execute(
                "MERGE dbo.OrderFastMoverPins AS t USING (SELECT ? AS StoreName, ? AS ProductCode) AS s "
                "ON t.StoreName = s.StoreName AND t.ProductCode = s.ProductCode "
                "WHEN MATCHED THEN UPDATE SET Pin = ?, ProductName = COALESCE(?, t.ProductName), "
                "UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
                "WHEN NOT MATCHED THEN INSERT (StoreName, ProductCode, Pin, ProductName, UpdatedBy) "
                "VALUES (?, ?, ?, ?, ?);",
                store_name, code, pin, product_name, actor,
                store_name, code, pin, product_name, actor,
            )
        conn.commit()
    return {"store_name": store_name, "product_code": code, "pin": pin, "product_name": product_name}


def _pins(cur, store_name):
    return {int(r[0]): r[1] for r in cur.execute(
        "SELECT ProductCode, Pin FROM dbo.OrderFastMoverPins WHERE StoreName = ?", store_name
    ).fetchall()}


# ---- per-run decision ---------------------------------------------------------

def set_run_override(store_name, value, min_days=None, max_days=None, top_n=None):
    """A manual run's one-off on/off (None = use the store setting), with the
    fast min/max days and top-N typed on the Legacy Order grid (None = saved)."""
    with _override_lock:
        if value is None and min_days is None and max_days is None and top_n is None:
            _run_override.pop(store_name, None)
        else:
            _run_override[store_name] = (None if value is None else bool(value), min_days, max_days, top_n)


def _take_run_override(store_name):
    """(on/off or None, min_days, max_days, top_n) for this run, or None."""
    with _override_lock:
        return _run_override.pop(store_name, None)


def run_days(settings, min_days, max_days, top_n=None):
    """The saved settings with a run's own fast days / top-N put in (checked like the saved ones)."""
    out = dict(settings)
    if top_n is not None:
        out["top_n"] = max(1, min(int(top_n), TOP_N_LIMIT))
    if min_days is not None:
        out["min_days"] = max(1, min(int(min_days), MAX_DAYS_LIMIT))
    if max_days is not None:
        out["max_days"] = max(1, min(int(max_days), MAX_DAYS_LIMIT))
    if out["max_days"] < out["min_days"]:
        raise ValueError("Fast max days cannot be below fast min days.")
    return out


def is_active(settings, trigger, override=None):
    if override is not None:
        return bool(override)
    return settings["auto_enabled"] if (trigger or "manual") != "manual" else settings["enabled"]


# ---- the rule -----------------------------------------------------------------

def _sales_rank(cur, store_name, since):
    """Bills and largest single bill qty per product in the window (central copy)."""
    rows = cur.execute(
        "SELECT TRY_CAST(ps.ProductCode AS INT) AS code, COUNT(DISTINCT ps.ID) AS bills, MAX(ps.Quantity) AS maxbill "
        "FROM ProductSaleInformation ps WITH (NOLOCK) "
        "WHERE ps.StoreName = ? AND ps.TransactionDate >= ? AND ps.SeriesTransID = 1 "
        "AND ps.TransactionValidity = 0 AND ps.Quantity > 0 "
        "GROUP BY ps.ProductCode",
        store_name, since,
    ).fetchall()
    return {int(r[0]): {"bills": int(r[1] or 0), "maxbill": float(r[2] or 0)} for r in rows if r[0] is not None}


def _like(original, value):
    """`value` in the same Python type as the engine's own value, so a column
    never mixes types in the bulk insert."""
    if isinstance(original, decimal.Decimal):
        return decimal.Decimal(str(value))
    if isinstance(original, bool):
        return value
    if isinstance(original, int):
        return int(round(value))
    if isinstance(original, float):
        return float(value)
    return value


def _num(v):
    try:
        return float(v) if v is not None else 0.0
    except (TypeError, ValueError):
        return 0.0


def fast_line(sls_qty, stock, sale_unit, normal_min, normal_max, normal_qty, maxbill, settings):
    """(fast_min, fast_max, fast_qty) for one line, or None when the rule can't apply."""
    if sls_qty <= 0 or sale_unit <= 0 or normal_qty <= 0:
        return None
    avg = sls_qty / WINDOW_DAYS
    fast_max = max(math.ceil(avg * settings["max_days"]), math.ceil(maxbill or 0), 1)
    fast_min = max(math.ceil(avg * settings["min_days"]), 1)
    if normal_max > 0:
        fast_max = min(fast_max, normal_max)
    if normal_min > 0:
        fast_min = min(fast_min, normal_min)
    fast_min = min(fast_min, fast_max)
    if fast_min <= stock:
        fast_qty = 0
    else:
        fast_qty = math.ceil((fast_max - stock) / sale_unit)
    return fast_min, fast_max, int(max(0, min(fast_qty, normal_qty)))


def is_ho_order(min_days):
    return min_days is not None and int(min_days) > HO_ORDER_MIN_DAYS


def apply_to_order(store_name, columns, rows, trigger="manual", as_of=None, normal_days=None, min_days=None):
    """Work out every fast-mover line of a freshly calculated order and, when
    the rule is on for this run, put the 8/10 quantities into the rows.
    Returns (rows, records, summary); records go to save_cover() once the
    order is written."""
    run = _take_run_override(store_name)
    override = run[0] if run else None
    settings = get_settings(store_name)
    if run:
        settings = run_days(settings, run[1], run[2], run[3] if len(run) > 3 else None)
    # A regular order (manual or automatic) follows the store's fast rule; an
    # HO order (Min days over 25) never does, whatever the switches say.
    ho_order = is_ho_order(min_days)
    active = False if ho_order else is_active(settings, trigger, override)
    idx = {c.lower(): i for i, c in enumerate(columns)}
    need = ["productcode", "slsqty", "totalstock", "saleunit", "minqty", "maxqty", "orderqty", "wantedtype"]
    if any(k not in idx for k in need) or not rows:
        return rows, [], {"active": False, "lines": 0, "fast_lines": 0, "settings": settings}
    pc, sls, ts, su, mn, mx, oq, wt = (idx[k] for k in need)
    since = ((as_of or datetime.datetime.now()) - datetime.timedelta(days=WINDOW_DAYS)).strftime("%Y-%m-%d")
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        rank = _sales_rank(cur, store_name, since)
        pins = _pins(cur, store_name)
    ordered = sorted(rank.items(), key=lambda kv: (-kv[1]["bills"], kv[0]))
    top = {code: i + 1 for i, (code, _) in enumerate(ordered[: settings["top_n"]])}
    wanted_fast = fast_wanted(settings)
    days = f"{settings['min_days']}/{settings['max_days']}"

    out, records, saved_packs, excluded = [], [], 0, 0
    for row in rows:
        row = list(row)
        out.append(row)
        try:
            code = int(_num(row[pc]))
        except (TypeError, ValueError):
            continue
        pin = pins.get(code)
        if pin == PIN_NEVER:
            continue
        reason = "PINNED" if pin == PIN_FAST else ("TOP" if code in top else None)
        if not reason:
            continue
        wanted = str(row[wt] or "")
        if wanted.strip().lower() in _SKIP_WANTED or wanted.lower().startswith("rule book · rare"):
            continue
        normal_qty = int(_num(row[oq]))
        calc = fast_line(_num(row[sls]), _num(row[ts]), _num(row[su]), _num(row[mn]), _num(row[mx]),
                         normal_qty, rank.get(code, {}).get("maxbill", 0), settings)
        if calc is None:
            continue
        fast_min, fast_max, fast_qty = calc
        # 8/10 on and stock already covers the fast min: the product is left
        # out of the order entirely (owner 2026-12-02) instead of sitting in
        # Qty Check at 0 -- every trigger, manual or automatic.
        if active and fast_qty == 0:
            out.pop()
            excluded += 1
            saved_packs += normal_qty
            continue
        records.append({
            "product_code": code, "reason": reason, "bills_rank": top.get(code),
            "bills": rank.get(code, {}).get("bills"),
            "rule": RULE_FAST if active else RULE_NORMAL,
            "normal_qty": normal_qty, "fast_qty": fast_qty,
            "normal_min": _num(row[mn]), "normal_max": _num(row[mx]),
            "fast_min": float(fast_min), "fast_max": float(fast_max),
            "normal_wanted": wanted[:100], "fast_days": days, "normal_days": normal_days,
        })
        if active:
            saved_packs += normal_qty - fast_qty
            row[oq] = _like(row[oq], fast_qty)
            row[mn] = _like(row[mn], fast_min)
            row[mx] = _like(row[mx], fast_max)
            row[wt] = wanted_fast
    summary = {
        "active": active, "override": override, "trigger": trigger, "settings": settings, "ho_order": ho_order,
        "lines": len(records), "fast_lines": len(records) if active else 0,
        "packs_saved": saved_packs if active else 0,
        "excluded_lines": excluded,
    }
    return out, records, summary


def save_cover(store_name, order_id, records, actor=None):
    """Replace the store's cover lines with this order's."""
    ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute("DELETE FROM dbo.OrderLineCover WHERE StoreName = ?", store_name)
        if records and order_id is not None:
            cur.fast_executemany = True
            cur.executemany(
                "INSERT INTO dbo.OrderLineCover (StoreName, ProductCode, OrderId, Reason, BillsRank, Bills, "
                "RuleApplied, NormalQty, FastQty, NormalMinQty, NormalMaxQty, FastMinQty, FastMaxQty, "
                "NormalWanted, FastDays, NormalDays, UpdatedBy) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(store_name, r["product_code"], int(order_id), r["reason"], r["bills_rank"], r["bills"],
                  r["rule"], int(r["normal_qty"]), int(r["fast_qty"]), float(r["normal_min"]), float(r["normal_max"]),
                  float(r["fast_min"]), float(r["fast_max"]), r["normal_wanted"], r["fast_days"],
                  r.get("normal_days"), actor)
                 for r in records],
            )
        conn.commit()


# ---- review: list and switch lines -------------------------------------------

def cover_lines(store_name):
    """The current order's fast-mover lines with the live order qty/state."""
    ensure_schema()
    from modules.legacy_order import store_transfer
    store_transfer.ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        rows = cur.execute(
            "SELECT c.ProductCode, c.OrderId, c.Reason, c.BillsRank, c.Bills, c.RuleApplied, c.NormalQty, c.FastQty, "
            "c.FastDays, c.NormalWanted, c.NormalDays, om.ProductName, om.OrderQty, om.Status, om.TotalStock, om.SaleUnit, om.SLSQty, "
            "p.Pin, "
            "(SELECT ISNULL(SUM(t.Packs), 0) FROM dbo.StoreTransferRequest t WHERE t.ToStoreName = c.StoreName "
            "   AND t.ToProductCode = c.ProductCode AND t.OrderId = c.OrderId AND t.Status = 'OPEN') AS TransferPacks "
            "FROM dbo.OrderLineCover c "
            "INNER JOIN OrderManagement om ON om.StoreName = c.StoreName AND om.ProductCode = c.ProductCode "
            "   AND om.OrderId = c.OrderId "
            "LEFT JOIN dbo.OrderFastMoverPins p ON p.StoreName = c.StoreName AND p.ProductCode = c.ProductCode "
            "WHERE c.StoreName = ? ORDER BY c.BillsRank, om.ProductName",
            store_name,
        ).fetchall()
    return [{
        "product_code": int(r[0]), "order_id": int(r[1]), "reason": r[2], "bills_rank": r[3], "bills": r[4],
        "rule": r[5], "normal_qty": int(r[6]), "fast_qty": int(r[7]), "fast_days": r[8], "normal_wanted": r[9],
        "normal_days": r[10], "product_name": r[11], "order_qty": _num(r[12]), "status": int(r[13] or 0),
        "stock": _num(r[14]), "sale_unit": _num(r[15]), "sls_qty": _num(r[16]), "pin": r[17],
        "transfer_packs": int(r[18] or 0),
    } for r in rows]


def set_line_rule(store_name, product_code, rule, actor=None):
    """Switch one open line of the current order between 13/18 (NORMAL) and
    8/10 (FAST). Open store transfers for the line stay subtracted."""
    from modules.legacy_order import repository, store_transfer
    rule = (rule or "").strip().upper()
    if rule not in (RULE_FAST, RULE_NORMAL):
        raise ValueError("Rule must be FAST or NORMAL.")
    code = int(product_code)
    ensure_schema()
    store_transfer.ensure_schema()
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        rec = cur.execute(
            "SELECT OrderId, RuleApplied, NormalQty, FastQty, NormalMinQty, NormalMaxQty, FastMinQty, FastMaxQty, "
            "NormalWanted, FastDays FROM dbo.OrderLineCover WITH (UPDLOCK) WHERE StoreName = ? AND ProductCode = ?",
            store_name, code,
        ).fetchone()
        if not rec:
            raise LookupError("This product is not a fast-mover line of the current order.")
        line = cur.execute(
            "SELECT Status, OrderQty, OrderId FROM OrderManagement WITH (UPDLOCK) "
            "WHERE StoreName = ? AND ProductCode = ?",
            store_name, code,
        ).fetchone()
        if not line or int(line[2]) != int(rec[0]):
            raise LookupError("This line belongs to an older order.")
        if int(line[0] or 0) != 0:
            raise ValueError("The line is already assigned to a supplier -- unassign it first.")
        packs = store_transfer.open_packs(cur, store_name, code, int(rec[0]))
        if rule == RULE_FAST:
            qty, mn, mx = int(rec[3]), rec[6], rec[7]
            min_d, max_d = (rec[9] or "").split("/") if rec[9] and "/" in rec[9] else (DEFAULTS["min_days"], DEFAULTS["max_days"])
            wanted = f"Fast Mover {min_d}/{max_d} Days"
        else:
            qty, mn, mx, wanted = int(rec[2]), rec[4], rec[5], rec[8]
        qty = max(0, qty - packs)
        cur.execute(
            "UPDATE OrderManagement SET OrderQty = ?, MinQty = ?, MaxQty = ?, WantedType = ? "
            "WHERE StoreName = ? AND ProductCode = ? AND Status = 0",
            float(qty), mn, mx, wanted, store_name, code,
        )
        cur.execute(
            "UPDATE dbo.OrderLineCover SET RuleApplied = ?, UpdatedAt = SYSUTCDATETIME(), UpdatedBy = ? "
            "WHERE StoreName = ? AND ProductCode = ?",
            rule, actor, store_name, code,
        )
        repository._record_line_audit(cur, store_name, int(rec[0]), code, "COVER_RULE", rec[1], rule, actor)
        conn.commit()
    return {"product_code": code, "rule": rule, "order_qty": qty, "transfer_packs": packs}
