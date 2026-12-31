"""The partner API with the REAL AI: a photo, a field recheck, an order, and a
field of the partner's own - what its other tests let a stand-in answer.
Skipped unless RUN_LIVE_AI=1 and a Gemini key is configured. About eight requests."""
import os
import pathlib
import sys

import pytest

from app.config import settings
from tests.fixtures.made_invoices import SELLER, document, items
from tests.partner_kit import API, Partner, send

sys.path.insert(0, str(pathlib.Path(__file__).parent))

pytestmark = pytest.mark.skipif(
    os.environ.get("RUN_LIVE_AI") != "1" or not settings.gemini_keys_list,
    reason="live partner tests run only with RUN_LIVE_AI=1 and a GEMINI_API_KEY")


@pytest.fixture()
def soham(client, db_session, monkeypatch):
    from app.services import partner_scans

    settings.allow_mock_ocr = False
    monkeypatch.setattr(partner_scans, "launch", lambda work, *args: work(*args))
    return Partner(client, db_session).ready()


def _photo(pdf: bytes) -> bytes:
    import photo_kit
    import pypdfium2

    return photo_kit.camera(pypdfium2.PdfDocument(pdf)[0].render(scale=2.2).to_pil(), seed=3, strength=0.5)


def _read(r) -> dict:
    if r.status_code == 202:
        pytest.skip("the AI is busy just now")
    out = r.json()
    if (out.get("error") or {}).get("code") == "READING_UNAVAILABLE":
        pytest.skip("the AI is not available just now")
    assert r.status_code == 200 and out["status"] != "FAILED", out
    return out


def _header(out: dict) -> dict:
    return {f["fieldName"]: f for f in out["header"]}


def test_a_photo_is_read_and_a_field_rechecked(soham):
    pdf, lines, total = document(lines=items(4))
    out = _read(send(soham, data=_photo(pdf), filename="bill.jpg", kind="image/jpeg", waitSeconds="0"))
    header = _header(out)
    assert header["GSTNNO"]["value"] == SELLER["gstin"]
    assert header["InvoiceAmount"]["value"] == f"{total:.2f}"
    assert "XYZ" in header["CompanyName"]["value"].upper()
    rows = [{f["fieldName"]: f["value"] for f in r["fields"]} for r in out["details"]]
    assert [r["Batch"] for r in rows] == [i["batch"] for i in lines]
    assert [r["Qty"] for r in rows] == [str(i["quantity"]) for i in lines]
    assert [float(r["GstPer"]) for r in rows] == [i["gst"] for i in lines]

    r = soham.http.post(f"{API}/scan/{out['wauid']}/recheck", headers=soham.auth, json={
        "level": "FIELD", "reason": "Is it right?", "waitSeconds": 1, "requestedBy": {"userCode": "U045"},
        "fields": [{"fieldId": 9, "rowNo": 1, "userValue": lines[0]["expiry"]}, {"fieldId": 4}]})
    again = _read(r)
    if any(v["code"] == "NOT_RECHECKED" for v in again["validations"]):
        pytest.skip("the AI is busy just now")
    assert again["status"] == "RECHECKED" and again["attemptNo"] == 2
    expiry = next(f for f in again["details"][0]["fields"] if f["fieldId"] == 9)
    assert (expiry["value"], expiry["fieldStatus"] != "LOW_CONFIDENCE") == (lines[0]["expiry"], True)
    assert "GIDC" in _header(again)["Address"]["value"]


def test_a_sales_order_with_no_tax_or_batch_is_read(soham):
    pdf, lines, total = document("SALES ORDER", "Order No: SO/26-27/01877", tax=None)
    soham.document(soham.mfr["id"], code="SALES_ORD", name="SalesOrder", issued_by_client=False,
                   fields=["supplier*", "final_amount*", "description*", "quantity*", "amount*"])
    out = _read(send(soham, data=pdf, filename="order.pdf", kind="application/pdf", documentCode="SALES_ORD",
                     waitSeconds="0"))
    rows = [{f["fieldName"]: f["value"] for f in r["fields"]} for r in out["details"]]
    assert [r["Qty"] for r in rows] == [str(i["quantity"]) for i in lines]
    assert [r["ItemAmount"] for r in rows] == [f"{i['amount']:.2f}" for i in lines]
    assert _header(out)["InvoiceAmount"]["value"] == f"{total:.2f}"


def test_a_partner_s_own_field_is_found_by_its_hint(soham):
    """Its label is not told: only the words of the hint say what to look for."""
    soham.portal("POST", "/fields", 201, json={
        "code": "vehicle", "name": "Vehicle number", "field_type": "header", "data_type": "string",
        "description": "The registration number of the vehicle that carried the goods", "map_to": [soham.purchase["id"]]})
    training = soham.portal("GET", "/trainings", 200).json()[0]
    pdf, _, _ = document(extra=["Goods sent by GJ01AB4321 on 20/12/2026"])
    soham.portal("POST", f"/trainings/{training['id']}/samples", 201, files={"file": ("s.pdf", pdf, "application/pdf")},
                 data={"expected": "GJ01AB4321"})
    sample = soham.portal("GET", f"/trainings/{training['id']}/samples", 200).json()[0]
    if sample.get("correct") is None:
        pytest.skip("the AI is busy just now")
    assert sample["correct"] is True, sample
