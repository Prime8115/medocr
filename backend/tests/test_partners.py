"""ERP partners and their clients (docs/PARTNER_TIER.md): onboarding, the ERP
client ID, one-step connection to the partner's receiver, isolation, and the
payload telling the ERP whose bill it is."""
import json

import pytest

from app.services.connectors.signing import SIGNATURE_HEADER, verify
from app.services.ocr.verify import open_checks
from tests.conftest import register_and_login, sample_image

RECEIVER = "https://erp.partner.test/mediscan/{erp_ref}"


class _Response:
    def __init__(self, status_code, text=""):
        self.status_code = status_code
        self.text = text


@pytest.fixture()
def erp(monkeypatch):
    """The partner's ERP: records each delivery and accepts it."""
    calls = []

    def post(url, data=None, headers=None, timeout=None, **options):
        calls.append({"url": url, "data": data, "headers": headers})
        return _Response(200, json.dumps({"status": "received"}))

    monkeypatch.setattr("app.services.connectors.webhook.requests.post", post)
    return calls


def _login(client, email, password="password123"):
    r = client.post("/v1/auth/login", data={"username": email, "password": password})
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


def _platform_admin(client, db_session, email="ops@mediscan.in"):
    from app.models.user import User

    headers = register_and_login(client, email=email, shop="MediScan Ops")
    with db_session() as s:
        s.query(User).filter_by(email=email).update({"is_platform_admin": True})
        s.commit()
    return headers


def _partner(client, db_session, name="SohamERP", admin="it@sohamerp.example.com"):
    """A partner made by MediScan, with one admin who has their own account."""
    ops = _platform_admin(client, db_session)
    partner = client.post("/v1/platform/partners", headers=ops, json={"name": name}).json()
    register_and_login(client, email=admin, shop=f"{name} office")
    granted = client.post(f"/v1/platform/partners/{partner['id']}/admins", headers=ops, json={"email": admin})
    assert granted.status_code == 200, granted.text
    return ops, partner, _login(client, admin)


def _client(client, head, name, email, erp_ref="CL-1", **extra):
    r = client.post("/v1/partner/clients", headers=head, json={
        "name": name, "plan": "growth", "erp_ref": erp_ref, "admin_email": email,
        "admin_password": "password123", **extra})
    assert r.status_code == 201, r.text
    return r.json()


def test_only_partner_admins_reach_the_partner_console(client, db_session):
    someone = register_and_login(client, email="who@shop.example.com", shop="Shop")
    assert client.get("/v1/partner", headers=someone).status_code == 403
    assert client.get("/v1/platform/partners", headers=someone).status_code == 403
    _ops, partner, head = _partner(client, db_session)
    me = client.get("/v1/auth/me", headers=head).json()
    assert (me["partner_id"], me["partner_name"]) == (partner["id"], "SohamERP")
    assert client.get("/v1/partner", headers=head).json()["name"] == "SohamERP"
    assert "growth" in client.get("/v1/partner/plans", headers=head).json()
    assert client.get("/v1/partner/plans", headers=someone).status_code == 403


def test_a_partner_onboards_a_client_connected_to_its_erp(client, db_session, erp):
    _ops, _partner_row, head = _partner(client, db_session)
    set_up = client.put("/v1/partner/receiver", headers=head, json={"url": RECEIVER})
    assert set_up.status_code == 200, set_up.text
    secret = set_up.json()["secret"]
    assert secret and set_up.json()["has_secret"]

    row = _client(client, head, "Krush Pharma", "owner@krush.example.com", erp_ref="SOHAM-0042")
    assert row["plan"] == "growth" and row["admin_email"] == "owner@krush.example.com"
    assert row["workspaces"][0]["erp_ref"] == "SOHAM-0042" and row["workspaces"][0]["connected"]

    # The client works as any customer: its own login, its own connection,
    # filled in with its ERP client ID and signed with the partner's secret.
    owner = _login(client, "owner@krush.example.com")
    hooks = client.get("/v1/connectors/", headers=owner).json()
    assert len(hooks) == 1 and hooks[0]["config"]["url"] == "https://erp.partner.test/mediscan/SOHAM-0042"

    files = {"file": ("bill.png", sample_image("INVOICE"), "image/png")}
    doc_id = client.post("/v1/documents/", files=files, headers=owner).json()["document_id"]
    payload = client.get(f"/v1/documents/{doc_id}", headers=owner).json()["payload"]
    acknowledged = [c["id"] for c in open_checks(payload["meta"]["verification"])]
    assert client.post(f"/v1/documents/{doc_id}/approve", headers=owner,
                       json={"acknowledged": acknowledged}).status_code == 200
    client.post(f"/v1/documents/{doc_id}/push", headers=owner)
    call = erp[-1]
    body = json.loads(call["data"])
    assert call["url"] == "https://erp.partner.test/mediscan/SOHAM-0042"
    assert verify(secret, call["data"], call["headers"][SIGNATURE_HEADER])
    assert body["workspace"]["erp_ref"] == "SOHAM-0042"
    assert body["workspace"]["name"] == "Krush Pharma"
    assert body["org_id"] == row["id"] and body["partner_id"] == _partner_row["id"]


