"""The invoice API for partner apps (MRBuddy): upload, status, result, correct,
approve, history, details and cancel - with a user's token or an API key."""
from app.models.document import Document
from app.models.job import OcrJob
from app.models.supplier_label import SupplierLabel
from app.services.ocr.verify import verify_invoice
from tests.conftest import register_and_login, sample_image

API = "/api/v1/invoices"


def _upload(client, headers, marker="INVOICE"):
    r = client.post(f"{API}/upload", headers=headers,
                    files={"file": ("bill.png", sample_image(marker), "image/png")})
    assert r.status_code == 200, r.text
    return r.json()


def _key(client, headers, name="MRBuddy"):
    workspace = client.get("/v1/org/workspaces", headers=headers).json()[0]["id"]
    r = client.post("/v1/org/api-keys", headers=headers, json={"name": name, "workspace_id": workspace})
    assert r.status_code == 201, r.text
    return r.json()


def test_upload_read_and_fetch_the_result_by_field_code(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    assert up["invoice_ids"] == [up["invoice_id"]] and up["duplicate"] is False

    status = client.get(f"{API}/{up['invoice_id']}/status", headers=headers).json()
    assert status["ready"] is True and status["status"] == "needs_review"

    result = client.get(f"{API}/{up['invoice_id']}/result", headers=headers).json()
    assert {"invoice_no", "invoice_date", "supplier_gstin", "final_amount", "po_no"} <= set(result["header"])
    assert set(result["header"]["invoice_no"]) == {"value", "confidence"}
    assert result["details"] and result["details"][0]["line"] == 1
    assert {"description", "batch_no", "expiry", "quantity", "mrp"} <= set(result["details"][0]["fields"])


def test_the_same_file_again_returns_the_earlier_invoice(client, mock_ocr):
    headers = register_and_login(client)
    data = sample_image("INVOICE")
    first = client.post(f"{API}/upload", headers=headers, files={"file": ("a.png", data, "image/png")}).json()
    again = client.post(f"{API}/upload", headers=headers, files={"file": ("a.png", data, "image/png")}).json()
    assert again["duplicate"] is True and again["invoice_id"] == first["invoice_id"]


def test_an_api_key_works_for_its_workspace_until_it_is_revoked(client, mock_ocr):
    headers = register_and_login(client)
    made = _key(client, headers)
    assert made["key"].startswith("msk_") and made["prefix"] == made["key"][:12]
    listed = client.get("/v1/org/api-keys", headers=headers).json()
    assert [k["id"] for k in listed] == [made["id"]] and "key" not in listed[0]

    key_headers = {"X-API-Key": made["key"]}
    up = _upload(client, key_headers)
    history = client.get(f"{API}/history", headers=key_headers).json()
    assert history["total"] == 1 and history["items"][0]["invoice_id"] == up["invoice_id"]

    assert client.delete(f"/v1/org/api-keys/{made['id']}", headers=headers).json() == {"revoked": True}
    assert client.get(f"{API}/history", headers=key_headers).status_code == 401
    assert client.get("/v1/org/api-keys", headers=headers).json() == []


def test_no_credentials_or_a_wrong_key_is_refused(client):
    assert client.get(f"{API}/history").status_code == 401
    assert client.get(f"{API}/history", headers={"X-API-Key": "msk_wrong"}).status_code == 401


def test_only_an_admin_makes_keys(client, db_session):
    from app.models.organization import Organization

    owner = register_and_login(client)
    s = db_session()
    s.get(Organization, client.get("/v1/org", headers=owner).json()["id"]).plan = "starter"
    s.commit()
    s.close()
    workspace = client.get("/v1/org/workspaces", headers=owner).json()[0]["id"]
    client.post("/v1/org/users", headers=owner, json={"email": "staff@shop.com", "password": "password123",
                                                      "role": "staff", "workspace_ids": [workspace]})
    staff = {"Authorization": "Bearer " + client.post(
        "/v1/auth/login", data={"username": "staff@shop.com", "password": "password123"}).json()["access_token"]}
    r = client.post("/v1/org/api-keys", headers=staff, json={"name": "x", "workspace_id": workspace})
    assert r.status_code == 403


def test_a_key_cannot_see_another_organisations_invoices(client, mock_ocr):
    a = register_and_login(client, email="a@shop.com", shop="Shop A")
    b = register_and_login(client, email="b@shop.com", shop="Shop B")
    up = _upload(client, a)
    key_b = {"X-API-Key": _key(client, b)["key"]}
    assert client.get(f"{API}/{up['invoice_id']}/result", headers=key_b).status_code == 404


def test_corrections_by_code_change_header_lines_and_add_a_line(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    before = client.get(f"{API}/{up['invoice_id']}/result", headers=headers).json()
    count = len(before["details"])

    r = client.put(f"{API}/{up['invoice_id']}/result", headers=headers, json={
        "header": {"po_no": "PO-2026-1052", "invoice_no": "INV-1001"},
        "details": [{"line": n, **({"batch_no": "PK01"} if n == 1 else {})} for n in range(1, count + 1)]
        + [{"description": "NEW ITEM", "quantity": "10", "batch_no": "NB1"}],
    })
    assert r.status_code == 200, r.text
    after = r.json()
    assert after["header"]["po_no"] == {"value": "PO-2026-1052", "confidence": 1.0}
    assert after["header"]["invoice_no"]["value"] == "INV-1001"
    assert after["details"][0]["fields"]["batch_no"]["value"] == "PK01"
    assert len(after["details"]) == count + 1
    assert after["details"][-1]["fields"]["description"]["value"] == "NEW ITEM"
    # Unchanged lines keep what was read.
    assert after["details"][0]["fields"]["description"] == before["details"][0]["fields"]["description"]

    removed = client.put(f"{API}/{up['invoice_id']}/result", headers=headers,
                         json={"details": [{"line": 1}]}).json()
    assert len(removed["details"]) == 1


def test_an_unknown_field_or_line_is_refused(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    bad = client.put(f"{API}/{up['invoice_id']}/result", headers=headers, json={"header": {"colour": "red"}})
    assert bad.status_code == 422 and "colour" in bad.json()["detail"]
    nope = client.put(f"{API}/{up['invoice_id']}/result", headers=headers, json={"details": [{"line": 99}]})
    assert nope.status_code == 422


def test_approval_needs_each_open_check_confirmed(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    result = client.get(f"{API}/{up['invoice_id']}/result", headers=headers).json()
    if result["open_checks"]:
        refused = client.post(f"{API}/{up['invoice_id']}/approve", headers=headers, json={})
        assert refused.status_code == 409
    ok = client.post(f"{API}/{up['invoice_id']}/approve", headers=headers,
                     json={"acknowledged": [c["id"] for c in result["open_checks"]]})
    assert ok.status_code == 200, ok.text
    assert ok.json()["status"] == "approved"


def test_cancel_keeps_the_invoice_out_of_history_and_closed(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    r = client.post(f"{API}/{up['invoice_id']}/cancel", headers=headers, json={"reason": "uploaded twice"})
    assert r.status_code == 200 and r.json()["status"] == "cancelled"
    # Asking again changes nothing.
    assert client.post(f"{API}/{up['invoice_id']}/cancel", headers=headers).json()["status"] == "cancelled"

    assert client.get(f"{API}/history", headers=headers).json()["total"] == 0
    assert client.get(f"{API}/history?status=cancelled", headers=headers).json()["total"] == 1
    assert client.post(f"{API}/{up['invoice_id']}/approve", headers=headers, json={}).status_code == 409
    assert client.get(f"{API}/{up['invoice_id']}/result", headers=headers).status_code == 409
    details = client.get(f"{API}/{up['invoice_id']}", headers=headers).json()
    assert details["cancelled"]["reason"] == "uploaded twice" and details["result"] is None


def test_a_sent_invoice_is_cancelled_in_the_software_not_here(client, db_session, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    s = db_session()
    s.get(Document, up["invoice_id"]).status = "pushed"
    s.commit()
    s.close()
    r = client.post(f"{API}/{up['invoice_id']}/cancel", headers=headers)
    assert r.status_code == 409 and "software" in r.json()["detail"]


def test_a_bill_cancelled_while_waiting_is_never_read(client, db_session):
    import app.api.documents as documents_module

    headers = register_and_login(client)
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    s = db_session()
    doc = Document(shop_id=shop_id, doc_type="invoice", status="queued", image_ref="missing.png")
    s.add(doc)
    s.commit()
    from app.services import jobs
    jobs.enqueue(s, doc.id, "image/png", "invoice")
    s.commit()
    doc_id = doc.id
    s.close()

    assert client.post(f"{API}/{doc_id}/cancel", headers=headers).json()["status"] == "cancelled"
    documents_module.run_due_jobs()
    s = db_session()
    assert s.get(Document, doc_id).status == "cancelled"
    assert s.query(OcrJob).filter(OcrJob.document_id == doc_id).one().last_error == "cancelled"
    s.close()


def test_process_reports_where_reading_is_and_rereads_on_request(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    same = client.post(f"{API}/{up['invoice_id']}/process", headers=headers).json()
    assert same["status"] == "needs_review"
    again = client.post(f"{API}/{up['invoice_id']}/process", headers=headers, json={"reprocess": True})
    assert again.status_code == 200 and again.json()["status"] in ("queued", "processing", "needs_review")


def test_details_bring_everything_together(client, mock_ocr):
    headers = register_and_login(client)
    up = _upload(client, headers)
    details = client.get(f"{API}/{up['invoice_id']}", headers=headers).json()
    assert details["invoice_id"] == up["invoice_id"] and details["status"] == "needs_review"
    assert details["result"]["header"] and details["deliveries"] == [] and details["cancelled"] is None


def test_history_filters_and_searches(client, mock_ocr):
    headers = register_and_login(client)
    for _ in range(3):
        _upload(client, headers)
    page = client.get(f"{API}/history?limit=2", headers=headers).json()
    assert page["total"] == 3 and len(page["items"]) == 2
    assert client.get(f"{API}/history?status=approved", headers=headers).json()["total"] == 0
    assert client.get(f"{API}/history?search=no-such-supplier", headers=headers).json()["total"] == 0


def test_swagger_lists_the_invoice_api(client):
    paths = client.get("/openapi.json").json()["paths"]
    for path in ("/api/v1/invoices/upload", "/api/v1/invoices/{invoice_id}/process",
                 "/api/v1/invoices/{invoice_id}/status", "/api/v1/invoices/{invoice_id}/result",
                 "/api/v1/invoices/{invoice_id}/approve", "/api/v1/invoices/history",
                 "/api/v1/invoices/{invoice_id}", "/api/v1/invoices/{invoice_id}/cancel"):
        assert path in paths, path
    assert "put" in paths["/api/v1/invoices/{invoice_id}/result"]


# --- learning only from approved corrections ------------------------------------------

GSTIN = "27AAACI9822K1Z9"
PAGE = ("NEW SUPPLIER PVT LTD  GSTIN : 27AAACI9822K1Z9\nInvoice No. : INV-1  Invoice Date : 22-09-2025\n"
        "Docket No. & Date : DK778812 / 23-09-2025\nGrand Total 1000.00")


def _leaf(v):
    return {"value": v, "confidence": 1.0}


def _fields(**invoice):
    return {"supplier": {"name": _leaf("NEW SUPPLIER PVT LTD"), "gstin": _leaf(GSTIN)}, "bill_to": {}, "ship_to": {},
            "invoice": {"invoice_no": _leaf("INV-1"), "invoice_date": _leaf("22-09-2025"),
                        "total_amount": _leaf("1000.00"), **{k: _leaf(v) for k, v in invoice.items()}},
            "line_items": [{"description": _leaf("MED"), "quantity": _leaf("10"), "batch_no": _leaf("B-1"),
                            "expiry": _leaf("09/2028"), "rate": _leaf("100.00"), "amount": _leaf("1000.00")}]}


def _seed(db_session, shop_id):
    fields = _fields()
    meta = {"total_reconciles": True, "page_text": PAGE, "original_fields": fields}
    meta["verification"] = verify_invoice(fields, meta)
    s = db_session()
    doc = Document(shop_id=shop_id, doc_type="invoice", status="needs_review",
                   payload={"schema_version": "1", "doc_type": "invoice", "fields": fields, "meta": meta})
    s.add(doc)
    s.commit()
    doc_id = doc.id
    s.close()
    return doc_id


def _labels(db_session):
    s = db_session()
    try:
        return s.query(SupplierLabel).count()
    finally:
        s.close()


def test_a_workspace_learning_after_approval_learns_nothing_from_the_edit_alone(client, db_session):
    headers = register_and_login(client)
    assert client.put("/v1/auth/shop/learning", headers=headers, json={"after_approval": True}).status_code == 200
    assert client.get("/v1/auth/shop", headers=headers).json()["learn_after_approval"] is True
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    doc_id = _seed(db_session, shop_id)

    r = client.patch(f"/v1/documents/{doc_id}", headers=headers, json={"fields": _fields(lr_no="DK778812")})
    assert r.status_code == 200
    assert _labels(db_session) == 0
    feedback = r.json()["payload"]["meta"]["learning_feedback"]
    assert feedback and all(f["status"] == "pending" for f in feedback)

    open_ids = [c["id"] for c in client.get(f"{API}/{doc_id}/result", headers=headers).json()["open_checks"]]
    ok = client.post(f"/v1/documents/{doc_id}/approve", headers=headers, json={"acknowledged": open_ids})
    assert ok.status_code == 200, ok.text
    assert _labels(db_session) == 1


def test_a_direct_shop_still_learns_when_it_saves(client, db_session):
    headers = register_and_login(client)
    assert client.get("/v1/auth/shop", headers=headers).json()["learn_after_approval"] is False
    shop_id = client.get("/v1/auth/me", headers=headers).json()["shop_id"]
    doc_id = _seed(db_session, shop_id)
    client.patch(f"/v1/documents/{doc_id}", headers=headers, json={"fields": _fields(lr_no="DK778812")})
    assert _labels(db_session) == 1


def test_a_partners_client_learns_after_approval_by_default(client, db_session):
    from app.models.organization import Organization
    from app.models.partner import Partner

    headers = register_and_login(client)
    s = db_session()
    partner = Partner(name="Soham ERP")
    s.add(partner)
    s.flush()
    org_id = client.get("/v1/org", headers=headers).json()["id"]
    s.get(Organization, org_id).partner_id = partner.id
    s.commit()
    s.close()
    assert client.get("/v1/auth/shop", headers=headers).json()["learn_after_approval"] is True
