"""The partner's portal: business types, documents, field mapping, the format
rule of a custom field, and the partner's own logins (docs/PARTNER_API.md)."""
from datetime import timedelta

import pytest

from app.models.document import Document
from app.models.user import User
from app.services import field_config, invoice_fields, logins, mailer, partner_fields, partner_setup
from tests.conftest import register_and_login, settle_password


@pytest.fixture()
def soham(client, db_session):
    """MediScan's admin and Soham's admin, as headers."""
    ops = register_and_login(client, email="ops@mediscan.example", shop="MediScan")
    with db_session() as s:
        s.query(User).filter_by(email="ops@mediscan.example").update({"is_platform_admin": True})
        s.commit()
    made = client.post("/v1/platform/partners", headers=ops, json={
        "name": "Soham ERP Solutions", "code": "soham", "admin_email": "it@soham.example",
        "admin_password": "temporary-1"})
    assert made.status_code == 201, made.text
    assert (made.json()["code"], made.json()["number"]) == ("SOHAM", 1)
    return ops, settle_password(client, "it@soham.example", "temporary-1")


def _type(client, head, code="MFR", name="Manufacturer"):
    r = client.post("/v1/partner/business-types", headers=head, json={"code": code, "name": name})
    assert r.status_code == 201, r.text
    return r.json()


def _document(client, head, type_id, code="PURCH_INV", name="PurchaseInvoice", **extra):
    r = client.post("/v1/partner/documents", headers=head,
                    json={"business_type_id": type_id, "code": code, "name": name, **extra})
    assert r.status_code == 201, r.text
    return r.json()


def _map(client, head, document_id, *fields):
    r = client.put(f"/v1/partner/documents/{document_id}/fields", headers=head, json={
        "fields": [{"code": f.rstrip("*"), "mandatory": f.endswith("*")} for f in fields]})
    assert r.status_code == 200, r.text
    return [f for f in r.json()["fields"] if f["mapped"]]


def test_business_types_are_the_partners_and_kept_while_in_use(client, db_session, soham):
    ops, head = soham
    mfr = _type(client, head)
    assert (mfr["code"], mfr["documents"], mfr["software"], mfr["is_active"]) == ("MFR", 0, 0, True)
    again = client.post("/v1/partner/business-types", headers=head, json={"code": "MFR", "name": "Makers"})
    same_name = client.post("/v1/partner/business-types", headers=head, json={"code": "MF2", "name": "manufacturer"})
    assert (again.status_code, same_name.status_code) == (409, 409)
    assert client.patch(f"/v1/partner/business-types/{mfr['id']}", headers=head, json={"code": "X"}).status_code == 422

    software = client.post("/v1/partner/software", headers=head, json={
        "code": "SOHAM_PHARMA_ERP", "name": "Soham Pharma ERP", "business_type_id": mfr["id"]}).json()
    assert (software["business_type_id"], software["number"]) == (mfr["id"], 1)
    assert client.delete(f"/v1/partner/business-types/{mfr['id']}", headers=head).status_code == 409
    off = client.patch(f"/v1/partner/business-types/{mfr['id']}", headers=head, json={"is_active": False})
    assert off.json()["is_active"] is False
    spare = _type(client, head, "FF", "Field Force")
    assert client.delete(f"/v1/partner/business-types/{spare['id']}", headers=head).status_code == 200

    client.post("/v1/platform/partners", headers=ops, json={
        "name": "Other ERP", "admin_email": "it@other.example", "admin_password": "temporary-1"})
    other = settle_password(client, "it@other.example", "temporary-1")
    assert client.get("/v1/partner/business-types", headers=other).json() == []
    assert client.patch(f"/v1/partner/business-types/{mfr['id']}", headers=other,
                        json={"name": "Mine"}).status_code == 404
    assert client.post("/v1/partner/software", headers=other, json={
        "code": "S", "name": "S", "business_type_id": mfr["id"]}).status_code == 404


