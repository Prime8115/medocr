"""ERP partners (docs/PARTNER_TIER.md).

`/v1/partner` is the partner admin's own console: its clients, their ERP
client IDs and connections, and their usage - never their bills.
`/v1/platform/partners` is MediScan's: create partners and name their admins.
"""
from datetime import date
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import func
from sqlalchemy.orm import Session

from app.core.deps import require_partner_admin, require_platform_admin
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.organization import Organization
from app.models.partner import Partner
from app.models.user import User
from app.services import analytics, licensing, partner_setup, partners

router = APIRouter()
platform_router = APIRouter()


def _fail(exc: partners.PartnerError):
    raise HTTPException(status_code=400, detail=str(exc))


# --- the partner admin ------------------------------------------------------

class Receiver(BaseModel):
    url: str = Field(min_length=1, max_length=1000)
    profile: Optional[str] = None
    erp: Optional[str] = None
    rotate_secret: bool = False


class NewClient(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    plan: str = licensing.DEFAULT_PLAN
    workspace_name: Optional[str] = None
    erp_ref: Optional[str] = Field(None, max_length=128)
    admin_email: EmailStr
    admin_password: str = Field(min_length=8)
    connect: bool = True


class ClientChange(BaseModel):
    is_active: Optional[bool] = None


class WorkspaceChange(BaseModel):
    erp_ref: Optional[str] = Field(None, max_length=128)


def _client(db: Session, partner: Partner, org_id: str) -> Organization:
    org = db.get(Organization, org_id)
    if org is None or org.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Client not found.")
    return org


def _audit_shop(org: Organization, fallback: str) -> str:
    return org.workspaces[0].id if org.workspaces else fallback


@router.get("")
def my_partner(ctx=Depends(require_partner_admin)):
    _user, partner = ctx
    return partners.summary(partner)


@router.get("/plans")
def plans(_ctx=Depends(require_partner_admin)):
    """The plans a partner can start a client on. Changing a client's plan
    or validity later stays with MediScan."""
    return licensing.PLANS


@router.put("/receiver")
def set_receiver(body: Receiver, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """The partner's ERP receiver. Every connected client follows a change.
    A new signing secret is shown once."""
    user, partner = ctx
    try:
        url = partners.check_receiver(body.url)
    except partners.PartnerError as exc:
        _fail(exc)
    partner.connection = {"url": url, "profile": body.profile or None, "erp": body.erp or "other"}
    shown = None
    if body.rotate_secret or not partner.secret_ref:
        partner.secret_ref = shown = partners.new_secret()
    try:
        updated = partners.refresh_connections(db, partner, user.id)
    except partners.PartnerError as exc:
        db.rollback()
        _fail(exc)
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="partner.receiver_set", target=partner.id,
                    detail={"url": url, "secret_rotated": bool(shown), "connections_updated": updated}))
    db.commit()
    return {**partners.summary(partner), "secret": shown, "connections_updated": updated}


