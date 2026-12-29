"""Field settings, following the requirements' own example: PDISPLUS for ABC
Pharma and XYZ Pharma, ABC overriding two fields, defaults changing later."""
from app.models.document import Document
from app.models.user import User
from app.services.connectors.payload import build_push_payload
from app.services.ocr.verify import verify_invoice
from tests.conftest import register_and_login, settle_password

API = "/api/v1/invoices"
GSTIN = "27AAACI9822K1Z9"


def _login(client, email):
    token = client.post("/v1/auth/login", data={"username": email, "password": "password123"}).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def _setup(client, db_session):
    """MediScan, Soham with PDISPLUS, and two clients using it."""
    platform = register_and_login(client, email="admin@mediscan.example", shop="MediScan")
    s = db_session()
    s.query(User).filter(User.email == "admin@mediscan.example").one().is_platform_admin = True
    s.commit()
    s.close()
    assert client.post("/v1/platform/partners", headers=platform, json={
        "name": "Soham ERP Solutions", "admin_email": "pratik@soham.example",
        "admin_password": "password123"}).status_code == 201
    partner = settle_password(client, "pratik@soham.example", "password123")
    pdis = client.post("/v1/partner/software", headers=partner, json={"code": "PDISPLUS", "name": "PDIS Plus"}).json()
    orgs = {}
    for name, email in (("ABC Pharma", "admin@abc.example"), ("XYZ Pharma", "admin@xyz.example")):
        org = client.post("/v1/partner/clients", headers=partner, json={
            "name": name, "plan": "growth", "admin_email": email, "admin_password": "password123",
            "connect": False}).json()
        client.put(f"/v1/partner/clients/{org['id']}/software", headers=partner, json={"software_ids": [pdis["id"]]})
        orgs[name] = org
    return platform, partner, pdis, orgs


def _effective(client, partner, org, pdis):
    rows = client.get(f"/v1/partner/clients/{org['id']}/software/{pdis['id']}/fields", headers=partner).json()["fields"]
    return {r["code"]: r["effective"] for r in rows}


def _configure_pdisplus(client, partner, pdis):
    r = client.put(f"/v1/partner/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "invoice_no", "enabled": True, "requirement": "mandatory"},
        {"code": "invoice_date", "enabled": True, "requirement": "mandatory"},
        {"code": "supplier_gstin", "enabled": True, "requirement": "optional"},
        {"code": "batch_no", "enabled": True, "requirement": "mandatory"},
        {"code": "expiry", "enabled": True, "requirement": "mandatory"},
        {"code": "mrp", "enabled": True, "requirement": "optional"},
    ]})
    assert r.status_code == 200, r.text


def test_the_field_master_lists_built_in_fields_and_takes_new_ones(client, db_session):
    platform, partner, _pdis, _orgs = _setup(client, db_session)
    fields = client.get("/v1/platform/fields", headers=platform).json()
    codes = {f["code"]: f for f in fields}
    assert {"invoice_no", "supplier_gstin", "batch_no", "expiry", "mrp"} <= set(codes)
    assert codes["invoice_no"]["is_builtin"] and codes["invoice_no"]["field_type"] == "header"
    assert codes["batch_no"]["field_type"] == "detail"
    assert len([f for f in fields if f["field_type"] == "header"]) >= 27
    assert len([f for f in fields if f["field_type"] == "detail"]) >= 37

    r = client.post("/v1/platform/fields", headers=platform, json={
        "code": "purchase_order_number", "name": "Purchase Order Number", "field_type": "header",
        "data_type": "string", "description": "Purchase order reference",
        "aliases": ["PO No.", "P.O. Number", "Order Ref."], "default_requirement": "optional"})
    assert r.status_code == 201, r.text
    po = r.json()
    assert po["aliases"] == ["PO No.", "P.O. Number", "Order Ref."] and po["enabled_by_default"] is False
    # Available for software settings at once - no code change.
    rows = client.get(f"/v1/partner/software/{_pdis['id']}/fields", headers=partner).json()["fields"]
    assert next(r for r in rows if r["code"] == "purchase_order_number")["effective"]["enabled"] is False

    assert client.post("/v1/platform/fields", headers=platform,
                       json={"code": "purchase_order_number", "name": "Again"}).status_code == 422
    assert client.post("/v1/platform/fields", headers=platform,
                       json={"code": "batch_no", "name": "Batch"}).status_code == 422
    assert client.patch(f"/v1/platform/fields/{codes['batch_no']['id']}", headers=platform,
                        json={"data_type": "number"}).status_code == 422
    changed = client.patch(f"/v1/platform/fields/{codes['po_no']['id']}", headers=platform,
                           json={"aliases": ["Cust PO", "Order Ref."]}).json()
    assert changed["aliases"] == ["Cust PO", "Order Ref."]


