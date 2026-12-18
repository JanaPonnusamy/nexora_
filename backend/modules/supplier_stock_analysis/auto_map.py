"""Auto-map a supplier's unmapped stock lines to the store's products, right
after an import (owner 2026-12-14: "write one engine, when import that time
automatically").

Suppliers renumber their product codes (SMMAM and THANTHAI both did in
2026-12), so a fresh import lands with every renumbered line unmapped and
out of Live Stock until someone maps them by hand.  This maps only the
lines that are certain -- the same rules used for the hand mapping of
2026-12-14 -- and leaves the rest for the operator:

  * the supplier name is cleaned of offer text ("(10+2) (12%) ~", "#", "@")
    and compared by ``norm_key`` (rate_analysis);
  * exactly one store product with that key -> mapped ("name");
  * else exactly one product that SupplierProductMatch already ties an
    equal name to, for any supplier of this store, whose name carries every
    distinctive word of the supplier's -> mapped ("history");
  * never when the pack sizes differ (75GM vs 60GM, from the name or the
    packing column), or the form differs (SYP vs TAB, GEL vs CAP).  A liquid
    or topical line whose product name carries no form needs the same pack
    size in the product name ("CYCLOPAM SYP 60ML" never goes to "CYCLOPAM"),
    and a multipack ("TEDIBAR-2*75GM") only matches a multipack.

Mappings are written like a manual confirm (repository.upsert_mapping): one
row in the store's sync.SupplierProductMatch and in the central
SupplierProductMatch (UserName = MAPPED_BY), then SupplierStock is
re-stamped.  Existing matches are never changed.  ``SUPPLIER_AUTO_MAP=0``
turns it off.
"""

import logging
import os
import re

from rapidfuzz import fuzz

from config.database import get_connection
from modules.legacy_order import database as legacy_database
from modules.rate_analysis.service import norm_key
from modules.supplier_stock_analysis import repository

log = logging.getLogger(__name__)

MAPPED_BY = "AUTO MAP (import)"

_OFFER_TEXT = re.compile(r"\([^)]*\)|[~#@*]")
_PACK = re.compile(r"(\d+(?:\.\d+)?)\s*(GMS?|G|ML|KG|LTR|L)\b")
_PACK_UNIT = {"GM": "G", "GMS": "G", "G": "G", "ML": "ML", "KG": "KG", "LTR": "L", "L": "L"}
_FORMS = (
    ("solid", r"TABLETS?|TABS?|CAPSULES?|CAPS?|CAPTAB"),
    ("liquid", r"SYRUP|SYP|SYR|SUSP\w*|LIQUID|DRY\s*SYP|ELIXIR|SOLUTION|ORAL\s*SOL"),
    ("drops", r"DROPS?|E/D|EYE|EAR|NASAL"),
    ("injection", r"INJ\w*|AMPS?|AMPOULES?|VIALS?|CART\w*|CATRIDGE|PEN|FLEXPEN|SOLOSTAR|FLEXTOUCH|\d+\s*IU"),
    ("topical", r"CREAM|GEL|OINT\w*|LOTION|PASTE|SOAP|SHAMPOO|SPRAY|POWDER|SACHETS?|FACE\s*WASH"),
    ("inhaler", r"INH|INHALERS?|RESP|RESPULES?|ROTACAPS?"),
)
# "TEDIBAR-2*75GM SOAP", "MEDIMIX 125GM*3": a multipack is never the single pack.
_MULTIPACK = re.compile(r"\d\s*[*X]\s*\d")
# Words that never tell two products apart (form, unit, filler) -- skipped by
# _same_words, which keeps a history hit from dropping a variant word
# ("DELETUS-D PLUS SYRUP" is not "DELETUS D 100ML").
_PLAIN_WORDS = {
    "TAB", "TABS", "TABLET", "TABLETS", "CAP", "CAPS", "CAPSULE", "CAPSULES", "CAPTAB", "SYP", "SYR", "SYRUP",
    "SUSP", "SUSPENSION", "LIQUID", "DRY", "INJ", "INJECTION", "AMP", "AMPS", "VIAL", "VIALS", "CART",
    "CARTRIDGE", "CATRIDGE", "CREAM", "GEL", "OINT", "OINTMENT", "LOTION", "PASTE", "SOAP", "POWDER", "SACHET",
    "SACHETS", "GRANULES", "INH", "INHALER", "RESP", "RESPULES", "DROP", "DROPS", "EYE", "EAR", "MG", "MCG", "ML", "GM",
    "GMS", "IU", "KG", "LTR", "MEDICATED", "NEW", "ADV", "ADVANCE", "AYURVED", "AYURVEDIC", "MRP", "MIN", "ND", "NU",
}
_FORM_RE = [(name, re.compile(rf"\b(?:{pattern})\b")) for name, pattern in _FORMS]


