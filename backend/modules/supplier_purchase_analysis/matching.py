"""Warehouse product -> the same product in each retail store, for Supplier
Purchase Analysis. Product codes are store-local, so the list and the product
detail both resolve through here, in this order (first hit wins per store):

  mapped     dbo.product_mapping, either direction: APPROVED/AUTO, or PENDING
             whose target code IS the source code (the chain's shared product
             master -- same rule as repository.supplier_bridge_targets); an
             unapproved one across a different form, strength or volume is
             not trusted (owner 2026-12-23: AUTO mapped KETOFLY SOAP to NMS's
             KETOFLY TAB, so its rate and sales came from the tablet)
  name       same normalised name (rate_analysis.norm_key)
  fuzzy      a) the same core words once pack counts ("10'S") and form words
                are ignored, unique in the store; or
             b) product-mapping score >= FUZZY_MIN_SCORE with a clear lead and
                no short variant word on one side only (LB, D, SP, MR...)
             -- either way never across a different strength, volume or form
                (AZICUN 250 is not AZICUN 500, an ointment is not a cream),
                and b) only for the same brand word (one typo allowed) and an
                MRP within FUZZY_MAX_MRP_GAP: LULIMAX CREAM is not LULICAN
                CREAM (owner 2026-12-22, "miss matched product in NMA").

The tenant has ~215k retail products; holding them in memory costs ~300 MB,
too much next to SQL Server Express on the HO. Instead temp tables (#wc / #ws
/ #rc / #pf) pull just the candidates -- the mapped codes and the products
whose name starts like the warehouse product's -- and the matching runs on
those. Each product's result is cached for MATCH_TTL."""

import re
import threading
from time import monotonic

from config.database import get_connection
from modules.product_mapping import service as mapping_service
from modules.rate_analysis.service import norm_key

MATCH_TTL = 15 * 60
FUZZY_MIN_SCORE = 78.0
FUZZY_MIN_LEAD = 4.0
PREFIX_LEN = 3
FUZZY_MAX_MRP_GAP = 0.30

_lock = threading.Lock()
_matches = {}    # (tenant, WH, wh_code) -> (expires, {STORE_ID: match})

_FORMS = {
    "TAB": "TAB", "TABS": "TAB", "TABLET": "TAB", "TABLETS": "TAB",
    "CAP": "CAP", "CAPS": "CAP", "CAPSULE": "CAP", "CAPSULES": "CAP",
    "SYP": "LIQ", "SYR": "LIQ", "SYRUP": "LIQ", "SUS": "LIQ", "SUSP": "LIQ", "SUSPENSION": "LIQ",
    "CREAM": "CREAM", "CRM": "CREAM",
    "OIN": "OINT", "OINT": "OINT", "OINTMENT": "OINT", "ONITMENT": "OINT", "OILMENT": "OINT", "OINMENT": "OINT",
    "GEL": "GEL", "LOTION": "LOTION", "SOAP": "SOAP", "SHAMPOO": "SHAMPOO",
    "DROP": "DROP", "DROPS": "DROP", "INJ": "INJ", "INJECTION": "INJ",
    "POWDER": "POWDER", "PWD": "POWDER", "SACHET": "SACHET", "SPRAY": "SPRAY",
}
_PACK_RE = re.compile(r"\b\d+\s*['\"]?\s*S\b")
_NUM_RE = re.compile(r"^(\d+(?:\.\d+)?)(MG|MCG|IU|G|GM|ML|L|KG)?$")
_VOLUME_UNITS = {"G": "G", "GM": "G", "ML": "ML", "L": "L", "KG": "KG"}


def _parts(name):
    """(core words, strengths, volumes, form class) of a product name."""
    s = _PACK_RE.sub(" ", (name or "").upper())
    core, strength, volume, form = set(), set(), set(), None
    for tok in re.sub(r"[^A-Z0-9.]", " ", s).split():
        tok = tok.strip(".")
        if not tok:
            continue
        if tok in _FORMS:
            form = form or _FORMS[tok]
            continue
        m = _NUM_RE.match(tok)
        if m:
            num = m.group(1).rstrip("0").rstrip(".") if "." in m.group(1) else m.group(1)
            unit = _VOLUME_UNITS.get(m.group(2))
            if unit:
                volume.add(num + unit)
            else:
                strength.add(num)
            continue
        core.add(tok)
    return frozenset(core), frozenset(strength), frozenset(volume), form


