"""The partner's portal: business types, documents, their fields, and the
partner's own logins (docs/PARTNER_API.md). Admins change them; any of the
partner's logins may look at the business types and documents."""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import require_partner_admin, require_partner_user
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.field_training import FieldTraining, FieldTrainingSample
from app.models.hierarchy import SoftwareProduct
from app.models.partner_api import UAT, BOTH, ApiAuthLog, PartnerApiClient
from app.models.user import User
from app.services import api_clients, field_training, intake, partner_scans
from app.services import partner_setup as setup
from app.services import partner_users

router = APIRouter()


class _Refusals:
    """Turns a refused change into its HTTP answer, undoing what it began."""

    def __init__(self, db: Session):
        self.db = db

    def __enter__(self):
        return self

    def __exit__(self, kind, exc, _tb):
        if isinstance(exc, setup.SetupError):
            self.db.rollback()
            raise HTTPException(status_code=exc.status, detail=str(exc)) from exc
        return False


def _audit(db: Session, user, action: str, target, detail: Optional[dict] = None) -> None:
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action=f"partner.{action}", target=str(target),
                    detail=detail))


# --- business types ----------------------------------------------------------------------

class BusinessTypeIn(BaseModel):
    code: Optional[str] = Field(None, max_length=40, examples=["MFR"])
    name: Optional[str] = Field(None, max_length=100, examples=["Manufacturer"])
    is_active: Optional[bool] = None


def _type_view(db: Session, partner_id: str, type_id: int) -> dict:
    return next(v for v in setup.business_type_views(db, partner_id) if v["id"] == type_id)