@router.get("/clients")
def list_clients(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    _user, partner = ctx
    return [partners.client_row(db, partner, org) for org in partners.clients(db, partner)]


@router.post("/clients", status_code=201)
def create_client(body: NewClient, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Onboard a client: its organisation, first workspace and admin - and,
    when the partner's receiver is set, its connection to the partner's ERP."""
    user, partner = ctx
    try:
        org = partners.create_org(db, name=body.name, plan=body.plan, valid_until=None,
                                  workspace_name=body.workspace_name, admin_email=str(body.admin_email),
                                  admin_password=body.admin_password, actor_id=user.id,
                                  action="partner.client_created", partner_id=partner.id, erp_ref=body.erp_ref)
        db.flush()
        db.refresh(org)
        if body.connect and (partner.connection or {}).get("url"):
            for shop in org.workspaces:
                partners.connect_workspace(db, partner, shop, user.id)
    except partners.PartnerError as exc:
        db.rollback()
        _fail(exc)
    db.commit()
    db.refresh(org)
    return partners.client_row(db, partner, org)


# --- software products and the structure of each client (docs/HIERARCHY.md) -----------

class SoftwareIn(BaseModel):
    business_type_id: Optional[int] = None
    code: Optional[str] = Field(None, max_length=64)
    name: Optional[str] = Field(None, max_length=255)
    description: Optional[str] = Field(None, max_length=2000)
    is_active: Optional[bool] = None


class ClientSoftwareIn(BaseModel):
    software_ids: List[str] = []


class ClientCompanyIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    gstin: Optional[str] = Field(None, max_length=20)
    pan: Optional[str] = Field(None, max_length=12)
    address: Optional[str] = Field(None, max_length=2000)


class ClientLocationIn(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    company_id: Optional[str] = None
    erp_ref: Optional[str] = Field(None, max_length=128)


def _hierarchy_fail(exc):
    raise HTTPException(status_code=422, detail=str(exc))


def _business_type(db: Session, partner: Partner, type_id: Optional[int]) -> Optional[int]:
    try:
        return partner_setup.software_type(db, partner, type_id)
    except partner_setup.SetupError as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc))


def _software(db: Session, partner: Partner, software_id: str):
    from app.models.hierarchy import SoftwareProduct

    product = db.get(SoftwareProduct, software_id)
    if product is None or product.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="Software product not found.")
    return product


@router.get("/software")
def list_software(db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """The partner's software products, with how many clients use each."""
    from app.models.hierarchy import ClientSoftware, SoftwareProduct
    from app.services.hierarchy import software_view

    _user, partner = ctx
    counts = dict(db.query(ClientSoftware.software_id, func.count(ClientSoftware.id))
                  .group_by(ClientSoftware.software_id).all())
    products = (db.query(SoftwareProduct).filter(SoftwareProduct.partner_id == partner.id)
                .order_by(SoftwareProduct.name).all())
    return [software_view(p, counts.get(p.id, 0)) for p in products]


@router.post("/software", status_code=201)
def add_software(body: SoftwareIn, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    from app.models.hierarchy import SoftwareProduct
    from app.services.hierarchy import HierarchyError, check_code, clean, software_view

    user, partner = ctx
    try:
        code = check_code(body.code or body.name or "")
        name = clean(body.name) or code
    except HierarchyError as exc:
        _hierarchy_fail(exc)
    if db.query(SoftwareProduct).filter(SoftwareProduct.partner_id == partner.id,
                                        SoftwareProduct.code == code).first():
        raise HTTPException(status_code=409, detail=f"There is already a software product with code {code}.")
    product = SoftwareProduct(number=partner_setup.next_number(db, SoftwareProduct),
                              business_type_id=_business_type(db, partner, body.business_type_id),
                              partner_id=partner.id, code=code, name=name,
                              description=clean(body.description), is_active=True)
    db.add(product)
    db.flush()
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="partner.software_added", target=product.id,
                    detail={"code": code, "name": name}))
    db.commit()
    return software_view(product, 0)


@router.patch("/software/{software_id}")
def change_software(software_id: str, body: SoftwareIn, db: Session = Depends(get_db),
                    ctx=Depends(require_partner_admin)):
    """Rename, describe, or switch a product off. Its code stays: integrations use it."""
    from app.services.hierarchy import HierarchyError, clean, software_view

    user, partner = ctx
    product = _software(db, partner, software_id)
    given = body.model_fields_set
    if "code" in given and body.code and body.code.strip().upper() != product.code:
        raise HTTPException(status_code=422, detail="A product's code cannot change; integrations use it.")
    if "name" in given:
        name = clean(body.name)
        if not name:
            _hierarchy_fail(HierarchyError("A software product needs a name."))
        product.name = name
    if "description" in given:
        product.description = clean(body.description)
    if "business_type_id" in given:
        product.business_type_id = _business_type(db, partner, body.business_type_id)
    if "is_active" in given and body.is_active is not None:
        product.is_active = bool(body.is_active)
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="partner.software_changed", target=product.id,
                    detail={k: getattr(product, k) for k in ("name", "is_active")}))
    db.commit()
    return software_view(product)


