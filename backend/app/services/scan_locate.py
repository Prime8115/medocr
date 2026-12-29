"""Where on the page a value stands, so that the portal can point at it.

A digital PDF says where its words are. A photo or a scan is read by the local
OCR, when the server has one, only to find the place - never to change a value.
"""
from __future__ import annotations

import base64
import io
import logging
import re
from collections import OrderedDict
from threading import Lock
from typing import Dict, List, Optional, Tuple

from app.services import intake, scan_result, source

log = logging.getLogger(__name__)

MOST_PAGES = 10
_ROW_REACH = 0.03          # share of the page's height a row's values may be off its name
_kept: "OrderedDict[tuple, tuple]" = OrderedDict()
_lock = Lock()


def _squash(text) -> str:
    return re.sub(r"[^A-Z0-9]", "", str(text or "").upper())


def page_words(key: str, data: bytes, page: int) -> Tuple[List[dict], float, float]:
    """(words, width, height) of one page; the last few pages are remembered."""
    with _lock:
        if (key, page) in _kept:
            _kept.move_to_end((key, page))
            return _kept[(key, page)]
    words, width, height = _read(data, page)
    with _lock:
        _kept[(key, page)] = (words, width, height)
        while len(_kept) > 64:
            _kept.popitem(last=False)
    return words, width, height


def _read(data: bytes, page: int) -> Tuple[List[dict], float, float]:
    try:
        if intake.sniff(data) == intake.PDF:
            import pdfplumber

            from app.services.ocr.pdf_table import _page_words

            with pdfplumber.open(io.BytesIO(data)) as pdf:
                p = pdf.pages[page - 1]
                words = _page_words(p)
                if words and not p.rotation:
                    left, top = float(p.bbox[0]), float(p.bbox[1])
                    return ([{**w, "x0": w["x0"] - left, "x1": w["x1"] - left, "top": w["top"] - top,
                              "bottom": w["bottom"] - top} for w in words], float(p.width), float(p.height))
        from app.services.ocr import tesseract_table

        if not tesseract_table.available():
            return [], 1, 1
        from PIL import Image

        shown = source.preview(data, page)
        image = Image.open(io.BytesIO(base64.b64decode(shown["image"].split(",", 1)[1])))
        # Read at 72 "dots per inch", a point is a pixel of the picture shown.
        return tesseract_table.page_words(image, dpi=72), image.width, image.height
    except Exception:  # noqa: BLE001 - the page is still shown, without the outline
        log.info("could not find the words of a page", exc_info=True)
        return [], 1, 1


def _ordered(words: List[dict]) -> List[dict]:
    """Reading order: line by line, left to right."""
    lines: List[List[dict]] = []
    for w in sorted(words, key=lambda w: (w["top"] + w["bottom"]) / 2):
        middle = (w["top"] + w["bottom"]) / 2
        last = lines[-1] if lines else None
        if last and abs(middle - (last[0]["top"] + last[0]["bottom"]) / 2) <= (w["bottom"] - w["top"]) * 0.6:
            last.append(w)
        else:
            lines.append([w])
    return [w for line in lines for w in sorted(line, key=lambda w: w["x0"])]


def matches(words: List[dict], value: str) -> List[Tuple[float, float, float, float]]:
    """Every run of words that spells the value: (x0, top, x1, bottom)."""
    words = _ordered(words)
    number = scan_result._number(value) if re.fullmatch(r"[\d,.\s₹%/-]+", str(value)) else None
    if number is not None and "/" not in value and not re.search(r"\d-\d", value):
        return [(w["x0"], w["top"], w["x1"], w["bottom"]) for w in words
                if any(ch.isdigit() for ch in w["text"]) and scan_result._number(w["text"].strip("|:;")) == number]
    tokens = [t for t in (_squash(t) for t in str(value).split()) if t]
    # The whole value, else how a long one begins: an address breaks over lines.
    for wanted in dict.fromkeys(["".join(tokens), *("".join(tokens[:n]) for n in (4, 3, 2) if len(tokens) > n)]):
        if len(wanted) < 2:
            continue
        found = []
        for i in range(len(words)):
            text, box = "", None
            for w in words[i:i + 25]:
                part = _squash(w["text"])
                if not part:
                    if box is None:
                        break
                    continue
                text += part
                if not wanted.startswith(text):
                    break
                box = (w["x0"], w["top"], w["x1"], w["bottom"]) if box is None else (
                    min(box[0], w["x0"]), min(box[1], w["top"]), max(box[2], w["x1"]), max(box[3], w["bottom"]))
                if text == wanted:
                    found.append(box)
                    break
        if found:
            return found
    return []


def locate(key: str, data: bytes, values: List[str], beside: Optional[List[str]] = None) -> Optional[Dict[str, float]]:
    """{page, x, y, w, h} as shares of the page, for the first of these spellings
    that is found; `beside` names what stands on the same row."""
    pages = min(MOST_PAGES, source.page_total(data))
    values = [v for v in dict.fromkeys(str(v).strip() for v in values if v) if v]
    for page in range(1, pages + 1):
        words, width, height = page_words(key, data, page)
        if not words:
            continue
        rows = None
        if beside:
            rows = [(b[1] + b[3]) / 2 for name in beside if name for b in matches(words, name)]
            if not rows:
                continue   # the row is on another page
        for value in values:
            boxes = matches(words, value)
            if rows is not None:
                near = [(min(abs((b[1] + b[3]) / 2 - y) for y in rows), b) for b in boxes]
                boxes = [b for off, b in sorted(near, key=lambda n: n[0]) if off <= height * _ROW_REACH]
            if boxes:
                x0, top, x1, bottom = boxes[0]
                pad = 0.004
                return {"page": page, "x": max(0.0, x0 / width - pad), "y": max(0.0, top / height - pad),
                        "w": min(1.0, (x1 - x0) / width + 2 * pad), "h": min(1.0, (bottom - top) / height + 2 * pad)}
    return None
