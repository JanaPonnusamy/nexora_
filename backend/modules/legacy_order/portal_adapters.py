"""Supplier web-portal readers for the nightly stock harvest (portal_stock_engine).

Owner 2026-12-14/18: read each supplier's ordering site and keep its stock list
in the tenant's dbo.SupplierStock. Every reader here is plain HTTP (stdlib
urllib + a cookie jar) so the frozen HO exe needs no browser. Read only: no
cart, no order -- the same pages a customer sees after logging in.

A reader returns PortalRead(rows, qty_shown). Each row is a dict:
    code, name, packing, stock, ptr, mrp, scheme, free  (+ firm, see below)
`stock` is a quantity when qty_shown, else 1 = available / 0 = not.
`firm` is set by portals that serve more than one supplier (Omkar's company
column); the engine maps it to a supplier code via dbo.SupplierPortalFirm.

Portal families, recognised by the saved portal URL:
  pms        <host>/admin/index.php  ("Pharma Management System": S P Pharma,
             Muthu Meena, UPD) -- order.php embeds the whole price list.
  saradha    srisaradha.in -- one list call ("NAME _ In Stock _ PACK") + a
             product lookup (json-data.php) for qty/rate/offer. Serves three
             group firms; the engine splits them (it needs the tenant's data).
  easysol    .../EsLiveOrder/ (Shree Amman) -- GetItems web method, 100 rows
             per search, Avl/NA only -> prefix sweep.
  varthagam  *.varthagamsoft.co.in (Omkar + Incamed) -- form login, then the
             GetAutoCompleteData web method, 200 rows per search -> prefix sweep.
  shalimar   shalimaragencies-erode.in -- names only from SearchProducts;
             availability comes from picking each product (async postback), so
             only `targets` (products the tenant buys there) are read.
  retailorders  *.retailorders.in -- encrypted requests: NOT read here (the
             Stock Client's harvest reads it in a browser).
"""
from __future__ import annotations

import http.cookiejar
import json
import logging
import re
import string
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
CHARS = string.ascii_uppercase + string.digits
TIMEOUT = 60


class PortalError(Exception):
    """The portal could not be read (login refused, site down, unexpected page)."""


@dataclass
class PortalRead:
    rows: list
    qty_shown: bool = True
    note: str = ""
    extra: dict = field(default_factory=dict)


class Session:
    """A cookie-keeping HTTP session with polite retries."""

    def __init__(self):
        self.op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(http.cookiejar.CookieJar()))

    def get(self, url, data=None, headers=None, json_body=None, retries=3):
        if json_body is not None:
            body = json.dumps(json_body).encode()
            headers = {**(headers or {}), "Content-Type": "application/json; charset=utf-8"}
        else:
            body = urllib.parse.urlencode(data).encode() if data is not None else None
        last = None
        for attempt in range(retries):
            try:
                req = urllib.request.Request(url, data=body, headers={**UA, **(headers or {})})
                with self.op.open(req, timeout=TIMEOUT) as r:
                    return r.geturl(), r.read().decode("utf-8", "replace")
            except Exception as exc:  # network drop: wait and try again
                last = exc
                time.sleep(3 + 5 * attempt)
        raise PortalError(f"{url.split('?')[0]}: {last}")


def _num(s):
    try:
        v = float(str(s).replace(",", "").strip())
    except (TypeError, ValueError):
        return None
    return v if v == v and abs(v) < 1e8 else None


def _offer(text):
    m = re.search(r"(\d+)\s*\+\s*(\d+)", text or "") or re.search(r"Buy\s*(\d+)\s*Get\s*(\d+)", text or "", re.I)
    return (m.group(1), int(m.group(2))) if m else (None, 0)


def _hidden(html):
    return dict(re.findall(r'<input type="hidden" name="([^"]+)" id="[^"]*" value="([^"]*)"', html))


def family(url):
    u = (url or "").lower()
    if "retailorders.in" in u:
        return "retailorders"
    if "srisaradha.in" in u:
        return "saradha"
    if "esliveorder" in u:
        return "easysol"
    if "varthagamsoft" in u:
        return "varthagam"
    if "shalimaragencies" in u:
        return "shalimar"
    if "/admin/index.php" in u or u.rstrip("/").endswith("/admin"):
        return "pms"
    return None


def host(url):
    return urllib.parse.urlparse(url if "://" in (url or "") else f"https://{url}").netloc.lower()


def _root(url):
    p = urllib.parse.urlparse(url)
    return f"{p.scheme}://{p.netloc}/"


# ---------------------------------------------------------------- pms --------

