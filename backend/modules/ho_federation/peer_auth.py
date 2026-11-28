"""Federation peer auth.

Each HO backend signs its own JWTs with its own secret (see
config.security.decode_access_token), so a super admin's bearer token minted
on .80 is unverifiable on .32/.73 by design -- forwarding it as-is (the way
modules.ho_ops.service.list_nodes does for the "same box" self-update flow)
only works because that endpoint happens to accept any token valid on the
SAME node. Cross-HO federation calls need a separate credential the peers
recognize without sharing a user table.

NEXORA_HO_PEER_SECRET is a short shared secret, the same value set on every
HO that should accept federation calls from its siblings (home node and
peers alike -- it is symmetric, not a client/server keypair, since the set of
boxes is small and fixed, unlike the open-ended device-controller fleet).
Callers send it as `X-Ho-Peer-Secret`; `require_federation_peer` checks it
with a constant-time compare and otherwise behaves like require_super_admin
for routes also reachable by a normal logged-in super admin (the home node's
OWN federation endpoints — see router.py — accept either a real super-admin
session OR the peer secret, so the frontend can call them directly too).
"""
from __future__ import annotations

import hmac
import os

from fastapi import Header, HTTPException


def peer_secret() -> str:
    return os.getenv("NEXORA_HO_PEER_SECRET", "").strip()


def verify_peer_secret(provided: str | None) -> bool:
    expected = peer_secret()
    if not expected or not provided:
        return False
    return hmac.compare_digest(expected, provided)


def require_federation_peer(x_ho_peer_secret: str | None = Header(default=None)) -> dict:
    """FastAPI dependency for inbound federation calls FROM a sibling HO.

    Returns a synthetic claims dict (no real user) so route handlers can log
    "called by peer federation" without special-casing the two auth modes.
    """
    if not verify_peer_secret(x_ho_peer_secret):
        raise HTTPException(status_code=403, detail="Not a recognized federation peer")
    return {"username": "ho-federation-peer", "is_federation_peer": True}
