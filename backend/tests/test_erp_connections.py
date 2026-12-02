"""Connecting an ERP by webhook: SohamERP and any other ERP, end to end.

Set up, test, edit, rotate the secret, send, and remove - including removing
a connection that already delivered, which the database refused before
(push_deliveries keeps a foreign key to its connector).
"""
import json

import pytest
import requests

from app.config import settings
from app.models.connector import Connector
from app.models.push_delivery import PushDelivery
from app.services.connectors.base import FAILED, SUCCESS, DeliveryResult
from app.services.connectors.signing import EVENT_HEADER, SIGNATURE_HEADER, verify
from app.services.connectors.webhook import WebhookURLError, check_webhook_url, explain
from app.services.ocr.verify import open_checks
from tests.conftest import register_and_login, sample_image

ERP_URL = "https://erp.example.com/integrations/mediscan/documents"


class _Response:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


@pytest.fixture()
def erp(monkeypatch):
    """A fake ERP receiver: records each request, answers what the test sets."""
    state = {"calls": [], "answer": _Response(200, json.dumps({"status": "received"}))}

    def post(url, data=None, headers=None, timeout=None, **options):
        state["calls"].append({"url": url, "data": data, "headers": headers, "options": options})
        answer = state["answer"]
        if isinstance(answer, Exception):
            raise answer
        return answer

    monkeypatch.setattr("app.services.connectors.webhook.requests.post", post)
    return state


def _foreign_keys_on(db_session):
    # The in-memory SQLite shares one connection: enforce keys as Postgres does.
    with db_session.kw["bind"].connect() as conn:
        conn.exec_driver_sql("PRAGMA foreign_keys=ON")


def _approved_doc(client, headers):
    files = {"file": ("bill.png", sample_image("INVOICE"), "image/png")}
    doc_id = client.post("/v1/documents/", files=files, headers=headers).json()["document_id"]
    payload = client.get(f"/v1/documents/{doc_id}", headers=headers).json()["payload"]
    required = open_checks(payload["meta"]["verification"])
    approved = client.post(f"/v1/documents/{doc_id}/approve", headers=headers,
                           json={"acknowledged": [c["id"] for c in required]})
    assert approved.status_code == 200, approved.text
    return doc_id


# --- setting up a connection ----------------------------------------------------

def test_options_name_sohamerp_and_other_erps(client):
    headers = register_and_login(client)
    erps = client.get("/v1/connectors/options", headers=headers).json()["erps"]
    assert [e["id"] for e in erps] == ["sohamerp", "other"]
    assert erps[0]["requires_secret"] is True


def test_a_sohamerp_connection_always_gets_a_secret_shown_once(client):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": ERP_URL, "erp": "sohamerp"}})
    assert made.status_code == 201, made.text
    body = made.json()
    assert body["has_secret"] is True and len(body["secret"]) >= 32
    assert body["config"]["erp"] == "sohamerp"
    # Never shown again.
    assert client.get(f"/v1/connectors/{body['id']}", headers=headers).json()["secret"] is None
    assert all(c["secret"] is None for c in client.get("/v1/connectors/", headers=headers).json())
    # Nor can it be cleared: SohamERP verifies every request.
    cleared = client.patch(f"/v1/connectors/{body['id']}", headers=headers, json={"secret": ""})
    assert cleared.status_code == 400


def test_another_erp_may_bring_its_own_secret_or_none(client):
    headers = register_and_login(client)
    own = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "Other ERP", "config": {"url": ERP_URL}, "secret": "their-secret"}).json()
    assert own["has_secret"] is True and own["secret"] is None
    assert own["config"]["erp"] == "other"
    unsigned = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "Unsigned", "config": {"url": ERP_URL}}).json()
    assert unsigned["has_secret"] is False


@pytest.mark.parametrize("url, words", [
    ("", "Enter"),
    ("erp.example.com/hook", "https://"),
    ("ftp://erp.example.com/hook", "https://"),
    ("https://user:pass@erp.example.com/hook", "password"),
    ("http://localhost:8000/hook", "localhost"),
    ("http://127.0.0.1/hook", "private"),
    ("http://10.0.0.5/hook", "private"),
    ("http://169.254.169.254/latest", "private"),
])
def test_an_unusable_endpoint_is_refused_with_the_reason(client, url, words):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "ERP", "config": {"url": url}})
    assert made.status_code == 400
    assert words in made.json()["detail"]