def read_pms(url, user, password, **_):
    base = url[: url.lower().find("/admin/") + len("/admin/")] if "/admin/" in url.lower() else _root(url) + "admin/"
    s = Session()
    s.get(base + "index.php")
    landed, _ = s.get(base + "dologin.php", {"userid": user, "password": password, "login": "", "remember": "on"})
    if "dashboard" not in landed:
        raise PortalError("login refused")
    _, html = s.get(base + "order.php")
    rows, seen = [], set()
    for raw in re.findall(r'"([^"]*~[^"]*~[^"]*~[^"]*)"', html):
        f = [x.strip() for x in raw.split("~")]
        if len(f) < 7 or not f[0]:
            continue
        code = f[6] or f[0]
        if code in seen:
            continue
        seen.add(code)
        sch, free = _offer(f[4])
        rows.append({"code": code, "name": f[0], "packing": f[1], "stock": _num(f[3]) or 0, "ptr": _num(f[5]),
                     "mrp": _num(f[7]) if len(f) > 7 else None, "scheme": sch, "free": free})
    if not rows:
        raise PortalError("price list not found on order.php")
    return PortalRead(rows, True)


# ---------------------------------------------------------------- saradha ----

class SaradhaPortal:
    """srisaradha.in: list() gives every line (no code, no qty); detail() looks
    one name+pack up. The portal lists one line per group firm that carries a
    product, so the same name can appear twice (one firm in stock, one not)."""

    BASE = "https://www.srisaradha.in/"

    def __init__(self, user, password):
        self.s = Session()
        self.s.get(self.BASE + "index.php")
        _, page = self.s.get(self.BASE + "index.php", {"usr_email": user, "pwd": password, "submit": "Login"})
        if "logout" not in page.lower():
            raise PortalError("login refused")

    def list(self):
        _, txt = self.s.get(self.BASE + f"autoCompleteMain.php?q=%25&limit=100000&timestamp={int(time.time() * 1000)}")
        out = []
        for line in txt.splitlines():
            if " _ " not in line:
                continue
            name, st, pack = (x.strip() for x in (line.split(" _ ") + ["", ""])[:3])
            out.append({"name": name, "packing": pack, "in_stock": "in stock" in st.lower()})
        if not out:
            raise PortalError("product list empty")
        return out

    def detail(self, name, pack):
        _, j = self.s.get(self.BASE + "json-data.php", {"pname": f"{name} _ In Stock _ {pack}"}, retries=5)
        try:
            d = json.loads(j)
        except ValueError:
            return None
        sch, free = _offer(d.get("offers"))
        return {"qty": _num(d.get("available")) or 0, "ptr": _num(d.get("price")), "scheme": sch, "free": free}

    def details(self, keys, threads=2):
        with ThreadPoolExecutor(threads) as ex:
            return dict(zip(keys, ex.map(lambda k: self.detail(*k), keys)))


# ---------------------------------------------------------------- sweeps -----

def _sweep(search, cap, start, min_new=20, max_len=5, label=""):
    """Prefix sweep for portals whose search matches ANYWHERE in the name and
    stops at `cap` rows: a blind split never ends, so a capped prefix is split
    only while it still turns up >= min_new unseen products."""
    found, queue, calls = {}, list(start), 0
    while queue:
        q = queue.pop(0)
        rows = search(q)
        calls += 1
        new = 0
        for r in rows:
            new += r["code"] not in found
            found[r["code"]] = r
        if len(rows) >= cap and new >= min_new and len(q) < max_len:
            queue.extend(q + ch for ch in CHARS + " ")
        if calls % 500 == 0:
            logger.info("[PORTAL_HARVEST] %s %d searches, %d products, %d queued", label, calls, len(found), len(queue))
    return list(found.values()), calls


def read_easysol(url, user, password, **_):
    base = url[: url.lower().find("/esliveorder/") + len("/esliveorder/")]
    s = Session()
    _, html = s.get(base + "Default.aspx")
    form = _hidden(html)
    form.update({"txtuser": user, "txtpass": password, "btn_login": "Login"})
    landed, html = s.get(base + "Default.aspx", form)
    if "ItemOrderTab" not in landed:
        form = _hidden(html)
        form["btnYes"] = "Continue"   # "already logged in elsewhere" prompt
        landed, html = s.get(base + "Default.aspx", form)
    if "ItemOrderTab" not in landed:
        raise PortalError("login refused")

    def search(q):
        _, body = s.get(base + "ItemOrderTab.aspx/GetItems", json_body={"prefixText": q, "count": 100, "contextKey": "Item"})
        out = []
        for line in json.loads(body).get("d") or []:
            f = line.split("|")
            if len(f) < 4:
                continue
            sch, free = _offer(f[4] if len(f) > 4 else "")
            out.append({"code": f[0], "name": re.sub(r"\s+", " ", f[1]).strip(), "packing": f[2],
                        "stock": 1 if f[3] == "Avl" else 0, "ptr": None, "mrp": None, "scheme": sch, "free": free})
        return out

    rows, calls = _sweep(search, 100, [a + b for a in CHARS for b in CHARS], label="easysol")
    return PortalRead(rows, False, f"{calls} searches")


