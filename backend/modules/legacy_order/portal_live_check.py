"""Live "Check in portal": one product, every saved supplier portal, right now.

Owner 2026-12-23: "inside possible area add check in portal -- it connects to
the supplier portal and shows the stock and availability". The night harvest
(portal_stock_engine) keeps whole lists; this answers for ONE product on the
spot, from MediQ's Procurement product panel and the Not-Supplied Watch.

For the store's tenant, every portal saved on dbo.OrderSuppliers (one per host)
is asked in parallel with the same plain-HTTP clients the harvest uses
(portal_adapters). Each client stays logged in for SESSION_MINUTES so the next
check is a single search. The portal's hits are compared with our product by
portal_match (same brand, strength, form and variant words: "exact" / "close";
the same brand otherwise is shown as "other" only when nothing matches);
Saradha's best lines get their quantity/rate/offer
lookup, Shalimar's best names are picked for availability, and multi-firm
portals label each hit with its own supplier (dbo.SupplierPortalFirm).

All database work runs on the request thread (the tenant lives in a context
variable that pool threads do not see); the pool threads only talk HTTP.
RetailOrders portals encrypt their data and are answered "open in the browser".
"""
from __future__ import annotations

import collections
import concurrent.futures as cf
import logging
import re
import threading
import time

from modules.legacy_order import database, portal_adapters as pa, portal_match, portal_stock_engine as engine, supplier_portal

logger = logging.getLogger(__name__)

SESSION_MINUTES = 15
PORTAL_SECONDS = 45          # one slow portal never holds the whole answer longer
EXACT_SCORE, CLOSE_SCORE = 95, 80   # portal_match score: 95+ exact, 80-94 close, below = another variant
SHOW_PER_PORTAL, OTHERS_PER_PORTAL = 4, 3

_clients = {}                # (database, host) -> {"client", "at", "lock"}
_clients_lock = threading.Lock()


def search_term(name):
    """First word of the product name, or the first two when it is short (AB FLO)."""
    words = [w for w in re.split(r"\s+", (name or "").strip().upper()) if w]
    if not words:
        return ""
    t = words[0].strip(".,()")
    if len(t) < 3 and len(words) > 1:
        t = f"{t} {words[1].strip('.,()')}"
    return t


def _product(code):
    with database.get_central_connection() as conn:
        row = conn.cursor().execute(
            "SELECT TOP 1 LTRIM(RTRIM(ProductName)), MRP FROM dbo.Products WHERE ProductCode = ?", code).fetchone()
    return (row[0], float(row[1]) if row and row[1] is not None else None) if row else (None, None)


def _supplier_names():
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            "SELECT COALESCE(NULLIF(LTRIM(RTRIM(UnifiedSupplierCODE)), ''), RTRIM(suppliercode)), MAX(LTRIM(RTRIM(SupplierNAME))) "
            "FROM dbo.OrderSuppliers GROUP BY COALESCE(NULLIF(LTRIM(RTRIM(UnifiedSupplierCODE)), ''), RTRIM(suppliercode))").fetchall()
    return {c: n for c, n in rows}


def _saradha_owners(term, rules):
    """Name -> [supplier code] for the Saradha group firms (product-code prefix
    rules), from each firm's own product list, for names starting with term."""
    from modules.product_mapping.normalization import normalize_product_name as norm

    codes = sorted(set(rules.values()))
    if not codes or not term:
        return {}
    marks = ",".join("?" * len(codes))
    with database.get_central_connection() as conn:
        rows = conn.cursor().execute(
            f"SELECT RTRIM(SupplierCode), LTRIM(RTRIM(SupplierProductCode)), SupplierProductName FROM dbo.SupplierProductMatch "
            f"WHERE RTRIM(SupplierCode) IN ({marks}) AND SupplierProductName LIKE ?", *codes, term.split()[0] + "%").fetchall()
    out = collections.defaultdict(set)
    for sup, spc, name in rows:
        if rules.get((spc or "")[:1]) == sup:
            out[norm(name or "")].add(sup)
    return out


