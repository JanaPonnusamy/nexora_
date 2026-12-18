"""Supplier offer files: txt (tab / | / ; / comma / fixed-width), csv or Excel.

Every supplier sends a different layout, so the header row is found automatically, each column gets a guessed
field, and the purchase manager can change the mapping before importing. A combined scheme cell like
"10+1" / "10 F 1" is split into base + free.
"""
from __future__ import annotations

import csv
import io
import re

import pandas as pd

from modules.procurement.supplier_stock_import import looks_total_row, parse_scheme
from modules.supplier_offers import repository as repo

FIELDS = [
    {"value": "product_name", "label": "Product name", "mandatory": True},
    {"value": "scheme", "label": "Offer (e.g. 10+1)", "mandatory": False},
    {"value": "base_qty", "label": "Offer buy qty", "mandatory": False},
    {"value": "free_qty", "label": "Offer free qty", "mandatory": False},
    {"value": "mrp", "label": "MRP", "mandatory": False},
    {"value": "ptr", "label": "PTR / rate", "mandatory": False},
    {"value": "net_rate", "label": "Net rate", "mandatory": False},
    {"value": "supplier_stock", "label": "Stock", "mandatory": False},
    {"value": "product_code", "label": "Supplier product code", "mandatory": False},
    {"value": "valid_to", "label": "Valid till", "mandatory": False},
]
_GUESS = [
    ("product_name", r"^(product|item|description|name|medicine|particulars)"),
    ("scheme", r"(scheme|offer|deal|sch\b|bonus)"),
    ("free_qty", r"^free"),
    ("base_qty", r"(buy|base|sch ?qty|min ?qty)"),
    ("mrp", r"^mrp"),
    ("net_rate", r"(net|landing)"),
    ("ptr", r"(ptr|rate|price|pts)"),
    ("supplier_stock", r"(stock|qty|quantity|avail|bal)"),
    ("product_code", r"(code|id)$"),
    ("valid_to", r"(valid|till|upto|expiry date|to date)"),
]
_HEADER_WORDS = re.compile(r"product|item|name|mrp|scheme|offer|free|rate|ptr|stock|qty|pack|deal|description", re.I)


def _rows_from_text(raw: bytes):
    text = raw.decode("utf-8-sig", errors="replace")
    lines = [ln for ln in text.splitlines() if ln.strip()]
    for delim in ("\t", "|", ";", ","):
        counts = [ln.count(delim) for ln in lines[:50]]
        if counts and sum(c >= 2 for c in counts) >= max(1, len(counts) // 2):
            return [[c.strip() for c in row] for row in csv.reader(io.StringIO("\n".join(lines)), delimiter=delim)]
    # fixed width: columns are separated by 2+ spaces
    return [[c.strip() for c in re.split(r"\s{2,}", ln.strip())] for ln in lines]


def read_matrix(raw: bytes, filename: str):
    ext = (filename or "").lower().rsplit(".", 1)[-1]
    if ext in ("xlsx", "xls", "xlsm"):
        df = pd.read_excel(io.BytesIO(raw), header=None, dtype=str)
        return [["" if pd.isna(v) else str(v).strip() for v in row] for row in df.values.tolist()]
    return _rows_from_text(raw)


def _header_index(matrix):
    for i, row in enumerate(matrix[:40]):
        hits = sum(bool(_HEADER_WORDS.search(str(c))) for c in row if str(c).strip())
        if hits >= 2:
            return i
    return 0


def guess_mapping(headers):
    out, used = {}, set()
    for field, rx in _GUESS:
        for i, h in enumerate(headers):
            if i in used or not str(h).strip():
                continue
            if re.search(rx, str(h).strip(), re.I):
                out[field] = i
                used.add(i)
                break
    return out


def preview(raw: bytes, filename: str):
    matrix = read_matrix(raw, filename)
    if not matrix:
        return {"headers": [], "rows": [], "mapping": {}, "fields": FIELDS, "row_count": 0}
    h = _header_index(matrix)
    width = max(len(r) for r in matrix[h:h + 200])
    headers = [(matrix[h][i] if i < len(matrix[h]) else "") or f"Column {i + 1}" for i in range(width)]
    body = [r + [""] * (width - len(r)) for r in matrix[h + 1:]]
    return {"headers": headers, "rows": body[:25], "mapping": guess_mapping(headers), "fields": FIELDS,
            "row_count": len(body), "header_row": h + 1}


def _num(v):
    try:
        return float(str(v).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def _date(v):
    d = pd.to_datetime(v, errors="coerce", dayfirst=True)
    return None if pd.isna(d) else d.date()


def parse_offers(raw: bytes, filename: str, mapping: dict, supplier_code: str, supplier_name: str):
    """Rows with a usable offer (base > 0, 0 < free <= base) as dicts for repository.replace_offers."""
    matrix = read_matrix(raw, filename)
    h = _header_index(matrix)
    get = lambda row, f: row[int(mapping[f])] if f in mapping and mapping[f] not in (None, "") and int(mapping[f]) < len(row) else None
    out, skipped = [], 0
    for row in matrix[h + 1:]:
        name = str(get(row, "product_name") or "").strip()
        if not name or looks_total_row(get(row, "product_code") or name):
            skipped += 1
            continue
        base, free = _num(get(row, "base_qty")), _num(get(row, "free_qty"))
        if not (base and free):
            b2, f2 = parse_scheme(get(row, "scheme"))
            if b2 and f2:
                base, free = float(b2), float(f2)
            elif free and not base:
                base = _num(get(row, "scheme"))
        if not base or not free or free <= 0 or free > base:
            skipped += 1
            continue
        ptr, net = _num(get(row, "ptr")), _num(get(row, "net_rate"))
        if net is None and ptr:
            net = ptr * base / (base + free)
        out.append(dict(supplier_code=supplier_code, supplier_name=supplier_name, product_name=name[:300], product_key=repo.product_key(name),
                        store_code=None, product_code=(str(get(row, "product_code") or "").strip() or None), mrp=_num(get(row, "mrp")),
                        ptr=ptr, net_rate=net, base_qty=base, free_qty=free, supplier_stock=_num(get(row, "supplier_stock")),
                        offer_date=pd.Timestamp.today().date(), valid_to=_date(get(row, "valid_to")), source_ref=(filename or "")[:160]))
    return out, skipped
