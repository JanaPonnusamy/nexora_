from modules.legacy_order import database, detail_bundle as D


def test_changes_reports_moved_products_and_resets_on_a_new_order(monkeypatch):
    state = {"order": 1, "fp": {"10": 1, "20": 2}}
    monkeypatch.setattr(D, "_read_state", lambda store: (state["order"], dict(state["fp"])))
    monkeypatch.setattr(D, "CHANGE_CHECK_SECONDS", 0)
    monkeypatch.setattr(database, "active_tenant", lambda: "T1")
    D._track.clear()
    D._cache[("T1", "NMX", "S", "purchase", "10", None)] = (10 ** 12, "old")
    D._cache[("T1", "NMX", "S", "purchase", "20", None)] = (10 ** 12, "kept")

    first = D.changes("NMX")
    assert first["changed"] == [] and not first["reset"]

    state["fp"]["10"] = 9  # a sale synced for product 10
    moved = D.changes("NMX", first["version"])
    assert moved["changed"] == ["10"] and not moved["reset"]
    assert ("T1", "NMX", "S", "purchase", "10", None) not in D._cache
    assert ("T1", "NMX", "S", "purchase", "20", None) in D._cache

    assert D.changes("NMX", moved["version"])["changed"] == []
    # a client two versions behind still gets the product
    assert D.changes("NMX", first["version"])["changed"] == ["10"]

    state["order"] = 2  # new order: everything goes
    reset = D.changes("NMX", moved["version"])
    assert reset["reset"] and reset["order_id"] == 2
    assert not [k for k in D._cache if k[1] == "NMX"]
    D._track.clear()
