"""A partner's scans end to end (docs/PARTNER_API.md): upload, result, recheck,
confirmation, the feed of changes and callbacks."""
import copy
import json
from datetime import timedelta

import pytest

from app.models.document import Document
from app.models.document_correction import DocumentCorrection
from app.models.organization import Organization
from app.models.partner_scan import (
    PartnerScan, ScanAttempt, ScanChange, ScanFile, ScanRecheck, ScanWebhook,
)
from app.models.shop import Shop
from app.services import partner_scans, scan_rechecks, scan_webhooks
from app.services.connectors.signing import verify
from app.services.logins import now
from app.services.ocr import OCRError
from tests.conftest import register_and_login, sample_image, sample_pdf
from tests.partner_kit import API, WAUID, Partner, Reader, bill, error_of, field, leaf, line, send, server_at, valid_gstin


@pytest.fixture()
def reader(monkeypatch):
    r = Reader(monkeypatch)
    r.readings = [bill()]
    return r


@pytest.fixture()
def soham(client, db_session, reader):
    return Partner(client, db_session).ready()


def _get(soham, path, **kw):
    return soham.http.get(API + path, headers=kw.pop("auth", soham.auth), **kw)


def _post(soham, path, body, **kw):
    return soham.http.post(API + path, headers=kw.pop("auth", soham.auth), json=body, **kw)


def _doubtful():
    """The document of the integration guide: the address missing, an expiry unclear."""
    first = line()
    first["expiry"] = leaf("08/27", 0.714)
    return bill(first, address=None)


# --- upload ---------------------------------------------------------------------------------------------

def test_a_clean_document_comes_back_in_the_same_call(db_session, soham, reader):
    data = sample_image("INVOICE")
    r = send(soham, data=data)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["attemptNo"], out["duplicate"], out["businessType"], out["documentCode"]) == \
        ("SUCCESS", 1, False, "MFR", "PURCH_INV")
    assert out["validations"] == []
    assert [f["fieldName"] for f in out["header"]] == ["CompanyName", "GSTNNO", "InvoiceAmount", "Address"]
    assert field(out, 3) == {"fieldId": 3, "fieldName": "InvoiceAmount", "value": "1120.00", "confidence": 97.0,
                             "mandatory": True, "fieldStatus": "OK"}
    assert [(field(out, n, 1)["value"]) for n in (7, 8, 9, 10, 12, 13, 14)] == \
        ["PARACETAMOL 650 TAB", "PCM2401", "08/27", "100", "1000.00", "12", "120.00"]
    assert out["overallConfidence"] == 97.0
    assert out["processedOn"].endswith("+05:30")

    with db_session() as s:
        scan = s.query(PartnerScan).one()
        assert (scan.branch_code, scan.user_name, scan.machine, scan.extra) == \
            ("AHD01", "Ramesh", "STORE-PC-02", {"partyCode": "SUP0012"})
        org = s.get(Organization, scan.org_id)
        assert (org.name, org.partner_client_code, org.partner_id) == ("ABC Pharma Ltd.", "CMP001", soham.id)
        assert s.query(ScanFile).one().size_bytes == len(data)
        assert scan.field_counts["expiry"] == [1, 0, 0, 0, 0, 0]


def test_the_same_file_again_is_the_same_scan_and_another_file_is_refused(db_session, soham, reader):
    data = sample_image("INVOICE")
    first = send(soham, data=data).json()
    again = send(soham, data=data)
    assert (again.status_code, again.json()["duplicate"], again.json()["scanId"]) == (200, True, first["scanId"])
    assert reader.read == 1
    other = send(soham, data=sample_image("INVOICE"))
    assert (other.status_code, error_of(other)) == (409, "WAUID_ALREADY_USED")


