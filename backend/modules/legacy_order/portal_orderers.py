"""Place an order on a supplier's web portal (owner 2026-12-23).

Owner ruling: from Procurement Qty Check the PM adds products to a supplier's
portal cart; at the supplier's line count (default 10) or before its cutoff
time the order is submitted on the portal by itself (portal_order.py). This
REVERSES the 2026-11-04 rule "add to cart, never place the order" -- by the
owner's explicit decision.

  !! UNVERIFIED !!  Built 2026-12-23 from each portal's own page and script
  (read only, nothing was ever sent). The owner chose "build now, test later
  with real data". Every orderer supports dry_run=True: it logs in, prepares
  the exact requests and returns them WITHOUT sending a cart line or an order.
  portal_order.py sends for real only when PORTAL_ORDER_SUBMIT=1.

place_order(family, url, user, password, lines, dry_run) -> dict:
  sent        True once the portal accepted the order request
  order_no    the portal's order number when the reply shows one
  message     short text for the PM
  steps       what was (or would be) sent, for the order log
lines: [{code, name, raw, packing, qty, ptr, mrp, stock, extra}] -- the portal
row the live check returned (portal_live_check order_ref) plus the qty.
"""
from __future__ import annotations

import json
import logging
import random
import re
import urllib.parse
import urllib.request

from modules.legacy_order import portal_adapters as pa

logger = logging.getLogger(__name__)


class OrderError(Exception):
    """The portal refused a step (login, add line, submit)."""


def _text(html, limit=300):
    t = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", re.sub(r"(?s)<(script|style).*?</\1>", "", html or "")))
    return t.strip()[:limit]


def _order_no(text):
    m = re.search(r"order\s*(?:no|number|id)?\s*[:.#-]?\s*(\d{3,})", text or "", re.I)
    return m.group(1) if m else None


def _async(s, url, state, script_manager, panel, target, extra, argument=""):
    """ASP.NET partial postback; returns (delta text, new hidden state)."""
    form = dict(state)
    form.update(extra)
    form.update({script_manager: f"{panel}|{target}", "__EVENTTARGET": target, "__EVENTARGUMENT": argument,
                 "__ASYNCPOST": "true"})
    _, delta = s.get(url, form, headers={"X-MicrosoftAjax": "Delta=true"})
    if delta.startswith("1|#||4|") or "|error|" in delta[:200]:
        raise OrderError(f"{target}: {delta[:200]}")
    new = dict(state)
    for k, v in re.findall(r"\|hiddenField\|([^|]+)\|([^|]*)\|", delta):
        new[k] = v
    return delta, new


# ---------------------------------------------------------------- pms --------

