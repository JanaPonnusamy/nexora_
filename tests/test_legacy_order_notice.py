"""ORDER_GENERATED summary image: render + send gating."""
import datetime

import pytest

from modules.legacy_order import auto_order_entry, order_notice
from modules.whatsapp import service as wa

INFO = dict(store_name="SMG", organization=None, order_no=1, order_id="20261127075212",
            generated_at=datetime.datetime(2026, 11, 27, 7, 52),
            products=3, pharma=2, non_pharma=1, nil={"fast": (1, 0), "medium": (2, 1), "slow": (0, 0)},
            settings={"fast_bills": 30, "medium_bills": 10, "slow_bills": 2, "ho_min_days": 25}, rare_review=0, removed=0, compare_covered=None, compare_reduced=None,
            pending_supply=None, bills_today=4, last_bill="B1", last_bill_at=None, last_grn=None, last_grn_at=None)


@pytest.fixture
def env(monkeypatch):
    sent = []
    state = {"enabled": True, "targets": [{"name": "SMG Orders", "kind": "group"}], "production": True}
    monkeypatch.setattr(auto_order_entry, "get_message_setting",
                        lambda store, mt: {"enabled": state["enabled"], "targets": state["targets"]})
    monkeypatch.setattr(auto_order_entry, "get_automation", lambda store: {"production_mode": state["production"]})
    monkeypatch.setattr(order_notice, "_ho_profile_id", lambda: "p1")
    monkeypatch.setattr(order_notice, "collect", lambda store, job=None: INFO)
    monkeypatch.setattr(wa, "send_to_chat", lambda pid, chat, msg, attachment_name=None, attachment_content=None:
                        sent.append((chat, msg, attachment_name, attachment_content[:8])) or {"status": "sent"})
    return sent, state


def test_render_is_a_png():
    assert order_notice.render(INFO)[:8] == b"\x89PNG\r\n\x1a\n"


def test_sends_one_image_no_text_to_the_linked_group(env):
    sent, _ = env
    r = order_notice.send("SMG", {"trigger": "morning"})
    assert r["sent"] == ["SMG Orders"] and len(sent) == 1
    chat, msg, name, head = sent[0]
    assert msg == "" and name.endswith(".png") and head == b"\x89PNG\r\n\x1a\n"


def test_off_or_unlinked_is_skipped(env):
    sent, state = env
    state["enabled"] = False
    assert order_notice.send("SMG", {"trigger": "morning"})["skipped"]
    state["enabled"], state["targets"] = True, []
    assert order_notice.send("SMG", {"trigger": "morning"})["skipped"]
    assert sent == []


def test_ho_orders_and_opt_out_send_nothing(env, monkeypatch):
    sent, _ = env
    monkeypatch.setattr(order_notice, "get_settings", lambda: {"fast_bills": 30, "medium_bills": 10, "slow_bills": 2, "ho_min_days": 25})
    assert "HO" in order_notice.send("SMG", {"min_days": 25})["skipped"]
    assert "HO" in order_notice.send("SMG", {"min_days": 13, "notify_group": False})["skipped"]
    assert sent == []
    assert order_notice.send("SMG", {"min_days": 13, "trigger": "morning"})["sent"] == ["SMG Orders"]


def test_image_does_not_say_it_was_auto_generated():
    import inspect
    assert "auto" not in inspect.getsource(order_notice.render).lower()


def test_test_send_ignores_the_switch(env):
    _, state = env
    state["enabled"] = False
    assert order_notice.send("SMG", None, force=True)["sent"] == ["SMG Orders"]
