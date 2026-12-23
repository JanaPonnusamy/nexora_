"""Is a supplier-portal product the same as ours? Pure, DB-free.

The rules the 12-11 SMS nil-stock portal check settled on (same spirit as the
Stock Client's siteCheck.js): the brand (first word) must be equal, strengths
must agree (650 is not 500, 1.2KG is not 400GM), a different dosage form never
matches (CREAM is not TAB), and short variant words (D, MR, SP, DSR, PLUS,
FORTE ...) must be the same. Pack counts (10S, 15'S) are ignored.

same_product() -> None (a different product) or a score: 95+ exact, 80-94 close
(e.g. one name gives no strength). same_brand() says whether a non-matching row
is at least the same brand (shown as "other strength / variant").
"""
from __future__ import annotations

import re

FAMILY = {
    "TAB": "TAB", "TABS": "TAB", "TABLET": "TAB", "TABLETS": "TAB", "DT": "TAB",
    "CAP": "CAP", "CAPS": "CAP", "CAPSULE": "CAP", "CAPSULES": "CAP", "SOFTCAPS": "CAP", "SOFTGEL": "CAP",
    "SYP": "LIQ", "SYRUP": "LIQ", "SUSP": "LIQ", "SUS": "LIQ", "SUSPENSION": "LIQ", "SUSPEN": "LIQ", "LIQ": "LIQ",
    "LIQUID": "LIQ", "ORAL": "LIQ",
    "INJ": "INJ", "INJECTION": "INJ", "INFUSION": "INJ", "VIAL": "INJ",
    "CREAM": "TOP", "CRM": "TOP", "OINT": "TOP", "OINTMENT": "TOP", "GEL": "TOP", "LOTION": "TOP", "LOT": "TOP",
    "LOTN": "TOP", "LOTIN": "TOP",
    "DROPS": "DROP", "DROP": "DROP", "E/D": "DROP", "ED": "DROP",
    "SOAP": "SOAP", "SHAMPOO": "SHAMPOO", "SPRAY": "SPRAY", "POWDER": "PWD", "PWD": "PWD", "SACHET": "SACHET",
    "STRIP": "STRIP", "STRIPS": "STRIP",
}
NOISE = {"MG", "ML", "GM", "GMS", "G", "KG", "MCG", "IU", "S", "NO", "NOS", "X", "OF", "THE", "AND", "N", "W/V", "W/W",
         "PCS", "PC", "NEW", "1NO", "EACH", "WITH", "FOR", "PACK", "BOTTLE", "TUBE", "BOX", "STAGE", "JAR", "TIN",
         "REFILL", "REF", "PACKET", "POUCH"}
KEEP_SOFT = {"PLUS", "FORTE", "JUNIOR", "KID", "KIDS", "ACTIVE", "MAX", "GOLD", "LITE", "ULTRA", "PRO", "DS", "SR", "CR",
             "XR", "OD", "ER", "MR", "SP", "AM", "LS", "NT", "TH", "AQ", "AA", "XL", "LZ", "DX", "LA", "CT", "HS", "PD",
             "BABY"}


def _tokens(name):
    s = (name or "").upper().replace("`", "'").replace("’", "'")
    s = re.sub(r"(\d)'S\b", r"\1S", s)
    s = re.sub(r"[^A-Z0-9.%/+'\s-]", " ", s)
    s = re.sub(r"(?<!\d)\.|\.(?!\d)", " ", s)        # keep 0.5 / 1.25, split TAB.10'S
    s = re.sub(r"(?<=[A-Z])-(?=[A-Z0-9])|(?<=[0-9])-(?=[A-Z])", " ", s)
    return [t.strip(".-'/") for t in s.split() if t.strip(".-'/")]


def parse(name):
    t = _tokens(name)
    brand = re.sub(r"[^A-Z0-9]", "", t[0]) if t else ""
    nums, forms, variant = set(), set(), set()
    for w in t[1:]:
        if re.fullmatch(r"\d+S", w) or re.fullmatch(r"\d+X\d+(ML|S)?", w) or re.fullmatch(r"\d+'?S", w):
            continue                                    # pack count (10S, 15'S, 5X1ML)
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(%|MG|ML|GM|GMS|G|KG|MCG|IU|L|LTR|M)?", w)
        if m:
            v = float(m.group(1))
            nums.add(round(v * 1000 if m.group(2) == "KG" else v, 3))
            continue
        m = re.fullmatch(r"(\d+(?:\.\d+)?)(MG|ML|GM|G)?/(\d+(?:\.\d+)?)(MG|ML|GM|G)?", w)
        if m:
            nums.update({float(m.group(1)), float(m.group(3))})
            continue
        if w in FAMILY:
            forms.add(FAMILY[w])
            continue
        if w in NOISE:
            continue
        variant.add(re.sub(r"[^A-Z0-9+]", "", w))
    variant.discard("")
    m = re.fullmatch(r"([A-Z]+?)(\d+(?:\.\d+)?)", brand)   # DOLO650, PAN40 -> brand + strength
    if m and len(m.group(1)) >= 3:
        brand = m.group(1)
        nums.add(float(m.group(2)))
    return {"brand": brand, "nums": nums, "forms": forms, "variant": variant}


def _critical(v):
    return {w for w in v if len(w) <= 3 or w in KEEP_SOFT}


def same_brand(ours, theirs):
    a, b = parse(ours)["brand"], parse(theirs)["brand"]
    return bool(a) and a == b


def same_product(ours, theirs):
    """None = a different product; else a score (95+ exact, 80-94 close)."""
    src, tgt = parse(ours), parse(theirs)
    if not src["brand"] or src["brand"] != tgt["brand"]:
        return None
    if src["forms"] and tgt["forms"] and not (src["forms"] & tgt["forms"]):
        return None
    if _critical(src["variant"]) != _critical(tgt["variant"]):
        return None
    sn, tn = src["nums"], tgt["nums"]
    if sn and tn and not (sn <= tn or tn <= sn):
        return None
    s = 50.0
    if sn and tn:
        s += 30 * len(sn & tn) / len(sn | tn)
    elif sn or tn:
        s += 5          # one side silent on strength -- weaker
    else:
        s += 20
    soft_s, soft_t = src["variant"] - _critical(src["variant"]), tgt["variant"] - _critical(tgt["variant"])
    s += 20 * len(soft_s & soft_t) / len(soft_s | soft_t) if (soft_s or soft_t) else 20
    if src["forms"] and src["forms"] == tgt["forms"]:
        s += 5
    return s
