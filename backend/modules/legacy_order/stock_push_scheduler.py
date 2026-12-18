"""Periodic warehouse -> stores stock push.

Between orders a store's SupplierStock still held the stock from the last
order run, i.e. a previous day's list. This loop re-pushes the warehouse's
CURRENT stock (SHP -> SMA/SMF/SMG for SMS, NMW -> its stores for NMC, ...)
into every other active store of every tenant every STOCK_PUSH_MINUTES.

Each push goes through service.start_stock_update, which first syncs the
warehouse's Products/Batches and then replaces the store's SupplierStock,
so it always reads fresh stock. Stores are pushed one at a time (parallel
pushes deadlocked, SQL 1205) and a store with an order/other job running is
skipped until the next pass.

After a tenant's pushes finish, the warehouse stock list is mailed as an Excel
file to LEGACY_STOCK_PUSH_MAIL_TO (comma list; empty = no mail) through the
tenant's own Supplier Mail Import mailbox.

Env: LEGACY_STOCK_PUSH_DISABLED=1 turns it off, LEGACY_STOCK_PUSH_MINUTES
(default 60), LEGACY_STOCK_PUSH_FROM / _UNTIL (hour, default 6 / 22).
"""
from __future__ import annotations

import datetime
import io
import logging
import os
import smtplib
import ssl
import threading
import time
from email.message import EmailMessage
from email.utils import formataddr, make_msgid

from modules.legacy_order import morning_order

logger = logging.getLogger(__name__)

_started = False
_start_lock = threading.Lock()
_run_lock = threading.Lock()


def _int_env(name, default):
    try:
        return int(os.getenv(name, "") or default)
    except ValueError:
        return default


def _stock_xlsx(rows):
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Stock"
    ws.append(["Code", "Product", "Stock", "Disc %", "Rack"])
    for r in rows:
        ws.append([r["code"], r["name"], r["stock"], r["disc_percent"], r["rack"] or ""])
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def mail_stock_list(source, tenant_id):
    """Mail the warehouse's current stock list to LEGACY_STOCK_PUSH_MAIL_TO."""
    from modules.legacy_order import repository, supplier_order_mail as som
    from modules.supplier_mail_import import repository as mail_repository

    to = som.split_addresses(os.getenv("LEGACY_STOCK_PUSH_MAIL_TO", ""))
    if not to:
        return "no recipient set"
    tenant, _store_id, _label = som._store_info(source)
    config = mail_repository.get_config(tenant or tenant_id, with_password=True) or {}
    if not (config.get("imap_host") and config.get("username") and config.get("password")):
        return "tenant mailbox not set up"
    rows = repository.central_branch_stock(source)
    when = datetime.datetime.now().strftime("%d-%m-%Y %I:%M %p")
    msg = EmailMessage()
    msg["Subject"] = f"{source} stock list - {when} - {len(rows)} products"
    msg["From"] = formataddr((source, config["username"]))
    msg["To"] = ", ".join(to)
    msg["Message-ID"] = make_msgid()
    msg.set_content(f"{source} current stock list ({len(rows)} products) as of {when}, "
                    "pushed to the stores' supplier stock. Excel attached.")
    msg.add_attachment(_stock_xlsx(rows), maintype="application",
                       subtype="vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       filename=f"{source}_stock_{datetime.datetime.now():%Y%m%d_%H%M}.xlsx")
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
    """Push the tenant's warehouse stock to each other active store, one by
    one. Returns [{store_name, status}]."""
    from modules.legacy_order import repository, service

    results = []
    stores = repository.list_stores(active_only=True)
    warehouses = [s for s in stores if service.is_warehouse_store(s["store_name"])]
    if not warehouses:
        return results
    source = warehouses[0]["store_name"]
    for store in stores:
        name = store["store_name"]
        if name == source:
            continue
        if service._running_job_kind(name):
            results.append({"store_name": name, "status": "skipped (job running)"})
            continue
        try:
            job_id = service.start_stock_update(name, source)
            job = morning_order._wait_for_job(job_id)
            results.append({"store_name": name, "status": (job or {}).get("status", "unknown")})
        except Exception as exc:
            logger.warning("[STOCK_PUSH] %s <- %s failed: %s", name, source, exc)
            results.append({"store_name": name, "status": f"failed: {exc}"})
    if any(r["status"] == "completed" for r in results):
        try:
            results.append({"store_name": source, "status": "mail " + mail_stock_list(source, tenant_id)})
        except Exception as exc:
            logger.warning("[STOCK_PUSH] stock list mail failed: %s", exc)
            results.append({"store_name": source, "status": f"mail failed: {exc}"})
    return results


def tick(now=None):
    now = now or datetime.datetime.now()
    if not _int_env("LEGACY_STOCK_PUSH_FROM", 6) <= now.hour < _int_env("LEGACY_STOCK_PUSH_UNTIL", 22):
        return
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
    minutes = max(10, _int_env("LEGACY_STOCK_PUSH_MINUTES", 60))
    while True:
        try:
            tick()
        except Exception:
            logger.exception("[STOCK_PUSH] pass failed")
        time.sleep(minutes * 60)


def start_background_loop():
    global _started
    if os.getenv("LEGACY_STOCK_PUSH_DISABLED", "").strip().lower() in ("1", "true", "yes"):
        return False
    with _start_lock:
        if _started:
            return False
        _started = True
    threading.Thread(target=_loop, name="legacy-stock-push", daemon=True).start()
    print("[STOCK_PUSH] periodic warehouse stock push started")
    return True
