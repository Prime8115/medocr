"""MediScan's review of rechecks, and the training of a partner's own fields
(docs/PARTNER_API.md)."""
import time
from datetime import timedelta

import pytest

from app.models.field_training import FieldTraining, FieldTrainingSample
from app.models.partner_api import PartnerApiClient
from app.models.partner_scan import ScanAttempt
from app.services import api_clients, field_training, mailer, partner_scans
from app.services.logins import now
from tests.conftest import register_and_login, sample_image
from tests.partner_kit import API, WAUID, Partner, Reader, bill, field, leaf, line, send


@pytest.fixture()
def reader(monkeypatch):
    r = Reader(monkeypatch)
    r.readings = [bill()]
    return r


@pytest.fixture()
def soham(client, db_session, reader):
    return Partner(client, db_session).ready()


@pytest.fixture()
def mail(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, text: sent.append((list(to), subject, text)) or True)
    return sent


def _doubtful():
    first = line()
    first["expiry"] = leaf("08/27", 0.6)
    return bill(first, address=None)


def _recheck(soham, **extra):
    return soham.http.post(f"{API}/scan/{WAUID}/recheck", headers=soham.auth, json={
        "level": "FIELD", "reason": "Unclear", "requestedBy": {"userCode": "U045", "userName": "Ramesh"},
        "fields": [{"fieldId": 4}, {"fieldId": 9, "rowNo": 1}], **extra})


def _result(soham, wauid=WAUID):
    return soham.http.get(f"{API}/scan/{wauid}", headers=soham.auth).json()


def _review(client, soham, on=True):
    r = client.patch(f"/v1/platform/partners/{soham.id}", headers=soham.ops, json={"review_enabled": on})
    assert r.status_code == 200 and r.json()["review_enabled"] is on, r.text


# --- review ---------------------------------------------------------------------------------------------------

def test_without_a_review_team_a_recheck_ends_with_what_was_found(client, soham, reader):
    reader.readings = [_doubtful()]
    send(soham)
    assert _recheck(soham, waitSeconds=5).json()["status"] == "RECHECKED"
    assert client.get("/v1/platform/reviews", headers=soham.ops).json() == []


def test_a_person_settles_what_the_recheck_could_not(client, db_session, soham, reader):
    _review(client, soham)
    reader.readings = [_doubtful()]
    send(soham)
    began = time.monotonic()
    r = _recheck(soham, waitSeconds=20)
    assert time.monotonic() - began < 10     # it is told at once that a person will look
    assert (r.status_code, r.json()["status"], r.json()["retryAfterSeconds"]) == (202, "RECHECK_IN_PROGRESS", 300)

    queue = client.get("/v1/platform/reviews", headers=soham.ops).json()
    assert [(q["wauid"], q["client_code"], q["requested_by"], q["reason"], q["attempt_no"]) for q in queue] == \
        [(WAUID, "CMP001", "Ramesh", "Unclear", 2)]
    path = f"/v1/platform/reviews/{queue[0]['id']}"
    seen = client.get(path, headers=soham.ops).json()
    assert [(a["fieldId"], a["rowNo"]) for a in seen["asked"]] == [(4, None), (9, 1)]
    assert field(seen["result"], 9, 1)["fieldStatus"] == "LOW_CONFIDENCE"
    assert client.get(f"{path}/source?page=1", headers=soham.ops).json()["image"].startswith("data:image/jpeg")
    # Nobody else sees it: not the partner, not a shop.
    for head in (soham.head, register_and_login(client, email="s@s.example")):
        assert client.get("/v1/platform/reviews", headers=head).status_code == 403
        assert client.post(f"{path}/complete", headers=head, json={}).status_code == 403

    bad = client.post(f"{path}/complete", headers=soham.ops, json={"header": [{"field_id": 999, "value": "x"}]})
    assert bad.status_code == 422
    done = client.post(f"{path}/complete", headers=soham.ops, json={
        "header": [{"field_id": 4, "value": "12, GIDC Estate, Vatva"}]})
    assert (done.status_code, done.json()["status"]) == (200, "RECHECKED"), done.text
    out = _result(soham)
    address, expiry = field(out, 4), field(out, 9, 1)
    assert (address["value"], address["correctedBy"], address["fieldStatus"]) == \
        ("12, GIDC Estate, Vatva", "MEDISCAN_REVIEW", "CORRECTED")
    # Left as it was by someone who had the page in front of them.
    assert (expiry["value"], expiry["fieldStatus"], expiry["confidence"]) == ("08/27", "OK", 99.0)
    assert out["validations"] == []
    with db_session() as s:
        last = s.query(ScanAttempt).order_by(ScanAttempt.id.desc()).first()
        assert last.processed_by == "MANUAL_REVIEW"
    assert client.post(f"{path}/complete", headers=soham.ops, json={}).status_code == 409