def test_a_partners_own_field_is_its_own(client, db_session):
    platform, partner, _pdis, _orgs = _setup(client, db_session)
    mine = client.post("/v1/partner/fields", headers=partner, json={
        "code": "scheme_code", "name": "Scheme code", "field_type": "detail"}).json()
    assert mine["partner_id"]
    assert "scheme_code" not in {f["code"] for f in client.get("/v1/platform/fields", headers=platform).json()}
    builtin = next(f for f in client.get("/v1/partner/fields", headers=partner).json() if f["code"] == "invoice_no")
    assert client.patch(f"/v1/partner/fields/{builtin['id']}", headers=partner, json={"name": "X"}).status_code == 404


def test_clients_inherit_override_follow_later_defaults_and_reset(client, db_session):
    _platform, partner, pdis, orgs = _setup(client, db_session)
    abc, xyz = orgs["ABC Pharma"], orgs["XYZ Pharma"]
    _configure_pdisplus(client, partner, pdis)

    # Both start with the PDISPLUS settings.
    for org in (abc, xyz):
        eff = _effective(client, partner, org, pdis)
        assert eff["invoice_no"] == {"enabled": True, "requirement": "mandatory", "source": "software"}
        assert eff["supplier_gstin"]["requirement"] == "optional" and eff["expiry"]["enabled"] is True

    # ABC: GSTIN mandatory, expiry disabled.
    r = client.put(f"/v1/partner/clients/{abc['id']}/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "supplier_gstin", "enabled": True, "requirement": "mandatory"},
        {"code": "expiry", "enabled": False}]})
    assert r.status_code == 200, r.text
    eff = _effective(client, partner, abc, pdis)
    assert eff["supplier_gstin"] == {"enabled": True, "requirement": "mandatory", "source": "client"}
    assert eff["expiry"]["enabled"] is False and eff["expiry"]["source"] == "client"
    assert _effective(client, partner, xyz, pdis)["supplier_gstin"]["requirement"] == "optional"

    # PDISPLUS changes: MRP mandatory, GSTIN off. ABC gets MRP, keeps its GSTIN.
    client.put(f"/v1/partner/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "mrp", "enabled": True, "requirement": "mandatory"},
        {"code": "supplier_gstin", "enabled": False}]})
    eff = _effective(client, partner, abc, pdis)
    assert eff["mrp"]["requirement"] == "mandatory"
    assert eff["supplier_gstin"] == {"enabled": True, "requirement": "mandatory", "source": "client"}
    xyz_eff = _effective(client, partner, xyz, pdis)
    assert xyz_eff["mrp"]["requirement"] == "mandatory" and xyz_eff["supplier_gstin"]["enabled"] is False

    # Reset: back to the software default.
    client.put(f"/v1/partner/clients/{abc['id']}/software/{pdis['id']}/fields", headers=partner,
               json={"fields": [{"code": "supplier_gstin", "reset": True}]})
    assert _effective(client, partner, abc, pdis)["supplier_gstin"]["enabled"] is False

    history = client.get(f"/v1/partner/clients/{abc['id']}/software/{pdis['id']}/fields/history", headers=partner).json()
    gstin = [h for h in history if h["field_code"] == "supplier_gstin"]
    assert gstin[0]["after"] is None and gstin[-1]["before"] is None and gstin[0]["by"] == "pratik@soham.example"
    assert client.get(f"/v1/partner/software/{pdis['id']}/fields/history", headers=partner).json()

    # The client sees what applies to it.
    mine = client.get("/v1/org/field-settings", headers=_login(client, "admin@abc.example")).json()
    assert mine[0]["software"]["code"] == "PDISPLUS"
    assert next(f for f in mine[0]["fields"] if f["code"] == "expiry")["effective"]["enabled"] is False


