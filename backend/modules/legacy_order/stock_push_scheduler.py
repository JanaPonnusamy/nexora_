"""Warehouse stock change -> push to every store + mail the stock list.

Between orders a store's SupplierStock still held the warehouse stock from its
last order run, i.e. an earlier list. Owner 2026-12-11: no hourly push --
"once stock list change with previous one send to mail and push into all
stores stock".

Every LEGACY_STOCK_PUSH_CHECK_MINUTES this reads each tenant's warehouse stock
(SHP for SMS, NMW for NMC, ...) the way the order process does:
  * an AGENT warehouse (SHP): copy its Products/Batches from the agent's
    platform sync.* into the tenant DB (no device trigger -- the agent's own
    sync schedule brings new stock), then read the central copy;
  * a direct-SQL warehouse (NMW): read its branch DB.
When that list differs from the last one pushed (dbo.LegacyStockPushState),
it is written to every other active store's SupplierStock, one store at a
time (parallel writes deadlocked, SQL 1205), and mailed as an Excel file to
LEGACY_STOCK_PUSH_MAIL_TO (comma list; empty = no mail) through the tenant's
own Supplier Mail Import mailbox. A store with an order/other job running is
retried at the next check; the saved list only moves forward once every store
has it.

Env: LEGACY_STOCK_PUSH_ENABLED=1 turns it on (off by default, so a release
never starts pushing on an HO that did not ask for it),
LEGACY_STOCK_PUSH_SOURCES (comma list of warehouse store names, e.g. SHP;
empty = every tenant's warehouse -- .32 serves SUCCESS/MWH too, which must
not be pushed or mailed to SMS's address), LEGACY_STOCK_PUSH_CHECK_MINUTES
(default 5).
"""
from __future__ import annotations

import datetime
import io
import json
import logging
import os
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from modules.legacy_order import database, morning_order

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()

_STATE_SQL = """
IF OBJECT_ID('dbo.LegacyStockPushState', 'U') IS NULL
    CREATE TABLE dbo.LegacyStockPushState (
        SourceStore NVARCHAR(50) NOT NULL PRIMARY KEY,
        Snapshot NVARCHAR(MAX) NOT NULL,
        PushedAt DATETIME2(0) NOT NULL,
        LastMail NVARCHAR(400) NULL
    );
"""


def _int_env(name, default):
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _enabled():
    return os.getenv("LEGACY_STOCK_PUSH_ENABLED", "").strip().lower() in ("1", "true", "yes")


def _source_allowed(name):
    allowed = {s.strip().upper() for s in os.getenv("LEGACY_STOCK_PUSH_SOURCES", "").split(",") if s.strip()}
    return not allowed or (name or "").strip().upper() in allowed


def changes(previous, rows):
    """What differs from ``previous`` ({code: stock}): [(code, name, before,
    now)] for every product added, removed or with another stock."""
    now = {str(r["code"]): r for r in rows}
    out = []
    for code, r in now.items():
        before = previous.get(code, 0.0)
        if abs(r["stock"] - before) > 1e-9:
            out.append((code, r["name"], before, r["stock"]))
    for code, before in previous.items():
        if code not in now and before:
            out.append((code, None, before, 0.0))
    return out


def _load_snapshot(source):
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(_STATE_SQL)
        conn.commit()
        row = cur.execute(
            "SELECT Snapshot FROM dbo.LegacyStockPushState WHERE SourceStore = ?", (source,)
        ).fetchone()
    if not row:
        return None
    try:
        return {str(k): float(v) for k, v in json.loads(row[0]).items()}
    except (ValueError, TypeError):
        return None


def _save_snapshot(source, rows, mail_status):
    snapshot = json.dumps({str(r["code"]): r["stock"] for r in rows})
    with database.get_central_connection() as conn:
        cur = conn.cursor()
        cur.execute(
            "UPDATE dbo.LegacyStockPushState SET Snapshot = ?, PushedAt = SYSDATETIME(), LastMail = ? "
            "WHERE SourceStore = ?",
            (snapshot, mail_status, source),
        )
        if cur.rowcount == 0:
            cur.execute(
                "INSERT INTO dbo.LegacyStockPushState (SourceStore, Snapshot, PushedAt, LastMail) "
                "VALUES (?, ?, SYSDATETIME(), ?)",
                (source, snapshot, mail_status),
            )
        conn.commit()


def read_warehouse_stock(source_store):
    """The warehouse's current stock rows, as the order process reads them."""
    from modules.legacy_order import order_process, repository, sync_engine

    name = source_store["store_name"]
    if (source_store.get("connection_type") or "").upper() != "AGENT":
        return repository.branch_stock(source_store)
    store_id = database.platform_store_id(name)
    if store_id:
        platform_cs = database.platform_connection_string()
        dest_cs = database.central_connection_string()
        for src, dest in order_process._WAREHOUSE_STOCK_SYNC_PLAN:
            _rows, errors = sync_engine.sync_table(platform_cs, dest_cs, src, dest, name, store_id=store_id)
            if errors:
                logger.warning("[STOCK_PUSH] %s %s copy had errors: %s", name, src, "; ".join(errors))
    return repository.central_branch_stock(name)


