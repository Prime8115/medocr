"""The partner's dashboard of its scans (docs/PARTNER_API.md)."""
import csv
import io
import json
from datetime import timedelta

import pytest

from app.models.partner_scan import PartnerScan, ScanWebhook
from app.services import scan_locate, scan_webhooks
from app.services.logins import now
from tests.conftest import register_and_login, sample_image, sample_pdf, settle_password
from tests.partner_kit import API, Partner, Reader, bill, error_of, leaf, line, send


@pytest.fixture()
def reader(monkeypatch):
    r = Reader(monkeypatch)
    r.readings = [bill()]
    return r


@pytest.fixture()
def soham(client, db_session, reader):
    return Partner(client, db_session).ready()


def _doubtful():
    first = line()
    first["expiry"] = leaf("08/27", 0.714)
    return bill(first)


@pytest.fixture()
def busy(soham, reader):
    """Five scans: two good, one of them another client's; one in doubt; one
    corrected by its user; one test."""
    send(soham, wauid="GOOD-1")
    send(soham, wauid="GOOD-2", info={"clientCompanyCode": "CMP002", "clientCompanyName": "=PQR Ltd", "userCode": "U112",
                                      "userName": "Amit", "branchCode": "SRT01", "referenceNo": "SO/1877"})
    reader.readings = [_doubtful()]
    send(soham, wauid="DOUBT")
    send(soham, wauid="FIXED")
    r = soham.http.post(f"{API}/scan/FIXED/confirm", headers=soham.auth, json={
        "confirmedBy": {"userCode": "U045"}, "details": [{"rowNo": 1, "fields": [{"fieldId": 9, "value": "08/28"}]}]})
    assert r.status_code == 200
    send(soham, wauid="TEST", auth=soham.token(soham.key(soham.erp["id"], "UAT")))
    return soham


def _dash(partner, path="", expect=200, head=None, **params):
    r = partner.client.get(f"/v1/partner/dashboard{path}", headers=head or partner.head, params=params)
    assert r.status_code == expect, r.text
    return r


def test_the_numbers_agree_everywhere(busy):
    out = _dash(busy, "/summary").json()
    t = out["totals"]
    assert (t["uploaded"], t["success"], t["confirmed"], t["recheck_required"], t["failed"]) == (4, 3, 1, 1, 0)
    assert len(out["daily"]) == 30 and out["daily"][-1]["uploaded"] == 4 and out["daily"][-1]["recheck"] == 1
    kind = out["documents"][0]
    assert (kind["business_type"], kind["document"], kind["uploaded"], kind["worst_field"], kind["worst_field_errors"]) == \
        ("Manufacturer", "PurchaseInvoice", 4, "Expiry date", 2)
    assert 90 < t["average_confidence"] < 97.1
    api = busy.http.get(f"{API}/dashboard/summary", headers=busy.auth).json()
    assert (api["total"], api["success"], api["recheckRequired"], api["documents"][0]["documentCode"]) == \
        (4, 3, 1, "PURCH_INV")
    assert _dash(busy, "/summary", environment="UAT").json()["totals"]["uploaded"] == 1


def test_filters_narrow_the_list(busy):
    def wauids(**params):
        return [s["wauid"] for s in _dash(busy, "/scans", **params).json()["scans"]]

    assert wauids() == ["FIXED", "DOUBT", "GOOD-2", "GOOD-1"]
    assert wauids(client_code="CMP002") == wauids(user_code="U112") == wauids(branch_code="SRT01") == \
        wauids(search="so/18") == ["GOOD-2"]
    assert wauids(status="RECHECK_REQUIRED") == wauids(search="doub") == ["DOUBT"]
    assert wauids(document_id=busy.purchase["id"], business_type_id=busy.mfr["id"], software_id=busy.erp["id"]) == wauids()
    assert wauids(document_id=999) == wauids(**{"from": "2020-01-01", "to": "2020-02-01"}) == []
    assert wauids(page=2, page_size=3) == ["GOOD-1"]
    _dash(busy, "/scans", 422, **{"from": "2026-02-01", "to": "2026-01-01"})
    _dash(busy, "/scans", 422, **{"from": "2020-01-01", "to": "2026-01-01"})
    _dash(busy, "/scans", 422, status="NOPE")
    o = _dash(busy, "/options").json()
    assert [c["code"] for c in o["clients"]] == ["CMP001", "CMP002"] and o["branches"] == ["AHD01", "SRT01"]


