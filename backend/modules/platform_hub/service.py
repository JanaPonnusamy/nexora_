"""Platform Hub: the platform HO's (.80) view of every HO and tenant.

* Registry CRUD (HO nodes, tenant links with DB settings) -- repository.py.
* URL selection: each HO has a LAN and a public URL; the first one that
  answers /health is used and cached briefly (same LAN-first rule MediQ and
  the store agent use).
* Remote calls to a peer HO carry a federation assertion (super-admin
  identity, see modules.ho_federation.assertion) as the bearer token.
* directory(): every tenant + store across every HO, each tagged with the
  HO that owns it -- what MediQ's tenant/store switcher shows a super admin.
* federated_login(): MediQ always signs in at the platform HO; a user who
  isn't local here is authenticated by their own HO and pinned to it.
"""
from __future__ import annotations

import logging
import os
import threading
import time

import pyodbc
import requests

from modules.ho_federation import assertion
from modules.platform_hub import repository

_log = logging.getLogger("nexora.platform_hub")

_TIMEOUT = float(os.getenv("NEXORA_HO_FEDERATION_TIMEOUT", "12"))
_PROBE_TIMEOUT = 3.0
_URL_CACHE_TTL = 60.0
_url_cache: dict[str, tuple[float, str]] = {}
_url_lock = threading.Lock()


def platform_mode() -> bool:
    return os.getenv("NEXORA_PLATFORM_MODE", "").strip().lower() in {"1", "true", "yes", "on"}


# ---- URL selection -------------------------------------------------------------

def _candidates(node: dict) -> list[str]:
    urls = []
    for url in (node.get("lan_url"), node.get("public_url")):
        url = str(url or "").strip().rstrip("/")
        if url and url not in urls:
            urls.append(url)
    return urls


def _probe(url: str) -> bool:
    try:
        return requests.get(f"{url}/health", timeout=_PROBE_TIMEOUT).ok
    except requests.RequestException:
        return False


def base_url(node: dict, *, refresh: bool = False) -> str:
    """The URL to use for this HO now: cached winner, else the first
    candidate that answers /health, else the LAN URL (so the caller surfaces
    the real network error)."""
    candidates = _candidates(node)
    if not candidates:
        raise ValueError(f"HO '{node.get('label')}' has no URL configured")
    if len(candidates) == 1:
        return candidates[0]
    key = node["ho_id"]
    with _url_lock:
        hit = _url_cache.get(key)
    if hit and not refresh and time.monotonic() - hit[0] < _URL_CACHE_TTL and hit[1] in candidates:
        return hit[1]
    chosen = next((u for u in candidates if _probe(u)), candidates[0])
    with _url_lock:
        _url_cache[key] = (time.monotonic(), chosen)
    return chosen


def forget_url(ho_id: str):
    with _url_lock:
        _url_cache.pop(ho_id, None)


# ---- calls to a peer HO ------------------------------------------------------------

def peer_headers(username: str = "platform-hub") -> dict:
    headers = {"Authorization": f"Bearer {assertion.create_assertion(username)}"}
    secret = os.getenv("NEXORA_HO_PEER_SECRET", "").strip()
    if secret:
        headers["X-Ho-Peer-Secret"] = secret
    return headers


def peer_get(node: dict, path: str, params: dict | None = None, *, username: str = "platform-hub"):
    url = base_url(node)
    try:
        resp = requests.get(f"{url}{path}", params=params, headers=peer_headers(username), timeout=_TIMEOUT)
    except requests.RequestException:
        forget_url(node["ho_id"])
        raise
    resp.raise_for_status()
    return resp.json()


def peer_call(node: dict, method: str, path: str, *, json: dict | None = None, params: dict | None = None,
              username: str = "platform-hub"):
    """Write-capable twin of peer_get. Returns (status_code, body); a network
    failure raises. Callers turn 4xx bodies into operator-facing messages."""
    url = base_url(node)
    try:
        resp = requests.request(method, f"{url}{path}", json=json, params=params,
                                headers=peer_headers(username), timeout=_TIMEOUT)
    except requests.RequestException:
        forget_url(node["ho_id"])
        raise
    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text[:300]}
    return resp.status_code, body


def _local_tenants() -> list[dict]:
    from services.tenant_service import TenantService

    return [
        {"tenant_id": str(r[0]).lower(), "tenant_code": r[1], "tenant_name": r[3],
         "db_name": r[4], "is_active": bool(r[5]), "legacy_db_name": r[6] if len(r) > 6 else None}
        for r in TenantService().get_all()
    ]


def _local_stores() -> list[dict]:
    from services.store_service import StoreService

    return [
        {"store_id": str(r[0]).lower(), "tenant_id": str(r[1]).lower(), "store_code": r[2],
         "store_name": r[3], "is_active": bool(r[6]),
         "is_warehouse": bool(r[7]) if len(r) > 7 else False}
        for r in StoreService().get_all()
    ]


