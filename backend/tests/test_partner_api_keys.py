"""The partner API's keys and tokens (docs/PARTNER_API.md)."""
from datetime import timedelta

import jwt
import pytest

from app.config import settings
from app.core.partner_auth import Limiter
from app.models.partner_api import ApiAuthLog, PartnerApiClient
from app.services import api_clients, sealed
from app.services.logins import now
from tests.partner_kit import API, SERVER, Partner, error_of, server_at


@pytest.fixture()
def soham(client, db_session):
    return Partner(client, db_session).ready()


def _change(db_session, client_id, **values):
    with db_session() as s:
        s.query(PartnerApiClient).filter_by(client_id=client_id).update(values)
        s.commit()


def _elsewhere(ip):
    return server_at("127.0.0.1", ip)


def test_a_key_gets_a_token_and_learns_what_it_can_scan(soham):
    r = soham.ask_token(soham.live).json()
    assert soham.live["client_id"] == "ms_soham_mfr_live"
    assert (r["tokenType"], r["expiresIn"], r["partnerId"], r["software"]["code"], r["businessType"]["code"]) == \
        ("Bearer", 3600, 1, "SOHAM_PHARMA_ERP", "MFR")
    claims = jwt.decode(r["accessToken"], settings.jwt_secret, algorithms=["HS256"])
    assert (claims["env"], claims["tokenVersion"], claims["exp"] - claims["iat"]) == ("LIVE", 1, 3600)
    assert "scan.upload" in claims["scope"]

    assert soham.http.get(f"{API}/business-types", headers=soham.auth).json() == {
        "businessTypes": [{"id": soham.mfr["id"], "code": "MFR", "name": "Manufacturer"}]}
    listed = soham.http.get(f"{API}/documents", params={"businessTypeCode": "MFR"}, headers=soham.auth).json()
    assert [(d["documentCode"], d["mappedFields"], d["configured"]) for d in listed["documents"]] == \
        [("PURCH_INV", 11, True)]
    fields = soham.http.get(f"{API}/documents/PURCH_INV/fields", headers=soham.auth).json()["fields"]
    assert [f["fieldId"] for f in fields] == [1, 2, 3, 4, 7, 8, 9, 10, 12, 13, 14]
    expiry = next(f for f in fields if f["fieldName"] == "ExpDate")
    assert (expiry["fieldCode"], expiry["fieldType"], expiry["dataType"], expiry["format"], expiry["mandatory"]) == \
        ("EXP_DATE", "Details", "Date", "MM/YY", False)
    assert fields[1]["dataType"] == "GSTIN"


def test_what_a_key_may_not_do(soham):
    get = lambda path, **kw: soham.http.get(API + path, headers=kw.pop("headers", soham.auth), **kw)  # noqa: E731
    wrong_type = get("/documents", params={"businessTypeCode": "DIST"})
    assert (wrong_type.status_code, error_of(wrong_type)) == (403, "BUSINESS_TYPE_NOT_ALLOWED")
    unknown = get("/documents/NOPE/fields")
    assert (unknown.status_code, error_of(unknown)) == (404, "DOCUMENT_NOT_FOUND")
    assert error_of(get("/documents", headers={})) == "INVALID_TOKEN"
    assert error_of(get("/documents", headers={"Authorization": "Bearer junk"})) == "INVALID_TOKEN"
    assert error_of(get("/no/such/thing")) == "INVALID_REQUEST"
    bad = soham.http.post(f"{API}/auth/token", json={"clientId": "x"})
    assert (bad.status_code, error_of(bad)) == (400, "INVALID_REQUEST")


def test_a_persons_token_and_a_keys_token_open_different_doors(client, soham):
    assert error_of(soham.http.get(f"{API}/documents", headers=soham.head)) == "INVALID_TOKEN"
    for path in ("/v1/auth/me", "/v1/documents/", "/v1/partner", "/api/v1/invoices/history"):
        assert client.get(path, headers=soham.auth).status_code == 401, path