def _compatible(a, b):
    """No conflicting strength, volume or form (missing on one side is fine)."""
    for x, y in ((a[1], b[1]), (a[2], b[2])):
        if x and y and x != y:
            return False
    return not (a[3] and b[3] and a[3] != b[3])


def _prefix(name):
    """The SQL candidate key: the first PREFIX_LEN characters of the name."""
    return (name or "").strip().upper()[:PREFIX_LEN]


class Product:
    __slots__ = ("code", "name", "unit", "mrp", "active", "_parts")

    def __init__(self, code, name, unit, mrp, active):
        self.code, self.name, self.unit, self.mrp, self.active = code, name, unit, mrp, active
        self._parts = None

    @property
    def parts(self):
        if self._parts is None:
            self._parts = _parts(self.name)
        return self._parts


def _brand(name):
    words = re.sub(r"[^A-Z0-9]", " ", (name or "").upper()).split()
    return words[0] if words else ""


def _one_typo(a, b):
    """a == b, or one letter added, dropped or changed (EYRUMENTN ~ EYRUMENTIN)."""
    if a == b:
        return True
    if abs(len(a) - len(b)) > 1 or min(len(a), len(b)) < 5:
        return False
    if len(a) == len(b):
        return sum(x != y for x, y in zip(a, b)) == 1
    if len(a) > len(b):
        a, b = b, a
    i = 0
    while i < len(a) and a[i] == b[i]:
        i += 1
    return a[i:] == b[i + 1:]


def _best(rows):
    """Active first, then the newest code."""
    return sorted(rows, key=lambda r: (not r.active, -r.code))


def _fuzzy(name, mrp, candidates):
    src = _parts(name)
    # a) the same core words, unique among compatible products
    same = [r for r in candidates if src[0] and r.parts[0] == src[0] and _compatible(src, r.parts)]
    if same:
        exact = [r for r in same if r.parts[1:] == src[1:]]
        pool = exact or same
        if len({r.name.upper() for r in pool}) == 1:
            return _best(pool)
    # b) product-mapping score with a clear lead
    attrs = mapping_service.extract_medicine_attributes(name)
    s = {"normalized_name": mapping_service.normalize_product_name(name), "brand": attrs["brand"],
         "strength": attrs["strength"], "dosage_form": attrs["dosage_form"], "mrp": mrp}
    block = s["normalized_name"][:4]
    scored = []
    for r in candidates:
        t_norm = mapping_service.normalize_product_name(r.name)
        if t_norm[:4] != block:
            continue
        a = mapping_service.extract_medicine_attributes(r.name)
        t = {"normalized_name": t_norm, "brand": a["brand"], "strength": a["strength"],
             "dosage_form": a["dosage_form"], "mrp": r.mrp}
        scored.append((mapping_service.calculate_match_score(s, t)["total_score"], r))
    scored.sort(key=lambda x: -x[0])
    if not scored or scored[0][0] < FUZZY_MIN_SCORE:
        return None
    if len(scored) > 1 and scored[0][0] - scored[1][0] < FUZZY_MIN_LEAD:
        return None
    best = scored[0][1]
    if not _compatible(src, best.parts):
        return None
    if not _one_typo(_brand(name), _brand(best.name)):
        return None
    if mrp and best.mrp and abs(float(best.mrp) - float(mrp)) > FUZZY_MAX_MRP_GAP * max(float(best.mrp), float(mrp)):
        return None
    # A short word on one side only is a variant (LB, D, SP, MR, DS...):
    # EYRUMENTIN 625 LB is not EYRUMENTIN 625.
    if any(len(w) <= 3 for w in src[0] ^ best.parts[0]):
        return None
    return [best]


def _match(rows, method):
    best = rows[0]
    return {"product_code": best.code, "product_name": best.name,
            "sale_unit": best.unit, "codes": [(r.code, r.unit) for r in rows], "method": method}


