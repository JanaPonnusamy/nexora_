"""Cross-HO federation API -- super admin only.

`/api/federation/stores`, `/api/federation/stock-search` and
`/api/federation/health` are called by a super admin's own HO (today: .80,
see NEXORA_HO_LABEL/NEXORA_HO_PEERS in .env) and fan out over HTTP to every
registered peer HO, merging the results. `/api/federation/_local-stock-search`
is the one endpoint peers call on EACH OTHER (never meant for a browser) --
it is gated by the peer secret instead of a normal user token, because a
product search is tenant-scoped data a peer's own user table can't vouch for
across HOs (see peer_auth.py).
"""
from fastapi import APIRouter, Depends, Query

from dependencies.store_scope import require_super_admin
from modules.ho_federation import service
from modules.ho_federation.peer_auth import require_federation_peer

router = APIRouter(prefix="/api/federation", tags=["HO Federation"])


@router.get("/stores")
def stores(_: dict = Depends(require_super_admin)):
    """Every store, across every registered HO, each tagged with its HO."""
    return service.all_stores()


@router.get("/stock-search")
def stock_search(q: str = Query(..., min_length=2), only_stock: bool = False,
                  _: dict = Depends(require_super_admin)):
    """Product search across every tenant on every registered HO -- which
    HO/tenant/store has it and at what rate, in one call."""
    return service.search_stock(q, only_stock)


@router.get("/health")
def health(_: dict = Depends(require_super_admin)):
    """Backend + sync health across every registered HO."""
    return service.health()


@router.get("/devices")
def devices(_: dict = Depends(require_super_admin)):
    """Every Device Controller PC across every registered HO, tagged by HO."""
    return service.all_devices()


@router.get("/_local-stock-search")
def local_stock_search(q: str = Query(..., min_length=2), only_stock: bool = False,
                        _: dict = Depends(require_federation_peer)):
    """Internal: called by a sibling HO's /api/federation/stock-search
    fan-out, never by a browser directly."""
    return service._local_stock_search({"q": q, "only_stock": only_stock})
