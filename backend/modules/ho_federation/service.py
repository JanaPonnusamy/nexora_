"""Cross-HO federation for super admins: "see every store under one roof"
across .32/.73/.80 (or however many HOs are registered) without merging
their databases -- each call fans out over HTTP to each peer's own existing
REST API (the same endpoints a browser pointed at that HO already calls),
tags every result with which HO it came from, and isolates per-peer failures
so one HO being down/under-maintenance never breaks the rest.

Auth to peers uses the X-Ho-Peer-Secret header (modules.ho_federation.
peer_auth), not the calling admin's own bearer token -- each HO signs its own
JWTs with its own secret, so a token from one is never valid on another (see
peer_auth.py's docstring). This node calls itself directly (no HTTP hop, no
peer secret needed) the same way ho_ops.list_nodes treats "This node".
"""
from __future__ import annotations

import os

import requests

from modules.ho_federation.peer_auth import peer_secret
from modules.ho_federation.registry import list_peers

_TIMEOUT = float(os.getenv("NEXORA_HO_FEDERATION_TIMEOUT", "12"))
_HOME_LABEL = os.getenv("NEXORA_HO_LABEL", "This HO")


def _home_label() -> str:
    """This node's name in results: its Platform Hub registry name when it is
    the platform HO (so the UI can match it to its registry card), else
    NEXORA_HO_LABEL."""
    try:
        from modules.platform_hub import repository, service

        if service.platform_mode():
            node = repository.self_node()
            if node:
                return node["label"]
    except Exception:
        pass
    return os.getenv("NEXORA_HO_LABEL", _HOME_LABEL)


def _peer_headers() -> dict:
    """Peer secret for the _local-* endpoints, plus a federation assertion as
    the bearer token -- without one, a peer's require_auth middleware rejects
    the call before the route's own peer check ever runs."""
    from modules.ho_federation import assertion

    secret = peer_secret()
    headers = {"X-Ho-Peer-Secret": secret} if secret else {}
    if assertion.is_enabled():
        headers["Authorization"] = f"Bearer {assertion.create_assertion('ho-federation')}"
    return headers


def _get_local(path: str, params: dict | None = None):
    """This node's own data, in-process -- reuses the same service layer a
    normal request on this box would hit, no HTTP round-trip to itself."""
    if path == "/api/stores":
        from services.store_service import StoreService

        rows = StoreService().get_all()
        return [
            {
                "store_id": str(r[0]), "tenant_id": str(r[1]), "store_code": r[2],
                "store_name": r[3], "is_active": bool(r[6]),
                "is_warehouse": bool(r[7]) if len(r) > 7 else False,
            }
            for r in rows
        ]
    if path == "/api/ho-ops/status":
        from modules.ho_ops.service import local_status

        return local_status()
    if path == "/api/ho-ops/sync-health":
        from modules.sync import health_monitor

        return health_monitor.current_status()
    if path == "/api/federation/_local-stock-search":
        return _local_stock_search(params or {})
    if path == "/api/device-controller/devices":
        from modules.device_controller import repository as dc_repository

        return {"devices": dc_repository.list_devices()}
    raise ValueError(f"no local handler for {path}")


def _local_stock_search(params: dict) -> list[dict]:
    """This HO's own stock_availability search, run once per tenant on this
    node (a product search is tenant-scoped data, unlike stores/health which
    are global) -- bypasses assert_tenant_access since this is reached only
    via the federation fan-out (in-process for "self", peer-secret-gated
    HTTP for a sibling HO), never by a normal user token."""
    from modules.stock_availability import repository
    from services.tenant_service import TenantService

    query = params.get("q") or ""
    only_stock = 1 if params.get("only_stock") else 0
    rows = []
    for t in TenantService().get_all():
        tenant_id = str(t[0])
        tenant_name = t[1] if len(t) > 1 else tenant_id
        for row in repository.search_products(tenant_id, query or None, only_stock):
            rows.append({**row, "tenant_id": tenant_id, "tenant_name": tenant_name})
    return rows


def _self_ho_id():
    try:
        from modules.platform_hub import repository, service

        if service.platform_mode():
            node = repository.self_node()
            return node["ho_id"] if node else None
    except Exception:
        pass
    return None