def test_the_same_document_code_in_two_business_types_is_two_documents(client, soham):
    _ops, head = soham
    mfr, dist = _type(client, head), _type(client, head, "DIST", "Distributor")
    one = _document(client, head, mfr["id"], "sales_inv", "SalesInvoice", issued_by_client=True)
    two = _document(client, head, dist["id"], "SALES_INV", "SalesInvoice", confidence_threshold=80, max_rechecks=2)
    assert (one["code"], one["confidence_threshold"], one["max_rechecks"], one["issued_by_client"]) == \
        ("SALES_INV", 85.0, 3, True)
    assert (two["confidence_threshold"], two["max_rechecks"], two["issued_by_client"]) == (80.0, 2, False)
    assert client.post("/v1/partner/documents", headers=head, json={
        "business_type_id": mfr["id"], "code": "SALES_INV", "name": "Again"}).status_code == 409
    assert client.patch(f"/v1/partner/documents/{one['id']}", headers=head,
                        json={"confidence_threshold": 120}).status_code == 422
    listed = client.get("/v1/partner/documents", headers=head, params={"business_type_id": dist["id"]}).json()
    assert [d["id"] for d in listed] == [two["id"]]


def test_mapping_keeps_order_counts_mandatory_and_copies(client, soham):
    _ops, head = soham
    mfr = _type(client, head)
    purchase = _document(client, head, mfr["id"])
    sales = _document(client, head, mfr["id"], "SALES_INV", "SalesInvoice")
    mapped = _map(client, head, purchase["id"], "supplier_gstin*", "supplier*", "expiry*", "description*",
                  "gst_amount", "mrp")
    assert {f["code"]: (f["number"], f["api_name"], f["sequence"], f["mandatory"]) for f in mapped} == {
        "supplier_gstin": (2, "GSTNNO", 1, True), "supplier": (1, "CompanyName", 2, True),
        "expiry": (9, "ExpDate", 1, True), "description": (7, "ItemName", 2, True),
        "gst_amount": (14, "GstAmount", 3, False), "mrp": (17, "MRP", 4, False)}
    row = next(d for d in client.get("/v1/partner/documents", headers=head).json() if d["id"] == purchase["id"])
    assert (row["fields"], row["mandatory_fields"]) == (6, 4)

    copied = client.post(f"/v1/partner/documents/{sales['id']}/fields/copy", headers=head,
                         json={"from_document_id": purchase["id"]}).json()
    assert copied["document"]["fields"] == 6
    assert [f["code"] for f in _map(client, head, purchase["id"], "supplier")] == ["supplier"]
    r = client.put(f"/v1/partner/documents/{sales['id']}/fields", headers=head,
                   json={"fields": [{"code": "nonsense"}]})
    assert r.status_code == 422
    # The refused change left the copied mapping alone.
    kept = client.get(f"/v1/partner/documents/{sales['id']}/fields", headers=head).json()
    assert kept["document"]["fields"] == 6


def test_a_new_field_can_go_straight_onto_documents(client, db_session, soham):
    _ops, head = soham
    purchase = _document(client, head, _type(client, head)["id"])
    _map(client, head, purchase["id"], "supplier*")
    made = client.post("/v1/partner/fields", headers=head, json={
        "code": "food_licence", "name": "Food licence", "field_type": "header", "data_type": "string",
        "api_name": "FoodLicenceNo", "validation_rule": r"^\d{14}$",
        "description": "Printed under the supplier's address, label “FSSAI No.”", "map_to": [purchase["id"]]})
    assert made.status_code == 201, made.text
    assert (made.json()["number"], made.json()["api_name"]) == (1001, "FoodLicenceNo")
    with db_session() as s:
        config = partner_setup.config_of(s, purchase["id"])
    assert [c for c, v in config.items() if v["enabled"]] == ["supplier", "food_licence"]
    assert config["food_licence"]["aliases"] == ["FSSAI No."]
    assert config["supplier"]["requirement"] == "mandatory"
    # A document that is not there leaves no half-made field behind.
    r = client.post("/v1/partner/fields", headers=head, json={"code": "abc_no", "name": "ABC", "map_to": [999]})
    assert r.status_code == 404
    assert "abc_no" not in {f["code"] for f in client.get("/v1/partner/fields", headers=head).json()}


