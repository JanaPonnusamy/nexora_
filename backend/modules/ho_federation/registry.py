"""Peer HO registry for federation.

Reuses the NEXORA_HO_NODES convention ho_ops.service._peer_urls() already
established (comma-separated peer base URLs) instead of a new DB table --
the set of HO boxes is small (today: .32, .73, .80) and changes rarely
enough that an env var + process restart is the right amount of ceremony
for v1. A DB-backed, admin-editable registry can replace this later without
changing the federation module's callers (they only see `list_peers()`).

Format: NEXORA_HO_PEERS="label1|http://host1:8000,label2|http://host2:8000"
(falls back to bare "http://host:8000" entries with the host as the label,
and to ho_ops._peer_urls() when unset, for one less thing to configure
twice on a box that already has NEXORA_HO_NODES set).
"""
from __future__ import annotations

import os


def _registry_peers() -> list[dict] | None:
    """Active remote HOs from the Platform Hub registry (platform HO only).
    None when the registry isn't in use, so the env fallbacks apply."""
    try:
        from modules.platform_hub import repository, service

        if not service.platform_mode():
            return None
        nodes = [n for n in repository.list_nodes(use_cache=True) if n["is_active"] and not n["is_self"]]
        if not nodes:
            return None
        return [{"label": n["label"], "url": service.base_url(n), "ho_id": n["ho_id"]} for n in nodes]
    except Exception:
        return None


def list_peers() -> list[dict]:
    """Registry (Tenants & HOs screen) first, then NEXORA_HO_PEERS, then
    NEXORA_HO_NODES."""
    registry = _registry_peers()
    if registry is not None:
        return registry
    env = os.getenv("NEXORA_HO_PEERS", "").strip()
    if env:
        peers = []
        for item in env.split(","):
            item = item.strip()
            if not item:
                continue
            if "|" in item:
                label, url = item.split("|", 1)
            else:
                label, url = item, item
            url = url.strip().rstrip("/")
            if url:
                peers.append({"label": label.strip() or url, "url": url})
        return peers
    try:
        from modules.ho_ops.service import _peer_urls

        return [{"label": p.get("label") or p["url"], "url": p["url"]} for p in _peer_urls()]
    except Exception:
        return []
