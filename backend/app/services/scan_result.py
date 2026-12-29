"""What a partner gets for a scan: the mapped fields, each with a value, how
sure it is, and a status; and what is wrong with the document as a whole
(docs/PARTNER_API.md). Pure: a reading and its settings in, the answer out."""
from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation
from typing import Dict, List, Optional, Tuple

from app.services import field_config, invoice_fields, partner_fields

OK, LOW, MISSING, INVALID, TRAINING, CORRECTED = (
    "OK", "LOW_CONFIDENCE", "MISSING", "INVALID", "TRAINING", "CORRECTED")
AUTO_RECHECK, REVIEW, CONFIRM = "AUTO_RECHECK", "MEDISCAN_REVIEW", "PARTNER_CONFIRM"

_CODE_OF_PATH = {path: code for code, path in invoice_fields.HEADER_PATHS.items()}

# The document's own checks (ocr/verify.py) that a partner hears about by name.
_CHECK_CODES = {
    "total_reconciles": "TOTAL_MISMATCH", "cross_foot": "TOTAL_MISMATCH", "total_in_words": "TOTAL_MISMATCH",
    "item_count": "ITEM_COUNT_MISMATCH", "page_coverage": "UNREADABLE_PAGE",
    "source_page_integrity": "UNREADABLE_PAGE", "dates": "INVALID_DATE",
}
# Said already by the fields they lower or by the mapping's mandatory fields, or
# about purchase bills only.
_SILENT = {"extraction_coverage", "ai_review", "cross_read", "document_kind", "printed_not_read", "checks_ran", "irn"}


# --- one value ----------------------------------------------------------------------------------

def _number(text: str) -> Optional[Decimal]:
    cleaned = re.sub(r"(?i)^(?:rs\.?|inr|₹)\s*|\s*(?:%|/-)$|,", "", text.strip()).strip()
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    return value if value.is_finite() else None


def _plain(value: Decimal) -> str:
    text = format(value, "f")
    return text.rstrip("0").rstrip(".") if "." in text else text


def format_value(code: str, data_type: str, raw) -> Tuple[Optional[str], bool]:
    """(the value as the API gives it, whether it is of its kind). A value that
    is not comes back as printed."""
    text = " ".join(str(raw if raw is not None else "").split())
    if not text:
        return None, True
    if data_type != "string" and text.lower() in ("-", "--", "—", "–", "nil", "na", "n/a"):
        return None, True   # printed to say there is none
    if code == "expiry":
        from app.services.ocr.verify import parse_month

        when = parse_month(text)
        return (f"{when[1]:02d}/{when[0] % 100:02d}", True) if when else (text, False)
    if data_type == "date":
        from app.services.ocr.postprocess import normalize_date
        from app.services.ocr.verify import parse_month

        iso = normalize_date(text) if parse_month(text) else None
        return (iso, True) if iso else (text, False)
    if data_type in ("number", "decimal"):
        value = _number(text)
        if value is None:
            return text, False
        if code.endswith("_percent") or data_type == "number":
            return _plain(value), True
        # Money: two decimals, unless the bill prints a finer rate.
        return (format(value, ".2f") if -value.as_tuple().exponent <= 2 else format(value, "f")), True
    if code.endswith("_gstin"):
        from app.services.ocr.invoice_header import gstin_is_valid

        gstin = text.upper().replace(" ", "")
        return gstin, gstin_is_valid(gstin)
    return text, True


def same_value(code: str, data_type: str, a, b) -> bool:
    x, y = format_value(code, data_type, a)[0], format_value(code, data_type, b)[0]
    return (x or "").casefold() == (y or "").casefold()


# --- the whole answer -----------------------------------------------------------------------------