@pytest.mark.parametrize("change, status, code", [
    ({"wauid": "has space"}, 400, "INVALID_WAUID"),
    ({"wauid": "x" * 51}, 400, "INVALID_WAUID"),
    ({"businessTypeCode": "DIST"}, 403, "BUSINESS_TYPE_NOT_ALLOWED"),
    ({"documentCode": "NOPE"}, 404, "DOCUMENT_NOT_FOUND"),
    ({"documentCode": "GRN"}, 422, "DOC_NOT_CONFIGURED"),
    ({"data": b"hello, not a picture"}, 400, "INVALID_FILE_TYPE"),
    ({"data": b"%PDF-1.4 broken", "kind": "application/pdf"}, 422, "UNREADABLE_DOCUMENT"),
    ({"data": b""}, 400, "INVALID_REQUEST"),
    ({"data": b"\x89PNG\r\n\x1a\n" + b"0" * (10 * 1024 * 1024)}, 400, "FILE_TOO_LARGE"),
    ({"softwareInfo": "{oops"}, 400, "INVALID_REQUEST"),
    ({"softwareInfo": '{"softwareName": "x"}'}, 400, "INVALID_REQUEST"),
    ({"waitSeconds": "31"}, 400, "INVALID_REQUEST"),
])
def test_what_cannot_be_sent(db_session, soham, change, status, code):
    soham.document(soham.mfr["id"], "GRN", "GRN", fields=[])
    r = send(soham, **change)
    assert (r.status_code, error_of(r)) == (status, code), r.text
    with db_session() as s:
        assert s.query(PartnerScan).count() == s.query(Organization).filter(
            Organization.partner_client_code.isnot(None)).count() == 0


def test_a_document_in_doubt_says_what_is_wrong(soham, reader):
    reader.readings = [_doubtful()]
    soham.map(soham.purchase["id"], ["supplier*", "supplier_gstin*", "final_amount*", "supplier_address*",
                                     "description*", "expiry*", "quantity*"])
    out = send(soham).json()
    assert out["status"] == "RECHECK_REQUIRED"
    address, expiry = field(out, 4), field(out, 9, 1)
    assert (address["value"], address["confidence"], address["fieldStatus"]) == (None, 0.0, "MISSING")
    assert (expiry["value"], expiry["confidence"], expiry["fieldStatus"]) == ("08/27", 71.4, "LOW_CONFIDENCE")
    assert [(v["code"], v.get("fieldName"), v.get("rowNo")) for v in out["validations"]] == \
        [("MANDATORY_MISSING", "Address", None), ("LOW_CONFIDENCE", "ExpDate", 1)]
    assert out["overallConfidence"] < 97


def test_totals_and_gstins_are_checked(soham, reader):
    reader.readings = [bill(total="1500.00", gstin="24ABCDE1234F1Z9" if valid_gstin()[-1] != "9" else "24ABCDE1234F1Z8")]
    out = send(soham).json()
    codes = [v["code"] for v in out["validations"]]
    assert codes.count("TOTAL_MISMATCH") == 1 and codes.count("INVALID_GSTIN") == 1
    assert field(out, 2)["fieldStatus"] == "INVALID"
    # A document type that does not ask for the total does not hear about it.
    soham.map(soham.purchase["id"], ["supplier*", "description*"])
    assert send(soham, wauid="W2").json()["validations"] == []


def test_only_mapped_fields_are_returned_in_their_order(soham, reader):
    soham.map(soham.purchase["id"], ["final_amount*", "supplier", "mrp", "description*"])
    out = send(soham).json()
    assert [f["fieldId"] for f in out["header"]] == [3, 1]
    assert [f["fieldId"] for f in out["details"][0]["fields"]] == [17, 7]
    assert field(out, 17, 1)["fieldStatus"] == "MISSING" and out["status"] == "SUCCESS"   # it is optional


def test_a_document_that_cannot_be_read_fails(soham, reader):
    empty = bill(name=None, total=None, address=None, gstin="x")
    for section in empty["fields"].values():
        if isinstance(section, dict):
            for entry in section.values():
                if isinstance(entry, dict):
                    entry["value"] = None
    empty["fields"]["line_items"] = []
    reader.readings = [empty]
    out = send(soham).json()
    assert (out["status"], out["error"]["code"], out["header"]) == ("FAILED", "UNREADABLE_DOCUMENT", [])


