"""The partner's portal: business types, documents, their fields, and the
partner's own logins (docs/PARTNER_API.md). Admins change them; any of the
partner's logins may look at the business types and documents."""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy.orm import Session

from app.core.deps import require_partner_admin, require_partner_user
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.user import User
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
