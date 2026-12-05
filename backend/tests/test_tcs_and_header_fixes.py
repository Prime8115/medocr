"""Soham ERP's D-00004, as a client reviewed it: the Net Amount is the NET
INVOICE VALUE including the TCS the seller collects; the amount in words
"Six Lakhs ..." reads; a supplier name cut short is completed from its heading
line; and Recheck finds a header field on a long bill (names and figures
synthetic)."""
import pytest

from app.services import recheck
from app.services.ocr.amount_words import total_from_words
from app.services.ocr.invoice_checks import (
    complete_supplier_name,
    reconcile_invoice,
    record_tcs,
    tcs_collected,
)
from app.services.ocr.invoice_parser import _total_by_cross_foot

FOOT = """Total of Taxable Charges : 520.00 IGST % : 28.00 145.60
Total Taxable Value : 599272.00 22460 1234.00 Basic 598752.00
IGST VALUE 3656.93
Total 602928.93
TCS 0.010% 60.29
Rounding -0.22
TCS : 0.010% on 602928.93 = TCS Value INR 60.29
Rs. : Six Lakhs Two Thousand Nine Hundred Eighty-Nine Only NET INVOICE VALUE : 6,02,989.00
"""


def _leaf(v):
    return {"value": v, "confidence": 1.0}


def _fields(total="602989.00"):
    amounts = ["243787.50", "342203.40", "386.10", "12375.00"]
    return {"line_items": [{"amount": _leaf(a)} for a in amounts],
            "invoice": {"total_amount": _leaf(total), "total_taxable_amount": _leaf("599272.00"),
                        "total_gst_amount": _leaf("3656.93"), "total_igst_amount": _leaf("3656.93"),
                        "round_off": _leaf("-0.22")}}


@pytest.mark.parametrize("words, value", [
    ("Rs. : Six Lakhs Two Thousand Nine Hundred Eighty-Nine Only", "602989.00"),
    ("Rs. Six Lakhs Only", "600000.00"),
    ("Rupees Two Crores Five Lakhs Only", "20500000.00"),
    ("Rupees Fifty-One Thousand Five Hundred Eighty-Three Only", "51583.00"),
])
def test_plural_scales_and_a_colon_after_rs_read(words, value):
    assert total_from_words(words) == value


def test_the_tcs_figure_is_read_but_not_its_rate_or_base():
    assert tcs_collected(FOOT, 602989.00) == [60.29]
    assert tcs_collected("Total 1000.00", 1000.0) == []


def test_the_net_invoice_value_reconciles_with_charges_tcs_and_round_off():
    fields = _fields()
    report = reconcile_invoice(fields, None, "602989.00", page_text=FOOT)
    assert report["total_reconciles"] is True
    assert report["total_reconciled_by"] == "lines + taxable charges + bill tax + TCS + round-off"
    assert report["total_built_from_lines"] == "602989.00"
    assert report["total_in_words_disagrees"] is False
    assert record_tcs(fields, report, FOOT) == "60.29"
    assert fields["invoice"]["tcs_amount"]["value"] == "60.29"


def test_tcs_is_not_recorded_where_the_total_does_not_need_it():
    fields = _fields(total="602928.93")
    report = reconcile_invoice(fields, None, None, page_text=FOOT)
    assert "TCS" not in report["total_reconciled_by"]
    assert record_tcs(fields, report, FOOT) is None and "tcs_amount" not in fields["invoice"]


def test_the_parser_keeps_a_total_that_tcs_explains():
    meta = {"total_amount": _leaf("602989.00"), "total_taxable_amount": _leaf("599272.00"),
            "total_igst_amount": _leaf("3656.93")}
    _total_by_cross_foot(meta, FOOT.replace("Rs. : Six Lakhs Two Thousand Nine Hundred Eighty-Nine Only", ""))
    assert meta["total_amount"]["value"] == "602989.00"


PAGE = """TAX INVOICE ORIGINAL FOR RECIPIENT
SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED
S-16/181 SHANTI APPT,SOHAM SQU NEAR VARDAN TOWER
State : Gujarat, 24 GSTIN : 24AAKCM3927B1ZQ , Registered
To, PAN : AWGPV7107B Bill No. : D-00004
XYZ COMPANY PVT LTD
"""


@pytest.mark.parametrize("read, kept", [
    ("ERP SOLUTIONS PRIVATE", "SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED"),
    ("SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED",
     "SAI VENKATA RAMADA SOHAM ERP SOLUTIONS PRIVATE LIMITED"),
    ("SOHAM", "SOHAM"),                         # too short to complete
    ("SOHAM SQU", "SOHAM SQU"),                 # only in an address line
    ("XYZ", "XYZ"),
    # Never just an ending or a full stop: the reader leaves those off on purpose.
    ("SAI VENKATA RAMADA SOHAM ERP", "SAI VENKATA RAMADA SOHAM ERP"),
])
def test_a_supplier_name_cut_short_is_completed_from_its_heading_line(read, kept):
    fields = {"supplier": {"name": _leaf(read)}}
    complete_supplier_name(fields, PAGE)
    assert fields["supplier"]["name"]["value"] == kept


def _long_bill(monkeypatch, texts):
    from app.config import settings
    from app.services.ocr import pdf_utils
    monkeypatch.setattr(settings, "ocr_ai_review_max_pages", 2)
    monkeypatch.setattr(pdf_utils, "page_count", lambda _: 4)
    monkeypatch.setattr(pdf_utils, "split_pdf", lambda *_: [b"1", b"2", b"3", b"4"])
    monkeypatch.setattr(pdf_utils, "extract_text_pages", lambda _: texts)


def test_recheck_finds_header_fields_and_totals_on_a_long_bill(monkeypatch):
    _long_bill(monkeypatch, ["head", "lines", "Total 602989.00", "head copy"])
    fields = {"invoice": {"total_amount": _leaf("602989.00")}}
    for path in ("supplier.name", "supplier.gstin", "bill_to.address", "invoice.invoice_date"):
        assert recheck._pages(b"pdf", "application/pdf", fields, path)[0] == b"1"
    assert recheck._pages(b"pdf", "application/pdf", fields, "invoice.total_amount")[0] == b"3"


def test_recheck_still_abstains_on_a_total_no_page_prints(monkeypatch):
    _long_bill(monkeypatch, ["head", "lines", "Total 602989.00", ""])
    fields = {"invoice": {"total_amount": _leaf("1.00")}}
    with pytest.raises(recheck.RecheckError, match="safely locate"):
        recheck._pages(b"pdf", "application/pdf", fields, "invoice.total_amount")


@pytest.mark.parametrize("read, page", [
    ("Abbott Healthcare Pvt. Ltd", "Abbott Healthcare Pvt. Ltd.\nTAX INVOICE"),
    ("DOLAMIND PHARMACEUTICAL", "DOLAMIND PHARMACEUTICAL PVT.LTD.\n"),
    ("KREIT PHARMA PVT LTD", "Terms & Conditions FOR KREIT PHARMA PVT LTD\nKREIT PHARMA PVT LTD"),
    ("HINDUSTANCAPSULELLP", "HINDUSTANCAPSULELLP EASTERNAGENCIESHEALTHCARE PVTLTD CREDITNOTEINVOICE"),
    ("MEDIV PHARMA", "Terms & Conditions FOR MEDIV PHARMA"),
])
def test_a_name_read_whole_is_never_changed(read, page):
    fields = {"supplier": {"name": _leaf(read)}}
    assert complete_supplier_name(fields, page) is None
    assert fields["supplier"]["name"]["value"] == read
