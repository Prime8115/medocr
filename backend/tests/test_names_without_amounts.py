"""A GST group's subtotal printed into the name column is not part of a
product's name, whichever reader read the bill (invoice_checks)."""
from app.services.ocr.invoice_checks import amounts_out_of_names


def _fields(names, amounts):
    return {"line_items": [{"description": {"value": n, "confidence": 0.9}, "amount": {"value": a, "confidence": 1}}
                           for n, a in zip(names, amounts)],
            "invoice": {"total_taxable_amount": {"value": "599272.00"}, "total_amount": {"value": "602928.93"}}}


def _names(fields):
    return [i["description"]["value"] for i in fields["line_items"]]


AMOUNTS = ["243787.50", "342203.40", "386.10", "12375.00"]


def test_a_subtotal_at_the_end_of_the_line_above_goes():
    # Aneri's reading of the Soham ERP bill.
    fields = _fields(["PERACETAMOL 0", "PERACETAMOL 18 386.10", "PERACETAMOL 12 12375.00", "PERACETAMOL 28"],
                     AMOUNTS)
    assert amounts_out_of_names(fields) == 2
    assert _names(fields) == ["PERACETAMOL 0", "PERACETAMOL 18", "PERACETAMOL 12", "PERACETAMOL 28"]


def test_a_subtotal_at_the_start_goes_whichever_reader():
    fields = _fields(["585990.90 PERACETAMOL 0", "PERACETAMOL 18"], AMOUNTS[:2])
    groups = {"groups": [{"taxable": 585990.90, "rate": 0.0, "tax": 0.0}], "charges": []}
    assert amounts_out_of_names(fields, groups) == 1
    assert _names(fields)[0] == "PERACETAMOL 0"


def test_a_group_subtotal_known_only_from_the_groups_goes_at_the_end_too():
    fields = _fields(["PERACETAMOL 18 585990.90"], ["342203.40"])
    groups = {"groups": [{"taxable": 585990.90, "rate": 0.0, "tax": 0.0}], "charges": []}
    assert amounts_out_of_names(fields, groups) == 1


def test_figures_that_belong_to_the_name_stay():
    names = ["DOLO 650", "PARACETAMOL 650.00", "12.50 MG GLIMEPIRIDE", "SYRUP 100ML", "CREAM 0.05%"]
    fields = _fields(names, ["10.00", "20.00", "30.00", "40.00", "50.00"])
    assert amounts_out_of_names(fields) == 0
    assert _names(fields) == names
