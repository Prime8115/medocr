"""Custom fields read from a bill by their aliases, and learned for a supplier
from approved corrections - no AI call."""
import pytest

import app.api.documents as documents_module
from app.models.document import Document
from app.models.field_config import FieldDefinition
from app.models.shop import Shop
from app.services import custom_fields
from tests.conftest import sample_image
from tests.test_field_settings import GSTIN, _login, _setup

API = "/api/v1/invoices"


# --- finding values ----------------------------------------------------------------

@pytest.mark.parametrize("page, value", [
    ("Invoice No: INV-1   P.O. Number: PO-2026-1052\nDate: 01-12-2026", "PO-2026-1052"),
    ("PO No.  PO-2026-1052", "PO-2026-1052"),
    ("Order Ref.:\nPO/2026/77", "PO/2026/77"),
    ("p o number - 4519", "4519"),
])
def test_a_header_value_is_found_after_an_alias(page, value):
    assert custom_fields.find_header(page, ["PO No.", "P.O. Number", "Order Ref."]) == value


@pytest.mark.parametrize("page", [
    "Invoice No: INV-1  Date: 01-12-2026",                        # not printed
    "PO No: PO-1  ...  P.O. Number: PO-2",                        # two different values: no telling which
    "PO No: Date 12",                                             # a word after the label is the next label
    "SPO Nos 12345",                                              # not the alias, part of another word
])
def test_nothing_is_guessed(page):
    assert custom_fields.find_header(page, ["PO No", "P.O. Number"]) is None


def test_a_date_field_takes_only_a_date():
    assert custom_fields.find_header("Order Date: 30.06.2025 Ref 77", ["Order Date"], "date") == "30.06.2025"
    assert custom_fields.find_header("Order Date: soon", ["Order Date"], "date") is None


def test_a_detail_value_is_the_column_under_an_alias():
    extras = [{"label": "Q.Dis.", "value": "1"}, {"label": "Sch", "value": "2+1"}]
    assert custom_fields.find_column(extras, ["Q Dis", "Qty Discount"]) == "1"
    assert custom_fields.find_column(extras, ["Other"]) is None


def test_the_label_in_front_of_a_value_is_its_cell():
    page = "Invoice No: 12   Cust Order Ref : PO-77\nTotal 100"
    assert custom_fields._label_before(page, "PO-77") == "Cust Order Ref"
    assert custom_fields._label_before("PO-77 and PO-77", "PO-77") is None   # printed twice


# --- through a reading, the API and an approval ----------------------------------------------

PAGE = "SUPPLIER PVT LTD GSTIN {gstin}\nInvoice No: INV-{n}   {label}: {po}\nGrand Total 1000.00"


def _reading(po, label="P.O. Number", n=1):
    leaf = lambda v: {"value": v, "confidence": 1.0}  # noqa: E731
    return {
        "doc_type": "invoice",
        "fields": {"supplier": {"name": leaf("SUPPLIER PVT LTD"), "gstin": leaf(GSTIN)}, "bill_to": {}, "ship_to": {},
                   "invoice": {"invoice_no": leaf(f"INV-{n}"), "invoice_date": leaf("22-09-2025"),
                               "total_amount": leaf("1000.00")},
                   "line_items": [{"description": leaf("MED"), "quantity": leaf("10"), "batch_no": leaf("B-1"),
                                   "rate": leaf("100.00"), "amount": leaf("1000.00"),
                                   "extras": [{"label": "Q.Dis.", "value": "2", "confidence": 0.9}]}]},
        "meta": {"page_text": PAGE.format(gstin=GSTIN, n=n, label=label, po=po), "total_reconciles": True},
    }