@router.put("/clients/{org_id}/software")
def set_client_software(org_id: str, body: ClientSoftwareIn, db: Session = Depends(get_db),
                        ctx=Depends(require_partner_admin)):
    """The software this client uses: exactly the products listed."""
    from app.services.hierarchy import HierarchyError, set_client_software as assign

    user, partner = ctx
    org = _client(db, partner, org_id)
    try:
        ids = assign(db, partner.id, org, body.software_ids)
    except HierarchyError as exc:
        _hierarchy_fail(exc)
    db.add(AuditLog(shop_id=_audit_shop(org, user.shop_id), actor_id=user.id, action="partner.client_software_set",
                    target=org.id, detail={"software_ids": ids}))
    db.commit()
    db.refresh(org)
    return partners.client_row(db, partner, org)


@router.post("/clients/{org_id}/companies", status_code=201)
def add_client_company(org_id: str, body: ClientCompanyIn, db: Session = Depends(get_db),
                       ctx=Depends(require_partner_admin)):
    from app.models.hierarchy import Company
    from app.services.hierarchy import HierarchyError, change_company

    user, partner = ctx
    org = _client(db, partner, org_id)
    company = Company(org_id=org.id, name="", is_active=True)
    try:
        change_company(company, **body.model_dump(), is_active=None, given={"name", "gstin", "pan", "address"})
    except HierarchyError as exc:
        _hierarchy_fail(exc)
    db.add(company)
    db.flush()
    db.add(AuditLog(shop_id=_audit_shop(org, user.shop_id), actor_id=user.id, action="partner.company_added",
                    target=company.id, detail={"org": org.id, "name": company.name}))
    db.commit()
    db.refresh(org)
    return partners.client_row(db, partner, org)


@router.post("/clients/{org_id}/workspaces", status_code=201)
def add_client_location(org_id: str, body: ClientLocationIn, db: Session = Depends(get_db),
                        ctx=Depends(require_partner_admin)):
    """A new location (workspace) for a client, under one of its companies,
    within its plan - and connected to the partner's ERP when the receiver is set."""
    from app.models.shop import Shop
    from app.services.hierarchy import HierarchyError, company_of_org

    user, partner = ctx
    org = _client(db, partner, org_id)
    try:
        licensing.check_can_add_workspace(db, org)
    except licensing.LicenceError as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    try:
        company = company_of_org(db, org, body.company_id)
    except HierarchyError as exc:
        _hierarchy_fail(exc)
    shop = Shop(name=body.name.strip(), org_id=org.id, company_id=company.id,
                erp_ref=(body.erp_ref or "").strip() or None)
    db.add(shop)
    db.flush()
    if (partner.connection or {}).get("url"):
        try:
            partners.connect_workspace(db, partner, shop, user.id)
        except partners.PartnerError as exc:
            db.rollback()
            _fail(exc)
    db.add(AuditLog(shop_id=shop.id, actor_id=user.id, action="partner.workspace_added", target=shop.id,
                    detail={"org": org.id, "name": shop.name, "company_id": company.id}))
    db.commit()
    db.refresh(org)
    return partners.client_row(db, partner, org)


@router.patch("/clients/{org_id}")
def change_client(org_id: str, body: ClientChange, db: Session = Depends(get_db),
                  ctx=Depends(require_partner_admin)):
    """Suspend or reactivate a client. Plans and validity stay with MediScan."""
    user, partner = ctx
    org = _client(db, partner, org_id)
    if body.is_active is not None and body.is_active != org.is_active:
        org.is_active = body.is_active
        db.add(AuditLog(shop_id=_audit_shop(org, user.shop_id), actor_id=user.id, action="partner.client_changed",
                        target=org.id, detail={"is_active": body.is_active, "partner": partner.id}))
    db.commit()
    return partners.client_row(db, partner, org)


@router.patch("/clients/{org_id}/workspaces/{workspace_id}")
def change_workspace(org_id: str, workspace_id: str, body: WorkspaceChange, db: Session = Depends(get_db),
                     ctx=Depends(require_partner_admin)):
    """Set a workspace's ERP client ID. A connected workspace's receiver
    follows it."""
    user, partner = ctx
    org = _client(db, partner, org_id)
    shop = next((s for s in org.workspaces if s.id == workspace_id), None)
    if shop is None:
        raise HTTPException(status_code=404, detail="Workspace not found.")
    old = shop.erp_ref
    shop.erp_ref = (body.erp_ref or "").strip() or None
    try:
        if partners.partner_connection(db, partner, shop) is not None:
            partners.connect_workspace(db, partner, shop, user.id)
    except partners.PartnerError as exc:
        db.rollback()
        _fail(exc)
    db.add(AuditLog(shop_id=shop.id, actor_id=user.id, action="partner.erp_ref_set", target=shop.id,
                    detail={"from": old, "to": shop.erp_ref, "partner": partner.id}))
    db.commit()
    return partners.client_row(db, partner, org)