def test_a_self_hosted_install_may_reach_its_erp_on_its_own_network(client, monkeypatch):
    monkeypatch.setattr(settings, "webhook_allow_private_hosts", True)
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": "http://10.0.0.5:8080/mediscan", "erp": "sohamerp"}})
    assert made.status_code == 201, made.text


def test_staff_cannot_add_or_remove_connections(client, db_session):
    from app.core.security import create_access_token
    from app.models.user import User

    owner = register_and_login(client)
    cid = client.post("/v1/connectors/", headers=owner, json={
        "type": "webhook", "name": "ERP", "config": {"url": ERP_URL}}).json()["id"]
    with db_session() as db:
        shop_id = db.query(User).one().shop_id
        staff = User(shop_id=shop_id, email="staff@shop.com", hashed_password="x", role="staff")
        db.add(staff)
        db.commit()
        staff_headers = {"Authorization": f"Bearer {create_access_token(staff.id, shop_id, staff.role)}"}
    assert client.post("/v1/connectors/", headers=staff_headers, json={
        "type": "webhook", "name": "x", "config": {"url": ERP_URL}}).status_code == 403
    assert client.delete(f"/v1/connectors/{cid}", headers=staff_headers).status_code == 403
    assert client.post(f"/v1/connectors/{cid}/test", headers=staff_headers).status_code == 403


# --- testing and editing ---------------------------------------------------------

def test_the_connection_test_sends_one_signed_ping(client, erp):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": ERP_URL, "erp": "sohamerp"}}).json()
    result = client.post(f"/v1/connectors/{made['id']}/test", headers=headers).json()
    assert result["ok"] is True and result["message"].startswith("Connected")
    [call] = erp["calls"]
    ping = json.loads(call["data"])
    assert ping["event"] == "test.ping" and ping["test"] is True and ping["document_id"] is None
    assert ping["shop_id"]
    assert call["headers"][EVENT_HEADER] == "test.ping"
    assert verify(made["secret"], call["data"], call["headers"][SIGNATURE_HEADER])
    assert call["options"] == {"allow_redirects": False}


@pytest.mark.parametrize("answer, words", [
    (_Response(401, "bad signature"), "signing secret"),
    (_Response(404, "not found"), "404"),
    (_Response(302, ""), "redirected"),
    (_Response(503, "down"), "HTTP 503"),
    (_Response(200, json.dumps({"status": "rejected", "reason": "Unknown supplier"})), "Unknown supplier"),
    (requests.exceptions.SSLError("certificate verify failed"), "certificate"),
    (requests.exceptions.ConnectTimeout("timed out"), "10 seconds"),
    (requests.exceptions.ConnectionError("Failed to resolve 'erp.example.com' (getaddrinfo failed)"), "DNS"),
    (requests.exceptions.ConnectionError("Connection refused"), "firewall"),
])
def test_a_failed_test_says_what_to_fix(client, erp, answer, words):
    headers = register_and_login(client)
    cid = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "ERP", "config": {"url": ERP_URL}}).json()["id"]
    erp["answer"] = answer
    result = client.post(f"/v1/connectors/{cid}/test", headers=headers).json()
    assert result["ok"] is False
    assert words in result["message"]
    assert len(erp["calls"]) == 1          # the person is waiting: no retries


def test_a_connection_is_edited_disabled_and_its_secret_rotated(client, erp):
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": ERP_URL, "erp": "sohamerp"}}).json()
    cid = made["id"]
    moved = client.patch(f"/v1/connectors/{cid}", headers=headers,
                         json={"config": {"url": "https://erp2.example.com/in"}}).json()
    assert moved["config"] == {"url": "https://erp2.example.com/in", "erp": "sohamerp"}
    assert client.patch(f"/v1/connectors/{cid}", headers=headers,
                        json={"config": {"url": "http://localhost/in"}}).status_code == 400
    assert client.patch(f"/v1/connectors/{cid}", headers=headers, json={"enabled": False}).json()["enabled"] is False

    rotated = client.post(f"/v1/connectors/{cid}/secret", headers=headers).json()
    assert rotated["secret"] and rotated["secret"] != made["secret"]
    client.post(f"/v1/connectors/{cid}/test", headers=headers)
    call = erp["calls"][-1]
    assert verify(rotated["secret"], call["data"], call["headers"][SIGNATURE_HEADER])
    assert not verify(made["secret"], call["data"], call["headers"][SIGNATURE_HEADER])


