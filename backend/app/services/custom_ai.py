"""One question to the AI for all the partner's own fields a page did not give
up by their labels (services/custom_fields.py), in the words of their hints.
Asked only for documents a partner sent, and only when something is missing."""
from __future__ import annotations

import json
import logging
from typing import Dict, List, Optional

from app.services import custom_fields, scan_result

log = logging.getLogger(__name__)

_PROMPT = """Read these extra fields from the document shown.
{fields}
Answer with JSON only, with exactly these keys:
{shape}
Copy each value character for character. Never work a value out or guess: where
the document does not print one, answer null.
"""
_ROWS = "a list with one value for each of the {n} item rows, top to bottom"


def missing(fields: dict, config: Dict[str, dict]) -> List[str]:
    """The partner's fields with no value yet - for an item field, on any row."""
    out = []
    lines = [i for i in fields.get("line_items") or [] if isinstance(i, dict)]
    for code, s in config.items():
        if s["is_builtin"] or not s["enabled"]:
            continue
        if s["field_type"] == "header":
            leafs = [((fields.get("custom") or {}).get("header") or {}).get(code)]
        else:
            leafs = [(item.get("custom") or {}).get(code) for item in lines]
        if any(not str((leaf or {}).get("value") or "").strip() for leaf in leafs):
            out.append(code)
    return out


def ask(fields: dict, config: Dict[str, dict], codes: List[str], data: bytes, content_type: str) -> dict:
    """{code: value, or a list of values by row}; only what the page bears out."""
    from app.services import recheck
    from app.services.ocr import get_provider
    from app.services.scan_rechecks import _text_of

    rows = len(fields.get("line_items") or [])
    lines, shape = [], {}
    for code in codes:
        s = config[code]
        labels = ", ".join(a for a in s.get("aliases") or [] if a)
        samples = ", ".join(str(v) for v in (s.get("sample_values") or [])[:3])
        lines.append(f"- {code}: {s['name']}" + (f". {s['description'][:300]}" if s.get("description") else "")
                     + (f" Printed as: {labels}." if labels else "") + (f" For example: {samples}." if samples else ""))
        shape[code] = "value or null" if s["field_type"] == "header" else _ROWS.format(n=rows)
    answer = get_provider().review_json(
        _PROMPT.format(fields="\n".join(lines), shape=json.dumps(shape, ensure_ascii=False)), data, content_type)
    if not isinstance(answer, dict):
        return {}
    text = _text_of(data, content_type)

    def sound(code, value) -> Optional[str]:
        value = str(value).strip() if value not in (None, "", "null") and not isinstance(value, (dict, list)) else None
        if value is None or len(value) > 200 or not scan_result.format_value(code, config[code]["data_type"], value)[1]:
            return None
        return value if not text or recheck.printed_on_page(value, "name", text) else None

    out = {}
    for code in codes:
        value = answer.get(code)
        if config[code]["field_type"] == "header":
            if sound(code, value):
                out[code] = sound(code, value)
        elif isinstance(value, list) and len(value) == rows:
            values = [sound(code, v) for v in value]
            if any(values):
                out[code] = values
    return out


def put(fields: dict, config: Dict[str, dict], found: dict) -> None:
    """Fill the gaps; a value the page gave by its label stays."""
    for code, value in found.items():
        if config[code]["field_type"] == "header":
            header = fields.setdefault("custom", {}).setdefault("header", {})
            if not str((header.get(code) or {}).get("value") or "").strip():
                header[code] = {"value": value, "confidence": custom_fields.FOUND_CONFIDENCE}
            continue
        for item, v in zip(fields.get("line_items") or [], value):
            custom = dict(item.get("custom") or {})
            if v and not str((custom.get(code) or {}).get("value") or "").strip():
                custom[code] = {"value": v, "confidence": custom_fields.FOUND_CONFIDENCE}
                item["custom"] = custom


def fill(result: dict, config: Optional[Dict[str, dict]], learned: dict, data: bytes, content_type: str) -> dict:
    """The reading with the partner's fields found by label, then by the AI."""
    if not config or not any(s["enabled"] and not s["is_builtin"] for s in config.values()):
        return result
    try:
        result = custom_fields.read(result, config, learned)
        gaps = missing(result.get("fields") or {}, config)
        if gaps:
            found = ask(result["fields"], config, gaps, data, content_type)
            put(result["fields"], config, found)
            if found:
                result.setdefault("meta", {})["custom_ai"] = found
    except Exception as exc:  # noqa: BLE001 - the invoice itself was read; these can wait
        log.warning("could not ask about the partner's own fields: %s", str(exc)[:200])
    return result
