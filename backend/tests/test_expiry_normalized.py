"""An expiry printed as month and year means the end of that month: "Mar-28"
is 2028-03-31, never 28 March of this year (D-00004's PERACETAMOL 12)."""
import pytest

from app.services.connectors.mapping import flatten_rows
from app.services.ocr.postprocess import normalize_expiry, postprocess_fields


@pytest.mark.parametrize("printed, iso", [
    ("Mar-28", "2028-03-31"), ("03/28", "2028-03-31"), ("03-2028", "2028-03-31"),
    ("MAR 2028", "2028-03-31"), ("Feb-28", "2028-02-29"), ("Feb-27", "2027-02-28"),
    ("Aug'26", "2026-08-31"), ("12/26", "2026-12-31"), ("2028-03", "2028-03-31"),
    ("31/03/2028", "2028-03-31"), ("15-08-2027", "2027-08-15"),
])
def test_an_expiry_reads_as_the_date_it_means(printed, iso):
    assert normalize_expiry(printed) == iso


@pytest.mark.parametrize("printed", ["", None, "13/28", "2028/13"])
def test_no_month_no_date(printed):
    assert normalize_expiry(printed) is None


def test_the_reading_carries_the_end_of_the_month():
    fields = {"line_items": [{"expiry": {"value": "Mar-28", "confidence": 1.0}}], "invoice": {}}
    out = postprocess_fields("invoice", fields)
    assert out["line_items"][0]["expiry"] == {"value": "Mar-28", "confidence": 1.0, "normalized": "2028-03-31"}


def test_tcs_is_an_export_column():
    payload = {"doc_type": "invoice", "data": {"supplier": {}, "invoice": {
        "total_amount": {"value": "602989.00"}, "tcs_amount": {"value": "60.29"}},
        "line_items": [{"description": {"value": "PERACETAMOL 12"}}]}}
    row = flatten_rows(payload)[0]
    assert row["tcs_amount"] == "60.29" and row["final_amount"] == "602989.00"
