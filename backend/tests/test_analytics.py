"""Analytics: overall, by client, and by institute - and who may see which."""
from datetime import datetime, timedelta, timezone

from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.document import Document
from app.models.document_correction import DocumentCorrection
from app.models.organization import Organization
from app.models.push_delivery import PushDelivery
from app.models.shop import Shop
from app.models.user import User
from app.services.analytics import period
from tests.conftest import register_and_login

NOW = datetime.now(timezone.utc)


def _platform_admin(client, db_session):
    headers = register_and_login(client, email="ops@mediscan.in", shop="MediScan Ops")
    with db_session() as db:
        db.query(User).filter_by(email="ops@mediscan.in").update({"is_platform_admin": True})
        db.commit()
    return headers


def _doc(db, shop_id, *, status="approved", pipeline="pdf_parser", verdict="verified", lines=3, pages=1,
         ai=None, by=None, age_days=1):
    meta = {"pipeline": pipeline, "pages": pages, "verification": {"verdict": verdict}}
    if ai:
        meta["ai_calls"] = {"count": ai[0], "total_tokens": ai[1], "seconds": 2.0}
    doc = Document(shop_id=shop_id, doc_type="invoice", status=status, created_by=by,
                   payload={"fields": {"line_items": [{}] * lines}, "meta": meta},
                   created_at=NOW - timedelta(days=age_days))
    db.add(doc)
    db.flush()
    return doc


def _seed(db_session):
    """Two clients: Alpha with two institutes, Beta with one."""
    with db_session() as db:
        alpha = Organization(name="Alpha Hospitals", plan="growth")
        beta = Organization(name="Beta Pharmacy", plan="solo")
        db.add_all([alpha, beta])
        db.flush()
        a1 = Shop(name="Alpha North", org_id=alpha.id)
        a2 = Shop(name="Alpha South", org_id=alpha.id)
        b1 = Shop(name="Beta Main", org_id=beta.id)
        db.add_all([a1, a2, b1])
        db.flush()
        u = User(shop_id=a1.id, org_id=alpha.id, email="clerk@alpha.com", hashed_password="x", role="staff")
        db.add(u)
        db.flush()
        hook = Connector(shop_id=a1.id, type="webhook", name="ERP", config={"url": "https://erp.example.com"})
        db.add(hook)
        db.flush()

        d1 = _doc(db, a1.id, by=u.id)
        d2 = _doc(db, a1.id, pipeline="gemini", verdict="needs_check", ai=(2, 5000), status="pushed", pages=2)
        _doc(db, a1.id, status="failed", verdict=None, pipeline=None, lines=0)
        _doc(db, a2.id, status="needs_review", verdict="needs_check")
        _doc(db, b1.id)
        _doc(db, b1.id, age_days=90)      # outside the default 30 days
        db.add(AuditLog(shop_id=a1.id, actor_id=u.id, action="document.approved", target=d1.id,
                        created_at=d1.created_at + timedelta(minutes=10)))
        db.add(AuditLog(shop_id=a1.id, action="document.reported", target=d2.id))
        db.add(DocumentCorrection(shop_id=a1.id, document_id=d2.id, field="line.ptr", line=0,
                                  value_read="1", value_corrected="2"))
        db.add(DocumentCorrection(shop_id=a1.id, document_id=d2.id, field="invoice.invoice_no",
                                  value_read="A", value_corrected="B"))
        db.add(PushDelivery(document_id=d2.id, connector_id=hook.id, status="success",
                            delivery_state="imported", attempts=1))
        db.commit()
        return {"alpha": alpha.id, "beta": beta.id, "a1": a1.id, "a2": a2.id, "b1": b1.id}


