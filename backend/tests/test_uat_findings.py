"""What Soham's acceptance test found: ordinary invoice layouts read wrong."""
import pytest

from app.services.ocr import parties, process_document
from tests.fixtures.made_invoices import BUYER, FAR_BUYER, SELLER, document, item, items

NAMES = {"plain": ("Batch", "Exp", "Qty", "Free", "Taxable"),
         "scheme": ("B.No.", "Expiry", "Quantity", "Sch.", "Amount"),
         "long": ("Batch No.", "Exp.Dt", "Qty.", "Free Qty", "Taxable Value")}
TAX = {
    "GST% CGST SGST": (["GST%", "CGST", "SGST"], lambda i: [i["gst"], i["half"], i["half"]], False),
    "CGST SGST GST%": (["CGST", "SGST", "GST%"], lambda i: [i["half"], i["half"], i["gst"]], False),
    "GST% GST Amt": (["GST%", "GST Amt"], lambda i: [i["gst"], i["tax"]], False),
    "GST% CGST Amt SGST Amt": (["GST%", "CGST Amt", "SGST Amt"], lambda i: [f"{i['gst']}%", i["half"], i["half"]], False),
    "GST% IGST CGST SGST": (["GST%", "IGST", "CGST", "SGST"], lambda i: [i["gst"], "0.00", i["half"], i["half"]], False),
    "GST% IGST": (["GST%", "IGST"], lambda i: [i["gst"], i["tax"]], True),
    "Tax% Tax Amt": (["Tax%", "Tax Amt"], lambda i: [i["gst"], i["tax"]], False),
    "CGST% SGST%": (["CGST%", "SGST%"], lambda i: [i["gst"] / 2, i["gst"] / 2], False),
}
# Tax in rupees that is also a GST rate: 9.00 of CGST on a 5% line is not 9%.
LIKE_RATES = [item(0, 10, "36.00", 5), item(1, 5, "20.00", 12), item(2, 1, "100.00", 18), item(3, 10, "10.00", 5)]


def _v(node, key):
    return ((node or {}).get(key) or {}).get("value")


@pytest.mark.parametrize("names", NAMES)
@pytest.mark.parametrize("tax", TAX)
@pytest.mark.parametrize("lines", [items(), LIKE_RATES], ids=["usual", "like-rates"])
def test_every_tax_layout_is_read_whole(tax, names, lines):
    heads, cells, igst = TAX[tax]
    pdf, printed, total = document(lines=lines, tax=(heads, cells), names=NAMES[names], igst=igst,
                                   buyer=FAR_BUYER if igst else BUYER)
    fields = process_document("d", pdf, "application/pdf", "invoice")["fields"]
    assert _v(fields["supplier"], "address") == SELLER["address"]   # and not "Bill To" after it
    assert float(_v(fields["invoice"], "total_amount")) == float(total)
    assert len(fields["line_items"]) == len(printed)
    for read, line in zip(fields["line_items"], printed):
        tax_read = sum(float(_v(read, f"{h}_amount") or 0) for h in ("cgst", "sgst", "igst", "utgst"))
        assert (_v(read, "batch_no"), _v(read, "expiry")) == (line["batch"], line["expiry"])
        assert float(_v(read, "gst_percent")) == line["gst"]
        assert tax_read == pytest.approx(float(line["tax"]), abs=0.011)
        assert float(_v(read, "amount")) == float(line["amount"])
        assert (float(_v(read, "quantity")), float(_v(read, "free_quantity") or 0)) == (line["quantity"], line["free"])


def test_a_scheme_discount_beside_the_quantity_is_not_free_goods():
    from app.services.ocr.invoice_parser import _build_item, _map_columns

    head = ["Product Name", "Batch", "Exp", "Qty", "Sch.", "Rate", "Amount"]
    row = ["PARACETAMOL 650 TAB", "PCM2401", "01/27", "10", "3.50", "20.00", "200.00"]
    assert _v(_build_item(row, _map_columns(head), head, []), "free_quantity") is None
    row[4] = "2"
    assert _v(_build_item(row, _map_columns(head), head, []), "free_quantity") == "2"


def test_a_grn_s_number_is_not_part_of_the_supplier_s_address():
    pdf, _, _ = document("GOODS RECEIPT NOTE", "GRN No: GRN/26-27/00562", extra=["Supplier Invoice No: INV-9917"])
    fields = process_document("d", pdf, "application/pdf", "invoice")["fields"]
    assert _v(fields["supplier"], "address") == SELLER["address"]


@pytest.mark.parametrize("own", [None, [BUYER["gstin"]]])
def test_the_buyer_s_gstin_is_never_given_as_the_supplier_s(own):
    pdf, _, _ = document(seller={**SELLER, "gstin": None})
    fields = process_document("d", pdf, "application/pdf", "invoice", own_gstins=own)["fields"]
    assert _v(fields["supplier"], "gstin") is None and _v(fields["bill_to"], "gstin") == BUYER["gstin"]


def test_a_supplier_s_gstin_stays_when_the_buyer_prints_none():
    pdf, _, _ = document(buyer={**BUYER, "gstin": "Unregistered"})
    fields = process_document("d", pdf, "application/pdf", "invoice")["fields"]
    assert _v(fields["supplier"], "gstin") == SELLER["gstin"] and _v(fields["bill_to"], "gstin") is None


def _parties(supplier_gstin, buyer_gstin):
    leaf = lambda v: {"value": v, "confidence": 0.97 if v else None}  # noqa: E731
    return {"supplier": {"name": leaf(SELLER["name"]), "gstin": leaf(supplier_gstin)},
            "bill_to": {"name": leaf(BUYER["name"]), "gstin": leaf(buyer_gstin)}, "ship_to": {}}


def test_one_gstin_printed_under_the_buyer_but_marked_as_the_supplier_s_own():
    g = SELLER["gstin"]
    fields = _parties(g, None)
    parties.resolve(fields, f"{SELLER['name']}\nBill To: {BUYER['name']}\nSurat\nOur GSTIN: {g}")
    assert _v(fields["supplier"], "gstin") == g


def test_a_photo_with_one_gstin_for_both_parties_is_held_in_doubt():
    fields = _parties(BUYER["gstin"], BUYER["gstin"])
    notes = parties.resolve(fields, "")
    assert notes and fields["supplier"]["gstin"]["confidence"] <= 0.3
    assert fields["bill_to"]["gstin"]["confidence"] == 0.97


def test_a_total_that_does_not_match_is_told_with_both_figures():
    lines = items()
    pdf, _, _ = document(lines=lines)
    from app.services.ocr.verify import verify_invoice

    result = process_document("d", pdf, "application/pdf", "invoice")
    result["fields"]["invoice"]["total_amount"]["value"] = "99999.00"
    report = {**result["meta"], "total_reconciles": False, "line_items_total": "100.00"}
    check = next(c for c in verify_invoice(result["fields"], report)["checks"] if c["id"] == "total_reconciles")
    assert "100.00" in check["message"] and "99999.00" in check["message"]
