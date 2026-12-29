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