def _client(db, p):
    """A logged-in client for this portal, reused for SESSION_MINUTES."""
    key = (db, p["host"])
    with _clients_lock:
        entry = _clients.get(key)
        if entry and time.time() - entry["at"] > SESSION_MINUTES * 60:
            entry = None
        if not entry:
            entry = {"client": None, "at": time.time(), "lock": threading.Lock()}
            _clients[key] = entry
    return entry


def _ask(entry, p, login, term, fresh=False):
    """Runs in a pool thread: HTTP only. -> (rows, qty_shown)"""
    with entry["lock"]:
        if fresh or entry["client"] is None:
            entry["client"] = pa.CLIENTS[p["family"]](login["url"], login["username"], login["password"],
                                                      pa.Session(timeout=20, retries=2))
            entry["at"] = time.time()
        client = entry["client"]
        return client.search(term), client.qty_shown


def _rank(name, rows):
    """Portal rows for our product -> [(score, kind, row)], best first.
    kind "match": the same product (portal_match: brand, strength, form and
    variant words agree; 95+ exact, 80-94 close). kind "other": the same brand
    but another strength / variant -- shown only when nothing matches, so the
    buyer still sees what the supplier has of that brand."""
    matches, others = [], []
    for r in rows:
        theirs = r["name"] + (f" {r['packing']}" if r.get("packing") else "")
        s = portal_match.same_product(name, theirs)
        if s is not None and s >= CLOSE_SCORE:
            matches.append((s, "match", r))
        elif portal_match.same_brand(name, r["name"]):
            others.append((0.0, "other", r))
    matches.sort(key=lambda x: x[0], reverse=True)
    if matches:
        return matches[:SHOW_PER_PORTAL]
    return others[:OTHERS_PER_PORTAL]


def _finish(entry, p, ranked):
    """Runs in a pool thread: the extra lookups the best hits need."""
    client = entry["client"]
    with entry["lock"]:
        if p["family"] == "saradha":
            for _, _, r in ranked:
                if r.get("in_stock"):
                    d = client.detail(r["name"], r["packing"]) or {}
                    r.update(stock=d.get("qty") or 0, ptr=d.get("ptr"), scheme=d.get("scheme"), free=d.get("free") or 0,
                             offer_text=d.get("offer_text"))
                else:
                    r["stock"] = 0
        elif p["family"] == "shalimar":
            for _, _, r in ranked[:3]:
                got = client.pick(r.get("raw") or r["name"])   # the portal wants its own spacing
                if got:
                    r.update(got)
    return ranked