def _product(row):
    _sid, code, name, unit, mrp, active = row
    return Product(int(code), name, float(unit or 1) or 1.0, float(mrp or 0), bool(active))


def _load(tenant_id, wh_store_id, wh_codes):
    """(warehouse products {code: Product}, mapped {wh_code: {STORE_ID: code}},
    candidates {STORE_ID: [Product]}) for these warehouse codes."""
    wh = str(wh_store_id).upper()
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.fast_executemany = True
        cur.execute("CREATE TABLE #wc (ProductCode INT PRIMARY KEY)")
        cur.executemany("INSERT INTO #wc VALUES (?)", [(c,) for c in sorted(wh_codes)])
        cur.execute(
            """SELECT CAST(p.store_id AS VARCHAR(36)), p.ProductCode, RTRIM(p.ProductName),
                      ISNULL(p.SaleUnit, 1), ISNULL(p.MRP, 0), CAST(ISNULL(p.isActive, 1) AS INT)
                 FROM #wc JOIN sync.Products p ON p.store_id = ? AND p.ProductCode = #wc.ProductCode""",
            wh_store_id)
        src = {int(r[1]): _product(r) for r in cur.fetchall()}

        # dbo.product_mapping, either direction (codes are VARCHAR there).
        cur.execute("CREATE TABLE #ws (code VARCHAR(50) COLLATE DATABASE_DEFAULT PRIMARY KEY)")
        cur.executemany("INSERT INTO #ws VALUES (?)", [(str(c),) for c in sorted(wh_codes)])
        cur.execute(
            """SELECT CAST(m.source_store_id AS VARCHAR(36)), m.source_product_code,
                      CAST(m.target_store_id AS VARCHAR(36)), m.target_product_code, m.status
                 FROM dbo.product_mapping m
                WHERE m.tenant_id = ? AND m.is_deleted = 0 AND m.target_product_code IS NOT NULL
                  AND ((m.source_store_id = ? AND m.source_product_code IN (SELECT code FROM #ws))
                    OR (m.target_store_id = ? AND m.target_product_code IN (SELECT code FROM #ws)))
                  AND (m.status IN ('APPROVED', 'AUTO')
                       OR (m.status = 'PENDING'
                           AND LTRIM(RTRIM(m.target_product_code)) = LTRIM(RTRIM(m.source_product_code))))
                ORDER BY CASE WHEN m.status IN ('APPROVED', 'AUTO') THEN 0 ELSE 1 END DESC, m.confidence ASC""",
            tenant_id, wh_store_id, wh_store_id)
        mapped = {c: {} for c in wh_codes}
        for src_sid, src_code, dst_sid, dst_code, status in cur.fetchall():
            try:
                src_code, dst_code = int(float(src_code)), int(float(dst_code))
            except (TypeError, ValueError):
                continue
            approved = (status or "").upper() == "APPROVED"
            # Later rows win: best status / highest confidence come last.
            if src_sid.upper() == wh and src_code in mapped:
                mapped[src_code][dst_sid.upper()] = (dst_code, approved)
            elif dst_sid.upper() == wh and dst_code in mapped:
                mapped[dst_code][src_sid.upper()] = (src_code, approved)

        # Candidates: every mapped code, plus the products whose name starts
        # like a warehouse product's (the name and fuzzy tiers).
        cur.execute("CREATE TABLE #rc (store_id UNIQUEIDENTIFIER, ProductCode INT, PRIMARY KEY (store_id, ProductCode))")
        pairs = sorted({(sid, code) for m in mapped.values() for sid, (code, _) in m.items()})
        if pairs:
            cur.executemany("INSERT INTO #rc VALUES (?, ?)", pairs)
        cur.execute(f"CREATE TABLE #pf (pfx VARCHAR({PREFIX_LEN}) COLLATE DATABASE_DEFAULT PRIMARY KEY)")
        prefixes = sorted({_prefix(p.name) for p in src.values() if _prefix(p.name)})
        if prefixes:
            cur.executemany("INSERT INTO #pf VALUES (?)", [(x,) for x in prefixes])
        cur.execute(
            f"""SELECT CAST(p.store_id AS VARCHAR(36)), p.ProductCode, RTRIM(p.ProductName),
                       ISNULL(p.SaleUnit, 1), ISNULL(p.MRP, 0), CAST(ISNULL(p.isActive, 1) AS INT)
                  FROM sync.Products p
                 WHERE p.tenant_id = ? AND p.store_id <> ? AND p.ProductName IS NOT NULL
                   AND (EXISTS (SELECT 1 FROM #rc WHERE #rc.store_id = p.store_id AND #rc.ProductCode = p.ProductCode)
                        OR ((ISNULL(p.isActive, 1) = 1 OR ISNULL(p.TotalStock, 0) <> 0)
                            AND UPPER(LEFT(LTRIM(p.ProductName), {PREFIX_LEN})) IN (SELECT pfx FROM #pf)))""",
            tenant_id, wh_store_id)
        candidates = {}
        for row in cur.fetchall():
            candidates.setdefault(row[0].upper(), []).append(_product(row))
    finally:
        conn.close()
    return src, mapped, candidates


