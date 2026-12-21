from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
from fastapi import HTTPException

from controllers import auth_controller
from dtos.login_request import LoginRequest
from modules.login_lock import router as login_lock

LOCKS = {"superadmin": [{"lock_id": 1, "hostname": "SALES7-PC", "ips": ["192.168.1.7", "223.185.22.150"]}]}


def _request(ip="10.0.0.1", host=None):
    headers = {"x-nexora-host": host} if host else {}
    return SimpleNamespace(client=SimpleNamespace(host=ip), headers=headers)


def test_locked_pc_matches_by_public_ip_or_pc_name():
    assert login_lock.match("SuperAdmin", _request("223.185.22.150"), LOCKS)["lock_id"] == 1
    assert login_lock.match("superadmin", _request(host="sales7-pc"), LOCKS)["lock_id"] == 1


def test_other_pcs_and_other_users_are_not_locked():
    assert login_lock.match("superadmin", _request("192.168.10.80"), LOCKS) is None
    assert login_lock.match("Karthi", _request("223.185.22.150"), LOCKS) is None
    assert login_lock.match("", _request("223.185.22.150"), LOCKS) is None


def test_lock_ends_when_the_password_changes():
    old_hash = "$2b$12$old"
    rows = [(1, "superadmin", "SALES7-PC", login_lock._digest(old_hash), old_hash),
            (2, "superadmin", "DELL-DESKTOP", login_lock._digest(old_hash), "$2b$12$new")]
    cur = MagicMock()
    cur.execute.return_value.fetchall.side_effect = [rows, [("SALES7-PC", "192.168.1.7", "223.185.22.150")]]
    cur.execute.return_value.fetchone.return_value = (123,)
    conn = MagicMock()
    conn.cursor.return_value = cur
    with patch.object(login_lock, "get_connection", return_value=conn), patch.object(login_lock, "_schema_ready", True):
        out = login_lock._load_active()
    assert [l["lock_id"] for l in out["superadmin"]] == [1]
    assert out["superadmin"][0]["ips"] == ["192.168.1.7", "223.185.22.150"]


def test_login_from_a_locked_pc_shows_the_limit_message_before_the_password_check():
    req = LoginRequest(username="superadmin", password="whatever")
    with patch.object(login_lock, "active_locks", return_value=LOCKS), \
            patch.object(auth_controller, "record_audit"), \
            patch.object(auth_controller, "AuthService") as svc:
        with pytest.raises(HTTPException) as exc:
            auth_controller.login(req, _request("223.185.22.150"))
    assert exc.value.status_code == 403
    assert exc.value.detail == "Number of logins reached maximum"
    svc.assert_not_called()