def test_one_scan_in_full(busy):
    scan = _dash(busy, "/scans", search="FIXED").json()["scans"][0]
    out = _dash(busy, f"/scans/{scan['id']}").json()
    expiry = next(f for f in out["result"]["details"][0]["fields"] if f["fieldId"] == 9)
    assert (expiry["name"], expiry["value"], expiry["previousValue"], expiry["correctedBy"]) == \
        ("Expiry date", "08/28", "08/27", "PARTNER_CONFIRM")
    assert (out["info"]["machine"], out["info"]["api_key"], out["info"]["extra"]) == \
        ("STORE-PC-02", "ms_soham_mfr_live", {"partyCode": "SUP0012"})
    assert out["confirmed"]["by"] == "U045" and out["history"] == []
    assert _dash(busy, f"/scans/{scan['id']}/page").json()["image"].startswith("data:image/jpeg")
    assert _dash(busy, f"/scans/{scan['id']}/file").headers["content-type"] == "image/png"
    data = json.loads(_dash(busy, f"/scans/{scan['id']}/export").content)
    assert data["status"] == "CONFIRMED" and data["attempts"][0]["attemptNo"] == 1


def test_the_history_of_rechecks(soham, reader):
    reader.readings = [_doubtful()]
    send(soham, wauid="R1")
    reader.answers = {"expiry": "08/28"}
    soham.http.post(f"{API}/scan/R1/recheck", headers=soham.auth, json={
        "level": "FIELD", "reason": "Expiry unclear", "requestedBy": {"userCode": "U045", "userName": "Ramesh"},
        "fields": [{"fieldId": 9, "rowNo": 1, "userValue": "08/28"}]})
    scan = _dash(soham, "/scans").json()["scans"][0]
    history = _dash(soham, f"/scans/{scan['id']}").json()["history"]
    assert len(history) == 1
    h = history[0]
    assert (h["by"], h["reason"], h["status"], h["asked"]) == \
        ("Ramesh", "Expiry unclear", "COMPLETED", [{"name": "Expiry date", "row": 1, "user_value": "08/28"}])
    assert [(c["name"], c["rowNo"], c["previousValue"], c["value"]) for c in h["changes"]] == \
        [("Expiry date", 1, "08/27", "08/28")]


def test_a_user_looks_and_a_stranger_does_not(client, db_session, busy):
    busy.portal("POST", "/users", 201, json={"name": "Demo", "email": "demo@soham.example", "password": "temporary-2"})
    looker = settle_password(client, "demo@soham.example", "temporary-2")
    scan_id = _dash(busy, "/scans").json()["scans"][0]["id"]
    paths = ["/summary", "/scans", "/options", "/fields", "/rechecks", "/deliveries", "/export", f"/scans/{scan_id}",
             f"/scans/{scan_id}/page", f"/scans/{scan_id}/file", f"/scans/{scan_id}/export"]
    for path in paths:
        _dash(busy, path, head=looker)
    other = Partner(client, db_session, "Other ERP", "OTHER", "it@other.example", ops=busy.ops)
    shop = register_and_login(client, email="s@s.example")
    for path in paths:
        _dash(busy, path, 403, head=shop)
        if str(scan_id) in path:
            _dash(busy, path, 404, head=other.head)
    _dash(busy, f"/scans/{scan_id}/locate", 404, head=other.head, field_id=1)
    assert _dash(busy, "/summary", head=other.head).json()["totals"]["uploaded"] == 0
    assert _dash(busy, "/options", head=other.head).json()["clients"] == []


def test_how_well_each_field_is_read(busy):
    busy.portal("POST", "/fields", 201, json={"code": "rack", "name": "Rack", "field_type": "detail",
                                             "map_to": [busy.purchase["id"]]})
    rows = {r["field"]: r for r in _dash(busy, "/fields").json()}
    expiry = rows["Expiry date"]
    assert (expiry["values"], expiry["low_confidence"], expiry["corrected"], expiry["right"]) == (4, 1, 1, 50.0)
    assert rows["Supplier name"]["right"] == 100.0
    assert (rows["Rack"]["values"], rows["Rack"]["training"]) == (0, "PENDING")
    assert _dash(busy, "/fields").json()[0]["field"] == "Expiry date"     # the worst first


def test_what_still_waits(db_session, busy):
    with db_session() as s:
        s.query(PartnerScan).filter_by(wauid="DOUBT").update({"status_changed_at": now() - timedelta(hours=3)})
        s.commit()
    waiting = _dash(busy, "/rechecks").json()
    assert [(w["wauid"], w["waiting_minutes"]) for w in waiting] == [("DOUBT", 180)]