def test_only_from_its_own_addresses(db_session, soham):
    other = _elsewhere("198.51.100.25")
    assert error_of(soham.ask_token(soham.live, http=other)) == "IP_NOT_ALLOWED"
    assert error_of(other.get(f"{API}/documents", headers=soham.auth)) == "IP_NOT_ALLOWED"
    # Someone reaching the server directly cannot claim to be another address.
    direct = server_at("198.51.100.25", SERVER)
    assert error_of(soham.ask_token(soham.live, http=direct)) == "IP_NOT_ALLOWED"
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={
        "ips": [{"address": SERVER}, {"address": "198.51.100.0/24", "description": "Second office"}]})
    assert soham.ask_token(soham.live, http=other).status_code == 200
    with db_session() as s:
        events = [e for (e,) in s.query(ApiAuthLog.event).order_by(ApiAuthLog.id)]
    assert events.count("IP_BLOCKED") == 3 and "IP_CHANGED" in events


def test_live_needs_addresses_and_uat_does_not(soham):
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 422, json={"ips": []})
    for address in ("0.0.0.0/0", "10.0.0.0/8", "soham.in", "::/0"):
        soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 422, json={"ips": [{"address": address}]})
    uat = soham.key(soham.erp["id"], "UAT")
    assert soham.ask_token(uat, http=_elsewhere("198.51.100.99")).status_code == 200
    assert uat["client_id"] == "ms_soham_mfr_uat"


def test_five_wrong_secrets_lock_the_key_but_strangers_cannot(db_session, soham):
    stranger = _elsewhere("198.51.100.25")
    for _ in range(6):
        assert error_of(soham.ask_token(soham.live, "guess", http=stranger)) == "IP_NOT_ALLOWED"
    codes = [error_of(soham.ask_token(soham.live, "guess")) for _ in range(5)]
    assert codes == ["INVALID_CREDENTIALS"] * 5
    locked = soham.ask_token(soham.live)
    assert (locked.status_code, error_of(locked)) == (401, "CLIENT_LOCKED")
    # The token it already has still works.
    assert soham.http.get(f"{API}/documents", headers=soham.auth).status_code == 200
    _change(db_session, soham.live["client_id"], locked_until=now() - timedelta(seconds=1))
    assert soham.ask_token(soham.live).status_code == 200


def test_regenerate_gives_a_week_to_change_over(db_session, soham):
    new = soham.portal("POST", f"/api-clients/{soham.live['id']}/regenerate", 200).json()
    assert new["old_secret_until"]
    assert error_of(soham.http.get(f"{API}/documents", headers=soham.auth)) == "INVALID_TOKEN"
    assert soham.ask_token(soham.live).status_code == 200            # the old secret
    assert soham.ask_token(soham.live, new["client_secret"]).status_code == 200
    _change(db_session, soham.live["client_id"], previous_secret_until=now() - timedelta(seconds=1))
    assert error_of(soham.ask_token(soham.live)) == "INVALID_CREDENTIALS"
    # A leaked secret stops at once.
    leaked = soham.portal("POST", f"/api-clients/{soham.live['id']}/regenerate", 200, json={"keep_old": False}).json()
    assert error_of(soham.ask_token(soham.live, new["client_secret"])) == "INVALID_CREDENTIALS"
    assert soham.ask_token(soham.live, leaked["client_secret"]).status_code == 200


def test_disabling_stops_the_key_and_its_tokens_now(client, db_session, soham):
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={"is_active": False})
    assert error_of(soham.http.get(f"{API}/documents", headers=soham.auth)) == "CLIENT_DISABLED"
    assert error_of(soham.ask_token(soham.live)) == "CLIENT_DISABLED"
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={"is_active": True})
    assert error_of(soham.http.get(f"{API}/documents", headers=soham.auth)) == "INVALID_TOKEN"
    head = soham.token(soham.live)
    # Suspending the partner, its software or its business type stops it too.
    client.patch(f"/v1/platform/partners/{soham.id}", headers=soham.ops, json={"is_active": False})
    assert error_of(soham.http.get(f"{API}/documents", headers=head)) == "CLIENT_DISABLED"
    client.patch(f"/v1/platform/partners/{soham.id}", headers=soham.ops, json={"is_active": True})
    soham.portal("PATCH", f"/business-types/{soham.mfr['id']}", 200, json={"is_active": False})
    assert error_of(soham.http.get(f"{API}/documents", headers=head)) == "CLIENT_DISABLED"
    soham.portal("PATCH", f"/business-types/{soham.mfr['id']}", 200, json={"is_active": True})
    _change(db_session, soham.live["client_id"], expires_on=api_clients.today() - timedelta(days=1))
    assert error_of(soham.http.get(f"{API}/documents", headers=head)) == "CLIENT_DISABLED"