def test_a_scan_for_a_document_follows_its_mapping_not_the_softwares(client, db_session, soham):
    _ops, head = soham
    purchase = _document(client, head, _type(client, head)["id"])
    _map(client, head, purchase["id"], "supplier*", "description*", "gst_amount*")
    with db_session() as s:
        config = field_config.for_document(s, Document(partner_document_id=purchase["id"], software_id="whatever"))
    fields = {"supplier": {"name": {"value": "XYZ", "confidence": 0.9}, "gstin": {"value": "G", "confidence": 0.9}},
              "line_items": [{"description": {"value": "A", "confidence": 1}, "cgst_amount": {"value": "6.00", "confidence": 0.9},
                              "sgst_amount": {"value": "6", "confidence": 0.8}},
                             {"description": {"value": "B", "confidence": 1}}]}
    assert field_config.missing_mandatory(fields, config) == [{"code": "gst_amount", "name": "GST amount", "lines": [2]}]
    assert "gstin" not in field_config.filter_fields(fields, config)["supplier"]
    assert invoice_fields.gst_amount_of(fields["line_items"][0]) == {"value": "12.00", "confidence": 0.8}


def test_field_numbers_never_clash():
    numbers = partner_fields.NUMBERS
    assert len(set(numbers.values())) == len(numbers)
    assert max(numbers.values()) < partner_fields.FIRST_CUSTOM_NUMBER
    # Part of the published API: changing one breaks every partner program.
    assert (numbers["invoice_no"], numbers["hsn"], numbers["rate"]) == (123, 306, 316)
    # The last of each list: a field added anywhere but at the end shifts them.
    assert (numbers["amount_payable"], numbers["wp_amount"]) == (143, 339)


@pytest.mark.parametrize("rule", ["(a+)+$", "(a|aa)+$", "(?=a)b", r"(a)\1", "a*a*a*a*b", "[", "(x{1,5}){1,5}"])
def test_a_format_rule_that_could_run_for_ever_is_refused(rule):
    with pytest.raises(ValueError):
        partner_fields.check_rule(rule)


@pytest.mark.parametrize("rule, good, bad", [
    (r"^[A-Z]{2}-[A-Z]{3}-\d{4,8}$", "GJ-AHD-123456", "GJ-AHD-12"),
    (r"^(0[1-9]|1[0-2])/\d{2}$", "08/28", "13/28"),
    ("0|5|12|18|28", "5", "15"),
    (r"^\d{2}[A-Z]{5}\d{4}[A-Z][1-9A-Z]Z[0-9A-Z]$", "24ABCDE1234F1Z5", "24ABCDE1234F1X5"),
])
def test_format_rules_match_the_whole_value(rule, good, bad):
    assert partner_fields.check_rule(rule) == rule
    assert partner_fields.follows_rule(rule, good)
    assert not partner_fields.follows_rule(rule, bad)


# --- the partner's logins ----------------------------------------------------------------------

def _user(client, head, email="demo@soham.example", role="user", mobile="+91 98000 00001"):
    return client.post("/v1/partner/users", headers=head, json={
        "name": "Demo User", "email": email, "mobile": mobile, "role": role, "password": "temporary-2"})


def test_a_portal_user_changes_the_password_then_only_looks(client, db_session, soham):
    ops, head = soham
    _type(client, head)
    made = _user(client, head)
    assert made.status_code == 201, made.text
    assert (made.json()["role"], made.json()["must_change_password"]) == ("user", True)
    assert _user(client, head).status_code == 409
    assert _user(client, head, email="b@soham.example").status_code == 409   # the mobile is taken

    # Signing in by mobile works; nothing opens until the password is changed.
    r = client.post("/v1/auth/login", data={"username": "09800000001", "password": "temporary-2"})
    first = {"Authorization": f"Bearer {r.json()['access_token']}"}
    me = client.get("/v1/auth/me", headers=first).json()
    assert (me["must_change_password"], me["partner_role"], me["partner_only"]) == (True, "user", True)
    assert client.get("/v1/partner/business-types", headers=first).status_code == 403
    assert client.post("/v1/auth/change-password", headers=first, json={
        "current_password": "temporary-2", "new_password": "temporary-2"}).status_code == 400
    person = settle_password(client, "demo@soham.example", "temporary-2")
    assert len(client.get("/v1/partner/business-types", headers=person).json()) == 1
    for method, path in (("post", "/v1/partner/business-types"), ("get", "/v1/partner/users"),
                         ("get", "/v1/partner/clients"), ("get", "/v1/partner/fields")):
        assert getattr(client, method)(path, headers=person, **({"json": {}} if method == "post" else {})
                                       ).status_code == 403, path
    from tests.conftest import sample_image

    assert client.post("/v1/documents/", headers=person,
                       files={"file": ("a.png", sample_image(), "image/png")}).status_code == 403
    # The logins' own organisation is nobody's customer.
    names = [o["name"] for o in client.get("/v1/platform/orgs", headers=ops).json()]
    assert "Soham ERP Solutions portal" not in names


