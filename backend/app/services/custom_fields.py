"""Reading custom fields (the Field Master's) from a bill, and learning from
approved corrections where a supplier prints them (docs/FIELD_SETTINGS.md).

Nothing here calls the AI:

* A header field is found on the page after one of its aliases, or after a
  label this supplier was seen to use: "P.O. Number: PO-2026-1052".
* A detail field is a column the reader already kept by its printed heading
  (each line's `extras`), when the heading is one of the field's aliases.
* When a reviewer types a custom value and the bill is approved, the words
  printed before it (or the column it sits in) are remembered for that
  supplier, and the value joins the field's samples.

It is cautious in the same way the learned labels are (ocr/learned_labels.py):
a value must be printed on the page as found, have the field's data type, and
be the only value those labels lead to. A found value is held at a
confidence below a direct reading, for the reviewer to confirm.
"""
from __future__ import annotations

import logging
import re
from typing import Dict, List, Optional

log = logging.getLogger(__name__)

FOUND_CONFIDENCE = 0.8
_MAX_LABEL_WORDS = 4
_MAX_LEARNED = 8
_SEP = r"[ \t:.#\-/|]*"

_NUMBER = r"([+-]?\d[\d,]*(?:\.\d+)?)"
_CAPTURE = {
    "number": _NUMBER,
    "decimal": _NUMBER,
    "boolean": r"(yes|no|true|false|y|n)\b",
    # A reference: one token of letters and digits with -, / or . inside.
    "string": r"([A-Za-z0-9][A-Za-z0-9\-/.]*[A-Za-z0-9]|[A-Za-z0-9]{2,})",
}


def _date_capture() -> str:
    from app.services.ocr.invoice_header import _DATE

    return _DATE


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").lower())


def _label_pattern(label: str) -> str:
    words = [re.escape(w) for w in re.findall(r"[A-Za-z0-9]+", label)]
    if not words:
        return ""
    # Words in order, with any punctuation or spacing between: "P.O. No" = "PO No" = "P O No".
    return r"(?<![A-Za-z0-9])" + r"[^A-Za-z0-9\n]*".join(words) + r"(?![A-Za-z0-9])"


def _acceptable(value: str, data_type: str) -> bool:
    if not value or len(value) > 64:
        return False
    if data_type == "string":
        # A reference has a digit: a word after a label is more often the
        # next label ("Date") than a value.
        return any(ch.isdigit() for ch in value)
    if data_type == "date":
        from app.services.ocr.verify import parse_month

        return parse_month(value) is not None
    return True


def find_header(page_text: str, labels: List[str], data_type: str = "string") -> Optional[str]:
    """The one value printed after any of these labels, on the same line or
    alone on the next one; None when there is none or more than one."""
    if not page_text or not labels:
        return None
    capture = _date_capture() if data_type == "date" else _CAPTURE.get(data_type, _CAPTURE["string"])
    found = set()
    for label in labels:
        pattern = _label_pattern(label)
        if not pattern:
            continue
        for m in re.finditer(pattern + _SEP + capture, page_text, re.I):
            value = m.group(m.lastindex or 1).strip().rstrip(".,/-")
            if _acceptable(value, data_type):
                found.add(value)
        # The value printed under the label: "PO Number\nPO-2026-1052".
        for m in re.finditer(pattern + r"[ \t:.#\-/|]*\n[ \t]*" + capture, page_text, re.I):
            value = m.group(m.lastindex or 1).strip().rstrip(".,/-")
            if _acceptable(value, data_type):
                found.add(value)
    return found.pop() if len(found) == 1 else None


def find_column(extras: list, headings: List[str]) -> Optional[str]:
    """The line's value under a column whose printed heading is one of these."""
    wanted = {_norm(h) for h in headings if _norm(h)}
    values = {str(e.get("value")).strip() for e in extras or []
              if isinstance(e, dict) and _norm(e.get("label")) in wanted and str(e.get("value") or "").strip()}
    return values.pop() if len(values) == 1 else None


def _supplier(fields: dict) -> str:
    leaf = (fields.get("supplier") or {}).get("gstin")
    return str((leaf or {}).get("value") or "").strip().upper() if isinstance(leaf, dict) else ""


