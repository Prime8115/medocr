"""The bill's round-off in the invoice header, beside its Net Amount (total_amount)."""
import pytest

from app.services.connectors.mapping import flatten_rows
from app.services.ocr.invoice_checks import sign_round_off
from app.services.ocr.invoice_header import extract_round_off


@pytest.mark.parametrize("text, expected", [
    ("Total 51582.96\nRounding    0.04\nNET INVOICE VALUE : 51,583.00", "0.04"),
    ("Round Off -0.36", "-0.36"),
    ("ROUNDING OFF 0.40", "0.40"),
    ("Round Off(+) 0.12", "0.12"),
    ("Round Off(-) 0.12", "-0.12"),
    ("Round off 0.33-", "-0.33"),
    ("Less Rounding Off 0.44 0.44", "-0.44"),
    ("Round Off : -.40", "-0.40"),
    ("Round off: +0.20", "0.20"),
    ("Roundoff 0.49", "0.49"),
    ("R/Off -0.2", "-0.20"),
    ("Round Off Amt : 0.30", "0.30"),
    ("RoundedOff 0.00\nNetPayable 137,475.00", "0.00"),
    ("Round Off -0.10 For ACME PHARMA", "-0.10"),
    # Every copy prints the same one.
    ("Rounding 0.04\n...\nRounding 0.04", "0.04"),
])
def test_the_printed_round_off_is_read_with_its_sign(text, expected):
    assert extract_round_off(text) == expected


@pytest.mark.parametrize("text", [
    "TOTAL (ROUNDED OFF) : 73,000.00",          # a rounded total, not a round-off
    "Round Off Value : 123,456.000",
    "Grand total (Round off) 12000.00",
    "Round Off\n12345.00",
    "Rounding 0.04\nRounding 0.05",              # two different figures
    "Less Rounding Off 0.00 0.24",               # two figures under one label
    "No rounding printed here",
])
def test_nothing_is_read_where_the_bill_names_no_single_round_off(text):
    assert extract_round_off(text) is None


def _invoice(**values):
    return {"invoice": {k: {"value": v} for k, v in values.items()}}


def test_an_unsigned_round_off_takes_the_sign_the_figures_prove():
    # Taxable + GST = 64,276.20, Net Amount 64,276.00: the 0.20 came off.
    f = _invoice(round_off="0.20", total_amount="64276.00", total_taxable_amount="55212.50",
                 total_gst_amount="9063.70")
    sign_round_off(f)
    assert f["invoice"]["round_off"]["value"] == "-0.20"


def test_a_round_off_the_figures_agree_with_is_left_alone():
    f = _invoice(round_off="0.04", total_amount="51583.00", total_taxable_amount="44435.70",
                 total_gst_amount="7147.26")
    sign_round_off(f)
    assert f["invoice"]["round_off"]["value"] == "0.04"
    # Freight or a credit note in the total: the figures settle nothing.
    f = _invoice(round_off="0.10", total_amount="6577.10", total_taxable_amount="6000.00",
                 total_gst_amount="300.00")
    sign_round_off(f)
    assert f["invoice"]["round_off"]["value"] == "0.10"


def test_net_amount_and_round_off_reach_the_flat_export_rows():
    payload = {"doc_type": "invoice", "data": {
        "supplier": {}, "bill_to": {}, "ship_to": {},
        "invoice": {"invoice_no": {"value": "1"}, "total_amount": {"value": "51583.00"},
                    "round_off": {"value": "0.04"}},
        "line_items": [{"description": {"value": "X"}}],
    }}
    [row] = flatten_rows(payload)
    assert row["invoice_net_amount"] == "51583.00" and row["final_amount"] == "51583.00"
    assert row["round_off"] == "0.04"