def read_varthagam(url, user, password, **_):
    s = Session()
    landed, html = s.get(_root(url) + "login.aspx")
    base = landed.rsplit("/", 1)[0] + "/"   # cookieless session lives in the path: /(S(...))/
    form = _hidden(html)
    form.update({"txtusername": user, "txtpassword": password, "__EVENTTARGET": "btnSubmit", "__EVENTARGUMENT": ""})
    landed, _ = s.get(landed, form)
    if "mainpage.aspx" not in landed.lower():
        raise PortalError("login refused")

    def search(q):
        _, body = s.get(base + "AutoCompleteService.asmx/GetAutoCompleteData", json_body={
            "username": q, "userType": "C", "customerCode": user, "companyid": "0", "mfrcodes": "",
            "showstockonly": "0", "repcode": user, "catecodes": ""})
        out = []
        for line in json.loads(body).get("d") or []:
            f = line.split("φ")
            if len(f) < 13:
                continue
            sch, free = _offer(f[8])
            # f: 0 id, 2 name, 4 rate, 5 MRP, 6 stock qty, 8 offer, 12 company (OMKAR / INCAMED-1 ...)
            out.append({"code": f[0], "name": f[2].strip(), "packing": "", "stock": _num(f[6]) or 0, "ptr": _num(f[4]),
                        "mrp": _num(f[5]), "scheme": sch, "free": free, "firm": (f[12] or "").strip()})
        return out

    rows, calls = _sweep(search, 200, list(CHARS), min_new=1, max_len=6, label="varthagam")
    return PortalRead(rows, True, f"{calls} searches")


# ---------------------------------------------------------------- shalimar ---

def read_shalimar(url, user, password, targets=None, **_):
    """targets: product names the tenant buys from this supplier. Each is
    searched, the closest portal name is picked (exact normalized name, else the
    same first word + all strength numbers) and its availability read."""
    from modules.product_mapping.normalization import normalize_product_name

    base = _root(url)
    s = Session()
    _, html = s.get(base + "default.aspx")
    form = _hidden(html)
    form.update({"txt_login": user, "txt_password": password, "btn_login.x": "12", "btn_login.y": "8"})
    landed, html = s.get(base + "default.aspx", form)
    if "retailer.aspx" not in landed.lower():
        raise PortalError("login refused")
    form = _hidden(html)
    form.update({"__EVENTTARGET": "ctl00$ContentPlaceHolder1$lnkpurchaseorder", "__EVENTARGUMENT": ""})
    landed, page = s.get(landed, form)
    if "purchaseorder.aspx" not in landed.lower():
        raise PortalError("order page did not open")
    state = _hidden(page)

    found = {}

    def search(q):
        if q not in found:   # many products share a first word
            _, body = s.get(base + "purchaseorder.aspx/SearchProducts", json_body={"prefixText": q, "count": 500})
            found[q] = json.loads(body).get("d") or []
        return found[q]

    def pick(name):
        nonlocal state
        f = dict(state)
        f.update({"ScriptManager1": "UpdatePanel1|myTextBox", "__EVENTTARGET": "myTextBox", "__EVENTARGUMENT": "",
                  "__ASYNCPOST": "true", "myTextBox": name, "txtOrder": ""})
        _, delta = s.get(base + "purchaseorder.aspx", f, headers={"X-MicrosoftAjax": "Delta=true"})
        # partial-postback reply: "len|hiddenField|__VIEWSTATE|value|" -- keep the new state
        for k, v in re.findall(r"\|hiddenField\|([^|]+)\|([^|]*)\|", delta):
            state[k] = v
        span = dict(re.findall(r'<span id="(\w+)"[^>]*>([^<]*)</span>', delta))
        return span

    nums = lambda t: set(re.findall(r"\d+(?:\.\d+)?", t))
    rows, seen = [], set()
    for target in targets or []:
        words = target.split()
        if not words:
            continue
        key = normalize_product_name(target)
        cands = search(words[0][:20])
        best = next((c for c in cands if normalize_product_name(c) == key), None)
        if best is None:
            want = nums(target)
            best = next((c for c in cands if c.split() and c.split()[0].rstrip(".") == words[0].rstrip(".") and want <= nums(c)), None)
        if best is None or best in seen:
            continue
        seen.add(best)
        sp = pick(best)
        stock_text = sp.get("txtStock", "")
        if not stock_text:
            continue
        sch, free = _offer(sp.get("txtOffer"))
        mrp = re.match(r"\d+\.\d{2}(?!\d)", (sp.get("txtMRP") or "").strip())
        clean = " ".join(best.split())
        rows.append({"code": clean[:50], "name": clean, "packing": sp.get("lblBoxPack", ""),
                     "stock": 0 if re.search(r"not", stock_text, re.I) else 1, "ptr": _num(sp.get("txtPrice")),
                     "mrp": float(mrp.group()) if mrp else None, "scheme": sch, "free": free})
        time.sleep(0.15)   # the site timed out once under fast picking
    if targets and not rows:
        raise PortalError("none of the products could be read")
    return PortalRead(rows, False, f"{len(rows)} of {len(targets or [])} products bought here")


READERS = {"pms": read_pms, "easysol": read_easysol, "varthagam": read_varthagam, "shalimar": read_shalimar}