def _entry(code: str, setting: dict, leaf: dict, threshold: float, trained: Dict[str, Optional[float]]) -> dict:
    out = {"fieldId": setting["number"], "fieldName": partner_fields.api_name(code, setting["api_name"]),
           "value": None, "confidence": 0.0, "mandatory": setting["requirement"] == "mandatory",
           "fieldStatus": MISSING}
    if code in trained and trained[code] is None:
        # A new field is not returned until it is read well enough.
        return {**out, "confidence": None, "fieldStatus": TRAINING}
    value, right = format_value(code, setting["data_type"], (leaf or {}).get("value"))
    if value is None:
        return out
    confidence = float((leaf or {}).get("confidence") or 0) * 100
    if code in trained and (leaf or {}).get("confidence") != 1.0:
        # Found by its label: as sure as this field has measured on this document.
        confidence = max(confidence, trained[code])
    out.update(value=value, confidence=round(min(100.0, confidence), 1))
    if right and not setting["is_builtin"]:
        right = partner_fields.follows_rule(setting.get("validation_rule"), value)
    out["fieldStatus"] = INVALID if not right else LOW if out["confidence"] < threshold else OK
    return out


def _codes_in(paths: List[str]) -> set:
    out = set()
    for path in paths or []:
        line = re.fullmatch(r"line_items\[\d+\]\.(\w+)", path)
        code = line.group(1) if line else _CODE_OF_PATH.get(path)
        if code:
            out.add(code)
            if re.fullmatch(r"(?:cgst|sgst|igst|utgst)_amount", code):
                out.add(partner_fields.GST_AMOUNT)
    return out


def _document_validations(meta: dict, mapped: set, invalid_gstin: bool, has_total: bool) -> List[dict]:
    out: Dict[str, dict] = {}
    verification = (meta or {}).get("verification") or {}
    details = any(code in invoice_fields.DETAIL_CODES for code in mapped)
    for check in (verification.get("checks") or []) + (verification.get("review_requirements") or []):
        check_id = str(check.get("id") or "")
        if check.get("status") != "fail" or check_id in _SILENT or check_id.startswith("choice_"):
            continue
        code = "INVALID_GSTIN" if check_id.startswith("gstin_") else _CHECK_CODES.get(check_id, "CHECK_FAILED")
        about = _codes_in(check.get("fields"))
        if code == "TOTAL_MISMATCH" and not has_total:
            continue   # there is no total to disagree with
        if code == "INVALID_GSTIN" and invalid_gstin and "supplier_gstin" in about:
            continue   # said with its field
        if about and not about & mapped:
            continue
        if not about and code != "UNREADABLE_PAGE" and not (code == "ITEM_COUNT_MISMATCH" and details):
            continue
        key = f"{code}:{check_id}" if code == "CHECK_FAILED" else code
        out.setdefault(key, {"code": code, "message": str(check.get("message") or check.get("label") or "")[:300]})
    return list(out.values())


def build(fields: dict, meta: dict, config: Dict[str, dict], threshold: float,
          trained: Optional[Dict[str, Optional[float]]] = None) -> dict:
    """{"header", "details", "validations", "overallConfidence"}. `trained` has
    each custom field's measured accuracy in percent, or None while it is still
    in training."""
    trained = trained or {}
    fields = fields or {}
    header, details, validations = [], [], []
    on = [(code, s) for code, s in config.items() if s["enabled"]]

    def note(entry: dict, name: str, row: Optional[int] = None) -> None:
        status, where = entry["fieldStatus"], {"fieldId": entry["fieldId"], "fieldName": entry["fieldName"]}
        if row is not None:
            where["rowNo"] = row
        if status == MISSING and entry["mandatory"]:
            validations.append({"code": "MANDATORY_MISSING", **where, "message": f"Mandatory field {name} not found"})
        elif status == LOW:
            validations.append({"code": "LOW_CONFIDENCE", **where, "message":
                                f"Confidence {entry['confidence']:g}% below threshold {threshold:g}%"})
        elif status == INVALID:
            code = "INVALID_GSTIN" if name.upper().endswith("GSTIN") else "INVALID_FORMAT"
            validations.append({"code": code, **where, "message": f"{name} is not valid: {entry['value']}"})

    for code, setting in on:
        if setting["field_type"] == "header":
            entry = _entry(code, setting, field_config._header_leaf(fields, code, setting["is_builtin"]), threshold,
                           trained)
            header.append(entry)
            note(entry, setting["name"])
    detail = [(code, s) for code, s in on if s["field_type"] != "header"]
    if detail:
        for number, item in enumerate(fields.get("line_items") or [], start=1):
            row = []
            for code, setting in detail:
                entry = _entry(code, setting, field_config._detail_leaf(item or {}, code, setting["is_builtin"]),
                               threshold, trained)
                row.append(entry)
                note(entry, setting["name"], number)
            details.append({"rowNo": number, "fields": row})
        if not details and any(s["requirement"] == "mandatory" for _, s in detail):
            validations.append({"code": "MANDATORY_MISSING", "message": "No item rows found"})
    bad_gstin = any(e["fieldStatus"] == INVALID and e["fieldId"] == partner_fields.NUMBERS["supplier_gstin"]
                    for e in header)
    has_total = any(e["value"] and e["fieldId"] == partner_fields.NUMBERS["final_amount"] for e in header)
    validations += _document_validations(meta, {code for code, _ in on}, bad_gstin, has_total)
    return {"header": header, "details": details, "validations": validations,
            "overallConfidence": overall(header, details)}