def test_deliveries_not_taken_and_results_not_read(monkeypatch, db_session, soham, reader):
    class Answer:
        status_code, reason = 503, "Service Unavailable"

    monkeypatch.setattr(scan_webhooks.requests, "post", lambda *a, **k: Answer())
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={
        "webhook_url": "https://8.8.8.8/hook", "delivery_mode": "BOTH"})
    held = []
    monkeypatch.setattr("app.services.partner_scans.launch", lambda work, *args: held.append((work, args)))
    send(soham, wauid="LATE", waitSeconds="0")
    while held:
        work, args = held.pop(0)
        work(*args)
    out = _dash(soham, "/deliveries").json()
    assert out["counts"] == {"pending": 1, "delivered": 0, "failed": 0}
    hook = out["webhooks"][0]
    assert (hook["wauid"], hook["http_status"], hook["error"], hook["attempts"]) == ("LATE", 503, "Service Unavailable", 1)
    assert [u["wauid"] for u in out["unread"]] == ["LATE"]
    Answer.status_code = 200
    assert soham.portal("POST", f"/dashboard/deliveries/{hook['id']}/retry").status_code == 200
    while held:
        work, args = held.pop(0)
        work(*args)
    soham.http.get(f"{API}/scan/LATE", headers=soham.auth)
    out = _dash(soham, "/deliveries").json()
    assert out["counts"]["delivered"] == 1 and out["unread"] == []
    assert soham.portal("POST", f"/dashboard/deliveries/{hook['id']}/retry").status_code == 409
    with db_session() as s:
        assert s.query(ScanWebhook).one().attempts == 1


def test_exports_open_in_a_spreadsheet_and_run_nothing(busy):
    from openpyxl import load_workbook

    r = _dash(busy, "/export", kind="csv")
    rows = list(csv.reader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert rows[0][0] == "WAUID" and len(rows) == 5
    assert rows[3][6] == "'=PQR Ltd"
    book = load_workbook(io.BytesIO(_dash(busy, "/export").content))
    assert book.sheetnames == ["Scans", "Summary"]
    assert book["Scans"].max_row == 5 and book["Summary"]["C2"].value == 4
    assert book["Scans"]["G4"].value == "'=PQR Ltd"
    scan = _dash(busy, "/scans", search="FIXED").json()["scans"][0]
    one = load_workbook(io.BytesIO(_dash(busy, f"/scans/{scan['id']}/export", kind="xlsx").content))
    assert one.sheetnames == ["Header", "Items", "Rechecks"] and one["Items"]["B2"].value == "PARACETAMOL 650 TAB"


def test_a_value_is_pointed_at_on_its_own_row(soham, reader):
    text = ("XYZ Pharma Distributors\nGSTIN 24ABCDE1234F1Z5\nPARACETAMOL 650 TAB PCM2401 08/27 100 10.00 1,000.00\n"
            "AZITHRO 500 TAB AZ1188 08/27 50 20.00 1000.00\nTotal 2240.00")
    second = line("AZITHRO 500 TAB", "AZ1188", "08/27", "50", "20.00", "1000.00")
    reader.readings = [bill(line(), second, total="2240.00")]
    send(soham, wauid="P1", data=sample_pdf("A first page without them", text), filename="b.pdf", kind="application/pdf")
    scan_id = _dash(soham, "/scans").json()["scans"][0]["id"]

    def box(field_id, row=None):
        return _dash(soham, f"/scans/{scan_id}/locate", field_id=field_id, **({"row": row} if row else {})).json()["box"]

    first, other = box(9, 1), box(9, 2)
    assert first["page"] == other["page"] == 2
    assert 0.015 < other["y"] - first["y"] < 0.025        # one line apart
    assert box(12, 1)["y"] == pytest.approx(first["y"], abs=0.002) and box(12, 1)["x"] > first["x"]
    assert box(1)["y"] < first["y"] and 0 < box(1)["w"] < 0.5
    assert box(4) is None      # the address is not on the page
    assert box(12, 3) is None


def test_a_photo_is_looked_over_by_the_local_reader(monkeypatch, soham, reader):
    from app.services.ocr import tesseract_table

    monkeypatch.setattr(tesseract_table, "available", lambda: True)
    monkeypatch.setattr(tesseract_table, "page_words", lambda image, dpi: [
        {"text": t, "x0": x, "x1": x + 40, "top": 100, "bottom": 112} for t, x in (("PARACETAMOL", 20), ("650", 70), ("TAB", 120), ("PCM2401", 200))])
    send(soham, wauid="P1", data=sample_image("INVOICE"))
    scan_id = _dash(soham, "/scans").json()["scans"][0]["id"]
    assert _dash(soham, f"/scans/{scan_id}/locate", field_id=8, row=1).json()["box"]["x"] == pytest.approx(0.496, abs=0.01)
    monkeypatch.setattr(tesseract_table, "available", lambda: False)
    scan_locate._kept.clear()
    assert _dash(soham, f"/scans/{scan_id}/locate", field_id=8, row=1).json()["box"] is None


def test_the_api_summary_refuses_a_period_that_ends_first(soham):
    r = soham.http.get(f"{API}/dashboard/summary", headers=soham.auth, params={"from": "2026-02-01", "to": "2026-01-01"})
    assert (r.status_code, error_of(r)) == (400, "INVALID_REQUEST")
