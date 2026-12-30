"""Field settings (docs/FIELD_SETTINGS.md).

- `/v1/platform/fields`: MediScan's Field Master - built-in fields and custom
  fields for everyone.
- `/v1/partner/fields`: the Field Master as a partner sees it, plus its own
  custom fields; `/v1/partner/software/{id}/fields` its software defaults;
  `/v1/partner/clients/{org}/software/{id}/fields` a client's overrides.
- `/v1/org/field-settings`: what applies to the caller's organisation.
"""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_partner_admin, require_platform_admin
from app.database import get_db
from app.models.field_config import FieldDefinition
from app.models.hierarchy import ClientSoftware, SoftwareProduct
from app.models.organization import Organization
from app.models.user import User
from app.services import field_config, partner_setup

platform_router = APIRouter()
partner_router = APIRouter()
org_router = APIRouter()


class FieldIn(BaseModel):
    code: Optional[str] = Field(None, max_length=64, examples=["purchase_order_number"])
    name: Optional[str] = Field(None, max_length=255, examples=["Purchase Order Number"])
    field_type: Optional[str] = Field(None, pattern="^(header|detail)$")
    data_type: Optional[str] = Field(None, pattern="^(string|number|decimal|date|boolean)$")
    description: Optional[str] = Field(None, max_length=2000)
    aliases: Optional[List[str]] = Field(None, examples=[["PO No.", "P.O. Number", "Order Ref."]])
    sample_values: Optional[List[str]] = Field(None, examples=[["PO-2026-1052"]])
    default_requirement: Optional[str] = Field(None, pattern="^(mandatory|optional)$")
    is_active: Optional[bool] = None
    api_name: Optional[str] = Field(None, max_length=64, examples=["DrugLicenceNo"])
    validation_rule: Optional[str] = Field(None, max_length=200, examples=["^[A-Z]{2}-\\d{4,8}$"])


class NewPartnerField(FieldIn):
    # Documents (their numbers) that return the new field from the start, optional.
    map_to: List[int] = []


class SettingIn(BaseModel):
    code: str
    enabled: Optional[bool] = None
    requirement: Optional[str] = Field(None, pattern="^(mandatory|optional)$")
    reset: bool = False


class SettingsIn(BaseModel):
    fields: List[SettingIn]


def _refuse(exc: field_config.FieldConfigError):
    raise HTTPException(status_code=422, detail=str(exc))


def _values(body: FieldIn) -> dict:
    return body.model_dump(exclude_unset=True)


# --- MediScan's Field Master -------------------------------------------------------

@platform_router.get("")
def platform_fields(db: Session = Depends(get_db), _: User = Depends(require_platform_admin)):
    rows = [field_config.field_view(f) for f in field_config.fields_visible(db, None)]
    db.commit()
    return rows


@platform_router.post("", status_code=201)
def platform_add_field(body: FieldIn, db: Session = Depends(get_db), me: User = Depends(require_platform_admin)):
    try:
        field = field_config.create_field(db, _values(body), None, me.id)
    except field_config.FieldConfigError as exc:
        _refuse(exc)
    db.commit()
    return field_config.field_view(field)


@platform_router.patch("/{field_id}")
def platform_change_field(field_id: str, body: FieldIn, db: Session = Depends(get_db),
                          me: User = Depends(require_platform_admin)):
    field = db.get(FieldDefinition, field_id)
    if field is None or field.partner_id is not None:
        raise HTTPException(status_code=404, detail="Field not found.")
    try:
        field_config.change_field(db, field, _values(body), me.id)
    except field_config.FieldConfigError as exc:
        _refuse(exc)
    db.commit()
    return field_config.field_view(field)


# --- a partner's fields, software defaults and client overrides ------------------------

