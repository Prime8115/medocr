"""PP-OCRv6 as the scan reader: its words, and Tesseract whenever it cannot."""
import pytest

from app.config import settings
from app.services.ocr import paddle_words, tesseract_table


def _result():
    # Two lines as PaddleOCR returns them with return_word_box: tokens with
    # the single spaces between them, one box per token, one score per line.
    box = lambda x0, x1, y0, y1: ((x0, y0), (x1, y0), (x1, y1), (x0, y1))  # noqa: E731
    return {
        "text_word": [["PARACETAMOL", " ", "500", "MG"], ["|", "120.00"]],
        "text_word_region": [
            [box(100, 400, 50, 80), box(400, 420, 50, 80), box(420, 500, 50, 80), box(500, 560, 50, 80)],
            [box(1000, 1010, 50, 80), box(1010, 1200, 50, 80)],
        ],
        "rec_scores": [0.98, 0.35],
    }


def test_tokens_between_spaces_are_one_word_in_points():
    words = paddle_words.words_from_result(_result(), 72 / 300)
    assert [w["text"] for w in words] == ["PARACETAMOL", "500MG", "|120.00"]
    assert words[0]["x0"] == pytest.approx(24.0) and words[0]["x1"] == pytest.approx(96.0)
    assert words[1]["x0"] == pytest.approx(100.8) and words[1]["top"] == pytest.approx(12.0)
    assert words[0]["conf"] == pytest.approx(98.0)


@pytest.fixture
def paddle_engine(monkeypatch):
    monkeypatch.setattr(settings, "ocr_scan_engine", "paddle")
    monkeypatch.setattr(paddle_words, "available", lambda: True)
    monkeypatch.setattr(tesseract_table.subprocess, "run",
                        lambda *a, **k: pytest.fail("Tesseract ran although PaddleOCR read the page"))


def test_paddle_words_are_cleaned_and_filtered_like_tesseracts(paddle_engine, monkeypatch):
    monkeypatch.setattr(paddle_words, "page_words",
                        lambda image, dpi: paddle_words.words_from_result(_result(), 72 / dpi))
    words = tesseract_table.page_words(object())
    # The ruled line is stripped; the low-confidence line is dropped.
    assert [w["text"] for w in words] == ["PARACETAMOL", "500MG"]
    assert tesseract_table.engine() == f"paddle:PP-OCRv6_{settings.ocr_paddle_model}"


def test_a_page_paddle_cannot_read_goes_to_tesseract(paddle_engine, monkeypatch):
    monkeypatch.setattr(paddle_words, "page_words", lambda image, dpi: None)
    ran = []

    class Done:
        returncode = 0
        stdout = b"level\tpage_num\tblock_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
        stderr = b""

    monkeypatch.setattr(tesseract_table.subprocess, "run", lambda *a, **k: ran.append(1) or Done())

    class Image:
        def save(self, buf, format):
            buf.write(b"png")

    assert tesseract_table.page_words(Image()) == []
    assert ran


def test_tesseract_stays_the_engine_unless_paddle_is_chosen_and_installed(monkeypatch):
    assert settings.ocr_scan_engine == "tesseract"
    assert tesseract_table.engine() == "tesseract"
    monkeypatch.setattr(settings, "ocr_scan_engine", "paddle")
    monkeypatch.setattr(paddle_words, "available", lambda: False)
    assert tesseract_table.engine() == "tesseract"


def test_a_pdf_drawn_as_outlines_is_offered_to_the_scan_reader(monkeypatch):
    """No text layer and no page-sized picture: not "scanned", but its words
    can only be read from the rendered page - three of the corpus's four
    textless bills are such, and the scan reader reads two of them in full."""
    from io import BytesIO

    pytest.importorskip("reportlab")
    from reportlab.pdfgen import canvas

    import app.services.ocr as ocr
    from app.services.ocr import invoice_parser

    buf = BytesIO()
    c = canvas.Canvas(buf)
    c.rect(40, 700, 300, 40)
    c.save()
    asked = []
    monkeypatch.setattr(settings, "ocr_tesseract_tables", True)
    monkeypatch.setattr(settings, "allow_mock_ocr", True)
    monkeypatch.setattr(settings, "gemini_api_key", None)
    monkeypatch.setattr(settings, "gemini_api_keys", None)
    monkeypatch.setattr(ocr, "is_scanned_pdf", lambda data, *a, **k: False)
    monkeypatch.setattr(invoice_parser, "parse_scanned_invoice", lambda *a, **k: asked.append(1))
    ocr.process_document("outlines", buf.getvalue(), "application/pdf", doc_type="invoice")
    assert asked