# --- sending and removing --------------------------------------------------------

def test_a_connection_that_delivered_can_be_removed_and_its_receipts_stay(
        client, mock_ocr, db_session, erp):
    _foreign_keys_on(db_session)
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": ERP_URL, "erp": "sohamerp"}}).json()
    erp["answer"] = _Response(200, json.dumps({"status": "imported", "external_reference": "PUR-1"}))
    doc_id = _approved_doc(client, headers)
    sent = client.post(f"/v1/documents/{doc_id}/push", headers=headers).json()
    assert sent["deliveries"][0]["external_reference"] == "PUR-1"

    removed = client.delete(f"/v1/connectors/{made['id']}", headers=headers)
    assert removed.status_code == 204, removed.text
    assert client.get("/v1/connectors/", headers=headers).json() == []
    assert client.get(f"/v1/connectors/{made['id']}", headers=headers).status_code == 404
    with db_session() as db:
        kept = db.get(Connector, made["id"])
        assert kept.removed_at is not None and kept.enabled is False and kept.secret_ref is None
        assert db.query(PushDelivery).filter(PushDelivery.connector_id == made["id"]).count() == 1

    # Nothing more is sent to it; a new connection works as usual.
    calls = len(erp["calls"])
    assert client.post(f"/v1/documents/{doc_id}/push", headers=headers).status_code == 400
    assert len(erp["calls"]) == calls
    again = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "SohamERP", "config": {"url": ERP_URL, "erp": "sohamerp"}})
    assert again.status_code == 201


def test_a_connection_that_never_sent_is_deleted_outright(client, db_session):
    _foreign_keys_on(db_session)
    headers = register_and_login(client)
    cid = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "ERP", "config": {"url": ERP_URL}}).json()["id"]
    assert client.delete(f"/v1/connectors/{cid}", headers=headers).status_code == 204
    with db_session() as db:
        assert db.get(Connector, cid) is None


def test_a_removed_desktop_agent_loses_its_access(client, mock_ocr, db_session):
    _foreign_keys_on(db_session)
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={"type": "desktop_agent", "name": "Shop PC"}).json()
    token = client.post("/v1/agent/pair", json={"code": made["config"]["pairing_code"]}).json()["agent_token"]
    agent = {"Authorization": f"Bearer {token}"}
    doc_id = _approved_doc(client, headers)
    assert client.post(f"/v1/documents/{doc_id}/push", headers=headers).status_code == 200
    assert client.get("/v1/agent/deliveries", headers=agent).status_code == 200

    assert client.delete(f"/v1/connectors/{made['id']}", headers=headers).status_code == 204
    assert client.get("/v1/agent/deliveries", headers=agent).status_code == 401


def test_another_shop_cannot_remove_or_test_a_connection(client):
    a = register_and_login(client, email="a@shop.com", shop="A")
    b = register_and_login(client, email="b@shop.com", shop="B")
    cid = client.post("/v1/connectors/", headers=a, json={
        "type": "webhook", "name": "ERP", "config": {"url": ERP_URL}}).json()["id"]
    assert client.delete(f"/v1/connectors/{cid}", headers=b).status_code == 404
    assert client.post(f"/v1/connectors/{cid}/test", headers=b).status_code == 404
    assert client.patch(f"/v1/connectors/{cid}", headers=b, json={"enabled": False}).status_code == 404


# --- the pieces on their own -----------------------------------------------------

def test_endpoint_rules():
    assert check_webhook_url(" https://erp.example.com/in ", resolve=False) == "https://erp.example.com/in"
    assert check_webhook_url("http://10.1.2.3/in", allow_private=True) == "http://10.1.2.3/in"
    with pytest.raises(WebhookURLError):
        check_webhook_url("http://[::1]/in")
    with pytest.raises(WebhookURLError):
        check_webhook_url("https://192.168.1.20/in")


def test_explain_an_import():
    done = DeliveryResult(status=SUCCESS, delivery_state="imported", external_reference="PUR-7", response_code=200)
    assert "PUR-7" in explain(done)
    assert "rejected" in explain(DeliveryResult(status=FAILED, response_code=200, response_body="{}"))