def test_five_wrong_passwords_lock_a_partner_login_for_a_while(client, db_session, soham):
    _ops, head = soham
    _user(client, head)
    wrong = {"username": "demo@soham.example", "password": "not-it-at-all"}
    assert [client.post("/v1/auth/login", data=wrong).status_code for _ in range(6)] == [401] * 5 + [403]
    right = {**wrong, "password": "temporary-2"}
    assert client.post("/v1/auth/login", data=right).status_code == 403
    with db_session() as s:
        user = s.query(User).filter_by(email="demo@soham.example").one()
        user.locked_until = logins.now() - timedelta(seconds=1)
        s.commit()
    assert client.post("/v1/auth/login", data=right).status_code == 200
    # A shop's login is never paused by a stranger's guesses.
    register_and_login(client, email="shop@shop.example")
    for _ in range(7):
        client.post("/v1/auth/login", data={"username": "shop@shop.example", "password": "nope-nope"})
    assert client.post("/v1/auth/login", data={"username": "shop@shop.example",
                                               "password": "password123"}).status_code == 200


def test_the_last_admin_stays_and_a_deactivated_login_stops(client, soham):
    _ops, head = soham
    admin = next(u for u in client.get("/v1/partner/users", headers=head).json())
    assert client.patch(f"/v1/partner/users/{admin['id']}", headers=head, json={"role": "user"}).status_code == 409
    person = _user(client, head, role="admin").json()
    theirs = settle_password(client, "demo@soham.example", "temporary-2")
    assert client.get("/v1/partner/users", headers=theirs).status_code == 200
    off = client.patch(f"/v1/partner/users/{person['id']}", headers=head, json={"is_active": False})
    assert off.json()["is_active"] is False
    assert client.get("/v1/partner/users", headers=theirs).status_code == 401


def test_a_forgotten_password_is_reset_with_an_emailed_code(client, db_session, soham, monkeypatch):
    _ops, head = soham
    _user(client, head)
    ask = {"login": "demo@soham.example"}
    assert client.post("/v1/auth/forgot-password", json=ask).status_code == 503   # no mail server
    sent = []
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, text: sent.append((list(to), text)) or True)
    known = client.post("/v1/auth/forgot-password", json=ask)
    unknown = client.post("/v1/auth/forgot-password", json={"login": "nobody@soham.example"})
    assert (known.status_code, known.json()) == (unknown.status_code, unknown.json())
    assert [to for to, _ in sent] == [["demo@soham.example"]]
    code = next(w.rstrip(".") for w in sent[0][1].split() if w.rstrip(".").isdigit())
    body = {**ask, "new_password": "brand-new-pass"}
    wrong = "000000" if code != "000000" else "111111"
    assert client.post("/v1/auth/reset-password", json={**body, "code": wrong}).status_code == 400
    assert client.post("/v1/auth/reset-password", json={**body, "code": code}).status_code == 200
    assert client.post("/v1/auth/reset-password", json={**body, "code": code}).status_code == 400
    assert client.post("/v1/auth/login", data={"username": ask["login"],
                                               "password": "brand-new-pass"}).status_code == 200
    # After five wrong tries even the right code is dead, and codes are few.
    client.post("/v1/auth/forgot-password", json=ask)
    code = next(w.rstrip(".") for w in sent[-1][1].split() if w.rstrip(".").isdigit())
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(5):
        client.post("/v1/auth/reset-password", json={**body, "code": wrong})
    assert client.post("/v1/auth/reset-password", json={**body, "code": code}).status_code == 400
    for _ in range(3):
        client.post("/v1/auth/forgot-password", json=ask)
    assert len(sent) == 3


def test_a_reset_by_the_admin_is_temporary_again(client, soham):
    _ops, head = soham
    person = _user(client, head).json()
    settle_password(client, "demo@soham.example", "temporary-2")
    r = client.post(f"/v1/partner/users/{person['id']}/password", headers=head, json={"password": "temporary-3"})
    assert r.json()["must_change_password"] is True
    settle_password(client, "demo@soham.example", "temporary-3")
