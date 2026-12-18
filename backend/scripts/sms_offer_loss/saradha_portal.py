"""SaradhaPortal (srisaradha.in reader), copied from feat/supplier-portal-harvest
backend/modules/legacy_order/portal_adapters.py with the small helpers it needs.
Plain HTTP, read only: list page + product lookup, no cart, no order."""
from __future__ import annotations

import http.cookiejar
import json
import re
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36"}
TIMEOUT = 60


class PortalError(Exception):
    """The portal could not be read (login refused, site down, unexpected page)."""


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
