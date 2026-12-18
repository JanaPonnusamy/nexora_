"""Regression: a slow WhatsApp Web boot must never be reloaded or killed
(that unlinked the HO "Jana" device repeatedly, 11-14 to 12-10)."""

import time

from modules.whatsapp import service as wa


class _Page:
    def __init__(self, states):
        self.states = list(states)
        self.gotos = []

    def state(self):
        return self.states[0] if len(self.states) == 1 else self.states.pop(0)

    def goto(self, url, timeout=None):
        self.gotos.append(url)


def _patch(monkeypatch, page):
    monkeypatch.setattr(wa, "_page_state", lambda p: p.state())
    monkeypatch.setattr(wa, "_capture_debug", lambda *a, **k: None)
    monkeypatch.setattr(wa, "_warmup_log", lambda *a, **k: None)
    monkeypatch.setattr(wa.time, "sleep", lambda s: None)


def test_slow_boot_is_left_alone(monkeypatch):
    page = _Page(["loading"])
    _patch(monkeypatch, page)
    monkeypatch.setattr(wa, "_BOOT_WAIT_SECONDS", 0)
    profile = {"profile_id": "p1", "profile_name": "Jana"}
    closed = []
    entry = {"context": type("C", (), {"close": lambda self: closed.append(1)})(),
             "page": page, "headless": True, "loading_since": None}
    monkeypatch.setitem(wa._CONTEXTS, "p1", entry)

    assert wa._settle_session(profile, {}, page) is page
    assert page.gotos == [] and closed == []
    assert wa._CONTEXTS["p1"] is entry and entry["loading_since"] is not None

    # Still loading a few minutes later: still no reload.
    wa._recover_if_hung(profile, entry)
    assert page.gotos == []


def test_hung_page_gets_one_reload(monkeypatch):
    page = _Page(["loading"])
    _patch(monkeypatch, page)
    profile = {"profile_id": "p2", "profile_name": "Jana"}
    entry = {"page": page, "loading_since": time.time() - wa._HUNG_LOADING_SECONDS - 5}

    wa._recover_if_hung(profile, entry)
    wa._recover_if_hung(profile, entry)
    assert len(page.gotos) == 1


def test_ready_page_clears_loading_mark(monkeypatch):
    page = _Page(["ready"])
    _patch(monkeypatch, page)
    entry = {"page": page, "loading_since": time.time() - 99999}
    wa._recover_if_hung({"profile_id": "p3"}, entry)
    assert entry["loading_since"] is None and page.gotos == []