def test_a_client_not_using_the_software_cannot_be_set(client, db_session):
    _platform, partner, pdis, orgs = _setup(client, db_session)
    other = client.post("/v1/partner/software", headers=partner, json={"code": "DRUGPLUS", "name": "Drugplus"}).json()
    r = client.get(f"/v1/partner/clients/{orgs['ABC Pharma']['id']}/software/{other['id']}/fields", headers=partner)
    assert r.status_code == 409
    bad = client.put(f"/v1/partner/software/{pdis['id']}/fields", headers=partner,
                     json={"fields": [{"code": "nope", "enabled": True}]})
    assert bad.status_code == 422


def _seed(db_session, shop_id, software_id, gstin=None):
    leaf = lambda v: {"value": v, "confidence": 1.0}  # noqa: E731
    fields = {"supplier": {"name": leaf("NEW SUPPLIER PVT LTD"), "gstin": leaf(gstin)}, "bill_to": {}, "ship_to": {},
              "invoice": {"invoice_no": leaf("INV-1"), "invoice_date": leaf("22-09-2025"),
                          "total_amount": leaf("1000.00")},
              "line_items": [{"description": leaf("MED"), "quantity": leaf("10"), "batch_no": leaf("B-1"),
                              "expiry": leaf("09/2028"), "mrp": leaf("120.00"), "rate": leaf("100.00"),
                              "amount": leaf("1000.00")}]}
    meta = {"total_reconciles": True}
    meta["verification"] = verify_invoice(fields, meta)
    s = db_session()
    doc = Document(shop_id=shop_id, doc_type="invoice", status="needs_review", software_id=software_id,
                   payload={"schema_version": "1", "doc_type": "invoice", "fields": fields, "meta": meta})
    s.add(doc)
    s.commit()
    doc_id = doc.id
    s.close()
    return doc_id


def test_abcs_invoice_follows_abcs_settings_end_to_end(client, db_session):
    _platform, partner, pdis, orgs = _setup(client, db_session)
    abc = orgs["ABC Pharma"]
    _configure_pdisplus(client, partner, pdis)
    client.put(f"/v1/partner/clients/{abc['id']}/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "supplier_gstin", "enabled": True, "requirement": "mandatory"},
        {"code": "expiry", "enabled": False}]})
    headers = _login(client, "admin@abc.example")
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    doc_id = _seed(db_session, shop_id, pdis["id"], gstin=None)

    result = client.get(f"{API}/{doc_id}/result", headers=headers).json()
    assert result["software"] == "PDISPLUS"
    assert result["missing_mandatory"] == ["supplier_gstin"]
    assert "expiry" not in result["details"][0]["fields"]           # disabled: not in the API
    assert "batch_no" in result["details"][0]["fields"]

    # Missing GSTIN: Manual Verification - approval refused until it is filled in.
    refused = client.post(f"{API}/{doc_id}/approve", headers=headers, json={})
    assert refused.status_code == 409 and refused.json()["detail"]["missing_mandatory"][0]["code"] == "supplier_gstin"
    fixed = client.put(f"{API}/{doc_id}/result", headers=headers, json={"header": {"supplier_gstin": GSTIN}}).json()
    assert fixed["missing_mandatory"] == []
    s = db_session()
    meta = s.get(Document, doc_id).payload["meta"]
    s.close()
    assert meta["field_settings"]["missing_mandatory"] == []
    open_ids = [c["id"] for c in fixed["open_checks"]]
    ok = client.post(f"{API}/{doc_id}/approve", headers=headers, json={"acknowledged": open_ids})
    assert ok.status_code == 200, ok.text

    # What is sent to the software leaves the disabled field out and names the software.
    s = db_session()
    payload = build_push_payload(s.get(Document, doc_id))
    s.close()
    assert "expiry" not in payload["data"]["line_items"][0] and payload["software"]["code"] == "PDISPLUS"


