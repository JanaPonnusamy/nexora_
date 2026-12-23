from modules.legacy_order import portal_match as pm


def test_same_product_across_portal_spellings():
    assert pm.same_product("DOLO 650 TAB", "DOLO 650MG TABS 15'S") >= 95
    assert pm.same_product("DOLO 650 TAB", "DOLO -650MG") >= 80
    assert pm.same_product("PANTOCID DSR CAP", "PANTOCID-DSR CAP 15`S") >= 95
    assert pm.same_product("NOXA CREAM 5G", "NOXA CREAM. 5GM") >= 95


def test_different_strength_form_or_variant_is_not_the_same_product():
    assert pm.same_product("DOLO 650 TAB", "DOLO 1000MG TAB") is None
    assert pm.same_product("PANTOCID DSR CAP", "PANTOCID 40MG TAB") is None
    assert pm.same_product("NOXA CREAM 5G", "NOXA CREAM 10GM") is None
    assert pm.same_product("KETOKEM SOAP 75G", "KETOKEM-CT SOAP 75GM") is None
    assert pm.same_product("DOLO 650 TAB", "DOLOPAR 650MG TAB") is None


def test_same_brand_is_reported_separately():
    assert pm.same_brand("PANTOCID DSR CAP", "PANTOCID 40MG TAB")
    assert not pm.same_brand("DOLO 650 TAB", "DOLOPAR 650MG TAB")
