"""WhatsApp profile lives on ONE HO (owner ruling 2026-12-03).

When NEXORA_WA_HOME_URL is set (on .73: http://192.168.10.80:8000), every
/api/whatsapp/* call is forwarded to that HO -- the one with the automation
engine and the linked profile ("Jana" on .80) -- so MediQ, the Stock Client
and the web app share a single HO WhatsApp. The forwarded request carries a
federation assertion for the calling super admin (modules.ho_federation),
exactly like the platform gateway. Unset, the HO uses its own profile.
"""
from __future__ import annotations

import logging
import os

import requests
from fastapi import Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import Response

logger = logging.getLogger(__name__)

_DROP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te", "trailers",
         "transfer-encoding", "upgrade", "host", "content-length", "origin", "referer", "authorization"}
_CONNECT_TIMEOUT = 10
_READ_TIMEOUT = 300  # sends and chat lists drive a real browser


class Forwarded(Exception):
    def __init__(self, response: Response):
        self.response = response


def home_url() -> str:
    return os.getenv("NEXORA_WA_HOME_URL", "").strip().rstrip("/")


def _send(method, url, headers, body):
    return requests.request(method, url, headers=headers, data=body, timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT))


async def forward_to_home(request: Request) -> None:
    """Router dependency: answer the call from the home HO's WhatsApp. Only a
    signed-in super admin is forwarded (the peer trusts the assertion as one)."""
    base = home_url()
    if not base:
        return
    from dependencies.auth import get_current_user
    from dependencies.store_scope import require_super_admin
    from modules.ho_federation import assertion
    from fastapi.security import HTTPAuthorizationCredentials

    auth = request.headers.get("authorization", "")
    creds = HTTPAuthorizationCredentials(scheme="Bearer", credentials=auth.split(" ", 1)[1]) if " " in auth else None
    user = require_super_admin(get_current_user(creds))

    if not assertion.is_enabled():
        raise Forwarded(Response('{"detail":"WhatsApp home HO is set but NEXORA_HO_PEER_SECRET is not."}',
                                 status_code=503, media_type="application/json"))
    username = user.get("username", "")
    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP}
    headers["Authorization"] = f"Bearer {assertion.create_assertion(username)}"
    url = base + request.url.path + (f"?{request.url.query}" if request.url.query else "")
    try:
        r = await run_in_threadpool(_send, request.method, url, headers, await request.body())
    except requests.RequestException as exc:
        logger.warning("[WA_HOME] %s unreachable: %s", base, exc)
        raise Forwarded(Response('{"detail":"The WhatsApp HO (' + base.replace('"', '') + ') is unreachable."}',
                                 status_code=502, media_type="application/json"))
    out = {k: v for k, v in r.headers.items() if k.lower() not in _DROP | {"content-encoding"}}
    raise Forwarded(Response(r.content, status_code=r.status_code, headers=out))