def _pms(url, user, password, lines, dry_run):
    """Pharma Management System: the order table is form 1 of order.php
    (updateitemx.php) -- rows productId[i]/sl/pcode/product/packg/mrp/qty/free/
    rate/value plus the customer fields, sent with "Send Order"."""
    c = pa.PmsClient(url, user, password)
    _, html = c.s.get(c.base + "order.php")
    hidden = dict(re.findall(r'name="(ccode|customername|supno|lock_offer)"\s+id="[^"]*"\s+value="([^"]*)"', html))
    company = re.search(r'<select name="companyname"[^>]*>\s*(?:<!--.*?-->\s*)?<option value="([^"]*)"', html, re.S)
    form = {"companyname": company.group(1) if company else "", **hidden, "remarks": "", "newproduct": ""}
    total_qty = total_value = 0.0
    for i, ln in enumerate(lines):
        qty = int(ln["qty"])
        rate = float(ln.get("ptr") or 0)
        sch, free = pa._offer(ln.get("extra", {}).get("offer") or "")
        free_qty = (qty // int(sch)) * int(free) if sch and int(sch) else 0
        form.update({f"productId[{i}]": ln["code"], f"sl{i}": i + 1, f"pcode{i}": ln["code"], f"product{i}": ln["name"],
                     f"packg{i}": ln.get("packing") or "", f"mrp{i}": ln.get("mrp") or "", f"qty{i}": qty,
                     f"free{i}": free_qty, f"rate{i}": rate, f"value{i}": round(qty * rate, 2), f"del{i}": ""})
        total_qty += qty
        total_value += qty * rate
    form.update({"order_item": len(lines), "order_qty": int(total_qty), "order_value": round(total_value, 2),
                 "sendorder": "Send Order"})
    steps = [f"POST {c.base}updateitemx.php ({len(lines)} lines, value {total_value:.2f})"]
    if dry_run:
        return {"sent": False, "order_no": None, "message": "dry run - not sent", "steps": steps, "form": form}
    _, reply = c.s.get(c.base + "updateitemx.php", form, retries=1)
    text = _text(reply)
    return {"sent": True, "order_no": _order_no(text), "message": text[:200], "steps": steps}


# ---------------------------------------------------------------- saradha ----

def _saradha(url, user, password, lines, dry_run):
    """srisaradha.in purchase-order.php: each line is registered with
    ajax-post-history.php (action product_add, the product's prd_id), then the
    whole table is posted to ajax-post-data.php and the history cleared --
    exactly what the page's own Add / Submit buttons do."""
    p = pa.SaradhaPortal(user, password)
    _, page = p.s.get(p.BASE + "purchase-order.php")
    cid = re.search(r'id="customer_id"[^>]*value="([^"]*)"', page)
    cname = re.search(r'id="customer_name"[^>]*value="([^"]*)"', page)
    if not cid:
        raise OrderError("customer id not found on the order page")
    form = [("count", str(len(lines))), ("customer_id", cid.group(1)), ("customer_name", cname.group(1) if cname else "")]
    adds, steps = [], []
    for ln in lines:
        _, raw = p.s.get(p.BASE + "json-data.php", {"pname": f"{ln['name']} _ In Stock _ {ln.get('packing') or ''}"}, retries=3)
        d = json.loads(raw) if raw.strip().startswith("{") else {}
        if not d.get("prd_id"):
            raise OrderError(f"{ln['name']}: product not found on the portal")
        avail = int(float(d.get("available") or 0))
        qty = int(ln["qty"])
        if qty > avail:
            raise OrderError(f"{ln['name']}: only {avail} in stock")
        price = float(d.get("price") or 0)
        pack = (d.get("quantity") or "").strip().replace("&#39;", "'")
        row_id = f"rem{random.randint(1, 1000)}"
        adds.append({"customer_id": cid.group(1), "prd_id": d["prd_id"], "row_id": row_id, "qty": qty, "action": "product_add"})
        form += [("product[]", ln["name"]), ("product_qty[]", ln.get("packing") or ""), ("quantity[]", pack),
                 ("price[]", f"{price:g}"), ("qnty1[]", str(qty)), ("offers[]", d.get("offers") or ""),
                 ("available[]", str(avail)), ("total_price[]", f"{price * qty:.2f}")]
    steps.append(f"POST ajax-post-history.php product_add x{len(adds)}; POST ajax-post-data.php ({len(lines)} lines)")
    if dry_run:
        return {"sent": False, "order_no": None, "message": "dry run - not sent", "steps": steps, "form": form}
    for a in adds:
        p.s.get(p.BASE + "ajax-post-history.php", a, retries=1)
    body = urllib.parse.urlencode(form).encode()
    req = urllib.request.Request(p.BASE + "ajax-post-data.php", data=body, headers=pa.UA)
    with p.s.op.open(req, timeout=60) as r:
        reply = r.read().decode("utf-8", "replace")
    p.s.get(p.BASE + "ajax-post-history.php", {"customer_id": cid.group(1), "action": "clear_history"}, retries=1)
    text = _text(reply)
    return {"sent": True, "order_no": _order_no(text), "message": text[:200], "steps": steps}


# ---------------------------------------------------------------- easysol ----

def _easysol(url, user, password, lines, dry_run):
    """Shree Amman (EasySol ItemOrderTab.aspx, UpdatePanel): pick the item
    (hfCustomerId = item code, txt_name postback), enter txt_qty (TextChanged
    postback adds it to the grid), then btn_Save "Confirm Order" and btnConfirm."""
    c = pa.EasySolClient(url, user, password)
    page_url = c.base + "ItemOrderTab.aspx"
    _, html = c.s.get(page_url)
    state = pa._hidden(html)
    sm, panel = "ctl00$ContentPlaceHolder1$ScriptManager1", "ctl00$ContentPlaceHolder1$UpdatePanel1"
    steps = [f"{len(lines)} x (txt_name pick + txt_qty) then btn_Save + btnConfirm on {page_url}"]
    if dry_run:
        return {"sent": False, "order_no": None, "message": "dry run - not sent", "steps": steps}
    for ln in lines:
        # GetItems line: code|name|pack|Avl|scheme|code2|Avl|...|expiry -- the page's list item
        # carries the item code as its value; which field is "dbname" is a guess (code2) until tested.
        f = ((ln.get("extra") or {}).get("line") or "").split("|")
        _, state = _async(c.s, page_url, state, sm, panel, "ctl00$ContentPlaceHolder1$txt_name", {
            "ctl00$ContentPlaceHolder1$txt_name": ln["name"], "ctl00$ContentPlaceHolder1$hfCustomerId": ln["code"],
            "ctl00$ContentPlaceHolder1$hfDBName": f[5] if len(f) > 5 else ""})
        _, state = _async(c.s, page_url, state, sm, panel, "txt_qty", {
            "ctl00$ContentPlaceHolder1$txt_qty": str(int(ln["qty"]))}, argument="TextChanged")
    delta, state = _async(c.s, page_url, state, sm, panel, "ctl00$ContentPlaceHolder1$btn_Save", {})
    delta2, _ = _async(c.s, page_url, state, sm, panel, "ctl00$ContentPlaceHolder1$btnConfirm", {"confirm_value": "Yes"})
    text = _text(delta2) or _text(delta)
    return {"sent": True, "order_no": _order_no(text), "message": text[:200], "steps": steps}


# ---------------------------------------------------------------- varthagam --

def _varthagam(url, user, password, lines, dry_run):
    """Omkar (VarthagamSoft OrderPage.aspx): Product + txtProductCode +
    txtQuantity with btnAdd (one postback per line) builds the order grid;
    btnPlaceOrder places it."""
    c = pa.VarthagamClient(url, user, password)
    page_url = c.base + "OrderPage.aspx"
    _, html = c.s.get(page_url)
    state = pa._hidden(html)
    cust = re.search(r'name="ctl00\$cphBody\$Customer"[^>]*value="([^"]*)"', html)
    steps = [f"{len(lines)} x btnAdd then btnPlaceOrder on {page_url}"]
    if dry_run:
        return {"sent": False, "order_no": None, "message": "dry run - not sent", "steps": steps}
    base = {"ctl00$cphBody$Customer": cust.group(1) if cust else "", "ctl00$cphBody$txtCustomerCode": c.user}
    for ln in lines:
        form = dict(state)
        form.update(base)
        form.update({"ctl00$cphBody$Product": ln["name"], "ctl00$cphBody$txtProductCode": ln["code"],
                     "ctl00$cphBody$txtQuantity": str(int(ln["qty"])), "ctl00$cphBody$btnAdd": "Add",
                     "__EVENTTARGET": "", "__EVENTARGUMENT": ""})
        _, html = c.s.get(page_url, form, retries=1)
        state = pa._hidden(html)
    form = dict(state)
    form.update(base)
    form.update({"__EVENTTARGET": "ctl00$cphBody$btnPlaceOrder", "__EVENTARGUMENT": ""})
    _, reply = c.s.get(page_url, form, retries=1)
    text = _text(reply, 600)
    return {"sent": True, "order_no": _order_no(text), "message": text[:200], "steps": steps}


# ---------------------------------------------------------------- shalimar ---

def _shalimar(url, user, password, lines, dry_run):
    """Shalimar purchaseorder.aspx: pick the product (myTextBox postback), put
    the qty in txtOrder and press btn_add "Add to Cart"; btnFinishOrder places it."""
    c = pa.ShalimarClient(url, user, password)
    page_url = c.base + "purchaseorder.aspx"
    steps = [f"{len(lines)} x (myTextBox pick + btn_add) then btnFinishOrder on {page_url}"]
    if dry_run:
        return {"sent": False, "order_no": None, "message": "dry run - not sent", "steps": steps}
    for ln in lines:
        got = c.pick(ln.get("raw") or ln["name"])
        if not got or not got.get("stock"):
            raise OrderError(f"{ln['name']}: not available on the portal now")
        _, c.state = _async(c.s, page_url, c.state, "ScriptManager1", "UpdatePanel1", "btn_add", {
            "myTextBox": ln.get("raw") or ln["name"], "txtOrder": str(int(ln["qty"])), "btn_add": "Add to Cart"})
    form = dict(c.state)
    form.update({"btnFinishOrder": "Finish Order", "__EVENTTARGET": "", "__EVENTARGUMENT": ""})
    _, reply = c.s.get(page_url, form, retries=1)
    text = _text(reply, 600)
    return {"sent": True, "order_no": _order_no(text), "message": text[:200], "steps": steps}


ORDERERS = {"pms": _pms, "saradha": _saradha, "easysol": _easysol, "varthagam": _varthagam, "shalimar": _shalimar}


def place_order(family, url, user, password, lines, dry_run=True):
    if family not in ORDERERS:
        raise OrderError("this portal cannot take orders from the HO (open it in the browser)")
    if not lines:
        raise OrderError("no lines to order")
    try:
        return ORDERERS[family](url, user, password, lines, dry_run)
    except pa.PortalError as exc:
        raise OrderError(str(exc)) from exc