@pytest.fixture()
def abc(client, db_session, monkeypatch):
    platform, partner, pdis, orgs = _setup(client, db_session)
    client.post("/v1/platform/fields", headers=platform, json={
        "code": "purchase_order_number", "name": "Purchase Order Number", "field_type": "header",
        "aliases": ["PO No.", "P.O. Number"]})
    client.post("/v1/partner/fields", headers=partner, json={
        "code": "qty_discount", "name": "Qty discount", "field_type": "detail", "data_type": "number",
        "aliases": ["Q.Dis.", "Qty Disc"]})
    client.put(f"/v1/partner/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "purchase_order_number", "enabled": True, "requirement": "mandatory"},
        {"code": "qty_discount", "enabled": True, "requirement": "optional"}]})
    readings = []
    monkeypatch.setattr(documents_module, "process_document",
                        lambda *a, **k: readings.pop(0))
    return _login(client, "admin@abc.example"), readings


def _upload(client, headers):
    r = client.post(f"{API}/upload", headers=headers, files={"file": ("a.png", sample_image("INVOICE"), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()["invoice_id"]


def test_custom_fields_are_read_from_the_page_and_the_columns(client, abc):
    headers, readings = abc
    readings.append(_reading("PO-2026-1052"))
    result = client.get(f"{API}/{_upload(client, headers)}/result", headers=headers).json()
    assert result["header"]["purchase_order_number"] == {"value": "PO-2026-1052", "confidence": 0.8}
    assert result["details"][0]["fields"]["qty_discount"] == {"value": "2", "confidence": 0.8}
    assert result["missing_mandatory"] == []


def test_a_mandatory_custom_field_not_on_the_bill_holds_it_in_review(client, abc):
    headers, readings = abc
    readings.append(_reading("PO-1", label="Reference"))
    doc_id = _upload(client, headers)
    result = client.get(f"{API}/{doc_id}/result", headers=headers).json()
    assert result["header"]["purchase_order_number"]["value"] is None
    assert result["missing_mandatory"] == ["purchase_order_number"]
    assert client.post(f"{API}/{doc_id}/approve", headers=headers, json={}).status_code == 409


def test_an_approved_correction_teaches_the_suppliers_label(client, db_session, abc):
    headers, readings = abc
    readings.append(_reading("PO-7781", label="Cust Order Ref", n=1))
    doc_id = _upload(client, headers)
    client.put(f"{API}/{doc_id}/result", headers=headers, json={"header": {"purchase_order_number": "PO-7781"}})
    checks = [c["id"] for c in client.get(f"{API}/{doc_id}/result", headers=headers).json()["open_checks"]]

    s = db_session()
    shop = s.query(Shop).filter(Shop.id == s.get(Document, doc_id).shop_id).one()
    assert not (shop.settings or {}).get("custom_field_labels")         # saved, not yet learned
    s.close()
    assert client.post(f"{API}/{doc_id}/approve", headers=headers, json={"acknowledged": checks}).status_code == 200
    s = db_session()
    shop = s.query(Shop).filter(Shop.id == s.get(Document, doc_id).shop_id).one()
    assert shop.settings["custom_field_labels"][GSTIN]["purchase_order_number"]["labels"] == ["Cust Order Ref"]
    field = s.query(FieldDefinition).filter(FieldDefinition.code == "purchase_order_number").one()
    assert "PO-7781" in field.sample_values
    s.close()

    # The supplier's next bill arrives with it filled in.
    readings.append(_reading("PO-8890", label="Cust Order Ref", n=2))
    nxt = client.get(f"{API}/{_upload(client, headers)}/result", headers=headers).json()
    assert nxt["header"]["purchase_order_number"]["value"] == "PO-8890"


def test_a_field_the_software_does_not_enable_is_not_read(client, db_session, abc):
    headers, readings = abc
    s = db_session()
    from app.models.field_config import SoftwareFieldSetting
    s.query(SoftwareFieldSetting).filter(SoftwareFieldSetting.field_code == "qty_discount").one().enabled = False
    s.commit()
    s.close()
    readings.append(_reading("PO-1"))
    doc_id = _upload(client, headers)
    s = db_session()
    item = s.get(Document, doc_id).payload["fields"]["line_items"][0]
    s.close()
    assert "custom" not in item