def enabled():
    return os.getenv("SUPPLIER_AUTO_MAP", "1").strip() not in ("0", "false", "False", "")


def clean_name(name):
    return re.sub(r"\s+", " ", _OFFER_TEXT.sub(" ", name or "")).strip()


def pack_sizes(*texts):
    found = set()
    for text in texts:
        for qty, unit in _PACK.findall((text or "").upper()):
            found.add((float(qty), _PACK_UNIT[unit]))
    return found


def form_of(name):
    upper = (name or "").upper()
    for form, pattern in _FORM_RE:
        if pattern.search(upper):
            return form
    return None


def compatible(supplier_name, packing, product_name):
    """False when the product can't be this supplier line: a different pack
    size, a single vs a multipack, or a different form."""
    if bool(_MULTIPACK.search((supplier_name or "").upper())) != bool(_MULTIPACK.search((product_name or "").upper())):
        return False
    s_pack = pack_sizes(supplier_name, packing)
    p_pack = pack_sizes(product_name)
    if s_pack and p_pack and not (s_pack & p_pack):
        return False
    s_form, p_form = form_of(supplier_name), form_of(product_name)
    if s_form == "solid" and any(unit in ("ML", "L") for _, unit in p_pack):
        return False  # "TRIZ TAB" is not "TRIZ 60 ML"
    if s_form and p_form:
        return s_form == p_form
    if s_form and s_form != "solid":
        # "CYCLOPAM SYP" vs a bare "CYCLOPAM" (the tablet): only with the same pack size.
        return bool(s_pack & p_pack)
    return True


def _same_words(supplier_name, product_name):
    """Both names carry the same distinctive words, allowing a spelling slip
    (PROXYON / PROXYVON): "STORVA GOLD" is not "STORVA TRIO (GOLD)"."""
    def words(text):
        text = clean_name(re.sub(r"\[[^]]*\]", " ", (text or "").upper())).replace("+", " PLUS ")
        return [w for w in re.findall(r"[A-Z]{2,}", text) if w not in _PLAIN_WORDS]

    def covered(these, those):
        return all(any(fuzz.ratio(w, t) >= 80 for t in those) for w in these)
    ours, theirs = words(supplier_name), words(product_name)
    return covered(ours, theirs) and covered(theirs, ours)


def propose(lines, products, history):
    """lines: [(supplier_product_code, name, packing)]; products: {code: name};
    history: [(supplier_product_name, product_code)].
    Returns {supplier_product_code: (product_code, how)} for the certain ones."""
    by_key, hist_key = {}, {}
    for code, name in products.items():
        by_key.setdefault(norm_key(name), set()).add(code)
    for name, code in history:
        if code in products:
            hist_key.setdefault(norm_key(clean_name(name)), set()).add(code)
    out = {}
    for sp_code, name, packing in lines:
        clean = clean_name(name)
        key = norm_key(clean)
        if not key:
            continue
        for how, pool in (("name", by_key), ("history", hist_key)):
            hits = [c for c in pool.get(key, ()) if compatible(clean, packing, products[c])
                    and (how == "name" or _same_words(clean, products[c]))]
            if len(hits) == 1:
                out[sp_code] = (hits[0], how)
                break
            if hits:
                break  # ambiguous: leave it for the operator
    return out


def _unmapped_lines(cur, store_code, supplier_code):
    return cur.execute(
        "SELECT RTRIM(supplierproductcode), RTRIM(supplierproductname), RTRIM(packing) "
        "FROM SupplierStock WHERE storename = ? AND suppliercode = ? "
        "AND NULLIF(LTRIM(RTRIM(StoreProductCode)), '') IS NULL",
        (store_code, supplier_code),
    ).fetchall()


