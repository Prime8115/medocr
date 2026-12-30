"""ERP partners and their clients (models/partner.py, docs/PARTNER_TIER.md).

A partner - SohamERP, say - brings many client companies. Each client is an
ordinary organisation with its own workspaces, users, bills and licence; the
partner only gains a way to onboard them, give each workspace its ERP client
ID, connect them all to its one receiver, and follow their usage.
"""
import secrets
from datetime import date
from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import hash_password
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.organization import Organization
from app.models.partner import Partner
from app.models.shop import Shop
from app.models.user import User
from app.services import licensing
from app.services.connectors.webhook import WebhookURLError, check_webhook_url


class PartnerError(ValueError):
    """Something the partner asked for that cannot be done, said plainly."""


def new_secret() -> str:
    return secrets.token_urlsafe(32)


def create_org(db: Session, *, name: str, plan: str, valid_until: Optional[date], workspace_name: Optional[str],
               admin_email: str, admin_password: str, actor_id: str, action: str,
               partner_id: Optional[str] = None, erp_ref: Optional[str] = None) -> Organization:
    """A new organisation with its first workspace and its admin. Used by
    MediScan's platform admin and by a partner onboarding a client."""
    if plan not in licensing.PLANS:
        raise PartnerError(f"Unknown plan. Plans: {', '.join(licensing.PLANS)}.")
    email = admin_email.strip().lower()
    if db.query(User).filter(func.lower(User.email) == email).first():
        raise PartnerError("This email is already in use.")
    org = Organization(name=name.strip(), plan=plan, valid_until=valid_until, is_active=True, partner_id=partner_id)
    db.add(org)
    db.flush()
    from app.services.hierarchy import first_company

    shop = Shop(name=(workspace_name or name).strip(), org_id=org.id, erp_ref=(erp_ref or "").strip() or None,
                company_id=first_company(db, org).id)
    db.add(shop)
    db.flush()
    admin = User(email=email, hashed_password=hash_password(admin_password), role=licensing.ADMIN,
                 org_id=org.id, shop_id=shop.id, is_active=True)
    db.add(admin)
    db.flush()
    licensing.set_workspaces(db, admin, [shop.id])
    db.add(AuditLog(shop_id=shop.id, actor_id=actor_id, action=action, target=org.id,
                    detail={"name": org.name, "plan": org.plan, "admin": email, "partner": partner_id}))
    return org


def check_receiver(url: str) -> str:
    """The partner's receiver URL, checked as any webhook's is. Its
    placeholders are filled in with harmless values for the check."""
    probe = url.replace("{erp_ref}", "x").replace("{workspace_id}", "x")
    try:
        check_webhook_url(probe, allow_private=settings.webhook_allow_private_hosts)
    except WebhookURLError as exc:
        raise PartnerError(str(exc))
    return url.strip()


def client_url(partner: Partner, shop: Shop) -> str:
    """The partner's receiver for one workspace: {erp_ref} and {workspace_id}
    filled in, so the ERP can tell its clients apart by address as well as by
    the payload."""
    url = ((partner.connection or {}).get("url") or "").strip()
    if not url:
        raise PartnerError("Set the partner's ERP receiver URL first.")
    if "{erp_ref}" in url and not shop.erp_ref:
        raise PartnerError(f"Workspace '{shop.name}' has no ERP client ID yet; its receiver URL needs one.")
    return url.replace("{erp_ref}", shop.erp_ref or "").replace("{workspace_id}", shop.id)


def partner_connection(db: Session, partner: Partner, shop: Shop) -> Optional[Connector]:
    """The workspace's live connection to this partner's receiver, if any."""
    webhooks = (db.query(Connector)
                .filter(Connector.shop_id == shop.id, Connector.type == "webhook", Connector.removed_at.is_(None))
                .all())
    return next((c for c in webhooks if (c.config or {}).get("partner_id") == partner.id), None)


def connect_workspace(db: Session, partner: Partner, shop: Shop, actor_id: str) -> Connector:
    """Connect one client workspace to the partner's ERP receiver - or bring
    its existing partner connection up to date. One signing secret for all
    of the partner's clients; the payload's workspace block says whose bill."""
    if not partner.secret_ref:
        raise PartnerError("The partner has no signing secret yet.")
    url = check_receiver(client_url(partner, shop))
    profile = (partner.connection or {}).get("profile")
    config = {"url": url, "erp": (partner.connection or {}).get("erp") or "other", "partner_id": partner.id}
    if profile:
        config["profile"] = profile
    connector = partner_connection(db, partner, shop)
    if connector is None:
        connector = Connector(shop_id=shop.id, type="webhook", name=partner.name, config=config,
                              secret_ref=partner.secret_ref, enabled=True)
        db.add(connector)
        db.flush()
        action = "connector.created"
    else:
        connector.config, connector.secret_ref, connector.enabled = config, partner.secret_ref, True
        action = "connector.updated"
    db.add(AuditLog(shop_id=shop.id, actor_id=actor_id, action=action, target=connector.id,
                    detail={"partner": partner.id}))
    return connector


def refresh_connections(db: Session, partner: Partner, actor_id: str) -> int:
    """After the partner's URL or secret changes: every client workspace
    already connected follows it. Returns how many were updated."""
    updated = 0
    for org in partner.organizations:
        for shop in org.workspaces:
            if partner_connection(db, partner, shop) is not None:
                connect_workspace(db, partner, shop, actor_id)
                updated += 1
    return updated


def client_row(db: Session, partner: Partner, org: Organization) -> dict:
    """One client as its partner sees it: licence, and each workspace's ERP
    client ID and connection. Never its bills."""
    row = licensing.summary(db, org)
    row["created_at"] = org.created_at.isoformat() if org.created_at else None
    admin = (db.query(User).filter(User.org_id == org.id, User.role == licensing.ADMIN)
             .order_by(User.created_at).first())
    row["admin_email"] = admin.email if admin else None
    row["workspaces"] = [{
        "id": shop.id, "name": shop.name, "erp_ref": shop.erp_ref, "company_id": shop.company_id,
        "connected": partner_connection(db, partner, shop) is not None,
    } for shop in sorted(org.workspaces, key=lambda s: s.name or "")]
    from app.services.hierarchy import companies_view, software_of_client

    row["software_ids"] = [p.id for p in software_of_client(db, org)]
    row["companies"] = [{k: c[k] for k in ("id", "name", "gstin", "is_active")} for c in companies_view(db, org)]
    return row


def clients(db: Session, partner: Partner) -> List[Organization]:
    return (db.query(Organization).filter(Organization.partner_id == partner.id)
            .order_by(Organization.name).all())


def summary(partner: Partner) -> dict:
    connection = partner.connection or {}
    return {"id": partner.id, "number": partner.number, "code": partner.code, "name": partner.name, "is_active": bool(partner.is_active),
            "contact_person": partner.contact_person, "email": partner.email, "mobile": partner.mobile,
            "review_enabled": bool(partner.review_enabled), "receiver_url": connection.get("url"), "profile": connection.get("profile"),
            "has_secret": bool(partner.secret_ref), "clients": len(partner.organizations)}
