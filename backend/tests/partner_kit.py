"""A partner set up for the partner API: its business type, documents with
fields mapped, software and key - for the tests that call the API."""
from fastapi.testclient import TestClient

from app.main import app
from app.models.user import User
from tests.conftest import register_and_login, settle_password

SERVER = "203.0.113.10"
API = "/api/partner/v1"

PURCHASE = ["supplier*", "supplier_gstin*", "final_amount*", "supplier_address", "description*", "batch_no",
            "expiry", "quantity*", "amount*", "gst_percent", "gst_amount"]


def server_at(peer: str, stated: str = None) -> TestClient:
    """A caller whose connection reaches us from `peer`, with the address our
    proxy (or the caller itself) states in X-Real-IP."""
    async def from_peer(scope, receive, send):
        await app({**scope, "client": (peer, 50000)}, receive, send)

    return TestClient(from_peer, headers={"X-Real-IP": stated} if stated else {})


class Partner:
    """One partner, driven through the portal and the API as its people and
    its server would."""

    def __init__(self, client, db_session, name="Soham ERP Solutions", code="SOHAM", email="it@soham.example",
                 ops=None):
        self.client, self.db = client, db_session
        self.ops = ops or self._platform_admin()
        made = client.post("/v1/platform/partners", headers=self.ops, json={
            "name": name, "code": code, "admin_email": email, "admin_password": "temporary-1"})
        assert made.status_code == 201, made.text
        self.id = made.json()["id"]
        self.head = settle_password(client, email, "temporary-1")
        # The partner's server, seen through our proxy.
        self.http = server_at("127.0.0.1", SERVER)

    def _platform_admin(self):
        head = register_and_login(self.client, email="ops@mediscan.example", shop="MediScan")
        with self.db() as s:
            s.query(User).filter_by(email="ops@mediscan.example").update({"is_platform_admin": True})
            s.commit()
        return head

    def portal(self, method, path, expect=None, **kwargs):
        r = self.client.request(method, f"/v1/partner{path}", headers=self.head, **kwargs)
        if expect is not None:
            assert r.status_code == expect, r.text
        return r

    def business_type(self, code="MFR", name="Manufacturer"):
        return self.portal("POST", "/business-types", 201, json={"code": code, "name": name}).json()

    def document(self, type_id, code="PURCH_INV", name="PurchaseInvoice", fields=PURCHASE, **extra):
        row = self.portal("POST", "/documents", 201,
                          json={"business_type_id": type_id, "code": code, "name": name, **extra}).json()
        if fields:
            self.map(row["id"], fields)
        return row

    def map(self, document_id, fields):
        self.portal("PUT", f"/documents/{document_id}/fields", 200, json={
            "fields": [{"code": f.rstrip("*"), "mandatory": f.endswith("*")} for f in fields]})

    def software(self, type_id, code="SOHAM_PHARMA_ERP", name="Soham Pharma ERP"):
        return self.portal("POST", "/software", 201,
                           json={"code": code, "name": name, "business_type_id": type_id}).json()

    def key(self, software_id, environment="LIVE", **extra):
        body = {"software_id": software_id, "environment": environment,
                "ips": [{"address": SERVER}] if environment == "LIVE" else [], **extra}
        return self.portal("POST", "/api-clients", 201, json=body).json()

    def ask_token(self, key, secret=None, http=None):
        return (http or self.http).post(f"{API}/auth/token", json={
            "clientId": key["client_id"], "clientSecret": secret or key["client_secret"]})

    def token(self, key):
        r = self.ask_token(key)
        assert r.status_code == 200, r.text
        return {"Authorization": f"Bearer {r.json()['accessToken']}"}

    def ready(self, **document):
        """A business type, a purchase invoice, a software product and a LIVE key."""
        self.mfr = self.business_type()
        self.purchase = self.document(self.mfr["id"], **document)
        self.erp = self.software(self.mfr["id"])
        self.live = self.key(self.erp["id"])
        self.auth = self.token(self.live)
        return self


def error_of(response) -> str:
    body = response.json()["error"]
    assert body["traceId"] == response.headers["X-Trace-Id"] and body["message"]
    return body["code"]


# --- scans ---------------------------------------------------------------------------------------



def leaf(value, confidence=0.97):
    return {"value": value, "confidence": confidence if value is not None else None}


