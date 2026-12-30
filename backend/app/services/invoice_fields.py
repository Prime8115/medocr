"""Invoice fields by code: the names an API client, a column list and the Field
Master use for what the reader stores at a payload path.

The codes are the export column keys (services/connectors/mapping.py), so a
field is called the same thing in a CSV column, in the API and in the field
settings: "invoice_no", "supplier_gstin", "batch_no". A header code maps to
"section.key" in the payload; a detail code to a key of each line item.
"""
from __future__ import annotations

import copy
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

HEADER = "header"
DETAIL = "detail"

_DATE = "date"
_DECIMAL = "decimal"
_NUMBER = "number"
_STRING = "string"

# (code, display name, payload path, data type)
_HEADER_FIELDS: List[Tuple[str, str, str, str]] = [
    ("supplier", "Supplier name", "supplier.name", _STRING),
    ("supplier_gstin", "Supplier GSTIN", "supplier.gstin", _STRING),
    ("supplier_pan", "Supplier PAN", "supplier.pan", _STRING),
    ("supplier_email", "Supplier email", "supplier.email", _STRING),
    ("supplier_address", "Supplier address", "supplier.address", _STRING),
    *[(f"dl_no_{i}", f"Drug licence {i}", f"supplier.dl_no_{i}", _STRING) for i in (1, 2, 3, 4)],
    *[(f"dl_date_{i}", f"Drug licence {i} date", f"supplier.dl_date_{i}", _DATE) for i in (1, 2, 3, 4)],
    ("bill_to_name", "Bill-to name", "bill_to.name", _STRING),
    ("bill_to_gstin", "Bill-to GSTIN", "bill_to.gstin", _STRING),
    ("bill_to_pan", "Bill-to PAN", "bill_to.pan", _STRING),
    ("bill_to_address", "Bill-to address", "bill_to.address", _STRING),
    ("ship_to_name", "Ship-to name", "ship_to.name", _STRING),
    ("ship_to_gstin", "Ship-to GSTIN", "ship_to.gstin", _STRING),
    ("ship_to_pan", "Ship-to PAN", "ship_to.pan", _STRING),
    ("ship_to_address", "Ship-to address", "ship_to.address", _STRING),
    ("document_title", "Document title", "invoice.document_title", _STRING),
    ("invoice_no", "Invoice number", "invoice.invoice_no", _STRING),
    ("invoice_date", "Invoice date", "invoice.invoice_date", _DATE),
    ("due_date", "Due date", "invoice.due_date", _DATE),
    ("irn", "IRN", "invoice.irn", _STRING),
    ("eway_bill_no", "E-way bill number", "invoice.eway_bill_no", _STRING),
    ("lr_no", "LR number", "invoice.lr_no", _STRING),
    ("lr_date", "LR date", "invoice.lr_date", _DATE),
    ("transport", "Transport", "invoice.transport", _STRING),
    ("po_no", "Purchase order number", "invoice.po_no", _STRING),
    ("po_date", "Purchase order date", "invoice.po_date", _DATE),
    ("total_taxable_amount", "Taxable total", "invoice.total_taxable_amount", _DECIMAL),
    ("total_discount_amount", "Discount total", "invoice.total_discount_amount", _DECIMAL),
    ("total_gst_amount", "GST total", "invoice.total_gst_amount", _DECIMAL),
    ("total_cgst_amount", "CGST total", "invoice.total_cgst_amount", _DECIMAL),
    ("total_sgst_amount", "SGST total", "invoice.total_sgst_amount", _DECIMAL),
    ("total_igst_amount", "IGST total", "invoice.total_igst_amount", _DECIMAL),
    ("total_utgst_amount", "UTGST total", "invoice.total_utgst_amount", _DECIMAL),
    ("round_off", "Round off", "invoice.round_off", _DECIMAL),
    ("tcs_amount", "TCS", "invoice.tcs_amount", _DECIMAL),
    ("final_amount", "Net amount (bill total)", "invoice.total_amount", _DECIMAL),
    ("amount_payable", "Amount payable", "invoice.amount_payable", _DECIMAL),
]

# (code, display name, data type) - the key of each line item is the code.
_DETAIL_FIELDS: List[Tuple[str, str, str]] = [
    ("description", "Product", _STRING), ("product_code", "Product code", _STRING),
    ("manufacturer", "Manufacturer", _STRING), ("pack", "Pack", _STRING), ("uom", "Unit", _STRING),
    ("hsn", "HSN", _STRING), ("batch_no", "Batch number", _STRING), ("expiry", "Expiry date", _DATE),
    ("mfg_date", "Manufacturing date", _DATE), ("quantity", "Quantity", _NUMBER),
    ("free_quantity", "Free quantity", _NUMBER), ("total_quantity", "Total quantity", _NUMBER),
    ("mrp", "MRP", _DECIMAL), ("ptr", "PTR", _DECIMAL), ("pts", "PTS", _DECIMAL),
    ("rate", "Rate (billed)", _DECIMAL), ("rate_source", "Rate column", _STRING),
    ("discount_percent", "Discount %", _DECIMAL), ("discount_amount", "Discount amount", _DECIMAL),
    ("scheme", "Scheme", _STRING), ("scheme_percent", "Scheme %", _DECIMAL),
    ("scheme_value", "Scheme value", _DECIMAL), ("cd_percent", "Cash discount %", _DECIMAL),
    ("cd_amount", "Cash discount", _DECIMAL), ("gross_amount", "Gross amount", _DECIMAL),
    ("amount", "Amount (taxable)", _DECIMAL), ("gst_percent", "GST %", _DECIMAL),
    ("cgst_percent", "CGST %", _DECIMAL), ("cgst_amount", "CGST", _DECIMAL),
    ("sgst_percent", "SGST %", _DECIMAL), ("sgst_amount", "SGST", _DECIMAL),
    ("igst_percent", "IGST %", _DECIMAL), ("igst_amount", "IGST", _DECIMAL),
    ("utgst_percent", "UTGST %", _DECIMAL), ("utgst_amount", "UTGST", _DECIMAL),
    ("net_amount", "Line net amount", _DECIMAL), ("free_supply", "Free supply", _STRING),
    ("wp_percent", "WP %", _DECIMAL), ("wp_amount", "WP amount", _DECIMAL),
]