@partner_router.get("/fields")
def partner_fields(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    _user, partner = ctx
    rows = [field_config.field_view(f) for f in field_config.fields_visible(db, partner.id)]
    db.commit()
    return rows


@partner_router.post("/fields", status_code=201)
def partner_add_field(body: NewPartnerField, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """A field of the partner's own, for its software and clients only."""
    user, partner = ctx
    try:
        field = field_config.create_field(db, body.model_dump(exclude_unset=True, exclude={"map_to"}), partner.id,
                                          user.id)
        for document_id in dict.fromkeys(body.map_to):
            partner_setup.map_field(db, partner.id, partner_setup.document(db, partner.id, document_id), field.code)
    except field_config.FieldConfigError as exc:
        _refuse(exc)
    except partner_setup.SetupError as exc:
        db.rollback()
        raise HTTPException(status_code=exc.status, detail=str(exc))
    db.commit()
    return field_config.field_view(field)


@partner_router.patch("/fields/{field_id}")
def partner_change_field(field_id: str, body: FieldIn, db: Session = Depends(get_db),
                         ctx=Depends(require_partner_admin)):
    user, partner = ctx
    field = db.get(FieldDefinition, field_id)
    if field is None or field.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Field not found among your own fields.")
    try:
        field_config.change_field(db, field, _values(body), user.id)
    except field_config.FieldConfigError as exc:
        _refuse(exc)
    db.commit()
    return field_config.field_view(field)


def _software(db: Session, partner, software_id: str) -> SoftwareProduct:
    product = db.get(SoftwareProduct, software_id)
    if product is None or product.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Software product not found.")
    return product


@partner_router.get("/software/{software_id}/fields")
def software_fields(software_id: str, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Every field with the Field Master default and this software's setting."""
    _user, partner = ctx
    product = _software(db, partner, software_id)
    rows = field_config.software_rows(db, product)
    db.commit()
    return {"software": {"id": product.id, "code": product.code, "name": product.name}, "fields": rows}


@partner_router.put("/software/{software_id}/fields")
def set_software_fields(software_id: str, body: SettingsIn, db: Session = Depends(get_db),
                        ctx=Depends(require_partner_admin)):
    """Set fields enabled or disabled, mandatory or optional, for every client
    of this software (fields a client overrode keep the client's setting).
    `reset` returns a field to the Field Master default."""
    user, partner = ctx
    product = _software(db, partner, software_id)
    try:
        field_config.set_software(db, product, [c.model_dump() for c in body.fields], user.id)
    except field_config.FieldConfigError as exc:
        db.rollback()
        _refuse(exc)
    db.commit()
    return {"software": {"id": product.id, "code": product.code, "name": product.name},
            "fields": field_config.software_rows(db, product)}


@partner_router.get("/software/{software_id}/fields/history")
def software_fields_history(software_id: str, limit: int = Query(100, ge=1, le=500), db: Session = Depends(get_db),
                            ctx=Depends(require_partner_admin)):
    _user, partner = ctx
    product = _software(db, partner, software_id)
    return field_config.history(db, software_id=product.id, org_id=None, limit=limit)


def _client_software(db: Session, partner, org_id: str, software_id: str):
    org = db.get(Organization, org_id)
    if org is None or org.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Client not found.")
    product = _software(db, partner, software_id)
    if not db.query(ClientSoftware).filter(ClientSoftware.org_id == org.id,
                                           ClientSoftware.software_id == product.id).first():
        raise HTTPException(status_code=409, detail=f"{org.name} does not use {product.name}. Tick it first.")
    return org, product


@partner_router.get("/clients/{org_id}/software/{software_id}/fields")
def client_fields(org_id: str, software_id: str, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Every field: the software default, this client's override, and the result."""
    _user, partner = ctx
    org, product = _client_software(db, partner, org_id, software_id)
    rows = field_config.client_rows(db, org.id, product)
    db.commit()
    return {"client": {"id": org.id, "name": org.name},
            "software": {"id": product.id, "code": product.code, "name": product.name}, "fields": rows}


@partner_router.put("/clients/{org_id}/software/{software_id}/fields")
def set_client_fields(org_id: str, body: SettingsIn, software_id: str, db: Session = Depends(get_db),
                      ctx=Depends(require_partner_admin)):
    """Override fields for this client. `reset`, or neither part given, takes a
    field back to the software default."""
    user, partner = ctx
    org, product = _client_software(db, partner, org_id, software_id)
    try:
        field_config.set_client(db, org.id, product, [c.model_dump() for c in body.fields], user.id)
    except field_config.FieldConfigError as exc:
        db.rollback()
        _refuse(exc)
    db.commit()
    return {"client": {"id": org.id, "name": org.name},
            "software": {"id": product.id, "code": product.code, "name": product.name},
            "fields": field_config.client_rows(db, org.id, product)}


@partner_router.get("/clients/{org_id}/software/{software_id}/fields/history")
def client_fields_history(org_id: str, software_id: str, limit: int = Query(100, ge=1, le=500),
                          db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    _user, partner = ctx
    org, product = _client_software(db, partner, org_id, software_id)
    return field_config.history(db, software_id=product.id, org_id=org.id, limit=limit)


# --- what applies to an organisation ----------------------------------------------------

@org_router.get("/field-settings")
def my_field_settings(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """For each software this organisation uses, the fields it gets and which are mandatory."""
    from app.services.hierarchy import software_of_client

    org = db.get(Organization, user.org_id) if user.org_id else None
    if org is None:
        return []
    out = []
    for product in software_of_client(db, org):
        rows = field_config.client_rows(db, org.id, product)
        out.append({"software": {"id": product.id, "code": product.code, "name": product.name},
                    "fields": [{k: r[k] for k in ("code", "name", "field_type", "data_type", "is_builtin", "effective")}
                               for r in rows]})
    db.commit()
    return out