def remote_tenants(node: dict) -> list[dict]:
    """Tenants the given HO itself holds (for 'Import from HO')."""
    if node["is_self"]:
        return _local_tenants()
    rows = peer_get(node, "/api/tenants") or []
    return [{**r, "tenant_id": str(r.get("tenant_id") or "").lower()} for r in rows]


def test_node(node: dict) -> dict:
    """Reachability of each URL, plus whether the peer accepts our assertion."""
    out = {"ho_id": node["ho_id"], "urls": [], "assertion_ok": None, "detail": None}
    if node["is_self"]:
        out["urls"] = [{"url": u, "ok": True, "note": "this HO"} for u in _candidates(node)]
        out["assertion_ok"] = True
        return out
    for url in _candidates(node):
        started = time.monotonic()
        ok = _probe(url)
        out["urls"].append({"url": url, "ok": ok, "ms": int((time.monotonic() - started) * 1000)})
    if not assertion.is_enabled():
        out["assertion_ok"] = False
        out["detail"] = "NEXORA_HO_PEER_SECRET is not set on this HO"
        return out
    try:
        forget_url(node["ho_id"])
        tenants = remote_tenants(node)
        out["assertion_ok"] = True
        out["tenant_count"] = len(tenants)
    except requests.HTTPError as ex:
        out["assertion_ok"] = False
        code = ex.response.status_code if ex.response is not None else "?"
        out["detail"] = (f"HTTP {code}: the HO rejected the platform's signed token. Check that it runs the "
                         "updated backend and has the same NEXORA_HO_PEER_SECRET.") if code in (401, 403) \
            else f"HTTP {code}"
    except Exception as ex:
        out["assertion_ok"] = False
        out["detail"] = str(ex)
    return out


# ---- tenant DB -------------------------------------------------------------------

def _driver() -> str:
    return os.getenv("DB_DRIVER") or "ODBC Driver 17 for SQL Server"


def tenant_connection_string(link: dict, password: str | None, database: str | None = None) -> str:
    parts = [f"DRIVER={{{_driver()}}};", f"SERVER={link['db_server']};",
             f"DATABASE={database or link['db_database']};", "TrustServerCertificate=yes;"]
    if str(link.get("db_auth_mode") or "SQL").upper() == "WINDOWS":
        parts.append("Trusted_Connection=yes;")
    else:
        parts.append(f"UID={link.get('db_username') or ''};")
        parts.append(f"PWD={password or ''};")
    return "".join(parts)


def tenant_connection(tenant_id: str, database: str | None = None):
    """A pyodbc connection to a tenant's own DB, from its registry settings."""
    link = repository.get_link(tenant_id)
    if not link or not link.get("db_server") or not (database or link.get("db_database")):
        raise LookupError("No database is configured for this tenant on the platform HO")
    return pyodbc.connect(tenant_connection_string(link, repository.link_db_password(tenant_id), database),
                          timeout=10)


def test_db(settings: dict, password: str | None) -> dict:
    """Try the given DB settings. Never echoes the password or full connection
    string back (driver errors can include them)."""
    if not settings.get("db_server") or not settings.get("db_database"):
        return {"ok": False, "detail": "Server and database are required"}
    started = time.monotonic()
    try:
        conn = pyodbc.connect(tenant_connection_string(settings, password), timeout=8)
        try:
            row = conn.cursor().execute(
                "SELECT @@SERVERNAME, DB_NAME(), CAST(SERVERPROPERTY('ProductVersion') AS NVARCHAR(50))"
            ).fetchone()
        finally:
            conn.close()
        return {"ok": True, "server_name": row[0], "database": row[1], "version": row[2],
                "ms": int((time.monotonic() - started) * 1000)}
    except pyodbc.Error as ex:
        message = str(ex.args[1] if len(ex.args) > 1 else ex)
        if password:
            message = message.replace(password, "***")
        return {"ok": False, "detail": message[:400]}


# ---- directory -----------------------------------------------------------------------