def test_a_recheck_that_settles_everything_needs_nobody(client, soham, reader):
    _review(client, soham)
    reader.readings = [_doubtful()]
    send(soham)
    reader.answers = {"the supplier's address": "12, GIDC", "expiry": "08/27"}
    assert _recheck(soham, waitSeconds=5).json()["status"] == "RECHECKED"


def test_switching_review_off_lets_the_waiting_go(client, soham, reader):
    _review(client, soham)
    reader.readings = [_doubtful()]
    send(soham)
    _recheck(soham)
    assert _result(soham)["status"] == "RECHECK_IN_PROGRESS"
    _review(client, soham, on=False)
    assert _result(soham)["status"] == "RECHECKED"


# --- training ----------------------------------------------------------------------------------------------------

def _page(number, label="FSSAI Lic"):
    return (f"XYZ Pharma Distributors   GSTIN 24ABCDE1234F1Z5\n{label} {number}\n"
            "PARACETAMOL 650 TAB   PCM2401   08/27   100   10.00   1000.00")


def _licence(soham, **extra):
    made = soham.portal("POST", "/fields", 201, json={
        "code": "food_licence", "name": "Food licence", "field_type": "header", "data_type": "string",
        "api_name": "FoodLicenceNo", "description": 'Under the address, label "Food Lic No"',
        "map_to": [soham.purchase["id"]], **extra}).json()
    return made, soham.portal("GET", "/trainings", 200).json()[0]


def _sample(soham, training, *expected):
    r = soham.client.post(f"/v1/partner/trainings/{training['id']}/samples", headers=soham.head,
                          files={"file": ("s.png", sample_image("INVOICE"), "image/png")}, data={"expected": list(expected)})
    assert r.status_code == 201, r.text
    return r.json()


def _train(soham, reader, training, count, label="FSSAI Lic", start=0):
    for n in range(start, start + count):
        reader.readings = [bill(page_text=_page(10012345670000 + n, label))]
        last = _sample(soham, training, str(10012345670000 + n))
    return last


def test_a_new_field_is_held_back_until_it_is_read_well(soham, reader, mail):
    made, training = _licence(soham, default_requirement="mandatory")
    assert (training["status"], training["samples"], training["returned"]) == ("PENDING", 0, False)
    soham.map(soham.purchase["id"], ["supplier*", "food_licence*"])
    reader.readings = [bill(page_text=_page("10012345670000"))]
    out = send(soham).json()
    entry = field(out, made["number"])
    assert (entry["fieldName"], entry["value"], entry["confidence"], entry["fieldStatus"]) == \
        ("FoodLicenceNo", None, None, "TRAINING")
    assert out["status"] == "SUCCESS"      # not counted as a missing mandatory field
    listed = soham.http.get(f"{API}/documents/PURCH_INV/fields", headers=soham.auth).json()["fields"]
    assert listed[-1]["trainingStatus"] == "PENDING"

    # The first sample is not found: its label is new. The rest are read by it.
    first = _train(soham, reader, training, 1)
    assert (first["found"], first["correct"], first["label"]) == (None, False, "FSSAI Lic")
    _train(soham, reader, training, 8, start=1)
    now_ = soham.portal("GET", "/trainings", 200).json()[0]
    assert (now_["status"], now_["samples"], now_["accuracy"]) == ("TRAINING", 9, 100.0)
    assert "1 more sample" in now_["message"] and mail == []
    _train(soham, reader, training, 1, start=9)
    done = soham.portal("GET", "/trainings", 200).json()[0]
    assert (done["status"], done["returned"], done["labels"]) == ("ACTIVE", True, ["FSSAI Lic"])
    assert len(mail) == 1 and "Food licence is ready" in mail[0][1] and mail[0][0] == ["it@soham.example"]

    reader.readings = [bill(page_text=_page("10099999990000"))]
    entry = field(send(soham, wauid="W2").json(), made["number"])
    assert (entry["value"], entry["fieldStatus"], entry["confidence"]) == ("10099999990000", "OK", 100.0)