def read(result: dict, config: Optional[Dict[str, dict]], learned: Optional[dict] = None) -> dict:
    """The reading with the enabled custom fields filled in where the bill
    prints them. A value already there (a reviewer's, an exact replay) stays."""
    if not config:
        return result
    fields = result.get("fields") or {}
    meta = result.setdefault("meta", {})
    page = meta.get("page_text") or meta.get("raw_text") or ""
    mine = ((learned or {}).get(_supplier(fields)) or {})
    found = []
    for code, s in config.items():
        if s.get("is_builtin") or not s.get("enabled"):
            continue
        names = [*(s.get("aliases") or []), s.get("name") or "", code.replace("_", " ")]
        if s["field_type"] == "header":
            custom = fields.setdefault("custom", {}).setdefault("header", {})
            if str((custom.get(code) or {}).get("value") or "").strip():
                continue
            labels = [*(mine.get(code, {}).get("labels") or []), *names]
            value = find_header(page, labels, s.get("data_type") or "string")
            if value:
                custom[code] = {"value": value, "confidence": FOUND_CONFIDENCE}
                found.append({"code": code, "how": "label"})
            elif not custom:
                fields.pop("custom", None)
        else:
            headings = [*(mine.get(code, {}).get("headings") or []), *names]
            lines = []
            for n, item in enumerate(fields.get("line_items") or [], start=1):
                if not isinstance(item, dict):
                    continue
                custom = item.get("custom") if isinstance(item.get("custom"), dict) else {}
                if str((custom.get(code) or {}).get("value") or "").strip():
                    continue
                value = find_column(item.get("extras") or [], headings)
                if value:
                    custom[code] = {"value": value, "confidence": FOUND_CONFIDENCE}
                    item["custom"] = custom
                    lines.append(n)
            if lines:
                found.append({"code": code, "how": "column", "lines": lines})
    if found:
        meta["custom_read"] = found
    return result


# --- learning from approved corrections ------------------------------------------------

def _label_before(page: str, value: str) -> Optional[str]:
    """The words printed just before the value's one occurrence, in its cell
    of the line: the label this supplier uses for it ("P.O. Number")."""
    hits = [m for m in re.finditer(re.escape(value), page)
            if (m.start() == 0 or not page[m.start() - 1].isalnum())
            and (m.end() >= len(page) or not page[m.end()].isalnum())]
    if len(hits) != 1:
        return None
    line_start = page.rfind("\n", 0, hits[0].start()) + 1
    # Columns of a printed bill sit two or more spaces apart: the cell in front.
    cell = re.split(r"\s{2,}|\t", page[line_start:hits[0].start()].rstrip())[-1].rstrip(" :.#-/|")
    words = re.findall(r"[A-Za-z][A-Za-z.]*", cell)[-_MAX_LABEL_WORDS:]
    label = " ".join(words).strip()
    return label if len(_norm(label)) >= 2 else None


def learn(payload: dict, config: Optional[Dict[str, dict]], learned: dict) -> List[str]:
    """From an approved bill: where its supplier prints each custom value a
    reviewer entered. Updates `learned` in place; returns what was learned."""
    if not config:
        return []
    fields = payload.get("fields") or {}
    meta = payload.get("meta") or {}
    original = meta.get("original_fields") or {}
    supplier = _supplier(fields)
    page = meta.get("page_text") or meta.get("raw_text") or ""
    if len(supplier) != 15:
        return []
    mine = learned.setdefault(supplier, {})
    out = []
    for code, s in config.items():
        if s.get("is_builtin") or not s.get("enabled"):
            continue
        entry = mine.setdefault(code, {"labels": [], "headings": []})
        if s["field_type"] == "header":
            now = str((((fields.get("custom") or {}).get("header") or {}).get(code) or {}).get("value") or "").strip()
            was = str((((original.get("custom") or {}).get("header") or {}).get(code) or {}).get("value") or "").strip()
            if not now or now == was or not page:
                continue
            label = _label_before(page, now)
            if label and label.lower() not in {x.lower() for x in entry["labels"]}:
                entry["labels"] = [label, *entry["labels"]][:_MAX_LEARNED]
                out.append(f"{code} <- '{label}'")
        else:
            old_lines = original.get("line_items") or []
            for i, item in enumerate(fields.get("line_items") or []):
                now = str((((item or {}).get("custom") or {}).get(code) or {}).get("value") or "").strip()
                prior = old_lines[i] if i < len(old_lines) and isinstance(old_lines[i], dict) else {}
                was = str(((prior.get("custom") or {}).get(code) or {}).get("value") or "").strip()
                if not now or now == was:
                    continue
                headings = [str(e.get("label")) for e in (item.get("extras") or [])
                            if isinstance(e, dict) and str(e.get("value") or "").strip() == now and e.get("label")]
                if len(headings) == 1 and _norm(headings[0]) not in {_norm(h) for h in entry["headings"]}:
                    entry["headings"] = [headings[0], *entry["headings"]][:_MAX_LEARNED]
                    out.append(f"{code} <- column '{headings[0]}'")
        if not entry["labels"] and not entry["headings"]:
            mine.pop(code, None)
    if not mine:
        learned.pop(supplier, None)
    return out


def approved_samples(payload: dict, config: Optional[Dict[str, dict]]) -> Dict[str, List[str]]:
    """Each custom field's values on an approved bill - samples for the Field Master."""
    if not config:
        return {}
    fields = payload.get("fields") or {}
    out: Dict[str, List[str]] = {}
    for code, s in config.items():
        if s.get("is_builtin") or not s.get("enabled"):
            continue
        if s["field_type"] == "header":
            values = [(((fields.get("custom") or {}).get("header") or {}).get(code) or {}).get("value")]
        else:
            values = [(((item or {}).get("custom") or {}).get(code) or {}).get("value")
                      for item in fields.get("line_items") or [] if isinstance(item, dict)]
        values = [str(v).strip() for v in values if v not in (None, "")]
        if values:
            out[code] = values[:3]
    return out
