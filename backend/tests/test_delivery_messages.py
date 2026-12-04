"""A failed delivery is explained in plain words - never the raw error
("HTTPSConnectionPool(host=..., port=3321): Max retries exceeded ...")."""
import requests

from app.services.connectors.webhook import delivery_message
from app.services.ocr.verify import open_checks
from tests.conftest import register_and_login, sample_image

RAW_SSL = ("HTTPSConnectionPool(host='203.0.113.7', port=3321): Max retries exceeded with url: "
           "/integrations/mediscan/documents (Caused by SSLError(SSLError(1, '[SSL: WRONG_VERSION_NUMBER] "
           "wrong version number (_ssl.c:1011)')))")


def test_https_to_a_plain_http_port_is_explained():
    message = delivery_message("webhook", "failed", "failed", None, RAW_SSL)
    assert "does not use HTTPS at this address and port" in message
    assert "Pool" not in message and "_ssl" not in message


def test_each_kind_of_failure_reads_plainly():
    refused = ("HTTPSConnectionPool(host='erp.example.com', port=443): Max retries exceeded "
               "(Caused by NewConnectionError('<urllib3.connection.HTTPSConnection object at 0x7f>: "
               "[Errno 111] Connection refused'))")
    assert delivery_message("webhook", "failed", "failed", None, refused).startswith("Could not connect to the ERP")
    timeout = "HTTPSConnectionPool(host='erp.example.com', port=443): Read timed out. (read timeout=10)"
    assert "did not answer" in delivery_message("webhook", "failed", "failed", None, timeout)
    dns = ("HTTPSConnectionPool(host='nope.example', port=443): Max retries exceeded (Caused by "
           "NameResolutionError(\"Failed to resolve 'nope.example' ([Errno -2] Name or service not known)\"))")
    assert "could not be found" in delivery_message("webhook", "failed", "failed", None, dns)
    assert "signature" in delivery_message("webhook", "failed", "failed", 401, "unauthorized")
    # Our own plain reasons pass through as they are.
    assert delivery_message("webhook", "failed", None, None, "Webhook URL not configured.") == \
        "Webhook URL not configured."


def test_a_file_connection_hides_a_raw_error_but_keeps_a_plain_one():
    assert delivery_message("file_export", "failed", "failed", None,
                            "Write failed: [Errno 13] Permission denied: '/x'").startswith("The file could not")
    assert delivery_message("desktop_agent", "failed", None, None, "Agent not paired yet.") == "Agent not paired yet."


def test_a_delivery_that_did_not_fail_has_no_message():
    assert delivery_message("webhook", "success", "received", 200, '{"status":"received"}') is None


def test_the_app_is_shown_the_plain_reason_after_a_push(client, monkeypatch):
    def post(*args, **kwargs):
        raise requests.exceptions.SSLError(RAW_SSL)

    monkeypatch.setattr("app.services.connectors.webhook.requests.post", post)
    monkeypatch.setattr("app.services.connectors.webhook.time.sleep", lambda s: None)
    headers = register_and_login(client)
    made = client.post("/v1/connectors/", headers=headers, json={
        "type": "webhook", "name": "Drug Plus",
        "config": {"url": "https://erp.example.com:3321/integrations/mediscan/documents"}}).json()
    files = {"file": ("bill.png", sample_image("INVOICE"), "image/png")}
    doc_id = client.post("/v1/documents/", files=files, headers=headers).json()["document_id"]
    payload = client.get(f"/v1/documents/{doc_id}", headers=headers).json()["payload"]
    client.post(f"/v1/documents/{doc_id}/approve", headers=headers,
                json={"acknowledged": [c["id"] for c in open_checks(payload["meta"]["verification"])]})
    pushed = client.post(f"/v1/documents/{doc_id}/push", headers=headers).json()
    delivery = pushed["deliveries"][0]
    assert delivery["status"] == "failed"
    for shown in (delivery["response_body"], delivery["message"]):
        assert "does not use HTTPS" in shown and "Pool" not in shown
    log = client.get(f"/v1/connectors/{made['id']}/deliveries", headers=headers).json()
    assert "Pool" not in log[0]["response_body"] and "does not use HTTPS" in log[0]["message"]
