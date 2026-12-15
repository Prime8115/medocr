"""Partner → software products; client → software, companies, locations and
customers - for a partner's client and a direct customer alike."""
from app.models.organization import Organization
from app.models.user import User
from tests.conftest import register_and_login

GSTIN = "27AAACI9822K1Z9"


def _platform_admin(client, db_session, email="admin@mediscan.example"):
    headers = register_and_login(client, email=email, shop="MediScan")
    s = db_session()
    s.query(User).filter(User.email == email).one().is_platform_admin = True
    s.commit()
    s.close()
    return headers


def _partner(client, db_session):
    """Soham registered by MediScan with a new admin login; returns its headers."""
    admin = _platform_admin(client, db_session)
    r = client.post("/v1/platform/partners", headers=admin, json={
        "name": "Soham ERP Solutions", "contact_person": "Pratik Patel", "email": "partner@example.com",
        "mobile": "9876543210", "admin_email": "pratik@soham.example", "admin_password": "password123"})
    assert r.status_code == 201, r.text
    body = r.json()
    assert (body["contact_person"], body["email"], body["mobile"]) == ("Pratik Patel", "partner@example.com",
                                                                     "9876543210")
    assert [a["email"] for a in body["admins"]] == ["pratik@soham.example"]
    token = client.post("/v1/auth/login", data={"username": "pratik@soham.example",
                                                "password": "password123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}, admin, body["id"]


def _client(client, partner, name="ABC Pharma", email="admin@abc.example"):
    r = client.post("/v1/partner/clients", headers=partner, json={
        "name": name, "plan": "growth", "admin_email": email, "admin_password": "password123", "connect": False})
    assert r.status_code == 201, r.text
    return r.json()


def test_partner_registration_keeps_contacts_and_can_change_them(client, db_session):
    _partner_headers, admin, partner_id = _partner(client, db_session)
    r = client.patch(f"/v1/platform/partners/{partner_id}", headers=admin, json={"mobile": "+91 98765 43210"})
    assert r.json()["mobile"] == "+91 98765 43210"
    bad = client.patch(f"/v1/platform/partners/{partner_id}", headers=admin, json={"mobile": "call me"})
    assert bad.status_code == 422


def test_registering_with_an_unknown_admin_needs_a_password(client, db_session):
    admin = _platform_admin(client, db_session)
    r = client.post("/v1/platform/partners", headers=admin,
                    json={"name": "X", "admin_email": "nobody@x.example"})
    assert r.status_code == 422


def test_software_products_are_the_partners_and_codes_are_unique(client, db_session):
    partner, _admin, _ = _partner(client, db_session)
    for code, name in (("PDISPLUS", "PDIS Plus"), ("drug plus", "Drugplus"), ("MRBUDDY", "MRBuddy")):
        assert client.post("/v1/partner/software", headers=partner, json={"code": code, "name": name}).status_code == 201
    listed = client.get("/v1/partner/software", headers=partner).json()
    assert [p["code"] for p in listed] == ["DRUG_PLUS", "MRBUDDY", "PDISPLUS"]
    again = client.post("/v1/partner/software", headers=partner, json={"code": "PDISPLUS", "name": "Again"})
    assert again.status_code == 409

    product = listed[0]
    renamed = client.patch(f"/v1/partner/software/{product['id']}", headers=partner,
                           json={"name": "DrugPlus", "is_active": False}).json()
    assert (renamed["name"], renamed["is_active"]) == ("DrugPlus", False)
    assert client.patch(f"/v1/partner/software/{product['id']}", headers=partner,
                        json={"code": "OTHER"}).status_code == 422


def test_a_client_uses_several_products_and_sees_them(client, db_session):
    partner, _admin, _ = _partner(client, db_session)
    ids = {p["code"]: p["id"] for p in (
        client.post("/v1/partner/software", headers=partner, json={"code": c, "name": c}).json()
        for c in ("PDISPLUS", "MRBUDDY", "DRUGPLUS"))}
    abc = _client(client, partner)
    row = client.put(f"/v1/partner/clients/{abc['id']}/software", headers=partner,
                     json={"software_ids": [ids["PDISPLUS"], ids["MRBUDDY"]]}).json()
    assert set(row["software_ids"]) == {ids["PDISPLUS"], ids["MRBUDDY"]}
    # Exactly the list given: MRBuddy dropped, Drugplus added.
    row = client.put(f"/v1/partner/clients/{abc['id']}/software", headers=partner,
                     json={"software_ids": [ids["PDISPLUS"], ids["DRUGPLUS"]]}).json()
    assert set(row["software_ids"]) == {ids["PDISPLUS"], ids["DRUGPLUS"]}

    client_admin = {"Authorization": "Bearer " + client.post(
        "/v1/auth/login", data={"username": "admin@abc.example", "password": "password123"}).json()["access_token"]}
    assert sorted(p["code"] for p in client.get("/v1/org", headers=client_admin).json()["software"]) == [
        "DRUGPLUS", "PDISPLUS"]


def test_another_partners_product_cannot_be_assigned(client, db_session):
    partner, admin, _ = _partner(client, db_session)
    abc = _client(client, partner)
    other = client.post("/v1/platform/partners", headers=admin, json={
        "name": "Other ERP", "admin_email": "o@other.example", "admin_password": "password123"})
    other_headers = {"Authorization": "Bearer " + client.post(
        "/v1/auth/login", data={"username": "o@other.example", "password": "password123"}).json()["access_token"]}
    foreign = client.post("/v1/partner/software", headers=other_headers, json={"code": "X", "name": "X"}).json()
    assert other.status_code == 201
    r = client.put(f"/v1/partner/clients/{abc['id']}/software", headers=partner, json={"software_ids": [foreign["id"]]})
    assert r.status_code == 422


def test_partner_adds_companies_and_locations_for_a_client(client, db_session):
    partner, _admin, _ = _partner(client, db_session)
    abc = _client(client, partner)
    assert [c["name"] for c in abc["companies"]] == ["ABC Pharma"]      # every client starts with one
    row = client.post(f"/v1/partner/clients/{abc['id']}/companies", headers=partner,
                      json={"name": "ABC Healthcare Ltd.", "gstin": GSTIN}).json()
    healthcare = next(c for c in row["companies"] if c["name"] == "ABC Healthcare Ltd.")
    assert healthcare["gstin"] == GSTIN
    row = client.post(f"/v1/partner/clients/{abc['id']}/workspaces", headers=partner,
                      json={"name": "Mumbai", "company_id": healthcare["id"], "erp_ref": "ABC-MUM"}).json()
    mumbai = next(w for w in row["workspaces"] if w["name"] == "Mumbai")
    assert mumbai["company_id"] == healthcare["id"] and mumbai["erp_ref"] == "ABC-MUM"

    bad = client.post(f"/v1/partner/clients/{abc['id']}/companies", headers=partner,
                      json={"name": "Bad", "gstin": "27AAACI9822K1Z0"})
    assert bad.status_code == 422


def test_a_direct_customer_has_the_same_structure(client):
    headers = register_and_login(client, shop="Direct Chemist")
    companies = client.get("/v1/org/companies", headers=headers).json()
    assert [c["name"] for c in companies] == ["Direct Chemist"]
    assert [loc["name"] for loc in companies[0]["locations"]] == ["Direct Chemist"]


def test_client_admin_manages_companies_locations_and_customers(client, db_session):
    headers = register_and_login(client, shop="ABC Pharma")
    s = db_session()
    s.get(Organization, client.get("/v1/org", headers=headers).json()["id"]).plan = "growth"
    s.commit()
    s.close()
    first = client.get("/v1/org/companies", headers=headers).json()[0]
    second = client.post("/v1/org/companies", headers=headers,
                         json={"name": "ABC Healthcare Ltd.", "gstin": GSTIN, "pan": "AAACI9822K"})
    assert second.status_code == 201, second.text
    second = second.json()

    pune = client.post("/v1/org/workspaces", headers=headers, json={"name": "Pune", "company_id": second["id"]}).json()
    assert pune["company_id"] == second["id"]
    moved = client.put(f"/v1/org/workspaces/{pune['id']}/company", headers=headers,
                       json={"company_id": first["id"]}).json()
    assert moved["company_id"] == first["id"]

    customer = client.post(f"/v1/org/workspaces/{pune['id']}/customers", headers=headers, json={
        "name": "Shree Medical", "code": "C001", "gstin": GSTIN, "mobile": "9876543210",
        "email": "Shree@Example.com"})
    assert customer.status_code == 201, customer.text
    customer = customer.json()
    assert customer["email"] == "shree@example.com" and customer["location_id"] == pune["id"]
    listed = client.get(f"/v1/org/workspaces/{pune['id']}/customers", headers=headers).json()
    assert [c["name"] for c in listed] == ["Shree Medical"]
    view = client.get("/v1/org/companies", headers=headers).json()
    assert next(loc for c in view for loc in c["locations"] if loc["id"] == pune["id"])["customers"] == 1

    client.patch(f"/v1/org/customers/{customer['id']}", headers=headers, json={"is_active": False})
    assert client.get(f"/v1/org/workspaces/{pune['id']}/customers", headers=headers).json() == []
    assert len(client.get(f"/v1/org/workspaces/{pune['id']}/customers?include_inactive=true",
                          headers=headers).json()) == 1

    assert client.post(f"/v1/org/workspaces/{pune['id']}/customers", headers=headers,
                       json={"code": "C2"}).status_code == 422
    assert client.post(f"/v1/org/workspaces/{pune['id']}/customers", headers=headers,
                       json={"name": "X", "email": "not-an-email"}).status_code == 422


def test_one_organisation_cannot_touch_anothers_structure(client):
    a = register_and_login(client, email="a@x.example", shop="A")
    b = register_and_login(client, email="b@x.example", shop="B")
    a_company = client.get("/v1/org/companies", headers=a).json()[0]
    a_location = a_company["locations"][0]["id"]
    assert client.patch(f"/v1/org/companies/{a_company['id']}", headers=b, json={"name": "Mine"}).status_code == 404
    assert client.get(f"/v1/org/workspaces/{a_location}/customers", headers=b).status_code == 404
    b_location = client.get("/v1/org/companies", headers=b).json()[0]["locations"][0]["id"]
    assert client.put(f"/v1/org/workspaces/{b_location}/company", headers=b,
                      json={"company_id": a_company["id"]}).status_code == 422


def test_existing_organisations_get_a_company_on_upgrade(tmp_path):
    """The migration places every workspace of an existing organisation in one company."""
    import sqlalchemy as sa
    from alembic import command
    from tests.test_migrations import _alembic_config

    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = _alembic_config(url)
    command.upgrade(cfg, "c3a9e5f1b7d2")
    engine = sa.create_engine(url)
    with engine.begin() as conn:
        conn.execute(sa.text("INSERT INTO organizations (id, name, plan, is_active, created_at, updated_at) "
                             "VALUES ('o1', 'Old Org', 'solo', 1, '2026-01-01', '2026-01-01')"))
        for sid in ("s1", "s2"):
            conn.execute(sa.text("INSERT INTO shops (id, name, org_id, created_at, updated_at) "
                                 f"VALUES ('{sid}', '{sid}', 'o1', '2026-01-01', '2026-01-01')"))
    command.upgrade(cfg, "head")
    with engine.begin() as conn:
        companies = conn.execute(sa.text("SELECT id, name FROM companies WHERE org_id = 'o1'")).fetchall()
        placed = {r[0] for r in conn.execute(sa.text("SELECT company_id FROM shops WHERE org_id = 'o1'"))}
    assert [c[1] for c in companies] == ["Old Org"] and placed == {companies[0][0]}