def test_overall_equals_the_sum_of_clients(client, db_session):
    ops = _platform_admin(client, db_session)
    ids = _seed(db_session)
    report = client.get("/v1/platform/analytics", headers=ops).json()
    clients = {c["name"]: c for c in report["clients"]}
    alpha, beta = clients["Alpha Hospitals"]["stats"], clients["Beta Pharmacy"]["stats"]

    assert alpha["documents"] == 4 and beta["documents"] == 1
    assert report["totals"]["documents"] == sum(c["stats"]["documents"] for c in report["clients"])
    assert report["totals"]["line_items"] == sum(c["stats"]["line_items"] for c in report["clients"])
    assert alpha["by_status"] == {"approved": 1, "pushed": 1, "failed": 1, "needs_review": 1}
    assert alpha["approved"] == 2 and alpha["failed"] == 1
    assert alpha["read"] == 3 and alpha["verified_on_arrival"] == 1
    assert alpha["by_reader"] == {"pdf_parser": 2, "gemini": 1}
    assert alpha["ai"] == {"documents": 1, "calls": 2, "tokens": 5000, "seconds": 2.0}
    assert alpha["corrections"] == 2 and alpha["corrected_documents"] == 1
    assert alpha["deliveries"]["imported"] == 1 and alpha["deliveries"]["total"] == 1
    assert alpha["reports"] == 1
    assert alpha["turnaround_minutes_median"] == 10.0
    assert alpha["pages"] == 5
    assert clients["Alpha Hospitals"]["workspaces"] == 2
    assert clients["Alpha Hospitals"]["licence"]["plan"] == "growth"
    assert report["platform"]["clients_with_activity"] == 2
    assert len(report["totals"]["daily"]) == 30
    assert sum(d["uploaded"] for d in report["totals"]["daily"]) == report["totals"]["documents"]

    # A longer period takes in the older bill.
    longer = client.get("/v1/platform/analytics", headers=ops, params={"days": 120}).json()
    assert {c["name"]: c for c in longer["clients"]}["Beta Pharmacy"]["stats"]["documents"] == 2


def test_a_client_breaks_down_by_institute(client, db_session):
    ops = _platform_admin(client, db_session)
    ids = _seed(db_session)
    report = client.get(f"/v1/platform/analytics/clients/{ids['alpha']}", headers=ops).json()
    institutes = {i["name"]: i["stats"] for i in report["institutes"]}
    assert set(institutes) == {"Alpha North", "Alpha South"}
    assert institutes["Alpha North"]["documents"] == 3 and institutes["Alpha South"]["documents"] == 1
    assert report["totals"]["documents"] == 4
    assert report["org"]["name"] == "Alpha Hospitals"
    assert client.get("/v1/platform/analytics/clients/nope", headers=ops).status_code == 404


def test_an_org_admin_sees_only_their_own_institutes(client, db_session):
    admin = register_and_login(client, email="owner@gamma.com", shop="Gamma Clinic")
    ids = _seed(db_session)
    with db_session() as db:
        me = db.query(User).filter_by(email="owner@gamma.com").one()
        db.add(Document(shop_id=me.shop_id, doc_type="invoice", status="approved",
                        payload={"fields": {"line_items": [{}]}, "meta": {"pipeline": "pdf_parser"}}))
        db.commit()
    report = client.get("/v1/org/analytics", headers=admin).json()
    assert [i["name"] for i in report["institutes"]] == ["Gamma Clinic"]
    assert report["totals"]["documents"] == 1
    # Never another client's numbers, and never the platform view.
    assert client.get("/v1/platform/analytics", headers=admin).status_code == 403
    assert client.get(f"/v1/platform/analytics/clients/{ids['alpha']}", headers=admin).status_code == 403


def test_staff_do_not_see_analytics(client, db_session):
    from app.core.security import create_access_token

    register_and_login(client, email="owner@delta.com", shop="Delta")
    with db_session() as db:
        owner = db.query(User).filter_by(email="owner@delta.com").one()
        staff = User(shop_id=owner.shop_id, org_id=owner.org_id, email="s@delta.com", hashed_password="x", role="staff")
        db.add(staff)
        db.flush()
        from app.models.organization import UserWorkspace
        db.add(UserWorkspace(user_id=staff.id, shop_id=owner.shop_id))
        db.commit()
        headers = {"Authorization": f"Bearer {create_access_token(staff.id, owner.shop_id, 'staff')}"}
    assert client.get("/v1/org/analytics", headers=headers).status_code == 403


def test_the_period_is_checked(client, db_session):
    ops = _platform_admin(client, db_session)
    assert client.get("/v1/platform/analytics", headers=ops, params={"days": 0}).status_code == 422
    assert client.get("/v1/platform/analytics", headers=ops,
                      params={"from": "2026-05-01", "to": "2026-04-01"}).status_code == 400
    p = period(start=None, end=None, days=7)
    assert p.days == 7
