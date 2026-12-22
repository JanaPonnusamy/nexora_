"""Supplier Purchase Analysis fuzzy tier: real NMW -> branch name pairs."""

from modules.supplier_purchase_analysis.matching import Product, _compatible, _fuzzy, _parts


def _rows(*names):
    return [Product(i + 1, n, 1.0, 0.0, True) for i, n in enumerate(names)]


def _pick(name, *candidates, mrp=0.0):
    hit = _fuzzy(name, mrp, _rows(*candidates))
    return hit[0].name if hit else None


def test_pack_counts_and_form_words_are_ignored():
    assert _pick("ERYMONT BL  TAB", 'ERYMONT BL 10"S', "ERYMOX 500MG") == 'ERYMONT BL 10"S'
    assert _pick("ERYCOLD A  TAB", 'ERYCOLD A 10"S', "ERYCOLD DS 60ML SYP") == 'ERYCOLD A 10"S'
    assert _pick("EYRUMENTIN 625MG LB TAB", "EYRUMENTIN  LB 625MG") == "EYRUMENTIN  LB 625MG"


def test_other_strength_form_or_variant_is_never_matched():
    assert _pick("AZICUN 250MG  TAB", "AZICUN 500MG TAB", "AZICIP 500MG") is None
    assert _pick("ERYDERM 3 ONITMENT", "ERYDERM 3 CREAM  15GM", "ERYDOX 100 LB  CAP") is None
    assert _pick("EYRUMENTIN 625MG LB TAB", "EYRUMENTIN 625MG TAB", "EYRUDINE OIN 15GM") is None
    assert _pick("ERYCID MANGO FLAVOUR 170ML", "ERYCID MINT SF SYP 170ML", "ERYCID ELACHI SF SYP 170ML") is None


def test_misspelt_form_still_matches_by_score():
    assert _pick("ERYDERM 3 ONITMENT", "ERYDERM 3 OINMENT", "ERYDOX 100 LB") == "ERYDERM 3 OINMENT"
    assert _pick("MUPIRUS CREAM 5GM", "MUPIRUSS CREAM 5GM", "MUPISOFT 5 GM") == "MUPIRUSS CREAM 5GM"


def test_parts_and_compatibility():
    core, strength, volume, form = _parts("ERYKET K6 CREAM 15GM")
    assert core == {"ERYKET", "K6"} and volume == {"15G"} and form == "CREAM" and not strength
    assert _compatible(_parts("ERYPAR 250 SUS"), _parts("ERYPAR 250MG SYP"))
    assert not _compatible(_parts("ERYPAR 250 SUS"), _parts("ERYPAR 650MG TAB"))


def test_other_brand_or_far_mrp_is_never_matched():
    # owner 2026-12-22: NMW LULIMAX CREAM was shown as NMA's LULICAN CREAM.
    assert _pick("LULIMAX CREAM 20GM", "LULICAN CREAM 20GM", "LULIFIN CREAM 30GM") is None
    hit = _fuzzy("MUPIRUS CREAM 5GM", 120.0, [Product(1, "MUPIRUSS CREAM 5GM", 1.0, 60.0, True)])
    assert hit is None