def line(description="PARACETAMOL 650 TAB", batch="PCM2401", expiry="08/27", quantity="100", rate="10.00",
         amount="1000.00", gst="12", **extra):
    half = f"{float(amount) * float(gst) / 200:.2f}"
    return {"description": leaf(description), "batch_no": leaf(batch), "expiry": leaf(expiry),
            "quantity": leaf(quantity), "rate": leaf(rate), "amount": leaf(amount), "gst_percent": leaf(gst),
            "cgst_amount": leaf(half), "sgst_amount": leaf(half), **extra}


def bill(*lines, total="1120.00", address="12, GIDC Estate, Vatva, Ahmedabad", name="XYZ Pharma Distributors",
         gstin=None, page_text="", **invoice):
    """A reading of an invoice, checked as the reader checks it."""
    from app.schemas.extraction import validate_fields
    from app.services.ocr.invoice_checks import reconcile_invoice
    from app.services.ocr.postprocess import postprocess_fields
    from app.services.ocr.verify import flag_failed_fields, verify_invoice

    fields = postprocess_fields("invoice", validate_fields("invoice", {
        "supplier": {"name": leaf(name), "gstin": leaf(gstin or valid_gstin()), "address": leaf(address)},
        "invoice": {"invoice_no": leaf("7781"), "invoice_date": leaf("20/12/2026"), "total_amount": leaf(total),
                    **{k: leaf(v) for k, v in invoice.items()}},
        "line_items": list(lines) or [line()]}))
    meta = {"page_text": page_text or None, "pipeline": "test", "overall_confidence": 0.97, "pages": 1}
    report = reconcile_invoice(fields, None, None, page_text=page_text or None)
    report.pop("warnings", None)
    meta.update(report)
    meta["verification"] = verify_invoice(fields, meta)
    flag_failed_fields(fields, meta["verification"])
    return {"doc_type": "invoice", "fields": fields, "meta": meta}


def valid_gstin(first14="24ABCDE1234F1Z"):
    """A made-up GSTIN with its right check digit."""
    from app.services.ocr.invoice_header import gstin_is_valid

    return next(first14 + c for c in "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ" if gstin_is_valid(first14 + c))


class Reader:
    """Stands in for the AI: what each document is read as, and what it answers
    when asked about one field."""

    def __init__(self, monkeypatch):
        import app.api.documents as documents_module
        from app.services import partner_scans

        self.readings, self.answers, self.asked, self.read, self.down = [], {}, [], 0, False
        self.own = []
        monkeypatch.setattr(documents_module, "process_document", self._process)
        monkeypatch.setattr("app.services.ocr.get_provider", lambda: self)
        # Work runs where it is started, so a test sees its outcome.
        monkeypatch.setattr(partner_scans, "launch", lambda work, *args: work(*args))

    def _process(self, document_id, data, content_type, doc_type, on_progress=None, own_gstins=None, lessons=None):
        import copy

        self.read += 1
        self.own.append(own_gstins)
        reading = self.readings.pop(0) if len(self.readings) > 1 else self.readings[0]
        if isinstance(reading, Exception):
            raise reading
        return copy.deepcopy(reading)

    def review_json(self, prompt, file_bytes, content_type):
        from app.services.ocr import OCRError

        self.asked.append(prompt)
        if self.down:
            raise OCRError("busy", kind="busy")
        for words, value in self.answers.items():
            if words in prompt:
                return {"value": value, "printed_label": None, "printed_text": None}
        return {"value": None}


INFO = {"softwareName": "Soham Pharma ERP", "softwareVersion": "5.2.1", "clientCompanyCode": "CMP001",
        "clientCompanyName": "ABC Pharma Ltd.", "branchCode": "AHD01", "userCode": "U045", "userName": "Ramesh",
        "machineName": "STORE-PC-02", "financialYear": "2026-27", "referenceNo": "PI/26-27/00981",
        "extra": {"partyCode": "SUP0012"}}
WAUID = "WA-MFR-CMP001-20261225-000123"


def send(partner, wauid=WAUID, data=None, info=None, auth=None, filename="INV_7781.png", kind="image/png", **form):
    import json

    from tests.conftest import sample_image

    return partner.http.post(f"{API}/scan/upload", headers=auth or partner.auth, files={
        "file": (filename, data if data is not None else sample_image("INVOICE"), kind)}, data={
        "businessTypeCode": "MFR", "documentCode": "PURCH_INV", "wauid": wauid,
        "softwareInfo": json.dumps({**INFO, **(info or {})}), **form})


def field(result, field_id, row=None):
    entries = result["header"] if row is None else result["details"][row - 1]["fields"]
    return next(e for e in entries if e["fieldId"] == field_id)