def _retail_store_ids(tenant_id):
    conn = get_connection()
    try:
        cur = conn.cursor()
        cur.execute(
            """SELECT CAST(store_id AS VARCHAR(36)) FROM dbo.stores
                WHERE tenant_id = ? AND ISNULL(is_active, 1) = 1 AND ISNULL(is_warehouse, 0) = 0""",
            tenant_id)
        return [r[0].upper() for r in cur.fetchall()]
    finally:
        conn.close()


def resolve_many(tenant_id, wh_store_id, wh_codes, store_ids):
    """{wh_code: {STORE_ID: {product_code, product_name, sale_unit, codes, method}}}
    for warehouse products (codes = [(code, sale_unit)], every same-name
    duplicate for the name tier); a store with no match is left out."""
    tenant = str(tenant_id).upper()
    wh = str(wh_store_id).upper()
    wh_codes = {int(c) for c in wh_codes}
    found, missing = {}, set()
    now = monotonic()
    with _lock:
        for c in wh_codes:
            hit = _matches.get((tenant, wh, c))
            if hit and hit[0] > now:
                found[c] = hit[1]
            else:
                missing.add(c)
    if missing:
        src, mapped, candidates = _load(tenant_id, wh, missing)
        retail = [sid for sid in _retail_store_ids(tenant_id) if sid != wh]
        by_code = {sid: {r.code: r for r in rows} for sid, rows in candidates.items()}
        by_key = {}
        for sid, rows in candidates.items():
            idx = by_key.setdefault(sid, {})
            for r in rows:
                idx.setdefault(norm_key(r.name), []).append(r)
        built = {}
        for c in missing:
            p = src.get(c)
            out = {}
            for sid in retail:
                code, approved = mapped.get(c, {}).get(sid, (None, False))
                hit = by_code.get(sid, {}).get(code) if code is not None else None
                if hit and (approved or not p or _compatible(p.parts, hit.parts)):
                    out[sid] = _match([hit], "mapped")
                    continue
                if not p:
                    continue
                rows = candidates.get(sid, [])
                same = by_key.get(sid, {}).get(norm_key(p.name))
                if same:
                    out[sid] = _match(_best(same), "name")
                    continue
                fz = _fuzzy(p.name, p.mrp, rows)
                if fz:
                    out[sid] = _match(fz, "fuzzy")
            built[c] = out
        with _lock:
            expires = monotonic() + MATCH_TTL
            for c, out in built.items():
                _matches[(tenant, wh, c)] = (expires, out)
            if len(_matches) > 20000:
                now = monotonic()
                for k in [k for k, (exp, _) in _matches.items() if exp <= now]:
                    _matches.pop(k, None)
        found.update(built)
    wanted = {str(s).upper() for s in store_ids}
    return {c: {sid: m for sid, m in out.items() if sid in wanted} for c, out in found.items()}


def resolve(tenant_id, wh_store_id, wh_code, store_ids):
    """resolve_many for one warehouse product: {STORE_ID: match}."""
    return resolve_many(tenant_id, wh_store_id, [wh_code], store_ids)[int(wh_code)]


def clear():
    with _lock:
        _matches.clear()
