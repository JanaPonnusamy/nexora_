from modules.legacy_order import stock_push_scheduler as sps


def _row(code, stock):
    return {"code": code, "name": f"P{code}", "stock": stock, "disc_percent": 0.0, "rack": None}


def test_added_changed_and_gone_products_are_changes():
    previous = {"1": 10.0, "2": 5.0, "3": 4.0}
    rows = [_row(1, 10.0), _row(2, 8.0), _row(4, 1.0)]
    assert sorted(sps.changes(previous, rows)) == [
        ("2", "P2", 5.0, 8.0), ("3", None, 4.0, 0.0), ("4", "P4", 0.0, 1.0),
    ]


def test_same_list_is_no_change():
    # the snapshot is JSON (text keys); ProductCode may come back as int
    assert sps.changes({"8092": 400.0}, [_row(8092, 400.0)]) == []


def test_first_check_pushes_everything():
    assert len(sps.changes({}, [_row(1, 2.0), _row(2, 3.0)])) == 2


def test_empty_read_never_pushes(monkeypatch):
    class Repo:
        @staticmethod
        def list_stores(active_only=True):
            return [{"store_name": "SHP", "ho_code": None}, {"store_name": "SMA", "ho_code": "SHP"}]

        @staticmethod
        def get_store(name):
            return {"store_name": name, "connection_type": "AGENT"}

    import modules.legacy_order.repository as repository
    import modules.legacy_order.service as service

    for attr in ("list_stores", "get_store"):
        monkeypatch.setattr(repository, attr, getattr(Repo, attr))
    monkeypatch.setattr(service, "is_warehouse_store", lambda n: n == "SHP")
    monkeypatch.setattr(sps, "read_warehouse_stock", lambda s: [])
    monkeypatch.setattr(repository, "replace_supplier_stock",
                        lambda *a: (_ for _ in ()).throw(AssertionError("must not push")))
    assert sps.push_tenant(None) == []


def test_only_listed_warehouses_are_pushed(monkeypatch):
    monkeypatch.setenv("LEGACY_STOCK_PUSH_SOURCES", "shp")
    assert sps._source_allowed("SHP") and not sps._source_allowed("MWH")
    monkeypatch.delenv("LEGACY_STOCK_PUSH_SOURCES")
    assert sps._source_allowed("MWH")


def test_loop_is_off_unless_enabled(monkeypatch):
    monkeypatch.delenv("LEGACY_STOCK_PUSH_ENABLED", raising=False)
    monkeypatch.setattr(sps, "_started", False)
    assert sps.start_background_loop() is False