@router.get("/business-types")
def list_business_types(db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return setup.business_type_views(db, ctx[1].id)


@router.post("/business-types", status_code=201)
def add_business_type(body: BusinessTypeIn, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    with _Refusals(db):
        row = setup.add_business_type(db, partner.id, body.name or "", body.code or "")
    _audit(db, user, "business_type_added", row.id, {"code": row.code, "name": row.name})
    db.commit()
    return _type_view(db, partner.id, row.id)


@router.patch("/business-types/{type_id}")
def change_business_type(type_id: int, body: BusinessTypeIn, db: Session = Depends(get_db),
                         ctx=Depends(require_partner_admin)):
    user, partner = ctx
    values = body.model_dump(exclude_unset=True)
    with _Refusals(db):
        row = setup.change_business_type(db, setup.business_type(db, partner.id, type_id), values)
    _audit(db, user, "business_type_changed", row.id, values)
    db.commit()
    return _type_view(db, partner.id, row.id)


@router.delete("/business-types/{type_id}")
def delete_business_type(type_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    with _Refusals(db):
        row = setup.business_type(db, partner.id, type_id)
        _audit(db, user, "business_type_deleted", row.id, {"code": row.code})
        setup.delete_business_type(db, row)
    db.commit()
    return {"deleted": type_id}


# --- documents and their fields --------------------------------------------------------------

class DocumentIn(BaseModel):
    business_type_id: Optional[int] = None
    code: Optional[str] = Field(None, max_length=60, examples=["PURCH_INV"])
    name: Optional[str] = Field(None, max_length=100, examples=["PurchaseInvoice"])
    confidence_threshold: Optional[float] = None
    max_rechecks: Optional[int] = None
    issued_by_client: Optional[bool] = None
    is_active: Optional[bool] = None


class MappedField(BaseModel):
    code: str
    mandatory: bool = False


class MappingIn(BaseModel):
    fields: List[MappedField]


class CopyFrom(BaseModel):
    from_document_id: int


def _document_view(db: Session, partner_id: str, document_id: int) -> dict:
    return next(v for v in setup.document_views(db, partner_id) if v["id"] == document_id)


@router.get("/documents")
def list_documents(business_type_id: Optional[int] = None, db: Session = Depends(get_db),
                   ctx=Depends(require_partner_user)):
    return setup.document_views(db, ctx[1].id, business_type_id)


@router.post("/documents", status_code=201)
def add_document(body: DocumentIn, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    if body.business_type_id is None:
        raise HTTPException(status_code=422, detail="Choose the document's business type.")
    with _Refusals(db):
        b = setup.business_type(db, partner.id, body.business_type_id)
        row = setup.add_document(db, b, body.model_dump(exclude_unset=True, exclude={"business_type_id"}))
    _audit(db, user, "document_type_added", row.id, {"code": row.code, "business_type": b.code})
    db.commit()
    return _document_view(db, partner.id, row.id)


@router.patch("/documents/{document_id}")
def change_document(document_id: int, body: DocumentIn, db: Session = Depends(get_db),
                    ctx=Depends(require_partner_admin)):
    user, partner = ctx
    values = body.model_dump(exclude_unset=True, exclude={"business_type_id"})
    with _Refusals(db):
        row = setup.change_document(db, setup.document(db, partner.id, document_id), values)
    _audit(db, user, "document_type_changed", row.id, values)
    db.commit()
    return _document_view(db, partner.id, row.id)


@router.delete("/documents/{document_id}")
def delete_document(document_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    with _Refusals(db):
        row = setup.document(db, partner.id, document_id)
        _audit(db, user, "document_type_deleted", row.id, {"code": row.code})
        setup.delete_document(db, row)
    db.commit()
    return {"deleted": document_id}


def _mapping_view(db: Session, partner, row) -> dict:
    out = {"document": _document_view(db, partner.id, row.id), "fields": setup.mapping_view(db, partner.id, row)}
    db.commit()   # the Field Master's built-in rows may just have been made
    return out


@router.get("/documents/{document_id}/fields")
def document_fields(document_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Every field, and which of them this document returns."""
    _user, partner = ctx
    with _Refusals(db):
        row = setup.document(db, partner.id, document_id)
    return _mapping_view(db, partner, row)


@router.put("/documents/{document_id}/fields")
def set_document_fields(document_id: int, body: MappingIn, db: Session = Depends(get_db),
                        ctx=Depends(require_partner_admin)):
    """The document returns exactly these fields, header and detail fields each
    in the order given."""
    user, partner = ctx
    with _Refusals(db):
        row = setup.document(db, partner.id, document_id)
        setup.set_mapping(db, partner.id, row, [f.model_dump() for f in body.fields])
    _audit(db, user, "document_fields_set", row.id,
           {"fields": [f.code + ("*" if f.mandatory else "") for f in body.fields]})
    return _mapping_view(db, partner, row)


@router.post("/documents/{document_id}/fields/copy")
def copy_document_fields(document_id: int, body: CopyFrom, db: Session = Depends(get_db),
                         ctx=Depends(require_partner_admin)):
    """Replace this document's mapping with another's."""
    user, partner = ctx
    with _Refusals(db):
        row = setup.document(db, partner.id, document_id)
        setup.copy_mapping(db, partner.id, setup.document(db, partner.id, body.from_document_id), row)
    _audit(db, user, "document_fields_copied", row.id, {"from": body.from_document_id})
    return _mapping_view(db, partner, row)


# --- the partner's logins --------------------------------------------------------------------

class NewUser(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    email: EmailStr
    mobile: Optional[str] = Field(None, max_length=20)
    role: str = partner_users.USER
    password: str = Field(min_length=8, max_length=72)


class UserChange(BaseModel):
    name: Optional[str] = Field(None, max_length=255)
    mobile: Optional[str] = Field(None, max_length=20)
    role: Optional[str] = None
    is_active: Optional[bool] = None


class TemporaryPassword(BaseModel):
    password: str = Field(min_length=8, max_length=72)


def _person(db: Session, partner, user_id: str) -> User:
    person = db.get(User, user_id)
    if person is None or person.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="User not found.")
    return person


@router.get("/users")
def list_users(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    return [partner_users.view(u) for u in partner_users.everyone(db, ctx[1])]


@router.post("/users", status_code=201)
def add_user(body: NewUser, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """A new portal login. Its password is temporary: the person sets their own
    when they first sign in."""
    user, partner = ctx
    with _Refusals(db):
        person = partner_users.add(db, partner, name=body.name, email=str(body.email), mobile=body.mobile,
                                   role=body.role, password=body.password)
    _audit(db, user, "user_added", person.id, {"email": person.email, "role": body.role})
    db.commit()
    return partner_users.view(person)


@router.patch("/users/{user_id}")
def change_user(user_id: str, body: UserChange, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    values = body.model_dump(exclude_unset=True)
    with _Refusals(db):
        person = partner_users.change(db, _person(db, partner, user_id), values)
    _audit(db, user, "user_changed", person.id, values)
    db.commit()
    return partner_users.view(person)


@router.post("/users/{user_id}/password")
def reset_user_password(user_id: str, body: TemporaryPassword, db: Session = Depends(get_db),
                        ctx=Depends(require_partner_admin)):
    user, partner = ctx
    person = _person(db, partner, user_id)
    with _Refusals(db):
        partner_users.reset_password(person, body.password)
    _audit(db, user, "user_password_reset", person.id)
    db.commit()
    return partner_users.view(person)


# --- API keys ----------------------------------------------------------------------------------

class AllowedIp(BaseModel):
    address: str = Field(max_length=50)
    description: Optional[str] = Field(None, max_length=100)


class NewApiClient(BaseModel):
    software_id: str
    environment: str = UAT
    ips: List[AllowedIp] = []
    webhook_url: Optional[str] = None
    delivery_mode: str = BOTH
    expires_on: Optional[date] = None


class ApiClientChange(BaseModel):
    ips: Optional[List[AllowedIp]] = None
    webhook_url: Optional[str] = None
    delivery_mode: Optional[str] = None
    expires_on: Optional[date] = None
    is_active: Optional[bool] = None


class Regenerate(BaseModel):
    # False when the old secret leaked: it stops at once.
    keep_old: bool = True


def _api_client(db: Session, partner, client_id: int) -> PartnerApiClient:
    client = db.get(PartnerApiClient, client_id)
    if client is None or client.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="API key not found.")
    return client


@router.get("/api-clients")
def list_api_clients(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    rows = (db.query(PartnerApiClient).filter(PartnerApiClient.partner_id == ctx[1].id)
            .order_by(PartnerApiClient.is_active.desc(), PartnerApiClient.id).all())
    return [api_clients.view(db, c) for c in rows]


@router.post("/api-clients", status_code=201)
def add_api_client(body: NewApiClient, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """A key for one software product. Its secrets are in this answer only."""
    user, partner = ctx
    software = db.get(SoftwareProduct, body.software_id)
    if software is None or software.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Software product not found.")
    with _Refusals(db):
        client, secret, webhook_secret = api_clients.create(
            db, partner, software=software, environment=body.environment, ips=[ip.model_dump() for ip in body.ips],
            webhook_url=body.webhook_url, delivery_mode=body.delivery_mode, expires_on=body.expires_on,
            actor_id=user.id)
    _audit(db, user, "api_key_made", client.id, {"client_id": client.client_id})
    db.commit()
    return {**api_clients.view(db, client), "client_secret": secret, "webhook_secret": webhook_secret}


@router.patch("/api-clients/{client_id}")
def change_api_client(client_id: int, body: ApiClientChange, db: Session = Depends(get_db),
                      ctx=Depends(require_partner_admin)):
    user, partner = ctx
    values = body.model_dump(exclude_unset=True)
    if values.get("ips", []) is None:
        values.pop("ips")
    client = _api_client(db, partner, client_id)
    with _Refusals(db):
        api_clients.change(db, client, values, user.id)
    _audit(db, user, "api_key_changed", client.id, {"client_id": client.client_id, "changed": sorted(values)})
    db.commit()
    return api_clients.view(db, client)


@router.post("/api-clients/{client_id}/regenerate")
def regenerate_api_client(client_id: int, body: Optional[Regenerate] = None, db: Session = Depends(get_db),
                          ctx=Depends(require_partner_admin)):
    user, partner = ctx
    client = _api_client(db, partner, client_id)
    secret = api_clients.regenerate(db, client, user.id, keep_old=body.keep_old if body else True)
    _audit(db, user, "api_key_regenerated", client.id, {"client_id": client.client_id})
    db.commit()
    return {**api_clients.view(db, client), "client_secret": secret}


@router.post("/api-clients/{client_id}/webhook-secret")
def new_webhook_secret(client_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    user, partner = ctx
    client = _api_client(db, partner, client_id)
    secret = api_clients.new_webhook_secret(db, client, user.id)
    _audit(db, user, "api_key_webhook_secret_changed", client.id, {"client_id": client.client_id})
    db.commit()
    return {**api_clients.view(db, client), "webhook_secret": secret}


@router.get("/api-clients/{client_id}/log")
def api_client_log(client_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Its last tokens, refusals and changes."""
    client = _api_client(db, ctx[1], client_id)
    rows = (db.query(ApiAuthLog).filter(ApiAuthLog.api_client_id == client.id)
            .order_by(ApiAuthLog.id.desc()).limit(100).all())
    return [{"id": r.id, "at": r.created_at.isoformat(), "event": r.event, "ip": r.request_ip, "reason": r.reason}
            for r in rows]


# --- training the partner's own fields ------------------------------------------------------------

class Force(BaseModel):
    forced: bool


def _training(db: Session, partner, training_id: int) -> FieldTraining:
    t = db.get(FieldTraining, training_id)
    if t is None:
        raise HTTPException(status_code=404, detail="Training not found.")
    with _Refusals(db):
        setup.document(db, partner.id, t.document_id)
    return t


@router.get("/trainings")
def list_trainings(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Each of the partner's own fields on each document that returns it."""
    documents = {d["id"]: d for d in setup.document_views(db, ctx[1].id)}
    rows = (db.query(FieldTraining).filter(FieldTraining.document_id.in_(list(documents) or [0]))
            .order_by(FieldTraining.id).all())
    mapped = {(d, f["code"]) for d in {t.document_id for t in rows}
              for f in setup.mapping_view(db, ctx[1].id, setup.document(db, ctx[1].id, d)) if f["mapped"]}
    db.commit()
    return [{**field_training.view(db, t), "document": documents[t.document_id]["name"],
             "business_type": documents[t.document_id]["business_type_code"]}
            for t in rows if (t.document_id, t.field_code) in mapped]


@router.get("/trainings/{training_id}/samples")
def list_samples(training_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    t = _training(db, ctx[1], training_id)
    rows = (db.query(FieldTrainingSample).filter(FieldTrainingSample.training_id == t.id)
            .order_by(FieldTrainingSample.id.desc()).limit(100).all())
    return [field_training.sample_view(s) for s in rows]


@router.post("/trainings/{training_id}/samples", status_code=201)
def add_sample(training_id: int, file: UploadFile = File(...),
               expected: List[str] = Form(..., description="The right value; for an item field, one for each row"),
               db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """A document with the right value of the field. It is read in the
    background, and the field is measured again."""
    user, partner = ctx
    t = _training(db, partner, training_id)
    values = [" ".join(v.split())[:200] for v in expected]
    if not any(values):
        raise HTTPException(status_code=422, detail="Give the right value as it is printed on the document.")
    data = file.file.read(settings.partner_max_upload_mb * 1024 * 1024 + 1)
    if len(data) > settings.partner_max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"A sample is at most {settings.partner_max_upload_mb} MB.")
    try:
        prepared = intake.prepare(data, file.content_type, file.filename)
    except intake.UploadRejected as exc:
        raise HTTPException(status_code=400, detail=exc.message)
    sample = field_training.add_upload(db, t, prepared, file.filename or prepared.filename, values, user.id)
    _audit(db, user, "training_sample_added", t.id, {"field": t.field_code})
    db.commit()
    sample_id = sample.id
    partner_scans.launch(field_training.run, sample_id)
    return field_training.sample_view(db.get(FieldTrainingSample, sample_id, populate_existing=True))


@router.delete("/trainings/{training_id}/samples/{sample_id}")
def delete_sample(training_id: int, sample_id: int, db: Session = Depends(get_db),
                  ctx=Depends(require_partner_admin)):
    user, partner = ctx
    t = _training(db, partner, training_id)
    sample = db.get(FieldTrainingSample, sample_id)
    if sample is None or sample.training_id != t.id:
        raise HTTPException(status_code=404, detail="Sample not found.")
    field_training.remove(db, sample)
    _audit(db, user, "training_sample_deleted", t.id, {"field": t.field_code})
    db.commit()
    return field_training.view(db, t)


@router.put("/trainings/{training_id}/forced")
def force_training(training_id: int, body: Force, db: Session = Depends(get_db),
                   ctx=Depends(require_partner_admin)):
    """Return the field now, before it has reached its target - or stop doing so."""
    user, partner = ctx
    t = _training(db, partner, training_id)
    t.forced = body.forced
    _audit(db, user, "training_forced", t.id, {"field": t.field_code, "forced": body.forced})
    db.commit()
    return field_training.view(db, t)