def test_one_key_per_software_and_environment(soham):
    again = {"software_id": soham.erp["id"], "environment": "LIVE", "ips": [{"address": SERVER}]}
    soham.portal("POST", "/api-clients", 409, json=again)
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 200, json={"is_active": False})
    second = soham.portal("POST", "/api-clients", 201, json=again).json()
    assert second["client_id"] == "ms_soham_mfr_live_2"
    soham.portal("PATCH", f"/api-clients/{soham.live['id']}", 409, json={"is_active": True})
    plain = soham.portal("POST", "/software", 201, json={"code": "NEW", "name": "New"}).json()
    soham.portal("POST", "/api-clients", 422, json={**again, "software_id": plain["id"]})   # no business type


def test_secrets_are_never_stored_or_shown_again(db_session, soham):
    with db_session() as s:
        row = s.query(PartnerApiClient).one()
        assert soham.live["client_secret"] not in (row.secret_hash, row.webhook_secret_enc)
        assert sealed.unseal(row.webhook_secret_enc) == soham.live["webhook_secret"]
    listed = soham.portal("GET", "/api-clients", 200).json()[0]
    assert not {"client_secret", "webhook_secret", "secret_hash"} & set(listed)
    log = soham.portal("GET", f"/api-clients/{soham.live['id']}/log", 200).json()
    assert [e["event"] for e in log] == ["TOKEN_ISSUED", "CREATED"]


def test_webhook_addresses_are_checked(soham):
    path = f"/api-clients/{soham.live['id']}"
    for url in ("http://203.0.113.9/hook", "https://127.0.0.1/hook", "https://10.1.2.3/hook", "ftp://x.example"):
        soham.portal("PATCH", path, 422, json={"webhook_url": url})
    soham.portal("PATCH", path, 422, json={"delivery_mode": "WEBHOOK"})
    r = soham.portal("PATCH", path, 200, json={"webhook_url": "https://8.8.8.8/hook", "delivery_mode": "WEBHOOK"})
    assert r.json()["webhook_url"] == "https://8.8.8.8/hook"


def test_another_partner_sees_none_of_it(client, db_session, soham):
    other = Partner(client, db_session, "Other ERP", "OTHER", "it@other.example", ops=soham.ops)
    assert other.portal("GET", "/api-clients", 200).json() == []
    other.portal("PATCH", f"/api-clients/{soham.live['id']}", 404, json={"is_active": False})
    other.portal("POST", f"/api-clients/{soham.live['id']}/regenerate", 404)
    other.portal("POST", "/api-clients", 404, json={"software_id": soham.erp["id"]})


def test_too_many_calls_are_told_when_to_come_back(soham, monkeypatch):
    monkeypatch.setattr(settings, "partner_rate_limit_per_minute", 3)
    codes = [soham.http.get(f"{API}/documents", headers=soham.auth) for _ in range(4)]
    assert [r.status_code for r in codes] == [200, 200, 200, 429]
    assert error_of(codes[-1]) == "RATE_LIMITED" and 1 <= int(codes[-1].headers["Retry-After"]) <= 60


def test_the_limiter_opens_again_when_its_window_ends(monkeypatch):
    clock = [100.0]
    monkeypatch.setattr("app.core.partner_auth.time.monotonic", lambda: clock[0])
    limiter = Limiter()
    assert limiter.wait(("k",), 1, 5) is None
    assert limiter.wait(("k",), 1, 5) == 5
    clock[0] += 5
    assert limiter.wait(("k",), 1, 5) is None


def test_a_file_too_large_gets_the_apis_error(soham):
    r = soham.http.post(f"{API}/scan/upload", headers={**soham.auth, "Content-Length": str(10**9)}, content=b"x")
    assert (r.status_code, error_of(r)) == (400, "FILE_TOO_LARGE")