def test_partners_see_only_their_own_clients_and_never_their_bills(client, db_session):
    ops, _p, soham = _partner(client, db_session)
    other = client.post("/v1/platform/partners", headers=ops, json={"name": "Other ERP"}).json()
    register_and_login(client, email="it@other.example.com", shop="Other office")
    client.post(f"/v1/platform/partners/{other['id']}/admins", headers=ops, json={"email": "it@other.example.com"})
    other_head = _login(client, "it@other.example.com")

    mine = _client(client, soham, "Krush Pharma", "owner@krush.example.com")
    _client(client, other_head, "Other Chemist", "owner@chemist.example.com")
    assert [c["name"] for c in client.get("/v1/partner/clients", headers=soham).json()] == ["Krush Pharma"]
    # Another partner's client is not found, for every action.
    assert client.patch(f"/v1/partner/clients/{mine['id']}", headers=other_head,
                        json={"is_active": False}).status_code == 404
    assert client.post(f"/v1/partner/clients/{mine['id']}/connect", headers=other_head).status_code == 404
    # A partner admin's own login opens their own workspace, not the client's.
    assert client.get("/v1/documents/", headers=soham).json() == []
    ws = mine["workspaces"][0]["id"]
    assert client.post("/v1/auth/workspace", headers=soham, json={"workspace_id": ws}).status_code in (401, 403)


def test_a_suspended_client_cannot_sign_in(client, db_session):
    _ops, _p, head = _partner(client, db_session)
    row = _client(client, head, "Krush Pharma", "owner@krush.example.com")
    changed = client.patch(f"/v1/partner/clients/{row['id']}", headers=head, json={"is_active": False})
    assert changed.json()["is_active"] is False
    assert client.post("/v1/auth/login", data={"username": "owner@krush.example.com",
                                               "password": "password123"}).status_code == 403


def test_the_erp_client_id_and_a_new_receiver_reach_connected_workspaces(client, db_session, erp):
    _ops, _p, head = _partner(client, db_session)
    client.put("/v1/partner/receiver", headers=head, json={"url": RECEIVER})
    row = _client(client, head, "Krush Pharma", "owner@krush.example.com", erp_ref="A-1")
    ws = row["workspaces"][0]["id"]
    owner = _login(client, "owner@krush.example.com")

    client.patch(f"/v1/partner/clients/{row['id']}/workspaces/{ws}", headers=head, json={"erp_ref": "A-2"})
    assert client.get("/v1/connectors/", headers=owner).json()[0]["config"]["url"].endswith("/A-2")

    moved = client.put("/v1/partner/receiver", headers=head,
                       json={"url": "https://erp2.partner.test/in/{erp_ref}", "rotate_secret": True}).json()
    assert moved["connections_updated"] == 1 and moved["secret"]
    hook = client.get("/v1/connectors/", headers=owner).json()
    assert len(hook) == 1 and hook[0]["config"]["url"] == "https://erp2.partner.test/in/A-2"


def test_a_receiver_needing_the_erp_client_id_waits_for_it(client, db_session):
    _ops, _p, head = _partner(client, db_session)
    client.put("/v1/partner/receiver", headers=head, json={"url": RECEIVER})
    r = client.post("/v1/partner/clients", headers=head, json={
        "name": "No Ref", "admin_email": "owner@noref.example.com", "admin_password": "password123"})
    assert r.status_code == 400 and "ERP client ID" in r.json()["detail"]
    # Nothing was half-made: the email is still free.
    unconnected = _client(client, head, "No Ref", "owner@noref.example.com", erp_ref=None, connect=False)
    assert unconnected["workspaces"][0]["connected"] is False
    assert client.put("/v1/partner/receiver", headers=head,
                      json={"url": "http://localhost/in"}).status_code == 400


def test_the_platform_admin_moves_a_client_to_a_partner_and_sees_partners(client, db_session):
    ops, partner, head = _partner(client, db_session)
    org = client.post("/v1/platform/orgs", headers=ops, json={
        "name": "Direct Co", "plan": "solo", "admin_email": "head@direct.example.com", "admin_password": "password123"}).json()
    assert org["partner_id"] is None
    moved = client.patch(f"/v1/platform/orgs/{org['id']}", headers=ops, json={"partner_id": partner["id"]}).json()
    assert moved["partner_name"] == "SohamERP"
    assert [c["name"] for c in client.get("/v1/partner/clients", headers=head).json()] == ["Direct Co"]
    listed = client.get("/v1/platform/partners", headers=ops).json()
    assert listed[0]["clients"] == 1 and listed[0]["admins"][0]["email"] == "it@sohamerp.example.com"
    # Switched off, the partner's console closes; its clients keep working.
    client.patch(f"/v1/platform/partners/{partner['id']}", headers=ops, json={"is_active": False})
    assert client.get("/v1/partner/clients", headers=head).status_code == 403
    assert client.get("/v1/org", headers=_login(client, "head@direct.example.com")).status_code == 200


def test_partner_analytics_count_only_its_clients(client, db_session, mock_ocr):
    _ops, _p, head = _partner(client, db_session)
    _client(client, head, "Krush Pharma", "owner@krush.example.com")
    owner = _login(client, "owner@krush.example.com")
    files = {"file": ("bill.png", sample_image("INVOICE"), "image/png")}
    client.post("/v1/documents/", files=files, headers=owner)
    register_and_login(client, email="direct@shop.example.com", shop="Not a client")
    report = client.get("/v1/partner/analytics?days=7", headers=head).json()
    assert report["partner"]["clients"] == 1
    assert [c["name"] for c in report["clients"]] == ["Krush Pharma"]
    assert report["clients"][0]["stats"]["documents"] == 1
