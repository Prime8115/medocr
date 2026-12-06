"""A client's own column list on a connection: chosen from the fields MediScan
exports, or a printed column it has no name for ("extra:<heading>"), checked
when saved, and delivered in that shape."""
import pytest

from app.services.connectors import mapping
from tests.conftest import register_and_login

PAYLOAD = {"doc_type": "invoice", "document_id": "doc_1", "data": {
    "supplier": {"name": {"value": "SOHAM PHARMA"}, "gstin": {"value": "24AAKCM3927B1ZQ"}},
    "invoice": {"invoice_no": {"value": "D-00004"}, "total_amount": {"value": "602989.00"},
                "tcs_amount": {"value": "60.29"}},
    "line_items": [{"description": {"value": "PERACETAMOL 18"}, "quantity": {"value": "12345"},
                    "extras": [{"label": "Q.Dis.", "value": "1234F"}, {"label": "Sr.", "value": "2"}]}]}}


def test_every_ready_made_profile_uses_known_fields():
    for name, prof in mapping.PROFILES.items():
        assert mapping.check_columns(prof.get("invoice", [])), name


def test_a_client_list_delivers_its_own_headings_and_an_extra_column():
    columns = mapping.check_columns([
        {"header": "Party", "field": "supplier"}, {"header": "Bill No", "field": "invoice_no"},
        {"header": "Item", "field": "description"}, {"header": "Qty", "field": "quantity"},
        {"header": "Qty Disc", "field": "extra:Q.Dis."}, {"header": "TCS", "field": "tcs_amount"}])
    csv = mapping.render_csv(PAYLOAD, {"columns": columns})
    assert csv.splitlines() == ["Party,Bill No,Item,Qty,Qty Disc,TCS",
                                "SOHAM PHARMA,D-00004,PERACETAMOL 18,12345,1234F,60.29"]


@pytest.mark.parametrize("columns, words", [
    ([{"header": "", "field": "supplier"}], "heading"),
    ([{"header": "Party", "field": "supplier"}, {"header": "party", "field": "invoice_no"}], "twice"),
    ([{"header": "X", "field": "colour"}], "not a field"),
    ([{"header": "X", "field": "extra:"}], "printed heading"),
])
def test_a_column_list_that_cannot_work_is_refused(columns, words):
    with pytest.raises(mapping.ColumnsError, match=words):
        mapping.check_columns(columns)


def test_the_api_saves_checks_and_clears_a_column_list(client, db_session):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "file_export", "name": "Client B", "config": {"format": "csv", "profile": "generic"}}).json()
    good = client.patch(f"/v1/connectors/{made['id']}", headers=headers, json={"config": {"columns": [
        {"header": " Item ", "field": "description"}, {"header": "Qty Disc", "field": "extra:Q.Dis."}]}})
    assert good.status_code == 200, good.text
    assert good.json()["config"]["columns"] == [{"header": "Item", "field": "description"},
                                                {"header": "Qty Disc", "field": "extra:Q.Dis."}]
    bad = client.patch(f"/v1/connectors/{made['id']}", headers=headers,
                       json={"config": {"columns": [{"header": "X", "field": "colour"}]}})
    assert bad.status_code == 400 and "not a field" in bad.json()["detail"]
    cleared = client.patch(f"/v1/connectors/{made['id']}", headers=headers, json={"config": {"columns": []}})
    assert cleared.json()["config"]["columns"] is None   # back to the profile


def test_the_options_carry_the_field_catalogue_and_profile_columns(client):
    headers = register_and_login(client)
    options = client.get("/v1/connectors/options", headers=headers).json()
    keys = {f["key"]: f["level"] for f in options["fields"]}
    assert keys["invoice_no"] == "header" and keys["batch_no"] == "line" and keys["tcs_amount"] == "header"
    assert options["profile_columns"]["marg"]


def test_extra_columns_seen_on_this_workspaces_bills(client, db_session):
    from app.models.document import Document
    from app.models.user import User

    headers = register_and_login(client)
    with db_session() as s:
        shop = s.query(User).first().shop_id
        s.add(Document(shop_id=shop, doc_type="invoice", status="needs_review",
                       payload={"fields": {"line_items": [{"extras": [{"label": "Q.Dis.", "value": "5"}]},
                                                          {"extras": [{"label": "Q.Dis.", "value": "2"}]}]}}))
        s.commit()
    seen = client.get("/v1/connectors/extra-columns", headers=headers).json()
    assert seen == [{"label": "Q.Dis.", "field": "extra:Q.Dis.", "lines": 2}]