def every(result: dict):
    """(row or None, entry) for each field of an answer."""
    for entry in (result or {}).get("header") or []:
        yield None, entry
    for row in (result or {}).get("details") or []:
        for entry in row["fields"]:
            yield row["rowNo"], entry


def overall(header: list, details: list) -> Optional[float]:
    """The average over what was read and what had to be."""
    sure = [e["confidence"] for _, e in every({"header": header, "details": details})
            if e["fieldStatus"] != TRAINING and (e["value"] is not None or e["mandatory"])]
    return round(sum(sure) / len(sure), 1) if sure else None


def found_anything(result: dict) -> bool:
    return any(entry["value"] is not None for _, entry in every(result))


def compare(before: Optional[dict], after: dict, by) -> List[dict]:
    """Mark in `after` what changed since `before`, and return the changes.
    `by` names who corrected a field: a string, or (row, fieldId) -> string.
    Rows are compared only when there are as many of them as before."""
    if not before:
        return []
    earlier = {(row, e["fieldId"]): e for row, e in every(before)}
    same_rows = len(before.get("details") or []) == len(after.get("details") or [])
    changes = []
    for row, entry in every(after):
        old = earlier.get((row, entry["fieldId"])) if row is None or same_rows else None
        if old is None or entry["fieldStatus"] == TRAINING:
            continue
        if (old["value"] or "") == (entry["value"] or ""):
            # Unchanged now; an earlier recheck may have corrected it.
            if old.get("correctedBy"):
                entry["previousValue"], entry["correctedBy"] = old.get("previousValue"), old["correctedBy"]
                if entry["fieldStatus"] == OK:
                    entry["fieldStatus"] = CORRECTED
            continue
        entry["previousValue"] = old["value"]
        if entry["value"] is not None:
            entry["correctedBy"] = by if isinstance(by, str) else by(row, entry["fieldId"])
            if entry["fieldStatus"] == OK:
                entry["fieldStatus"] = CORRECTED
        change = {"fieldId": entry["fieldId"], "fieldName": entry["fieldName"]}
        if row is not None:
            change["rowNo"] = row
        changes.append({**change, "value": entry["value"], "previousValue": old["value"],
                        "correctedBy": entry.get("correctedBy")})
    return changes


def counts(result: dict, numbers: Dict[int, str]) -> Dict[str, List[int]]:
    """{field code: [values, missing, low confidence, invalid, corrected, any of these]}."""
    out: Dict[str, List[int]] = {}
    for _, e in every(result):
        code, status = numbers.get(e["fieldId"]), e["fieldStatus"]
        if code is None or status == TRAINING:
            continue
        row = out.setdefault(code, [0, 0, 0, 0, 0, 0])
        wrong = [status == MISSING and bool(e["mandatory"]), status == LOW, status == INVALID, bool(e.get("correctedBy"))]
        row[0] += 1
        for i, bad in enumerate([*wrong, any(wrong)], start=1):
            row[i] += bad
    return out