def check(store_name, name=None, product_code=None, supplier=None):
    """{product, term, portals: [...]} -- one entry per saved portal of the tenant."""
    mrp = None
    if product_code and not name:
        name, mrp = _product(product_code)
    elif product_code:
        _, mrp = _product(product_code)
    name = (name or "").strip()
    if not name:
        raise ValueError("Pick a product first.")
    term = search_term(name)
    db = database.active_database_name()
    engine.ensure_schema()
    names = _supplier_names()

    jobs, out = [], []
    for p in engine.portals():
        rules = engine.firm_rules(p["host"])
        sup_codes = {p["code"], *rules.values()}
        if supplier and supplier not in sup_codes:
            continue
        item = {"host": p["host"], "family": p["family"], "supplier_code": p["code"],
                "supplier_name": names.get(p["code"]) or p["name"], "status": "ok", "message": "", "seconds": None,
                "qty_shown": None, "matches": [], "url": p["url"]}
        out.append(item)
        if p["family"] in (None, "retailorders"):
            item.update(status="browser", message="This portal encrypts its data - open it from the Website panel.")
            continue
        login = None
        for st, code in p["logins"]:
            login = supplier_portal.get_login(st, code)
            if login and login.get("password"):
                break
            login = None
        if not login:
            item.update(status="no_login", message="No portal login with a password is saved for this supplier.")
            continue
        jobs.append((item, p, login, rules, _client(db, p)))

    owners_by_host = {}
    for item, p, login, rules, entry in jobs:
        if p["family"] == "saradha":
            pref = {k.split(":", 1)[1]: v for k, v in rules.items() if k.startswith("codeprefix:")}
            owners_by_host[p["host"]] = _saradha_owners(term, pref)

    def run(job):
        item, p, login, rules, entry = job
        t0 = time.time()
        try:
            try:
                rows, qty_shown = _ask(entry, p, login, term)
            except pa.PortalError:
                rows, qty_shown = _ask(entry, p, login, term, fresh=True)   # session expired: log in again
            ranked = _finish(entry, p, _rank(name, rows))
            return item, p, rules, ranked, qty_shown, None, time.time() - t0
        except Exception as exc:
            with _clients_lock:
                _clients.pop((db, p["host"]), None)
            return item, p, rules, [], None, exc, time.time() - t0

    with cf.ThreadPoolExecutor(max_workers=min(6, len(jobs) or 1)) as pool:
        futures = {pool.submit(run, j): j for j in jobs}
        done, pending = cf.wait(futures, timeout=PORTAL_SECONDS)
        for fut in pending:
            item = futures[fut][0]
            item.update(status="timeout", message=f"No answer within {PORTAL_SECONDS} s.")
        for fut in done:
            item, p, rules, ranked, qty_shown, exc, secs = fut.result()
            item["seconds"] = round(secs, 1)
            if exc is not None:
                item.update(status="failed", message=str(exc)[:300])
                continue
            item["qty_shown"] = qty_shown
            company = {k.split(":", 1)[1].upper(): v for k, v in rules.items() if k.startswith("company:")}
            owners = owners_by_host.get(p["host"], {})
            from modules.product_mapping.normalization import normalize_product_name as norm
            seen = set()
            for score, kind, r in ranked:
                if p["family"] == "varthagam" and company:
                    codes = [company.get((r.get("firm") or "").upper(), p["code"])]
                elif p["family"] == "saradha" and owners:
                    codes = sorted(owners.get(norm(r["name"]), []))
                else:
                    codes = [p["code"]]
                labels = [names.get(c) or c for c in codes] or ["Saradha group (firm not known)"]
                codes = codes or [p["code"]]
                stock = r.get("stock")
                key = (r["name"], r.get("packing") or "", stock, tuple(labels))
                if key in seen:
                    continue    # Saradha lists one line per firm: two in-stock lines read back the same
                seen.add(key)
                item["matches"].append({
                    "name": r["name"], "packing": r.get("packing") or "", "stock": stock,
                    "available": None if stock is None else stock > 0,
                    "rate": r.get("ptr"), "mrp": r.get("mrp"),
                    "offer": r.get("offer_text") or (f"{r['scheme']}+{r.get('free') or 0}" if r.get("scheme") else ""),
                    "expiry": r.get("expiry") or "",
                    "score": round(score), "match": ("exact" if score >= EXACT_SCORE else "close") if kind == "match" else "other",
                    "supplier_codes": codes, "supplier_names": labels,
                    # what portal_order needs to put this exact portal row in the cart
                    "ref": {"code": r.get("code"), "name": r["name"], "raw": r.get("raw") or r["name"],
                            "packing": r.get("packing") or "", "ptr": r.get("ptr"), "mrp": r.get("mrp"), "stock": stock,
                            "extra": {"offer": f"{r['scheme']}+{r.get('free') or 0}" if r.get("scheme") else "",
                                      "firm": r.get("firm") or "", "line": r.get("line") or ""}},
                })
            if not item["matches"]:
                item["message"] = f"Not found on this portal (searched '{term}')."
    order = {"ok": 0, "browser": 2, "no_login": 3, "timeout": 1, "failed": 1}
    out.sort(key=lambda i: (order.get(i["status"], 4), not any(m["available"] for m in i["matches"]), i["supplier_name"] or ""))
    return {"product": name, "product_code": product_code, "mrp": mrp, "term": term, "checked_at": time.strftime("%Y-%m-%d %H:%M:%S"),
            "portals": out}
