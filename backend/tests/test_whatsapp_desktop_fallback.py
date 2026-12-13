"""HO WhatsApp logged out -> user-started sends queue for the super admin's
Stock Client instead of failing (2026-12-13)."""

from modules.whatsapp import service as wa


def _setup(monkeypatch, exc):
    queued = []
    monkeypatch.setattr(wa, "_load_settings", lambda: {"delivery_mode": "selenium"})
    monkeypatch.setattr(wa, "_HAVE_PLAYWRIGHT", True)
    monkeypatch.setattr(wa, "_load_profiles", lambda: [{"profile_id": "p", "is_default": True}])
    monkeypatch.setattr(wa, "_save_profiles", lambda p: p)
    monkeypatch.setattr(wa, "_stage_attachment", lambda name, content: "C:/tmp/" + name)
    monkeypatch.setattr(wa, "_record_send", lambda *a, **k: None)
    monkeypatch.setattr(wa, "_latest_debug_snapshot", lambda: None)

    def boom(*a, **k):
        raise exc
    monkeypatch.setattr(wa, "_send_target_via_playwright", boom)

    from modules.whatsapp import desktop_outbox
    monkeypatch.setattr(desktop_outbox, "queue",
                        lambda chat, text, files, source, rk, ri: queued.append((chat, text, files, source, rk, ri)) or 7)
    return queued


def test_logged_out_chat_send_is_queued(monkeypatch):
    queued = _setup(monkeypatch, wa.NotLinkedError("not logged in"))
    r = wa._send_to_chat_impl("p", "NMC GROUP", "cap", "rg.png", b"png", None, desktop_fallback=True, source="chat")
    assert r["status"] == "queued_desktop" and r["outbox_id"] == 7
    assert queued == [("NMC GROUP", "cap", [("rg.png", b"png")], "chat", None, None)]


def test_without_opt_in_logged_out_still_fails(monkeypatch):
    queued = _setup(monkeypatch, wa.NotLinkedError("not logged in"))
    r = wa._send_to_chat_impl("p", "NMC GROUP", "cap", "rg.png", b"png", None)
    assert r["status"] != "queued_desktop" and queued == []


def test_other_failures_are_not_queued(monkeypatch):
    queued = _setup(monkeypatch, RuntimeError("chat not found"))
    r = wa._send_to_chat_impl("p", "NMC GROUP", "cap", "rg.png", b"png", None, desktop_fallback=True)
    assert r["status"] != "queued_desktop" and queued == []


def test_target_send_carries_distribution_ref(monkeypatch):
    queued = _setup(monkeypatch, wa.NotLinkedError("not logged in"))
    monkeypatch.setattr(wa, "_resolve_target", lambda tid, *a: {
        "target_id": tid, "profile_id": "p", "target_kind": "group", "target_name": "NMA GROUP",
        "target_ref": "NMA GROUP", "can_send": True, "is_active": True})
    r = wa._send_target_message_impl("t1", "", "NMW_Stock_NMA.xls", b"xls", desktop_fallback=True,
                                     source="distribution", ref=("distribution_item", "run-1"))
    assert r["status"] == "queued_desktop"
    assert queued == [("NMA GROUP", "", [("NMW_Stock_NMA.xls", b"xls")], "distribution", "distribution_item", "run-1")]
