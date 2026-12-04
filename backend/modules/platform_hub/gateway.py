"""Platform gateway: one MediQ, every HO.

Active only on the platform HO (NEXORA_PLATFORM_MODE=1). MediQ always talks
to this HO and names the HO that owns the selected tenant in `X-Nexora-HO`
(ho_id or ho_code from the Platform Hub registry). For a request naming
another HO, this middleware forwards it there, streaming the response back:

* Bearer token minted by THIS HO (a platform login):
    - super admin  -> swapped for a 60s federation assertion (the peer can't
                      verify our JWT; see modules.ho_federation.assertion);
    - anyone else  -> 403. Only a super admin crosses HOs/tenants.
* Bearer token minted by ANOTHER HO (a tenant user who signed in through
  /api/platform-hub/login and is pinned to their own HO) -> forwarded
  untouched. Only that HO can verify it, and that HO's own
  assert_tenant_access keeps the user inside their tenant. Naming a
  different HO just gets them a 401 from it.
* No bearer (e.g. a public endpoint) -> forwarded untouched.

No header, the header naming this HO, OPTIONS, non-/api paths and the
Platform Hub's own endpoints are always served locally.
"""
from __future__ import annotations

import logging

import jwt
import requests
from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse

from config.security import decode_access_token
from modules.ho_federation import assertion
from modules.platform_hub import repository, service

_log = logging.getLogger("nexora.platform_gateway")

ROUTE_HEADER = "x-nexora-ho"
_LOCAL_PREFIXES = ("/api/platform-hub/", "/api/federation/")
_HOP_BY_HOP = {"connection", "keep-alive", "proxy-authenticate", "proxy-authorization", "te",
               "trailer", "transfer-encoding", "upgrade"}
_DROP_REQUEST = _HOP_BY_HOP | {"host", "content-length", ROUTE_HEADER, "origin", "referer"}
_CONNECT_TIMEOUT = 10
_READ_TIMEOUT = 300  # long reports / order processing / device long-polls


def _json(status: int, detail: str) -> JSONResponse:
    return JSONResponse(status_code=status, content={"detail": detail})


def _is_super_admin(claims: dict) -> bool:
    from dependencies.store_scope import is_super_admin

    return is_super_admin(claims)


def _send(method, url, headers, body):
    return requests.request(method, url, headers=headers, data=body or None, stream=True,
                            allow_redirects=False, timeout=(_CONNECT_TIMEOUT, _READ_TIMEOUT))


def _audit(request: Request, claims: dict, node: dict, status: int):
    try:
        from modules.audit.context import AuditContext
        from modules.audit.writer import record_audit

        record_audit(
            ctx=AuditContext.from_request(request, user=claims),
            action="platform.gateway.forward",
            category="platform",
            target_type="ho",
            target_id=node["ho_id"],
            target_label=node["label"],
            reason=f"{request.method} {request.url.path} forwarded to {node['label']} (HTTP {status})",
            metadata={"method": request.method, "path": request.url.path, "status": status},
        )
    except Exception:  # audit must never break the forwarded call
        _log.exception("gateway audit failed")


async def dispatch(request: Request, call_next):
    path = request.url.path
    ref = request.headers.get(ROUTE_HEADER, "").strip()
    if (not ref or request.method == "OPTIONS" or not path.startswith("/api/")
            or path.startswith(_LOCAL_PREFIXES) or not service.platform_mode()):
        return await call_next(request)

    try:
        node = await run_in_threadpool(repository.get_node, ref, use_cache=True)
    except Exception:
        _log.exception("gateway: HO registry lookup failed")
        return _json(503, "Platform HO registry is unavailable")
    if node is None:
        return _json(404, "Unknown HO in X-Nexora-HO")
    if node["is_self"]:
        return await call_next(request)
    if not node["is_active"]:
        return _json(503, f"HO '{node['label']}' is disabled on the platform")

    headers = {k: v for k, v in request.headers.items() if k.lower() not in _DROP_REQUEST}
    claims = None
    auth = request.headers.get("authorization", "")
    if auth.lower().startswith("bearer "):
        token = auth[7:].strip()
        try:
            claims = decode_access_token(token)
        except jwt.ExpiredSignatureError:
            return _json(401, "Token expired")
        except jwt.InvalidTokenError:
            claims = None  # another HO's token: that HO verifies it
        if claims is not None:
            if claims.get("federated"):
                return _json(403, "A federation token cannot be forwarded again")
            if not _is_super_admin(claims):
                return _json(403, "Only a super admin can work across HOs and tenants")
            if not assertion.is_enabled():
                return _json(503, "Cross-HO access is not configured (NEXORA_HO_PEER_SECRET)")
            for key in [k for k in headers if k.lower() == "authorization"]:
                headers.pop(key)
            headers["Authorization"] = "Bearer " + assertion.create_assertion(
                claims.get("username") or "", actor_sub=claims.get("sub"))

    client = request.client.host if request.client else ""
    headers["X-Forwarded-For"] = ", ".join(x for x in (request.headers.get("x-forwarded-for"), client) if x)
    headers["X-Nexora-Platform"] = assertion.home_label()

    body = await request.body()
    try:
        url = await run_in_threadpool(service.base_url, node)
        target = f"{url}{path}" + (f"?{request.url.query}" if request.url.query else "")
        upstream = await run_in_threadpool(_send, request.method, target, headers, body)
    except Exception as ex:
        service.forget_url(node["ho_id"])
        _log.warning("gateway: %s %s -> %s failed: %s", request.method, path, node["label"], ex)
        return _json(502, f"HO '{node['label']}' is unreachable from the platform HO")

    if claims is not None and upstream.status_code == 401:
        # The peer rejected the platform's federation assertion (secret missing
        # or different there). Passing the 401 through would make the client
        # treat its OWN session as invalid and sign the user out.
        upstream.close()
        _log.warning("gateway: %s rejected the federation assertion for %s %s", node["label"], request.method, path)
        return _json(424, f"HO '{node['label']}' rejected the platform's credentials. "
                          "It needs the same NEXORA_HO_PEER_SECRET and an updated backend.")

    if claims is not None and request.method not in ("GET", "HEAD"):
        await run_in_threadpool(_audit, request, claims, node, upstream.status_code)

    response_headers = {
        k: v for k, v in upstream.headers.items()
        if k.lower() not in _HOP_BY_HOP and not k.lower().startswith("access-control-")
    }
    response_headers["X-Nexora-Served-By"] = node["label"]

    def _body():
        try:
            yield from upstream.raw.stream(64 * 1024, decode_content=False)
        finally:
            upstream.close()

    return StreamingResponse(_body(), status_code=upstream.status_code, headers=response_headers)