def _store_products(tenant_id, store_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            "SELECT ProductCode, RTRIM(ProductName) FROM sync.Products "
            "WHERE tenant_id = ? AND store_id = ? AND ProductCode IS NOT NULL AND ProductName IS NOT NULL",
            (tenant_id, store_id),
        )
        return {int(code): name for code, name in cur.fetchall()}
    finally:
        conn.close()


def _write(tenant_id, store_id, store_code, supplier_code, names, mapped):
    conn = get_connection()
    try:
        cur = conn.cursor()
        for sp_code, (product_code, _) in mapped.items():
            cur.execute(
                "IF NOT EXISTS (SELECT 1 FROM sync.SupplierProductMatch WHERE tenant_id = ? AND store_id = ? "
                "  AND CAST(SupplierCode AS VARCHAR(100)) = ? AND CAST(SupplierProductCode AS VARCHAR(100)) = ?) "
                "INSERT INTO sync.SupplierProductMatch (store_id, tenant_id, SupplierCode, SupplierProductCode, "
                "  SupplierProductName, ProductCode, UserName, LastModifiedDate, IsActive) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, GETDATE(), 1)",
                (tenant_id, store_id, supplier_code, sp_code,
                 store_id, tenant_id, supplier_code, sp_code, names[sp_code], product_code, MAPPED_BY),
            )
        conn.commit()
    finally:
        conn.close()
    with legacy_database.get_central_connection() as central:
        cur = central.cursor()
        for sp_code, (product_code, _) in mapped.items():
            cur.execute(
                "UPDATE SupplierProductMatch SET ProductCode = ?, SupplierProductName = ?, UserName = ?, "
                "LastModifiedDate = GETDATE(), IsActive = 1 "
                "WHERE StoreName = ? AND SupplierCode = ? AND SupplierProductCode = ? AND ProductCode IS NULL",
                (product_code, names[sp_code], MAPPED_BY, store_code, supplier_code, sp_code),
            )
            cur.execute(
                "IF NOT EXISTS (SELECT 1 FROM SupplierProductMatch WHERE StoreName = ? AND SupplierCode = ? "
                "  AND SupplierProductCode = ?) "
                "INSERT INTO SupplierProductMatch (StoreName, SupplierCode, SupplierProductCode, "
                "  SupplierProductName, ProductCode, UserName, LastModifiedDate, IsActive) "
                "VALUES (?, ?, ?, ?, ?, ?, GETDATE(), 1)",
                (store_code, supplier_code, sp_code,
                 store_code, supplier_code, sp_code, names[sp_code], product_code, MAPPED_BY),
            )
        central.commit()
    repository.backfill_store_product_codes(tenant_id, store_id, supplier_code)


def auto_map_after_import(tenant_id, store_id, supplier_code, dry_run=False):
    """Map what is certain among this store+supplier's unmapped stock lines.
    Never raises: an import must not fail because of the auto-map."""
    supplier_code = str(supplier_code).strip()
    result = {"auto_mapped": 0, "still_unmapped": 0}
    if not enabled():
        return result
    try:
        store_code = repository._store_code(tenant_id, store_id)
        if not store_code:
            return result
        with legacy_database.get_central_connection() as central:
            cur = central.cursor()
            lines = _unmapped_lines(cur, store_code, supplier_code)
            result["still_unmapped"] = len(lines)
            if not lines:
                return result
            history = [(name, int(code)) for name, code in cur.execute(
                "SELECT RTRIM(SupplierProductName), ProductCode FROM SupplierProductMatch "
                "WHERE StoreName = ? AND ProductCode IS NOT NULL AND SupplierProductName IS NOT NULL",
                (store_code,),
            ).fetchall()]
        mapped = propose(lines, _store_products(tenant_id, store_id), history)
        result["auto_mapped"] = len(mapped)
        result["still_unmapped"] = len(lines) - len(mapped)
        if dry_run:
            result["proposed"] = mapped
        elif mapped:
            names = {code: (name or "")[:250] for code, name, _ in lines}
            _write(tenant_id, store_id, store_code, supplier_code, names, mapped)
            log.info("supplier auto-map %s/%s: %d of %d unmapped lines mapped",
                     store_code, supplier_code, len(mapped), len(lines))
    except Exception:
        log.exception("supplier auto-map failed for store %s supplier %s", store_id, supplier_code)
    return result
