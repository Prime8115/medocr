"""Positioned words from PaddleOCR's PP-OCRv6 - an optional, better reader for scans.

A drop-in for Tesseract's word reading in `tesseract_table`: same words, same
units (PDF points), so the column rebuilder and the reconciliation gate are
untouched. Chosen with OCR_SCAN_ENGINE=paddle; when the package is not
installed, or it fails on a page, the scan is read by Tesseract as before.

Trial on 24 scanned bills (4 real scans, 20 degraded renders of pinned
digital bills), through the real scan reader and its reconciliation gate:

    engine          kept (no AI)   all lines right   header values   s/page
    Tesseract           1               3                15%           ~3
    PP-OCRv6 tiny       5              10                64%          ~5.5
    PP-OCRv6 medium     5              10                63%          ~37

Nothing either engine misread was kept - the gate held. Tiny is the default:
medium was seven times slower and no better.

Install with `pip install -r requirements-paddle.txt` (about 1 GB). Paddle
3.2.2 is pinned: 3.3's CPU acceleration (oneDNN) fails on these models
("ConvertPirAttribute2RuntimeAttribute not support"), and without it a page
took 15 s on tiny and 160 s on medium.
"""
import logging
import threading
from typing import List, Optional

from app.config import settings
from app.services.ocr.pdf_table import Word

log = logging.getLogger(__name__)

_POINTS_PER_INCH = 72.0

_model = None
_model_failed = False
# One model, shared; Paddle's predictor is not safe to call from two threads.
_lock = threading.Lock()


def available() -> bool:
    """Whether PaddleOCR is installed and has not failed to load."""
    if _model_failed:
        return False
    try:
        import paddleocr  # noqa: F401
    except Exception:  # noqa: BLE001 - not installed, or a broken install
        return False
    return True


def _get_model():
    global _model, _model_failed
    if _model is None and not _model_failed:
        try:
            from paddleocr import PaddleOCR

            size = settings.ocr_paddle_model
            _model = PaddleOCR(
                text_detection_model_name=f"PP-OCRv6_{size}_det",
                text_recognition_model_name=f"PP-OCRv6_{size}_rec",
                # A scanned invoice lies flat and upright; the page-level
                # correctors only add time.
                use_doc_orientation_classify=False, use_doc_unwarping=False,
                use_textline_orientation=False,
                return_word_box=True,
            )
        except Exception as exc:  # noqa: BLE001
            _model_failed = True
            log.warning("paddle_words: PaddleOCR could not load (%s) - using Tesseract", exc)
    return _model


def words_from_result(result, scale: float) -> List[Word]:
    """PaddleOCR's text lines, split back into words at its own spaces.

    With return_word_box each line comes as tokens - words and the single
    spaces between them - each with its box. A run of tokens between spaces is
    one word, boxed by what it covers."""
    words: List[Word] = []
    for tokens, boxes, score in zip(result["text_word"], result["text_word_region"], result["rec_scores"]):
        run = []
        for token, box in list(zip(tokens, boxes)) + [(" ", None)]:
            if str(token).strip():
                run.append((str(token), box))
                continue
            if run:
                xs = [p[0] for _, b in run for p in b]
                ys = [p[1] for _, b in run for p in b]
                words.append({
                    "text": "".join(t for t, _ in run),
                    "x0": min(xs) * scale, "x1": max(xs) * scale,
                    "top": min(ys) * scale,
                    "conf": float(score) * 100,
                })
                run = []
    return words


def page_words(image, dpi: int) -> Optional[List[Word]]:
    """Positioned words for one page image, in PDF points - or None when
    PaddleOCR cannot read it, so the caller uses Tesseract instead."""
    model = _get_model()
    if model is None:
        return None
    try:
        import numpy as np

        pixels = np.asarray(image.convert("RGB"))[:, :, ::-1]  # Paddle reads BGR
        with _lock:
            result = model.predict(pixels)[0]
        return words_from_result(result, _POINTS_PER_INCH / dpi)
    except Exception as exc:  # noqa: BLE001 - a page Paddle cannot read goes to Tesseract
        log.warning("paddle_words: could not read the page (%s) - using Tesseract", exc)
        return None
