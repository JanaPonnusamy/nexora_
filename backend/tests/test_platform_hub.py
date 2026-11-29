"""Platform Hub: federation assertions, token fallback and gateway routing."""
import asyncio
import time

import jwt
import pytest
from starlette.requests import Request

from config import security
from modules.ho_federation import assertion
from modules.platform_hub import crypto, gateway

SELF = {"ho_id": "00000000-0000-0000-0000-000000000080", "ho_code": "HO80", "label": "Platform .80",
        "lan_url": "http://127.0.0.1:8000", "public_url": None, "is_self": True, "is_active": True}
PEER = {"ho_id": "00000000-0000-0000-0000-000000000073", "ho_code": "HO73", "label": "Nathan .73",
        "lan_url": "http://10.0.0.73:8000", "public_url": None, "is_self": False, "is_active": True}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("NEXORA_HO_PEER_SECRET", "test-peer-secret")
    monkeypatch.setenv("NEXORA_PLATFORM_MODE", "1")
    monkeypatch.setenv("NEXORA_HO_LABEL", "Platform .80")


# ---- assertions ----------------------------------------------------------------------

def test_assertion_round_trip_maps_to_super_admin():
    claims = assertion.decode_assertion(assertion.create_assertion("superadmin"))
    assert claims["username"] == "superadmin"
    assert claims["role_names"] == ["SUPER_ADMIN"]
    assert claims["is_platform_user"] is True and claims["federated"] is True
    assert claims["tenant_id"] is None
    # sub is a stable GUID (grid settings etc. key on it)
    assert claims["sub"] == assertion.decode_assertion(assertion.create_assertion("SuperAdmin"))["sub"]
    assert len(claims["sub"]) == 36


def test_assertion_rejected_with_other_secret(monkeypatch):
    token = assertion.create_assertion("superadmin")
    monkeypatch.setenv("NEXORA_HO_PEER_SECRET", "another-secret")
    assert assertion.decode_assertion(token) is None


def test_assertion_disabled_without_secret(monkeypatch):
    monkeypatch.delenv("NEXORA_HO_PEER_SECRET")
    assert not assertion.is_enabled()
    with pytest.raises(RuntimeError):
        assertion.create_assertion("superadmin")


def test_expired_assertion_raises_expired(monkeypatch):
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() - 3600)  # minted an hour ago
    token = assertion.create_assertion("superadmin")
    monkeypatch.setattr(time, "time", real)
    with pytest.raises(jwt.ExpiredSignatureError):
        assertion.decode_assertion(token)
    with pytest.raises(jwt.ExpiredSignatureError):
        security.decode_access_token(token)


def test_normal_hs256_token_signed_with_peer_key_but_wrong_type_rejected():
    key = assertion._signing_key()
    forged = jwt.encode({"aud": assertion.ASSERTION_AUDIENCE, "exp": int(time.time()) + 60,
                         "username": "x", "typ": "something-else"}, key, algorithm="HS256")
    assert assertion.decode_assertion(forged) is None


def test_decode_access_token_falls_back_to_assertion():
    claims = security.decode_access_token(assertion.create_assertion("superadmin"))
    assert claims["federated"] is True


def test_decode_access_token_still_rejects_foreign_token():
    foreign = jwt.encode({"sub": "x"}, "some-other-ho-secret", algorithm="HS256")
    with pytest.raises(jwt.InvalidTokenError):
        security.decode_access_token(foreign)


def test_crypto_round_trip_and_bad_value():
    enc = crypto.encrypt("Admin123")
    assert enc and "Admin123" not in enc
    assert crypto.decrypt(enc) == "Admin123"
    assert crypto.decrypt("not-a-token") is None
    assert crypto.encrypt("") is None


# ---- gateway -------------------------------------------------------------------------

def _request(path="/api/stores", method="GET", headers=None):
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    scope = {"type": "http", "method": method, "path": path, "raw_path": path.encode(),
             "query_string": b"", "headers": raw, "client": ("10.0.0.5", 5000),
             "server": ("test", 80), "scheme": "http"}

    async def receive():
        return {"type": "http.request", "body": b"", "more_body": False}

    return Request(scope, receive)


class _Upstream:
    status_code = 200
    headers = {"content-type": "application/json", "access-control-allow-origin": "*"}

    class raw:
        @staticmethod
        def stream(*_a, **_k):
            yield b'{"ok": true}'

    def close(self):
        pass