def test_xyz_is_untouched_by_abcs_overrides(client, db_session):
    _platform, partner, pdis, orgs = _setup(client, db_session)
    _configure_pdisplus(client, partner, pdis)
    client.put(f"/v1/partner/clients/{orgs['ABC Pharma']['id']}/software/{pdis['id']}/fields", headers=partner,
               json={"fields": [{"code": "expiry", "enabled": False}]})
    headers = _login(client, "admin@xyz.example")
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    doc_id = _seed(db_session, shop_id, pdis["id"], gstin=GSTIN)
    result = client.get(f"{API}/{doc_id}/result", headers=headers).json()
    assert "expiry" in result["details"][0]["fields"] and result["missing_mandatory"] == []


def test_a_custom_field_enabled_for_the_software_can_be_filled_in(client, db_session):
    platform, partner, pdis, orgs = _setup(client, db_session)
    client.post("/v1/platform/fields", headers=platform, json={
        "code": "purchase_order_number", "name": "Purchase Order Number", "field_type": "header",
        "aliases": ["PO No."]})
    client.post("/v1/partner/fields", headers=partner, json={"code": "qty_discount", "name": "Qty discount",
                                                              "field_type": "detail", "data_type": "number"})
    client.put(f"/v1/partner/software/{pdis['id']}/fields", headers=partner, json={"fields": [
        {"code": "purchase_order_number", "enabled": True, "requirement": "optional"},
        {"code": "qty_discount", "enabled": True, "requirement": "optional"}]})
    headers = _login(client, "admin@abc.example")
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    doc_id = _seed(db_session, shop_id, pdis["id"], gstin=GSTIN)

    before = client.get(f"{API}/{doc_id}/result", headers=headers).json()
    assert before["header"]["purchase_order_number"] == {"value": None, "confidence": None}
    r = client.put(f"{API}/{doc_id}/result", headers=headers, json={
        "header": {"purchase_order_number": "PO-2026-1052"}, "details": [{"line": 1, "qty_discount": "2"}]})
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["header"]["purchase_order_number"]["value"] == "PO-2026-1052"
    assert after["details"][0]["fields"]["qty_discount"]["value"] == "2"
    s = db_session()
    fields = s.get(Document, doc_id).payload["fields"]
    s.close()
    assert fields["custom"]["header"]["purchase_order_number"]["value"] == "PO-2026-1052"
    assert fields["line_items"][0]["custom"]["qty_discount"]["value"] == "2"


def test_upload_picks_the_clients_only_software_or_the_one_named(client, db_session, mock_ocr):
    from tests.conftest import sample_image

    _platform, partner, pdis, orgs = _setup(client, db_session)
    headers = _login(client, "admin@abc.example")
    up = client.post(f"{API}/upload", headers=headers, files={"file": ("a.png", sample_image("INVOICE"), "image/png")})
    s = db_session()
    assert s.get(Document, up.json()["invoice_id"]).software_id == pdis["id"]
    s.close()
    wrong = client.post(f"{API}/upload", headers=headers, data={"software": "NOPE"},
                        files={"file": ("b.png", sample_image("INVOICE"), "image/png")})
    assert wrong.status_code == 422

    # A key for the software.
    workspace = client.get("/v1/org/workspaces", headers=headers).json()[0]["id"]
    key = client.post("/v1/org/api-keys", headers=headers, json={
        "name": "MRBuddy", "workspace_id": workspace, "software_code": "PDISPLUS"}).json()
    assert key["software_id"] == pdis["id"]


def test_a_shop_with_no_software_is_unchanged(client, mock_ocr):
    from tests.conftest import sample_image

    headers = register_and_login(client)
    up = client.post(f"{API}/upload", headers=headers, files={"file": ("a.png", sample_image("INVOICE"), "image/png")})
    result = client.get(f"{API}/{up.json()['invoice_id']}/result", headers=headers).json()
    assert result["software"] is None and result["missing_mandatory"] == [] and "expiry" in result["details"][0]["fields"]

