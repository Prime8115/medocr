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
from app.services import analytics, licensing, partners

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
    name: str = Field(min_length=1, max_length=255)


class PartnerChange(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=255)
    is_active: Optional[bool] = None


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
    partner = Partner(name=body.name.strip(), is_active=True, connection={})
    db.add(partner)
    db.flush()
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_created", target=partner.id,
                    detail={"name": partner.name}))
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
    user.partner_id = partner.id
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
    user.partner_id = None
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.partner_admin_revoked",
                    target=partner.id, detail={"user": user.email}))
    db.commit()
    return _with_admins(db, partner)