@router.post("/clients/{org_id}/connect")
def connect_client(org_id: str, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """Connect every workspace of a client to the partner's ERP receiver."""
    user, partner = ctx
    org = _client(db, partner, org_id)
    try:
        for shop in org.workspaces:
            partners.connect_workspace(db, partner, shop, user.id)
    except partners.PartnerError as exc:
        db.rollback()
        _fail(exc)
    db.commit()
    return partners.client_row(db, partner, org)


@router.get("/analytics")
def partner_analytics(days: Optional[int] = Query(None, ge=1, le=analytics.MAX_DAYS),
                      start: Optional[date] = Query(None, alias="from"), end: Optional[date] = Query(None, alias="to"),
                      db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    """The partner's clients: overall totals and one line per client."""
    _user, partner = ctx
    try:
        p = analytics.period(days, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return analytics.partner_report(db, partner, p)


# --- MediScan's platform admin ---------------------------------------------

class NewPartner(BaseModel):
    """Partner registration: the partner, who to talk to, and - optionally -
    its first admin, an existing user or a new login made here."""
    name: str = Field(min_length=1, max_length=255)
    code: Optional[str] = Field(None, max_length=40)
    contact_person: Optional[str] = Field(None, max_length=255)
    email: Optional[EmailStr] = None
    mobile: Optional[str] = Field(None, max_length=20)
    admin_email: Optional[EmailStr] = None
    admin_password: Optional[str] = Field(None, min_length=8)


class PartnerChange(BaseModel):
    # MediScan's people check what automatic rechecks leave in doubt.
    review_enabled: Optional[bool] = None
    code: Optional[str] = Field(None, max_length=40)
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    is_active: Optional[bool] = None
    contact_person: Optional[str] = Field(None, max_length=255)
    email: Optional[EmailStr] = None
    mobile: Optional[str] = Field(None, max_length=20)


def _mobile(value: Optional[str]) -> Optional[str]:
    import re

    text = " ".join(str(value or "").split()) or None
    if text and not re.fullmatch(r"\+?[0-9 -]{6,20}", text):
        raise HTTPException(status_code=422, detail=f"Not a phone number: {text}")
    return text


def _partner_code(db: Session, value: Optional[str], but: Optional[str] = None) -> Optional[str]:
    if not (value or "").strip():
        return None
    try:
        code = partner_setup.clean_code(value, 20)
    except partner_setup.SetupError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    if db.query(Partner.id).filter(Partner.code == code, Partner.id != (but or "")).first():
        raise HTTPException(status_code=409, detail=f"Another partner has the code {code}.")
    return code


class AdminGrant(BaseModel):
    email: EmailStr


def _partner(db: Session, partner_id: str) -> Partner:
    partner = db.get(Partner, partner_id)
    if partner is None:
        raise HTTPException(status_code=404, detail="Partner not found.")
    return partner


def _with_admins(db: Session, partner: Partner) -> dict:
    admins: List[User] = db.query(User).filter(User.partner_id == partner.id).order_by(User.email).all()
    return {**partners.summary(partner), "admins": [{"id": u.id, "email": u.email} for u in admins]}


@platform_router.get("")
def list_partners(db: Session = Depends(get_db), _: User = Depends(require_platform_admin)):
    return [_with_admins(db, p) for p in db.query(Partner).order_by(Partner.name).all()]


@platform_router.post("", status_code=201)
def create_partner(body: NewPartner, db: Session = Depends(get_db), me: User = Depends(require_platform_admin)):
    partner = Partner(number=partner_setup.next_number(db, Partner), code=_partner_code(db, body.code),
                      name=body.name.strip(), is_active=True, connection={},
                      contact_person=" ".join((body.contact_person or "").split()) or None,
                      email=str(body.email).lower() if body.email else None, mobile=_mobile(body.mobile))
    db.add(partner)
    db.flush()
    admin = None
    if body.admin_email:
        email = str(body.admin_email).strip().lower()
        admin = db.query(User).filter(func.lower(User.email) == email).first()
        if admin is None:
            if not body.admin_password:
                db.rollback()
                raise HTTPException(status_code=422, detail="No user with this email: give a password to make one.")
            # The admin's own login: an organisation of their own, as every user has.
            try:
                org = partners.create_org(db, name=partner.name, plan=licensing.DEFAULT_PLAN, valid_until=None,
                                          workspace_name=None, admin_email=email, admin_password=body.admin_password,
                                          actor_id=me.id, action="platform.partner_admin_created")
            except partners.PartnerError as exc:
                db.rollback()
                _fail(exc)
            db.flush()
            admin = db.query(User).filter(User.org_id == org.id).first()
            admin.must_change_password = True
        elif admin.partner_id and admin.partner_id != partner.id:
            db.rollback()
            raise HTTPException(status_code=409, detail="This user already administers another partner.")
        admin.partner_id, admin.partner_role = partner.id, "admin"
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_created", target=partner.id,
                    detail={"name": partner.name, "admin": admin.email if admin else None}))
    db.commit()
    return _with_admins(db, partner)


@platform_router.patch("/{partner_id}")
def change_partner(partner_id: str, body: PartnerChange, db: Session = Depends(get_db),
                   me: User = Depends(require_platform_admin)):
    partner = _partner(db, partner_id)
    changed = {}
    if body.name is not None and body.name.strip() != partner.name:
        changed["name"] = [partner.name, body.name.strip()]
        partner.name = body.name.strip()
    if body.is_active is not None and body.is_active != partner.is_active:
        changed["is_active"] = body.is_active
        partner.is_active = body.is_active
    if body.review_enabled is not None and body.review_enabled != partner.review_enabled:
        changed["review_enabled"] = partner.review_enabled = body.review_enabled
        if not body.review_enabled:
            from app.services import scan_reviews

            db.commit()
            changed["rechecks_finished"] = scan_reviews.nobody_there(db, partner)
    given = body.model_fields_set
    if "code" in given:
        changed["code"] = partner.code = _partner_code(db, body.code, but=partner.id)
    if "contact_person" in given:
        changed["contact_person"] = partner.contact_person = " ".join((body.contact_person or "").split()) or None
    if "email" in given:
        changed["email"] = partner.email = str(body.email).lower() if body.email else None
    if "mobile" in given:
        changed["mobile"] = partner.mobile = _mobile(body.mobile)
    if changed:
        db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_changed",
                        target=partner.id, detail=changed))
    db.commit()
    return _with_admins(db, partner)