HEADER_PATHS: Dict[str, str] = {code: path for code, _, path, _ in _HEADER_FIELDS}
DETAIL_CODES: List[str] = [code for code, _, _ in _DETAIL_FIELDS]


def builtin_fields() -> List[dict]:
    """Every field the reader stores, as the Field Master lists them."""
    return ([{"code": c, "name": n, "type": HEADER, "data_type": t, "path": p} for c, n, p, t in _HEADER_FIELDS]
            + [{"code": c, "name": n, "type": DETAIL, "data_type": t, "path": f"line_items[].{c}"}
               for c, n, t in _DETAIL_FIELDS])


def _leaf(node) -> dict:
    if isinstance(node, dict):
        return {"value": node.get("value"), "confidence": node.get("confidence")}
    return {"value": None, "confidence": None}


def _get(fields: dict, path: str) -> dict:
    section, _, key = path.partition(".")
    return _leaf((fields.get(section) or {}).get(key))


def gst_amount_of(item: dict) -> dict:
    """The line's whole GST - its CGST, SGST, UTGST and IGST together - which
    bills print in parts. As sure as its least sure part."""
    parts = [_leaf((item or {}).get(f"{tax}_amount")) for tax in ("cgst", "sgst", "utgst", "igst")]
    total, sure, seen = Decimal(0), [], False
    for part in parts:
        text = str(part["value"] if part["value"] is not None else "").replace(",", "").strip()
        if not text:
            continue
        try:
            total += Decimal(text)
        except InvalidOperation:
            return {"value": None, "confidence": None}
        seen = True
        if part["confidence"] is not None:
            sure.append(part["confidence"])
    if not seen:
        return {"value": None, "confidence": None}
    return {"value": f"{total:.2f}", "confidence": min(sure) if sure else None}


def header_of(fields: dict, custom: Optional[dict] = None) -> Dict[str, dict]:
    """{code: {value, confidence}} for every header field, custom ones included."""
    out = {code: _get(fields, path) for code, path in HEADER_PATHS.items()}
    for code, leaf in ((custom or {}).get("header") or {}).items():
        out[code] = _leaf(leaf)
    return out


def details_of(fields: dict) -> List[dict]:
    """One entry per line: its number, {code: {value, confidence}}, and the
    columns the bill printed that have no field of their own."""
    lines = []
    for n, item in enumerate(fields.get("line_items") or [], start=1):
        item = item or {}
        values = {code: _leaf(item.get(code)) for code in DETAIL_CODES}
        for code, leaf in ((item.get("custom") or {}) if isinstance(item.get("custom"), dict) else {}).items():
            values[code] = _leaf(leaf)
        lines.append({"line": n, "fields": values,
                      "extras": [{"label": e.get("label"), "value": e.get("value")}
                                 for e in (item.get("extras") or []) if isinstance(e, dict) and e.get("label")]})
    return lines


class UnknownField(ValueError):
    pass


def _set(node: dict, key: str, value) -> None:
    current = node.get(key) if isinstance(node.get(key), dict) else {}
    text = None if value is None else str(value).strip()
    # A value a person sets is certain; clearing it leaves nothing to rate.
    node[key] = {**current, "value": text or None, "confidence": 1.0 if text else None}


def apply_changes(fields: dict, header: Optional[dict] = None, details: Optional[list] = None,
                  header_extra: Optional[set] = None, detail_extra: Optional[set] = None) -> dict:
    """The payload fields with an API client's corrections applied.

    `header` changes only the codes it names. `details`, when given, is the
    whole list of lines: an entry with "line": n starts from that line as read
    and changes the codes it names; an entry without one is a new line. Lines
    left out are removed. `header_extra` and `detail_extra` are further codes
    that are allowed (custom fields), stored under "custom".
    """
    out = copy.deepcopy(fields or {})
    header_extra = header_extra or set()
    detail_extra = detail_extra or set()
    for code, value in (header or {}).items():
        if code in HEADER_PATHS:
            section, _, key = HEADER_PATHS[code].partition(".")
            _set(out.setdefault(section, {}), key, value)
        elif code in header_extra:
            _set(out.setdefault("custom", {}).setdefault("header", {}), code, value)
        else:
            raise UnknownField(f"Unknown header field '{code}'.")
    if details is not None:
        existing = out.get("line_items") or []
        lines = []
        for entry in details:
            if not isinstance(entry, dict):
                raise UnknownField("Each detail line must be an object.")
            entry = dict(entry)
            number = entry.pop("line", None)
            if number is not None:
                try:
                    number = int(number)
                except (TypeError, ValueError):
                    raise UnknownField(f"Line number {number!r} is not a number.")
                if not 1 <= number <= len(existing):
                    raise UnknownField(f"There is no line {number} on this invoice.")
                item = copy.deepcopy(existing[number - 1] or {})
            else:
                item = {}
            for code, value in entry.items():
                if code in DETAIL_CODES:
                    _set(item, code, value)
                elif code in detail_extra:
                    custom = item.get("custom") if isinstance(item.get("custom"), dict) else {}
                    _set(custom, code, value)
                    item["custom"] = custom
                else:
                    raise UnknownField(f"Unknown detail field '{code}'.")
            lines.append(item)
        out["line_items"] = lines
    return out