def test_one_sample_cannot_vouch_for_itself(soham, reader):
    """Ten layouts, each with its own label: every sample teaches its label, and
    none of them helps with any other."""
    _made, training = _licence(soham)
    for n in range(10):
        _train(soham, reader, training, 1, label=f"Licence kind {'ABCDEFGHIJ'[n]}", start=n)
    t = soham.portal("GET", "/trainings", 200).json()[0]
    assert (t["status"], t["accuracy"]) == ("TRAINING", 0.0)


def test_a_field_that_stays_poor_asks_for_help(soham, reader, mail):
    _made, training = _licence(soham)
    for n in range(20):
        reader.readings = [bill(page_text="nothing of the kind")]
        _sample(soham, training, "10012345670000")
    t = soham.portal("GET", "/trainings", 200).json()[0]
    assert t["status"] == "NEEDS_SAMPLES" and "Improve the hint" in t["message"]
    assert [m[1] for m in mail] == ["MediScan: Food licence needs more samples on Manufacturer › PurchaseInvoice"]
    # The admin may still have it returned, as unsure as it is.
    forced = soham.portal("PUT", f"/trainings/{t['id']}/forced", 200, json={"forced": True}).json()
    assert forced["returned"] is True
    reader.readings = [bill(page_text=_page("10012345670001", "Food Lic No"))]
    entry = field(send(soham).json(), 1001)
    assert (entry["value"], entry["confidence"], entry["fieldStatus"]) == ("10012345670001", 80.0, "LOW_CONFIDENCE")


def test_the_ai_is_asked_in_the_words_of_the_hint(soham, reader):
    _made, training = _licence(soham)
    reader.review_json = lambda prompt, *_: reader.asked.append(prompt) or {"food_licence": "10012345670000"}
    reader.readings = [bill()]          # a photo: no text of its own
    sample = _sample(soham, training, "10012345670000")
    assert (sample["found"], sample["correct"]) == ("10012345670000", True)
    assert "Food Lic No" in reader.asked[0] and "Under the address" in reader.asked[0]
    # A bill with nothing of the partner's own to find is not asked about.
    soham.map(soham.purchase["id"], ["supplier*"])
    before = len(reader.asked)
    send(soham)
    assert len(reader.asked) == before


def test_an_item_field_is_learned_from_its_column(soham, reader):
    soham.portal("POST", "/fields", 201, json={"code": "rack", "name": "Rack", "field_type": "detail",
                                              "data_type": "string", "map_to": [soham.purchase["id"]]})
    training = soham.portal("GET", "/trainings", 200).json()[0]
    lines = [line(extras=[{"label": "Loc.", "value": "R1"}, {"label": "Sch", "value": "0"}]),
             line(extras=[{"label": "Loc.", "value": "R2"}, {"label": "Sch", "value": "0"}])]
    reader.readings = [bill(*lines, total="2240.00")]
    first = _sample(soham, training, "R1", "R2")
    assert (first["correct"], first["label"]) == (False, "Loc.")
    second = _sample(soham, training, "R1", "R2")
    assert (second["found"], second["correct"]) == (["R1", "R2"], True)