@platform_router.post("/{partner_id}/admins")
def grant_admin(partner_id: str, body: AdminGrant, db: Session = Depends(get_db),
                me: User = Depends(require_platform_admin)):
    """Make an existing user an admin of the partner. They keep their own
    organisation and workspaces."""
    partner = _partner(db, partner_id)
    user = db.query(User).filter(func.lower(User.email) == str(body.email).strip().lower()).first()
    if user is None:
        raise HTTPException(status_code=404, detail="No user with this email. They register first.")
    if user.partner_id and user.partner_id != partner.id:
        raise HTTPException(status_code=409, detail="This user already administers another partner.")
    user.partner_id, user.partner_role = partner.id, "admin"
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_admin_granted",
                    target=partner.id, detail={"user": user.email}))
    db.commit()
    return _with_admins(db, partner)


@platform_router.delete("/{partner_id}/admins/{user_id}")
def revoke_admin(partner_id: str, user_id: str, db: Session = Depends(get_db),
                 me: User = Depends(require_platform_admin)):
    partner = _partner(db, partner_id)
    user = db.get(User, user_id)
    if user is None or user.partner_id != partner.id:
        raise HTTPException(status_code=404, detail="This user is not an admin of the partner.")
    if user.partner_only:
        user.is_active = False   # a login that was only for this partner's portal
    else:
        user.partner_id = user.partner_role = None
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_admin_revoked",
                    target=partner.id, detail={"user": user.email}))
    db.commit()
    return _with_admins(db, partner)