def directory() -> dict:
    """Every tenant and store across every active HO, tagged with its HO.

    Tenants come from the registry links; this HO's own tenants that aren't
    linked anywhere are included automatically (tagged with this HO), so a
    fresh platform box works before anything is registered. Stores are read
    live from each HO; an unreachable HO is reported in `errors` and its
    tenants are still listed (marked unreachable) so the switcher stays usable.
    """
    nodes = [n for n in repository.list_nodes() if n["is_active"]]
    self_node = next((n for n in nodes if n["is_self"]), None)
    links = [l for l in repository.list_links()]
    linked_ids = {l["tenant_id"] for l in links}
    active_ho_ids = {n["ho_id"] for n in nodes}

    tenants = []
    for l in links:
        if not l["is_active"] or l["ho_id"] not in active_ho_ids:
            continue
        tenants.append({"tenant_id": l["tenant_id"], "tenant_code": l["tenant_code"],
                        "tenant_name": l["tenant_name"], "is_active": True,
                        "ho_id": l["ho_id"], "ho_code": l["ho_code"], "ho_label": l["ho_label"],
                        "ho_is_self": l["ho_is_self"]})
    self_id = self_node["ho_id"] if self_node else None
    for t in _local_tenants():
        if t["tenant_id"] in linked_ids or not t["is_active"]:
            continue
        tenants.append({**t, "ho_id": self_id, "ho_code": self_node["ho_code"] if self_node else None,
                        "ho_label": self_node["label"] if self_node else assertion.home_label(),
                        "ho_is_self": True})

    tenant_ho = {t["tenant_id"]: t["ho_id"] for t in tenants}
    stores, errors, ho_status = [], [], []
    wanted_hos = {t["ho_id"] for t in tenants}
    # This HO's stores are read in-process. A local copy of a tenant that is
    # linked to another HO (e.g. a restored Nathan DB on .80) is skipped: that
    # tenant's stores come live from its own HO below.
    if self_id in wanted_hos:
        for s in _local_stores():
            if s["tenant_id"] in tenant_ho and tenant_ho[s["tenant_id"]] == self_id:
                stores.append({**s, "ho_id": self_id})
    for node in nodes:
        if node["is_self"] or node["ho_id"] not in wanted_hos:
            continue
        try:
            rows = peer_get(node, "/api/stores") or []
            ho_status.append({"ho_id": node["ho_id"], "label": node["label"], "reachable": True})
            for s in rows:
                tid = str(s.get("tenant_id") or "").lower()
                if tenant_ho.get(tid) != node["ho_id"]:
                    continue  # store of a tenant not linked to this HO
                stores.append({"store_id": str(s.get("store_id") or "").lower(), "tenant_id": tid,
                               "store_code": s.get("store_code"), "store_name": s.get("store_name"),
                               "is_active": s.get("is_active", True) is not False,
                               "is_warehouse": bool(s.get("is_warehouse")), "ho_id": node["ho_id"]})
        except Exception as ex:
            ho_status.append({"ho_id": node["ho_id"], "label": node["label"], "reachable": False})
            errors.append({"ho_id": node["ho_id"], "ho": node["label"], "error": str(ex)[:300]})
    unreachable = {e["ho_id"] for e in errors}
    # A tenant linked to another HO may also have a local copy here (e.g. a
    # restored Nathan DB on the platform HO). Flag it so the switcher can offer
    # "same tenant on this HO" without a second directory row.
    local_ids = {t["tenant_id"] for t in _local_tenants() if t["is_active"]}
    self_label = self_node["label"] if self_node else assertion.home_label()
    for t in tenants:
        t["ho_reachable"] = t["ho_id"] not in unreachable
        t["local_copy"] = bool(not t.get("ho_is_self") and str(t["tenant_id"]).lower() in local_ids)
        t["self_ho_label"] = self_label
    tenants.sort(key=lambda t: (str(t.get("ho_label") or ""), str(t.get("tenant_name") or "")))
    return {"hos": [{"ho_id": n["ho_id"], "ho_code": n["ho_code"], "label": n["label"],
                     "is_self": n["is_self"]} for n in nodes],
            "tenants": tenants, "stores": stores, "errors": errors, "ho_status": ho_status}


# ---- login ---------------------------------------------------------------------------

def peer_login(node: dict, username: str, password: str) -> tuple[int, dict | None]:
    """POST the user's own credentials to their HO's normal /api/auth/login.
    Returns (status_code, body) -- body None on a network failure."""
    try:
        url = base_url(node)
        resp = requests.post(f"{url}/api/auth/login", json={"username": username, "password": password},
                             timeout=_TIMEOUT)
    except Exception as ex:
        _log.warning("platform login: HO %s unreachable: %s", node.get("label"), ex)
        forget_url(node["ho_id"])
        return 0, None
    try:
        body = resp.json()
    except ValueError:
        body = {"detail": resp.text[:300]}
    return resp.status_code, body


def login_order(ho_hint: str | None) -> list[dict]:
    """Remote HOs to try, hinted HO first."""
    nodes = [n for n in repository.list_nodes(use_cache=True) if n["is_active"] and not n["is_self"]]
    hint = str(ho_hint or "").strip().lower()
    if hint:
        nodes.sort(key=lambda n: 0 if hint in (n["ho_id"], str(n["ho_code"] or "").lower()) else 1)
    return nodes
