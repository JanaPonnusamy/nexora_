"""Federation assertions: short-lived, peer-secret-signed super-admin identity.

The platform HO (.80) is where super admins log in. When one of them works
on a tenant hosted by another HO (.73 Nathan, .32 SMS/Success), the .80
gateway (modules.platform_hub.gateway) forwards the request there and swaps
the caller's .80 JWT -- unverifiable on the peer, each HO has its own
UNINEX_JWT_SECRET -- for one of these assertions.

An assertion is an HS256 JWT signed with a key derived from the shared
NEXORA_HO_PEER_SECRET (never the raw secret, so it can't be confused with
the X-Ho-Peer-Secret header value), valid for ASSERTION_TTL_SECONDS, and
carrying the real username so the peer's audit log shows who acted.

Only super admins are ever asserted (the gateway checks before minting), so
a peer turns a valid assertion into SUPER_ADMIN claims and nothing else --
tenant-scoped users never travel this path: their own HO token is forwarded
untouched and validated by their own HO.

config.security.decode_access_token falls back to decode_assertion(), so
every existing consumer (require_auth middleware, get_current_user, ...)
accepts an assertion with no per-route change.
"""
from __future__ import annotations

import hashlib
import os
import time
import uuid

import jwt

ASSERTION_TYPE = "nexora-federation"
ASSERTION_AUDIENCE = "nexora-ho-federation"
ASSERTION_TTL_SECONDS = int(os.getenv("NEXORA_HO_ASSERTION_TTL_SECONDS", "60"))
_ALGORITHM = "HS256"
# Tolerated clock difference between HOs (iat/exp checks on both sides).
_CLOCK_SKEW_SECONDS = 30
# Stable namespace so the same federated username always maps to the same
# synthetic user id on every peer (grid settings, label review, ... key on
# `sub` as a GUID).
_SUB_NAMESPACE = uuid.UUID("6f1b8a52-6d0e-4d0a-9a43-1f3c0e7b5a21")


def _signing_key() -> bytes | None:
    secret = os.getenv("NEXORA_HO_PEER_SECRET", "").strip()
    if not secret:
        return None
    return hashlib.sha256(f"nexora-fed-assert:{secret}".encode("utf-8")).digest()


def is_enabled() -> bool:
    return _signing_key() is not None


def home_label() -> str:
    return os.getenv("NEXORA_HO_LABEL", "Platform HO").strip() or "Platform HO"


def create_assertion(username: str, *, actor_sub: str | None = None) -> str:
    """Mint an assertion for a super admin. Caller MUST have already checked
    the user is a super admin on this (the issuing) HO."""
    key = _signing_key()
    if key is None:
        raise RuntimeError("NEXORA_HO_PEER_SECRET is not set; cross-HO access is disabled")
    now = int(time.time())
    payload = {
        "typ": ASSERTION_TYPE,
        "aud": ASSERTION_AUDIENCE,
        "iss": home_label(),
        # Backdated: a peer clock a fraction of a second behind ours would
        # otherwise reject the token as not-yet-valid (ImmatureSignatureError).
        "iat": now - _CLOCK_SKEW_SECONDS,
        "exp": now + ASSERTION_TTL_SECONDS,
        "jti": uuid.uuid4().hex,
        "username": str(username or "").strip(),
        "actor_sub": str(actor_sub or ""),
    }
    return jwt.encode(payload, key, algorithm=_ALGORITHM)


def decode_assertion(token: str) -> dict | None:
    """Verify an assertion and return SUPER_ADMIN claims, or None when the
    token is not a (valid) assertion. Expiry raises like a normal token so the
    caller reports 'Token expired' rather than 'Invalid token'."""
    key = _signing_key()
    if key is None or not token:
        return None
    try:
        raw = jwt.decode(token, key, algorithms=[_ALGORITHM], audience=ASSERTION_AUDIENCE,
                         leeway=_CLOCK_SKEW_SECONDS)
    except jwt.ExpiredSignatureError:
        raise
    except jwt.InvalidTokenError:
        return None
    if raw.get("typ") != ASSERTION_TYPE:
        return None
    username = str(raw.get("username") or "").strip()
    if not username:
        return None
    return {
        "sub": str(uuid.uuid5(_SUB_NAMESPACE, username.lower())),
        "username": username,
        "tenant_id": None,
        "is_platform_user": True,
        "role_names": ["SUPER_ADMIN"],
        "store_id": None,
        "store_code": None,
        "federated": True,
        "federated_by": raw.get("iss"),
    }