def test_confirmed_scans_are_samples_but_tests_are_not(db_session, soham, reader):
    _made, training = _licence(soham)
    reader.readings = [bill(page_text=_page("10012345670000"))]
    uat = soham.token(soham.key(soham.erp["id"], "UAT"))
    confirm = {"confirmedBy": {"userCode": "U"}, "header": [{"fieldId": 1001, "value": "10012345670000"}]}
    send(soham, auth=uat)
    soham.http.post(f"{API}/scan/{WAUID}/confirm", headers=uat, json=confirm)
    send(soham)
    # Accepted without a word about a field that was not shown: that says nothing.
    soham.http.post(f"{API}/scan/{WAUID}/confirm", headers=soham.auth, json={"confirmedBy": {"userCode": "U"}})
    with db_session() as s:
        assert s.query(FieldTrainingSample).count() == 0
    send(soham, wauid="W2")
    r = soham.http.post(f"{API}/scan/W2/confirm", headers=soham.auth, json=confirm)
    assert r.status_code == 200, r.text
    rows = soham.portal("GET", f"/trainings/{training['id']}/samples", 200).json()
    assert [(s["source"], s["expected"], s["label"]) for s in rows] == \
        [("CONFIRMED_SCAN", "10012345670000", "FSSAI Lic")]
    after = soham.portal("DELETE", f"/trainings/{training['id']}/samples/{rows[0]['id']}", 200).json()
    assert (after["samples"], after["status"]) == (0, "PENDING")


def test_a_sample_the_ai_was_too_busy_for_is_read_later(db_session, soham, reader):
    from app.services.ocr import OCRError

    _made, training = _licence(soham)
    reader.readings = [OCRError("busy", kind="busy")]
    sample = _sample(soham, training, "10012345670000")
    assert sample["waiting"] is True
    reader.readings = [bill(page_text=_page("10012345670000", "Food Lic No"))]
    with db_session() as s:
        s.query(FieldTrainingSample).update({"run_after": now() - timedelta(seconds=1)})
        s.commit()
    partner_scans.tick()
    row = soham.portal("GET", f"/trainings/{training['id']}/samples", 200).json()[0]
    assert (row["waiting"], row["correct"], row["error"]) == (False, True, None)


def test_training_belongs_to_the_partner(client, db_session, soham, reader):
    _made, training = _licence(soham)
    other = Partner(client, db_session, "Other ERP", "OTHER", "it@other.example", ops=soham.ops)
    assert other.portal("GET", "/trainings", 200).json() == []
    other.portal("GET", f"/trainings/{training['id']}/samples", 404)
    other.portal("PUT", f"/trainings/{training['id']}/forced", 404, json={"forced": True})
    r = soham.client.post(f"/v1/partner/trainings/{training['id']}/samples", headers=soham.head,
                          files={"file": ("s.png", sample_image(), "image/png")}, data={"expected": [" "]})
    assert r.status_code == 422


def test_an_active_field_that_gets_worse_goes_back(db_session, soham, reader, mail):
    _made, training = _licence(soham)
    _train(soham, reader, training, 11)
    with db_session() as s:
        t = s.query(FieldTraining).one()
        assert t.status == "ACTIVE"
        for sample in s.query(FieldTrainingSample).limit(4):
            sample.expected = "something else"
        field_training.judge(s, t)
        s.commit()
        assert t.status == "TRAINING"
    assert len(mail) == 2


def test_a_key_about_to_expire_is_told_of_once(db_session, soham, mail):
    with db_session() as s:
        assert api_clients.warn_expiring(s) == 0
        s.query(PartnerApiClient).update({"expires_on": api_clients.today() + timedelta(days=20)})
        s.commit()
        assert (api_clients.warn_expiring(s), api_clients.warn_expiring(s)) == (1, 0)
    assert "ms_soham_mfr_live expires soon" in mail[0][1]
