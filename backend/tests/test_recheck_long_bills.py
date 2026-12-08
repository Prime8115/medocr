"""Recheck on long bills: which page a line or total is shown from."""
import pytest

from app.services import recheck


def _leaf(value):
    return {"value": value, "confidence": 0.9}


def _long_bill(monkeypatch, texts):
    from app.config import settings
    from app.services.ocr import pdf_utils
    monkeypatch.setattr(settings, "ocr_ai_review_max_pages", 2)
    monkeypatch.setattr(pdf_utils, "page_count", lambda _: len(texts))
    monkeypatch.setattr(pdf_utils, "split_pdf", lambda *_: [str(n + 1).encode() for n in range(len(texts))])
    monkeypatch.setattr(pdf_utils, "extract_text_pages", lambda _: texts)


def _line(description="PERACETAMOL 0", batch="PK01", amount="243787.50"):
    return {"line_items": [{"description": _leaf(description), "batch_no": _leaf(batch),
                            "amount": _leaf(amount)}]}


COPY = "TAX INVOICE\n{caption}\nPERACETAMOL 0 PK01 Mar-26 9850 24.75 2,43,787.50\nPERACETAMOL 18 PK18 3,42,203.40"


def test_a_line_on_printed_copies_is_shown_from_the_first_copy(monkeypatch):
    # D-00004: four pages, Original / Duplicate / Triplicate / Extra copy.
    _long_bill(monkeypatch, [COPY.format(caption=c) for c in (
        "ORIGINAL FOR RECIPIENT", "DUPLICATE FOR TRANSPORTER", "TRIPLICATE FOR SUPPLIER", "EXTRA COPY")])
    for field in ("description", "batch_no", "expiry", "quantity", "amount"):
        assert recheck._pages(b"pdf", "application/pdf", _line(), f"line_items[0].{field}")[0] == b"1"


def test_a_line_on_a_later_page_of_a_long_bill_is_found(monkeypatch):
    texts = ["head\nDOLO 650 DL1 100.00", "CROCIN ADVANCE CR77 Mar-27 10 1,250.00", "Total 1,350.00"]
    _long_bill(monkeypatch, texts)
    fields = _line("CROCIN ADVANCE", "CR77", "1250.00")
    assert recheck._pages(b"pdf", "application/pdf", fields, "line_items[0].expiry")[0] == b"2"


def test_a_misread_or_wrapped_name_does_not_lose_the_line(monkeypatch):
    # The name is wrapped onto two rows with another cell between; batch and
    # amount still point at the page.
    texts = ["head", "CROCIN 30004 CR77 1,250.00\nADVANCE TAB", "foot"]
    _long_bill(monkeypatch, texts)
    fields = _line("CROCIN ADVANCE TAB", "CR77", "1250.00")
    assert recheck._pages(b"pdf", "application/pdf", fields, "line_items[0].ptr")[0] == b"2"


def test_the_same_product_on_two_different_pages_is_not_guessed(monkeypatch):
    texts = ["CROCIN ADVANCE CR77 1,250.00 qty 10", "CROCIN ADVANCE CR77 1,250.00 qty 10 other line", "foot"]
    _long_bill(monkeypatch, texts)
    with pytest.raises(recheck.RecheckError, match="View source pages"):
        recheck._pages(b"pdf", "application/pdf", _line("CROCIN ADVANCE", "CR77", "1250.00"),
                       "line_items[0].ptr")


def test_an_amount_alone_does_not_place_a_line(monkeypatch):
    # Only the amount is printed on page 2 - the name and batch are not.
    _long_bill(monkeypatch, ["head", "SOMETHING ELSE 1,250.00", "foot"])
    with pytest.raises(recheck.RecheckError, match="safely locate"):
        recheck._pages(b"pdf", "application/pdf", _line("CROCIN ADVANCE", "CR77", "1250.00"),
                       "line_items[0].ptr")


def test_a_scanned_long_bill_tells_the_reviewer_how_to_pick_the_page(monkeypatch):
    _long_bill(monkeypatch, ["", "", "", ""])
    with pytest.raises(recheck.RecheckError) as err:
        recheck._pages(b"pdf", "application/pdf", _line(), "line_items[0].batch_no")
    assert "Use this page for rechecks" in str(err.value)


def test_a_scanned_long_bill_rechecks_totals_on_its_last_page(monkeypatch):
    _long_bill(monkeypatch, ["", "", "", "", "", ""])
    fields = {"invoice": {"total_amount": _leaf("602989.00")}}
    assert recheck._pages(b"pdf", "application/pdf", fields, "invoice.total_amount")[0] == b"6"
    assert recheck._pages(b"pdf", "application/pdf", fields, "supplier.name")[0] == b"1"


def test_an_amount_glued_to_the_next_cell_does_not_lose_the_line(monkeypatch):
    # As D-00004 prints it: the amount runs into the pack, "243787.501X10 TAB".
    line = " 1 SAFLOMN PK PERACETAMOL 0  95.00 PK01 Mar-26  9850  25.00  24.75  243787.501X10 TAB 3004 1"
    _long_bill(monkeypatch, ["ORIGINAL FOR RECIPIENT\n" + line, "DUPLICATE FOR TRANSPORTER\n" + line, "foot"])
    for field in ("batch_no", "description", "expiry"):
        assert recheck._pages(b"pdf", "application/pdf", _line(), f"line_items[0].{field}")[0] == b"1"


@pytest.mark.parametrize("value, text, printed", [
    ("602989.00", "6,02,989.00NET INVOICE VALUE :Rs. :", True),
    ("243787.50", "24.75  243787.501X10 TAB", False),     # .501 is another figure
    ("12", "Batch AB12X", False),                           # whole numbers stay strict
    ("12.50", "PARACETAMOL 12.50MG", True),
    ("2.50", "Rate 12.50MG", False),
])
def test_an_amount_run_into_the_next_word_still_counts_as_printed(value, text, printed):
    assert recheck.printed_on_page(value, "money", text) is printed


def test_a_total_printed_against_its_label_is_found_on_a_long_bill(monkeypatch):
    foot = "6,02,989.00NET INVOICE VALUE :Rs. :  Six Lakhs Two Thousand Nine Hundred Eighty-Nine Only"
    _long_bill(monkeypatch, ["ORIGINAL FOR RECIPIENT\nhead\n" + foot, "DUPLICATE FOR TRANSPORTER\nhead\n" + foot,
                            "TRIPLICATE FOR SUPPLIER\nhead\n" + foot])
    fields = {"invoice": {"total_amount": _leaf("602989.00")}}
    assert recheck._pages(b"pdf", "application/pdf", fields, "invoice.total_amount")[0] == b"1"