@pytest.fixture
def routed(monkeypatch):
    """Gateway with a fake registry; records what would be sent upstream."""
    sent = {}
    nodes = {SELF["ho_id"]: SELF, "ho80": SELF, PEER["ho_id"]: PEER, "ho73": PEER}
    monkeypatch.setattr(gateway.repository, "get_node",
                        lambda ref, use_cache=False: nodes.get(str(ref).lower()))
    monkeypatch.setattr(gateway.service, "base_url", lambda node, refresh=False: node["lan_url"])
    monkeypatch.setattr(gateway, "_audit", lambda *a, **k: None)

    def fake_send(method, url, headers, body):
        sent.update(method=method, url=url, headers=headers)
        return _Upstream()

    monkeypatch.setattr(gateway, "_send", fake_send)
    return sent


def _run(request):
    async def call_next(_req):
        return "LOCAL"

    return asyncio.run(gateway.dispatch(request, call_next))


def _local_token(**claims):
    return security.create_access_token({"sub": "u1", "username": "u", **claims})


def test_no_header_is_local(routed):
    assert _run(_request()) == "LOCAL"
    assert not routed


def test_self_ho_is_local(routed):
    assert _run(_request(headers={"X-Nexora-HO": "HO80"})) == "LOCAL"


def test_platform_hub_paths_never_forwarded(routed):
    req = _request("/api/platform-hub/directory", headers={"X-Nexora-HO": "HO73"})
    assert _run(req) == "LOCAL"


def test_gateway_off_without_platform_mode(routed, monkeypatch):
    monkeypatch.setenv("NEXORA_PLATFORM_MODE", "0")
    assert _run(_request(headers={"X-Nexora-HO": "HO73"})) == "LOCAL"


def test_unknown_ho_404(routed):
    resp = _run(_request(headers={"X-Nexora-HO": "nope"}))
    assert resp.status_code == 404


def test_super_admin_token_swapped_for_assertion(routed):
    token = _local_token(role_names=["SUPER_ADMIN"], is_platform_user=False)
    resp = _run(_request(headers={"X-Nexora-HO": "HO73", "Authorization": f"Bearer {token}",
                                  "Origin": "http://localhost:5173"}))
    assert resp.status_code == 200
    assert routed["url"] == "http://10.0.0.73:8000/api/stores"
    sent_token = routed["headers"]["Authorization"][7:]
    assert sent_token != token
    assert assertion.decode_assertion(sent_token)["username"] == "u"
    assert "x-nexora-ho" not in {k.lower() for k in routed["headers"]}
    assert "origin" not in {k.lower() for k in routed["headers"]}
    # upstream CORS headers are dropped; this HO's CORS middleware sets its own
    assert "access-control-allow-origin" not in {k.lower() for k in resp.headers}


@pytest.mark.parametrize("roles", [["TENANT_ADMIN"], ["PURCHASE_MANAGER"], ["SALESMAN"], []])
def test_non_super_admin_local_token_cannot_cross(routed, roles):
    token = _local_token(role_names=roles, is_platform_user=False, tenant_id="t1")
    resp = _run(_request(headers={"X-Nexora-HO": "HO73", "Authorization": f"Bearer {token}"}))
    assert resp.status_code == 403
    assert not routed


def test_foreign_token_passed_through_untouched(routed):
    foreign = jwt.encode({"sub": "nathan-pm"}, "nathan-ho-secret", algorithm="HS256")
    resp = _run(_request(headers={"X-Nexora-HO": "HO73", "Authorization": f"Bearer {foreign}"}))
    assert resp.status_code == 200
    sent = {k.lower(): v for k, v in routed["headers"].items()}
    assert sent["authorization"] == f"Bearer {foreign}"


def test_assertion_cannot_be_reforwarded(routed):
    token = assertion.create_assertion("superadmin")
    resp = _run(_request(headers={"X-Nexora-HO": "HO73", "Authorization": f"Bearer {token}"}))
    assert resp.status_code == 403


def test_expired_local_token_401(routed, monkeypatch):
    monkeypatch.setattr(security, "EXPIRE_MINUTES", -1)
    token = _local_token(role_names=["SUPER_ADMIN"])
    resp = _run(_request(headers={"X-Nexora-HO": "HO73", "Authorization": f"Bearer {token}"}))
    assert resp.status_code == 401


def test_disabled_ho_503(routed, monkeypatch):
    disabled = {**PEER, "is_active": False}
    monkeypatch.setattr(gateway.repository, "get_node", lambda ref, use_cache=False: disabled)
    resp = _run(_request(headers={"X-Nexora-HO": "HO73"}))
    assert resp.status_code == 503


def test_unreachable_ho_502(routed, monkeypatch):
    def boom(*_a):
        raise ConnectionError("refused")

    monkeypatch.setattr(gateway, "_send", boom)
    monkeypatch.setattr(gateway.service, "forget_url", lambda _id: None)
    resp = _run(_request(headers={"X-Nexora-HO": "HO73"}))
    assert resp.status_code == 502