def test_the_ai_down_is_said_and_a_recheck_reads_it_later(soham, reader):
    reader.readings = [OCRError("no key works", kind="error"), bill()]
    out = send(soham).json()
    assert (out["status"], out["error"]["code"]) == ("FAILED", "READING_UNAVAILABLE")
    r = _post(soham, f"/scan/{WAUID}/recheck", {"level": "FIELD", "fields": [{"fieldId": 3}]})
    assert error_of(r) == "SCAN_FAILED"
    r = _post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT", "waitSeconds": 5})
    assert (r.status_code, r.json()["status"], r.json()["attemptNo"]) == (200, "RECHECKED", 2)


def test_not_waiting_gets_processing_then_polling_finds_the_result(monkeypatch, soham, reader):
    held = []
    monkeypatch.setattr(partner_scans, "launch", lambda work, *args: held.append((work, args)))
    r = send(soham, waitSeconds="0")
    assert (r.status_code, r.json()["status"]) == (202, "PROCESSING")
    assert r.json()["retryAfterSeconds"] == 5 and r.json()["header"] == []
    status = _get(soham, f"/scan/{WAUID}/status")
    assert (status.json()["status"], status.json()["resultReady"]) == ("PROCESSING", False)
    assert error_of(_get(soham, f"/scan/{WAUID}/status")) == "RATE_LIMITED"
    assert error_of(_post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT"})) == "STILL_PROCESSING"
    assert error_of(_post(soham, f"/scan/{WAUID}/confirm", {"confirmedBy": {"userCode": "U"}})) == "STILL_PROCESSING"
    while held:
        work, args = held.pop(0)
        work(*args)
    assert _get(soham, f"/scan/{WAUID}").json()["status"] == "SUCCESS"


# --- whose scan it is ---------------------------------------------------------------------------------------

def test_scans_are_seen_only_by_their_own_software_environment_and_partner(client, db_session, soham, reader):
    send(soham)
    dist = soham.business_type("DIST", "Distributor")
    other_software = soham.token(soham.key(soham.software(dist["id"], "SOHAM_DIST", "Soham Distribution")["id"]))
    uat = soham.token(soham.key(soham.erp["id"], "UAT"))
    stranger = Partner(client, db_session, "Other ERP", "OTHER", "it@other.example", ops=soham.ops).ready()
    for auth in (other_software, uat, stranger.auth):
        for path in (f"/scan/{WAUID}", f"/scan/{WAUID}/file", f"/scan/{WAUID}/attempts", f"/scan/{WAUID}/status"):
            r = _get(soham, path, auth=auth)
            assert (r.status_code, error_of(r)) == (404, "WAUID_NOT_FOUND")
        for path in ("recheck", "confirm"):
            body = {"level": "DOCUMENT", "confirmedBy": {"userCode": "U"}}
            assert _post(soham, f"/scan/{WAUID}/{path}", body, auth=auth).status_code == 404
        assert _get(soham, "/scans", auth=auth).json()["total"] == 0
        assert _get(soham, "/scans/changes", auth=auth).json()["changes"] == []
    # A WAUID is one partner's in one environment: tests may use the same one.
    assert send(soham, auth=uat).status_code == 200
    assert send(stranger).status_code == 200
    with db_session() as s:
        shops = {(shop.org_id, shop.api_environment) for shop in s.query(Shop).filter(Shop.api_environment.isnot(None))}
    assert len(shops) == 3 and len({org for org, _ in shops}) == 2


def test_a_known_client_is_used_and_a_suspended_one_refused(client, db_session, soham, reader):
    org = soham.portal("POST", "/clients", 201, json={
        "name": "ABC Pharma", "plan": "growth", "erp_ref": "CMP001", "admin_email": "a@abc.example",
        "admin_password": "password123", "connect": False}).json()
    send(soham)
    with db_session() as s:
        assert s.query(PartnerScan).one().org_id == org["id"]
        assert s.get(Organization, org["id"]).name == "ABC Pharma"   # it has people of its own
    # Its people do not find the scan among their own bills.
    theirs = client.post("/v1/auth/login", data={"username": "a@abc.example", "password": "password123"}).json()
    head = {"Authorization": f"Bearer {theirs['access_token']}"}
    assert client.get("/v1/documents/", headers=head).json() == []
    soham.portal("PATCH", f"/clients/{org['id']}", 200, json={"is_active": False})
    r = send(soham, wauid="W2")
    assert (r.status_code, error_of(r)) == (403, "CLIENT_COMPANY_SUSPENDED")
    assert send(soham, wauid="W3", info={"clientCompanyCode": "CMP002"}).status_code == 200


def test_a_person_cannot_change_a_partners_scan_as_a_document(client, db_session, soham, reader):
    send(soham)
    head = register_and_login(client, email="x@x.example")
    with db_session() as s:
        doc = s.query(Document).one()
        from app.models.user import User

        user = s.query(User).filter_by(email="x@x.example").one()
        user.shop_id, user.org_id = doc.shop_id, s.get(Shop, doc.shop_id).org_id
        s.commit()
        doc_id = doc.id
    token = client.post("/v1/auth/login", data={"username": "x@x.example", "password": "password123"}).json()
    head = {"Authorization": f"Bearer {token['access_token']}"}
    assert client.get(f"/v1/documents/{doc_id}", headers=head).status_code == 404
    assert client.post(f"/v1/documents/{doc_id}/approve", headers=head).status_code == 404


# --- recheck --------------------------------------------------------------------------------------------------

def _guide_recheck(soham, **extra):
    return _post(soham, f"/scan/{WAUID}/recheck", {
        "level": "FIELD", "reason": "Address missing, expiry unclear",
        "requestedBy": {"userCode": "U045", "userName": "Ramesh"},
        "fields": [{"fieldId": 4}, {"fieldId": 9, "rowNo": 1, "userValue": "08/28"}], **extra})


def test_the_guides_field_recheck(db_session, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    reader.answers = {"the supplier's address": "12, GIDC Estate, Vatva, Ahmedabad", "expiry": "08/28"}
    r = _guide_recheck(soham, waitSeconds=30)
    assert r.status_code == 200, r.text
    out = r.json()
    assert (out["status"], out["attemptNo"], out["resultAttemptNo"]) == ("RECHECKED", 2, 2)
    address, expiry = field(out, 4), field(out, 9, 1)
    assert (address["value"], address["previousValue"], address["fieldStatus"], address["correctedBy"]) == \
        ("12, GIDC Estate, Vatva, Ahmedabad", None, "CORRECTED", "AUTO_RECHECK")
    assert (expiry["value"], expiry["previousValue"], expiry["confidence"], expiry["fieldStatus"]) == \
        ("08/28", "08/27", 99.0, "CORRECTED")
    assert {(c["fieldId"], c.get("rowNo")) for c in out["changedFields"]} == {(4, None), (9, 1)}
    assert field(out, 8, 1)["fieldStatus"] == "OK" and out["validations"] == []

    history = _get(soham, f"/scan/{WAUID}/attempts").json()["attempts"]
    assert [(a["attemptNo"], a["trigger"], a["status"]) for a in history] == \
        [(1, "UPLOAD", "RECHECK_REQUIRED"), (2, "RECHECK_FIELD", "RECHECKED")]
    assert field(history[0], 9, 1)["value"] == "08/27"
    assert history[1]["recheck"]["recheckId"] == out["recheckId"]
    assert history[1]["recheck"]["fields"][1] == {"fieldId": 9, "rowNo": 1, "userValue": "08/28"}
    # Only the two fields were asked about.
    assert len(reader.asked) == 2


def test_a_recheck_without_waiting_answers_202(monkeypatch, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    held = []
    monkeypatch.setattr(partner_scans, "launch", lambda work, *args: held.append((work, args)))
    r = _guide_recheck(soham)
    assert r.status_code == 202
    assert set(r.json()) == {"wauid", "recheckId", "status", "attemptNo", "retryAfterSeconds"}
    # Sent again after a timeout, it is the same recheck, not a second one.
    assert _guide_recheck(soham).json()["recheckId"] == r.json()["recheckId"]
    assert error_of(_post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT"})) == "STILL_PROCESSING"
    now_out = _get(soham, f"/scan/{WAUID}").json()
    assert (now_out["status"], now_out["attemptNo"], now_out["resultAttemptNo"]) == ("RECHECK_IN_PROGRESS", 2, 1)
    assert field(now_out, 9, 1)["value"] == "08/27"


def test_the_page_decides_between_the_reading_and_the_user(soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    reader.answers = {"expiry": "08/27"}          # the page still says 08/27; the user says 08/28
    out = _guide_recheck(soham, waitSeconds=5).json()
    expiry = field(out, 9, 1)
    assert (expiry["value"], expiry["fieldStatus"]) == ("08/27", "LOW_CONFIDENCE")
    assert ("LOW_CONFIDENCE", "ExpDate") in {(v["code"], v.get("fieldName")) for v in out["validations"]}


def test_a_value_not_printed_on_the_page_is_not_believed(soham, reader):
    text = "XYZ Pharma Distributors\nPARACETAMOL 650 TAB PCM2401 100 10.00 1000.00\nTotal 1120.00"
    reader.readings = [_doubtful()]
    send(soham, data=sample_pdf(text), filename="b.pdf", kind="application/pdf")
    reader.answers = {"the supplier's address": "99 Invented Road, Surat"}
    out = _post(soham, f"/scan/{WAUID}/recheck", {"level": "FIELD", "fields": [{"fieldId": 4}],
                                                 "waitSeconds": 5}).json()
    assert field(out, 4)["value"] is None and out["changedFields"] == []


def test_a_document_recheck_with_a_clearer_file(db_session, soham, reader):
    reader.readings = [_doubtful()]
    first = send(soham)
    clear = sample_image("INVOICE")
    reader.readings = [bill()]
    r = soham.http.post(f"{API}/scan/{WAUID}/recheck", headers=soham.auth, files={
        "file": ("INV_7781_rescan.png", clear, "image/png")}, data={
        "level": "DOCUMENT", "reason": "Wrong page scanned", "waitSeconds": "5",
        "requestedBy": json.dumps({"userCode": "U045"})})
    assert r.status_code == 200, r.text
    assert (r.json()["status"], field(r.json(), 9, 1)["fieldStatus"]) == ("RECHECKED", "OK")
    assert _get(soham, f"/scan/{WAUID}/file").content == clear
    assert _get(soham, f"/scan/{WAUID}/file", params={"attemptNo": 1}).content != clear
    assert first.json()["scanId"] == r.json()["scanId"]
    with db_session() as s:
        assert s.query(ScanFile).count() == 2
    # The first file, sent again as an upload, is still the same scan.
    assert reader.read == 2


def test_a_document_recheck_asks_about_what_is_still_in_doubt(soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    reader.answers = {"expiry": "08/27"}
    out = _post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT", "waitSeconds": 5}).json()
    assert reader.read == 2 and len(reader.asked) == 1     # the address is optional here
    assert (field(out, 9, 1)["confidence"], field(out, 9, 1)["fieldStatus"]) == (90.0, "OK")   # read twice, the same


def test_the_limit_on_rechecks(soham, reader):
    soham.portal("PATCH", f"/documents/{soham.purchase['id']}", 200, json={"max_rechecks": 1})
    send(soham)
    assert _post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT"}).status_code == 202
    r = _post(soham, f"/scan/{WAUID}/recheck", {"level": "DOCUMENT"})
    assert (r.status_code, error_of(r)) == (409, "RECHECK_LIMIT_REACHED")


@pytest.mark.parametrize("body", [
    {"level": "FIELD"}, {"level": "FIELD", "fields": [{"fieldId": 999}]}, {"level": "FIELD", "fields": [{"fieldId": 9}]},
    {"level": "FIELD", "fields": [{"fieldId": 9, "rowNo": 2}]}, {"level": "PAGE"}, {},
    {"level": "DOCUMENT", "waitSeconds": 60}])
def test_a_recheck_that_makes_no_sense(soham, body):
    send(soham)
    r = _post(soham, f"/scan/{WAUID}/recheck", body)
    assert (r.status_code, error_of(r)) == (400, "INVALID_REQUEST")
    assert _get(soham, f"/scan/{WAUID}").json()["status"] == "SUCCESS"


def test_the_ai_busy_is_tried_again_and_then_said(db_session, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    reader.down = True
    assert _guide_recheck(soham).status_code == 202
    for tries in (1, 2):
        with db_session() as s:
            row = s.query(ScanRecheck).one()
            assert (row.status, row.tries) == ("IN_PROGRESS", tries)
            assert scan_rechecks.due(s) == []
            row.run_after = now() - timedelta(seconds=1)
            s.commit()
        partner_scans.tick()
    out = _get(soham, f"/scan/{WAUID}").json()
    assert out["status"] == "RECHECKED" and "NOT_RECHECKED" in {v["code"] for v in out["validations"]}
    assert field(out, 9, 1)["value"] == "08/27"


# --- confirm ---------------------------------------------------------------------------------------------------

def test_confirming_closes_the_scan_and_teaches(db_session, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    body = {"confirmedBy": {"userCode": "U045"}, "erpVoucherNo": "PI/26-27/00981",
            "header": [{"fieldId": 4, "value": "12, GIDC Estate, Vatva, Ahmedabad"}],
            "details": [{"rowNo": 1, "fields": [{"fieldId": 9, "value": "08/28"}, {"fieldId": 14, "value": "120.00"}]}]}
    r = _post(soham, f"/scan/{WAUID}/confirm", body)
    assert (r.status_code, r.json()["status"], r.json()["erpVoucherNo"]) == (200, "CONFIRMED", "PI/26-27/00981")
    out = _get(soham, f"/scan/{WAUID}").json()
    expiry = field(out, 9, 1)
    assert (out["status"], out["confirmedBy"], out["validations"]) == ("CONFIRMED", "U045", [])
    assert (expiry["value"], expiry["previousValue"], expiry["correctedBy"]) == ("08/28", "08/27", "PARTNER_CONFIRM")
    assert field(out, 7, 1).get("correctedBy") is None
    with db_session() as s:
        assert s.query(Document).one().status == "approved"
        assert {c.field for c in s.query(DocumentCorrection)} == {"supplier.address", "line.expiry"}
        # What MediScan had answered is still there.
        assert field(s.query(ScanAttempt).one().result, 9, 1)["value"] == "08/27"
    for path, more in (("confirm", body), ("recheck", {"level": "DOCUMENT"})):
        assert error_of(_post(soham, f"/scan/{WAUID}/{path}", more)) == "ALREADY_CONFIRMED"


@pytest.mark.parametrize("body", [
    {"header": [{"fieldId": 9, "value": "x"}]}, {"details": [{"rowNo": 3, "fields": []}]},
    {"details": [{"rowNo": 1, "fields": [{"fieldId": 1, "value": "x"}]}]}, {"header": [{"fieldId": 999, "value": "x"}]}])
def test_a_confirmation_that_makes_no_sense_changes_nothing(db_session, soham, body):
    send(soham)
    r = _post(soham, f"/scan/{WAUID}/confirm", {"confirmedBy": {"userCode": "U"}, **body})
    assert (r.status_code, error_of(r)) == (400, "INVALID_REQUEST")
    with db_session() as s:
        assert s.query(PartnerScan).one().status == "SUCCESS" and s.query(Document).one().status == "needs_review"


def test_a_row_the_reader_missed_can_be_added(soham):
    send(soham)
    r = _post(soham, f"/scan/{WAUID}/confirm", {"confirmedBy": {"userCode": "U"}, "details": [
        {"rowNo": 2, "fields": [{"fieldId": 7, "value": "AZITHRO 500 TAB"}, {"fieldId": 10, "value": "50"},
                                {"fieldId": 14, "value": "36.01"}]}]})
    assert r.status_code == 200, r.text
    out = _get(soham, f"/scan/{WAUID}").json()
    assert [field(out, n, 2)["value"] for n in (7, 10, 14)] == ["AZITHRO 500 TAB", "50", "36.01"]


def test_the_clients_own_sales_invoice_does_not_teach_who_the_client_is(db_session, soham, reader):
    from app.services.shop_identity import own_gstins

    customer = valid_gstin("27PQRSX5678K1Z")
    reading = bill()
    reading["fields"]["bill_to"] = {"gstin": leaf(customer), "name": leaf("A customer")}
    reader.readings = [reading]
    soham.document(soham.mfr["id"], "SALES_INV", "SalesInvoice", issued_by_client=True)
    accept = {"confirmedBy": {"userCode": "U"}}
    send(soham, wauid="S1", documentCode="SALES_INV")
    _post(soham, "/scan/S1/confirm", accept)
    with db_session() as s:
        shop_id = s.query(PartnerScan).first().shop_id
        assert own_gstins(s, shop_id) == []
    send(soham, wauid="P1")
    _post(soham, "/scan/P1/confirm", accept)
    with db_session() as s:
        assert own_gstins(s, shop_id) == [customer]
    send(soham, wauid="P2")
    send(soham, wauid="S2", documentCode="SALES_INV")
    assert customer in reader.own[-2] and reader.own[-1] == {}


# --- lists, the feed, files ------------------------------------------------------------------------------------------

def test_the_feed_tells_every_change_once(db_session, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    _guide_recheck(soham)
    _post(soham, f"/scan/{WAUID}/confirm", {"confirmedBy": {"userCode": "U045"}})
    r = _get(soham, "/scans/changes", params={"limit": 3}).json()
    assert [(c["previousStatus"], c["status"], c["attemptNo"], c["changeReason"]) for c in r["changes"]] == [
        (None, "PROCESSING", 1, "UPLOAD"), ("PROCESSING", "RECHECK_REQUIRED", 1, "AUTO_PROCESSING"),
        ("RECHECK_REQUIRED", "RECHECK_IN_PROGRESS", 2, "RECHECK_REQUESTED")]
    assert r["hasMore"] is True
    # More to read: at once.
    rest = _get(soham, "/scans/changes", params={"afterChangeId": r["nextAfterChangeId"]}).json()
    assert [c["status"] for c in rest["changes"]] == ["RECHECKED", "CONFIRMED"] and rest["hasMore"] is False
    late = _get(soham, "/scans/changes", params={"afterChangeId": rest["nextAfterChangeId"]})
    assert (late.status_code, error_of(late)) == (429, "RATE_LIMITED") and int(late.headers["Retry-After"]) > 30
    with db_session() as s:
        s.query(ScanChange).filter(ScanChange.id <= 2).update({"changed_at": now() - timedelta(days=91)})
        s.commit()
        assert partner_scans.prune(s) == 2 and s.query(ScanChange).count() == 3


def test_the_list_and_its_filters(soham, reader):
    send(soham, wauid="A1")
    send(soham, wauid="A2", info={"clientCompanyCode": "CMP002", "referenceNo": "GRN/7"})
    reader.readings = [_doubtful()]
    send(soham, wauid="A3")

    def wauids(**params):
        r = _get(soham, "/scans", params=params)
        assert r.status_code == 200, r.text
        return [s["wauid"] for s in r.json()["scans"]]

    assert wauids() == ["A3", "A2", "A1"]
    assert wauids(status="success") == ["A2", "A1"]
    assert wauids(clientCompanyCode="CMP002") == wauids(search="grn/") == ["A2"]
    assert wauids(documentCode="NOPE") == []
    assert wauids(pageSize=1, page=2) == ["A2"]
    assert wauids(**{"from": "2020-01-01", "to": "2020-01-31"}) == []
    assert error_of(_get(soham, "/scans", params={"status": "DONE"})) == "INVALID_REQUEST"


def test_the_file_and_its_short_lived_link(monkeypatch, soham):
    data = sample_image("INVOICE")
    link = send(soham, data=data, filename='../we"ird\n.png').json()["documentUrl"]
    path = link.split("//", 1)[1].partition("/")[2]
    anyone = server_at("8.8.8.8")
    r = anyone.get(f"/{path}")
    assert (r.status_code, r.content, r.headers["content-type"]) == (200, data, "image/png")
    assert "sandbox" in r.headers["content-security-policy"] and "\n" not in r.headers["content-disposition"]
    assert anyone.get(f"/{path}x").status_code == 404
    # Another kind of token is not a link.
    token = soham.auth["Authorization"].split()[1]
    assert anyone.get(f"{API}/files/{token}").status_code == 404
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={"is_active": False})
    assert anyone.get(f"/{path}").status_code == 404


# --- callbacks ---------------------------------------------------------------------------------------------------------

@pytest.fixture()
def their_server(monkeypatch, soham):
    calls = []

    class Answer:
        status_code, reason = 200, "OK"

    def post(url, data=None, headers=None, timeout=None, allow_redirects=None):
        calls.append({"url": url, "body": data, "headers": headers})
        return Answer()

    monkeypatch.setattr(scan_webhooks.requests, "post", post)
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={
        "webhook_url": "https://8.8.8.8/mediscan/callback", "delivery_mode": "BOTH"})
    return calls, Answer


def test_callbacks_are_signed_and_say_what_happened(db_session, soham, reader, their_server):
    calls, _ = their_server
    reader.readings = [_doubtful()]
    send(soham)
    _guide_recheck(soham)
    assert [json.loads(c["body"])["event"] for c in calls] == ["SCAN_COMPLETED", "RECHECK_COMPLETED"]
    last = calls[-1]
    body = json.loads(last["body"])
    assert (body["wauid"], body["status"], body["attemptNo"]) == (WAUID, "RECHECKED", 2)
    stamp = last["headers"]["X-MediScan-Timestamp"]
    assert verify(soham.live["webhook_secret"], stamp.encode() + b"." + last["body"],
                  last["headers"]["X-MediScan-Signature"])
    # An upload may name its own address.
    send(soham, wauid="W2", callbackUrl="https://1.1.1.1/other")
    assert calls[-1]["url"] == "https://1.1.1.1/other"
    assert error_of(send(soham, wauid="W3", callbackUrl="https://127.0.0.1/x")) == "INVALID_REQUEST"


def test_a_callback_not_taken_is_tried_five_times(db_session, soham, their_server):
    calls, answer = their_server
    answer.status_code, answer.reason = 503, "Service Unavailable"
    send(soham)
    waits = []
    for _ in range(5):
        with db_session() as s:
            row = s.query(ScanWebhook).one()
            if row.status == "FAILED":
                break
            waits.append(round((scan_webhooks.now() - row.next_try_at.replace(tzinfo=now().tzinfo)).total_seconds() / -60))
            row.next_try_at = now() - timedelta(seconds=1)
            s.commit()
        partner_scans.tick()
    assert waits == [1, 5, 30, 120]
    with db_session() as s:
        row = s.query(ScanWebhook).one()
        assert (row.status, row.attempts, row.last_http_status) == ("FAILED", 5, 503)
    assert len(calls) == 5
    assert _get(soham, f"/scan/{WAUID}").json()["status"] == "SUCCESS"


def test_no_callbacks_for_a_key_that_polls(db_session, soham, their_server):
    calls, _ = their_server
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={"delivery_mode": "POLLING"})
    send(soham, callbackUrl="https://1.1.1.1/other")
    assert calls == []


# --- interrupted work -----------------------------------------------------------------------------------------------------

def test_work_a_dying_process_left_is_finished(monkeypatch, db_session, soham, reader):
    inline = partner_scans.launch
    monkeypatch.setattr(partner_scans, "launch", lambda work, *args: None)
    real = partner_scans.document_done
    monkeypatch.setattr(partner_scans, "document_done", lambda db, doc: None)   # it died just before
    send(soham, waitSeconds="0")
    import app.api.documents as documents_module

    documents_module.run_due_jobs()
    monkeypatch.setattr(partner_scans, "document_done", real)
    monkeypatch.setattr(partner_scans, "launch", inline)
    with db_session() as s:
        assert s.query(PartnerScan).one().status == "PROCESSING"
        doc = s.query(Document).one()
        s.query(Document).filter_by(id=doc.id).update({"updated_at": now() - timedelta(minutes=5)})
        s.commit()
    partner_scans.tick()
    assert _get(soham, f"/scan/{WAUID}").json()["status"] == "SUCCESS"


def test_the_reading_is_not_changed_by_looking(soham, reader):
    reading = copy.deepcopy(reader.readings[0])
    assert send(soham).json()["header"] == _get(soham, f"/scan/{WAUID}").json()["header"]
    assert reading == reader.readings[0]
