"""Local parser for tabular PO uploads (CSV / XLSX / TXT).

Extracts rows into the PO dict shape used by PurchaseOrderListCreateView._parse:
    {"po_number": ..., "supplier": {...}, "items": [{sku_code, name,
    expected_qty, unit, expected_exp, ...}], "notes": ...}

No third-party deps — CSV via stdlib, XLSX via zipfile + ElementTree.
"""

import csv
import io
import logging
import re
import zipfile
import xml.etree.ElementTree as ET

logger = logging.getLogger(__name__)

TABULAR_EXTENSIONS = (".csv", ".xlsx", ".txt")
TABULAR_TYPES = (
    "text/csv",
    "text/plain",
    "application/vnd.ms-excel",
    "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
)


def is_tabular(filename: str, content_type: str) -> bool:
    name = (filename or "").lower()
    ctype = (content_type or "").lower()
    return (
        name.endswith(TABULAR_EXTENSIONS)
        or ctype in TABULAR_TYPES
        or "spreadsheetml" in ctype
    )


def parse_upload(file_bytes: bytes, filename: str, content_type: str = "") -> dict:
    """Return a parsed-PO dict, or {} if the file has no usable rows."""
    try:
        if (filename or "").lower().endswith(".xlsx") or "spreadsheetml" in (content_type or "").lower():
            rows = _xlsx_rows(file_bytes)
        else:
            rows = _text_rows(file_bytes)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Tabular PO parse failed for %s: %s", filename, exc)
        return {}
    return _rows_to_po(rows, filename)


# ---------------------------------------------------------------------------
# Row extraction
# ---------------------------------------------------------------------------

def _text_rows(file_bytes: bytes) -> list:
    text = None
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            text = file_bytes.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        return []
    sample = text[:4096]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    return [r for r in csv.reader(io.StringIO(text), dialect) if any((c or "").strip() for c in r)]


def _xlsx_rows(file_bytes: bytes) -> list:
    ns = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    with zipfile.ZipFile(io.BytesIO(file_bytes)) as zf:
        shared = []
        if "xl/sharedStrings.xml" in zf.namelist():
            root = ET.fromstring(zf.read("xl/sharedStrings.xml"))
            for si in root.iter(f"{ns}si"):
                shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t") or t.tag == "t"))
        sheet_name = "xl/worksheets/sheet1.xml"
        if sheet_name not in zf.namelist():
            sheets = [n for n in zf.namelist() if n.startswith("xl/worksheets/") and n.endswith(".xml")]
            if not sheets:
                return []
            sheet_name = sorted(sheets)[0]
        root = ET.fromstring(zf.read(sheet_name))

    rows = []
    for row in root.iter(f"{ns}row"):
        cells = []
        for c in row.iter(f"{ns}c"):
            ref = c.get("r", "")
            idx = _col_index(ref)
            while len(cells) <= idx:
                cells.append("")
            ctype = c.get("t", "")
            if ctype == "s":
                v = c.find(f"{ns}v")
                try:
                    cells[idx] = shared[int(v.text)] if v is not None and v.text else ""
                except (ValueError, IndexError):
                    cells[idx] = ""
            elif ctype == "inlineStr":
                is_el = c.find(f"{ns}is")
                cells[idx] = "".join(t.text or "" for t in is_el.iter() if t.tag.endswith("}t") or t.tag == "t") if is_el is not None else ""
            else:
                v = c.find(f"{ns}v")
                cells[idx] = (v.text or "") if v is not None else ""
        rows.append(cells)
    return [r for r in rows if any((c or "").strip() for c in r)]


def _col_index(ref: str) -> int:
    letters = re.match(r"[A-Za-z]+", ref or "")
    if not letters:
        return 0
    n = 0
    for ch in letters.group(0).upper():
        n = n * 26 + (ord(ch) - 64)
    return max(n - 1, 0)


# ---------------------------------------------------------------------------
# Row → PO dict
# ---------------------------------------------------------------------------

_SKU_PAT = re.compile(r"\bsku\b|code|material|item\s*code", re.I)
_NAME_PAT = re.compile(r"\bitem\b|\bname\b|description|product|goods", re.I)
_QTY_PAT = re.compile(r"expected|qty|quantity|units|\bcount\b|received", re.I)
_EXP_PAT = re.compile(r"\bexp\b|expiry|expiration|best\s*before|\bmfg\b|manufact", re.I)


def _find_col(header: list, pat: re.Pattern) -> int:
    for i, h in enumerate(header):
        if h and pat.search(str(h)):
            return i
    return -1


def _rows_to_po(rows: list, filename: str) -> dict:
    if not rows:
        return {}

    # Locate a header row within the first 8 rows.
    header_idx, col_map = -1, {}
    for i, row in enumerate(rows[:8]):
        cells = [(c or "").strip() for c in row]
        sku_i = _find_col(cells, _SKU_PAT)
        name_i = _find_col(cells, _NAME_PAT)
        qty_i = _find_col(cells, _QTY_PAT)
        exp_i = _find_col(cells, _EXP_PAT)
        hits = sum(x >= 0 for x in (sku_i, name_i, qty_i, exp_i))
        if hits >= 2:
            header_idx, col_map = i, {"sku": sku_i, "name": name_i, "qty": qty_i, "exp": exp_i}
            break
    if header_idx < 0:
        # Positional fallback: SKU, Item, Expected, EXP
        col_map = {"sku": 0, "name": 1, "qty": 2, "exp": 3}
        header_idx = -1

    def cell(row, key):
        i = col_map.get(key, -1)
        if i < 0 or i >= len(row):
            return ""
        return (row[i] or "").strip()

    items = []
    for row in rows[header_idx + 1:]:
        sku = cell(row, "sku")
        if not sku:
            continue
        name = cell(row, "name") or sku
        qty_raw = cell(row, "qty")
        m = re.search(r"\d+", qty_raw.replace(",", ""))
        exp = cell(row, "exp")
        items.append({
            "sku_code": sku[:100],
            "name": name[:255],
            "expected_qty": int(m.group(0)) if m else 0,
            "unit": "units",
            "expected_exp": exp[:20],
            "min_shelf_life_days": None,
        })

    stem = re.sub(r"\.[^.]+$", "", filename or "").upper().replace("-", " ")[:100] or "PO-UPLOAD"
    return {
        "po_number": stem,
        "supplier": {},
        "items": items,
        "notes": "Parsed locally from spreadsheet upload.",
    }