def _stock_xlsx(rows, diff):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Changes"
    ws.append(["Code", "Product", "Before", "Now", "Change"])
    for code, name, before, now in diff:
        ws.append([code, name or "(out of stock)", before, now, now - before])
    ws = wb.create_sheet("Stock")
    ws.append(["Code", "Product", "Stock", "Disc %", "Rack"])
    for r in rows:
        ws.append([r["code"], r["name"], r["stock"], r["disc_percent"], r["rack"] or ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def mail_stock_list(source, tenant_id, rows, diff):
    """Mail the warehouse's stock list (changes first) to LEGACY_STOCK_PUSH_MAIL_TO."""
    from modules.legacy_order import supplier_order_mail as som
    from modules.supplier_mail_import import repository as mail_repository

    to = som.split_addresses(os.getenv("LEGACY_STOCK_PUSH_MAIL_TO", ""))
    if not to:
        return "no recipient set"
    tenant, _store_id, _label = som._store_info(source)
    config = mail_repository.get_config(tenant or tenant_id, with_password=True) or {}
    if not (config.get("imap_host") and config.get("username") and config.get("password")):
        return "tenant mailbox not set up"
    now = datetime.datetime.now()
    when = now.strftime("%d-%m-%Y %I:%M %p")
    added = sum(1 for d in diff if d[3] > d[2])
    msg = EmailMessage()
    msg["Subject"] = f"{source} stock list - {when} - {len(diff)} changed ({added} new/more), {len(rows)} products"
    msg["From"] = formataddr((source, config["username"]))
    msg["To"] = ", ".join(to)
    msg["Message-ID"] = make_msgid()
    lines = [f"{name or code} ({code}): {before:g} -> {after:g}" for code, name, before, after in diff[:40]]
    more = f"\n... and {len(diff) - 40} more" if len(diff) > 40 else ""
    msg.set_content(
        f"{source} stock changed as of {when}: {len(diff)} products. The new list "
        f"({len(rows)} products) is pushed to every store's supplier stock.\n\n"
        + "\n".join(lines) + more + "\n\nExcel attached: 'Changes' and the full 'Stock' list."
    )
    msg.add_attachment(_stock_xlsx(rows, diff), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=f"{source}_stock_{now:%Y%m%d_%H%M}.xlsx")
    host, port = som.smtp_endpoint(config["imap_host"])
    context = ssl.create_default_context()
    if port == 465:
        with smtplib.SMTP_SSL(host, port, timeout=som.SMTP_TIMEOUT_SECONDS, context=context) as smtp:
            smtp.login(config["username"], config["password"])
            smtp.send_message(msg)
    else:
        with smtplib.SMTP(host, port, timeout=som.SMTP_TIMEOUT_SECONDS) as smtp:
            smtp.starttls(context=context)
            smtp.login(config["username"], config["password"])
            smtp.send_message(msg)
    return f"sent to {', '.join(to)}"


def push_tenant(tenant_id):
    """Push the tenant's warehouse stock to every other active store when it
    changed since the last push, then mail it. Returns [{store_name, status}]
    (empty when nothing changed)."""
    from modules.legacy_order import repository, service

    stores = repository.list_stores(active_only=True)
    warehouses = [s for s in stores if service.is_warehouse_store(s["store_name"])]
    if not warehouses or not _source_allowed(warehouses[0]["store_name"]):
        return []
    source = repository.get_store(warehouses[0]["store_name"]) or warehouses[0]
    name = source["store_name"]
    rows = read_warehouse_stock(source)
    if not rows:
        return []  # an empty read is a failed read, never "all stock gone"
    diff = changes(_load_snapshot(name) or {}, rows)
    if not diff:
        return []
    results, done = [], True
    for store in stores:
        target = store["store_name"]
        if target == name or not store.get("ho_code"):
            continue
        if service._running_job_kind(target):
            results.append({"store_name": target, "status": "retry next check (job running)"})
            done = False
            continue
        try:
            inserted = repository.replace_supplier_stock(target, store["ho_code"], rows)
            repository.sync_supplier_product_match_from_mapping(target, store["ho_code"], name, rows)
            results.append({"store_name": target, "status": f"pushed {inserted} rows"})
        except Exception as exc:
            logger.warning("[STOCK_PUSH] %s <- %s failed: %s", target, name, exc)
            results.append({"store_name": target, "status": f"failed: {exc}"})
            done = False
    if not done:
        return results  # same change is pushed again (and mailed once) at the next check
    try:
        mail = mail_stock_list(name, tenant_id, rows, diff)
    except Exception as exc:
        logger.warning("[STOCK_PUSH] stock list mail failed: %s", exc)
        mail = f"mail failed: {exc}"
    _save_snapshot(name, rows, mail[:400])
    results.append({"store_name": name, "status": f"{len(diff)} changed; {mail}"})
    return results


def tick():
    if not _run_lock.acquire(blocking=False):
        return
    try:
        for t in morning_order.tenants():
            with morning_order._in_tenant(t["tenant_id"]):
                try:
                    res = push_tenant(t["tenant_id"])
                    if res:
                        logger.info("[STOCK_PUSH] %s: %s", t["database"], res)
                except Exception:
                    logger.exception("[STOCK_PUSH] %s failed", t["database"])
    finally:
        _run_lock.release()


def _loop():
    time.sleep(180)  # let the backend and the agents settle first
    minutes = max(1, _int_env("LEGACY_STOCK_PUSH_CHECK_MINUTES", 5))
    while True:
        try:
            tick()
        except Exception:
            logger.exception("[STOCK_PUSH] check failed")
        time.sleep(minutes * 60)


def start_background_loop():
    global _started
    if not _enabled():
        return False
    with _start_lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="legacy-stock-push", daemon=True).start()
    print("[STOCK_PUSH] warehouse stock change push started")
    return True