def fan_out(path: str, params: dict | None = None) -> dict:
    """GET `path` on this node (in-process) + every registered peer (HTTP,
    with the peer secret), tag each result with its HO label/url, and return
    {results: [{ho, url, ok, data|error}], ok_count, error_count}."""
    results = []
    try:
        data = _get_local(path, params)
        results.append({"ho": _home_label(), "ho_id": _self_ho_id(), "url": None, "is_self": True, "ok": True, "data": data})
    except Exception as ex:  # local failure still isolated, same as a peer's
        results.append({"ho": _home_label(), "ho_id": _self_ho_id(), "url": None, "is_self": True, "ok": False, "error": str(ex)})

    headers = _peer_headers()
    for peer in list_peers():
        url = peer["url"].rstrip("/")
        try:
            resp = requests.get(f"{url}{path}", params=params, headers=headers, timeout=_TIMEOUT)
            resp.raise_for_status()
            results.append({"ho": peer["label"], "ho_id": peer.get("ho_id"), "url": url, "is_self": False, "ok": True, "data": resp.json()})
        except Exception as ex:
            results.append({"ho": peer["label"], "ho_id": peer.get("ho_id"), "url": url, "is_self": False, "ok": False, "error": str(ex)})

    ok_count = sum(1 for r in results if r["ok"])
    return {"results": results, "ok_count": ok_count, "error_count": len(results) - ok_count}


def all_stores() -> dict:
    """Every store across every registered HO, each row tagged with its HO
    label so the same store_code on two different HOs is never confused."""
    fanned = fan_out("/api/stores")
    stores = []
    for r in fanned["results"]:
        if not r["ok"]:
            continue
        for s in (r["data"] or []):
            stores.append({**s, "ho": r["ho"], "ho_id": r.get("ho_id"), "ho_url": r["url"]})
    return {
        "stores": stores,
        "ho_count": len(fanned["results"]),
        "ho_ok_count": fanned["ok_count"],
        "errors": [{"ho": r["ho"], "ho_id": r.get("ho_id"), "error": r.get("error")} for r in fanned["results"] if not r["ok"]],
    }


def search_stock(query: str, only_stock: bool = False) -> dict:
    """Product search across every tenant on every registered HO -- "which
    HO/tenant/store has this product, and at what rate" in one call, feeding
    the Rate Analysis cross-HO comparison view."""
    fanned = fan_out("/api/federation/_local-stock-search", {"q": query, "only_stock": int(only_stock)})
    rows = []
    for r in fanned["results"]:
        if not r["ok"]:
            continue
        for row in (r["data"] or []):
            rows.append({**row, "ho": r["ho"], "ho_id": r.get("ho_id"), "ho_url": r["url"]})
    return {
        "rows": rows,
        "ho_count": len(fanned["results"]),
        "ho_ok_count": fanned["ok_count"],
        "errors": [{"ho": r["ho"], "ho_id": r.get("ho_id"), "error": r.get("error")} for r in fanned["results"] if not r["ok"]],
    }


def health() -> dict:
    """Backend + sync health across every registered HO (extends ho_ops'
    single-node status with the sync-health check, one fan-out per kind)."""
    status_fanned = fan_out("/api/ho-ops/status")
    sync_fanned = fan_out("/api/ho-ops/sync-health")
    sync_by_ho = {r["ho"]: r for r in sync_fanned["results"]}
    nodes = []
    for r in status_fanned["results"]:
        sync = sync_by_ho.get(r["ho"], {})
        nodes.append({
            "ho": r["ho"], "ho_id": r.get("ho_id"), "url": r["url"], "is_self": r["is_self"],
            "reachable": r["ok"],
            "status": r.get("data") if r["ok"] else None,
            "status_error": r.get("error"),
            "sync_health": sync.get("data") if sync.get("ok") else None,
            "sync_health_error": sync.get("error") if not sync.get("ok") else None,
        })
    return {"nodes": nodes}


def all_devices() -> dict:
    """Every Device Controller PC across every registered HO, tagged with the
    HO it is enrolled with. Commands/terminals still go through that HO (the
    platform gateway forwards them when MediQ names it in X-Nexora-HO), so no
    store PC has to be re-enrolled."""
    fanned = fan_out("/api/device-controller/devices")
    devices = []
    for r in fanned["results"]:
        if not r["ok"]:
            continue
        for d in ((r["data"] or {}).get("devices") or []):
            devices.append({**d, "ho": r["ho"], "ho_id": r.get("ho_id"), "ho_is_self": r["is_self"]})
    return {
        "devices": devices,
        "ho_count": len(fanned["results"]),
        "ho_ok_count": fanned["ok_count"],
        "errors": [{"ho": r["ho"], "ho_id": r.get("ho_id"), "error": r.get("error")} for r in fanned["results"] if not r["ok"]],
    }
