"""The people of a partner who sign in to its portal: admins, who change its
setup, and users, who only look at the dashboard and its documents."""
from __future__ import annotations

from typing import List, Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models.organization import Organization
from app.models.partner import Partner
from app.models.shop import Shop
from app.models.user import User
from app.services import licensing, logins
from app.services.partner_setup import SetupError

ADMIN, USER = "admin", "user"


def role_of(user: User) -> str:
    return USER if user.partner_role == USER else ADMIN


def view(user: User) -> dict:
    return {"id": user.id, "name": user.name, "email": user.email, "mobile": user.mobile, "role": role_of(user),
            "is_active": bool(user.is_active), "must_change_password": bool(user.must_change_password),
            "locked": logins.locked(user), "portal_only": bool(user.partner_only),
            "last_login_at": logins.aware(user.last_login_at).isoformat() if user.last_login_at else None}


def everyone(db: Session, partner: Partner) -> List[User]:
    return db.query(User).filter(User.partner_id == partner.id).order_by(User.email).all()


def portal_shop(db: Session, partner: Partner) -> Shop:
    """Every login belongs to a workspace. The portal's own logins share one
    that holds no bills, made the first time it is needed."""
    shop = db.get(Shop, partner.portal_shop_id) if partner.portal_shop_id else None
    if shop is None:
        name = f"{partner.name} portal"
        org = Organization(name=name[:255], plan=licensing.DEFAULT_PLAN, is_active=True)
        db.add(org)
        db.flush()
        shop = Shop(name=name[:255], org_id=org.id)
        db.add(shop)
        db.flush()
        partner.portal_shop_id = shop.id
        db.flush()
    return shop


def _mobile(db: Session, value: Optional[str], but: Optional[str] = None) -> Optional[str]:
    try:
        mobile = logins.clean_mobile(value)
    except ValueError as exc:
        raise SetupError(str(exc))
    if mobile and db.query(User.id).filter(User.mobile == mobile, User.id != (but or "")).first():
        raise SetupError("This mobile number is already in use.", 409)
    return mobile


def _role(value: Optional[str]) -> str:
    if value not in (ADMIN, USER):
        raise SetupError("A role is admin or user.")
    return value


def add(db: Session, partner: Partner, *, name: str, email: str, mobile: Optional[str], role: str,
        password: str) -> User:
    name = " ".join(str(name or "").split())
    if not name:
        raise SetupError("A user needs a name.")
    email = email.strip().lower()
    if db.query(User.id).filter(func.lower(User.email) == email).first():
        raise SetupError("This email is already in use.", 409)
    shop = portal_shop(db, partner)
    user = User(email=email, name=name[:255], mobile=_mobile(db, mobile), role=licensing.MEMBER, shop_id=shop.id,
                org_id=shop.org_id, partner_id=partner.id, partner_role=_role(role), partner_only=True,
                is_active=True, hashed_password="")
    logins.set_password(user, password, temporary=True)
    db.add(user)
    db.flush()
    licensing.set_workspaces(db, user, [shop.id])
    return user


def _other_admins(db: Session, user: User) -> int:
    return sum(1 for u in db.query(User).filter(User.partner_id == user.partner_id, User.is_active.is_(True),
                                                User.id != user.id) if role_of(u) == ADMIN)


def change(db: Session, user: User, values: dict) -> User:
    losing_admin = role_of(user) == ADMIN and user.is_active and (
        values.get("role") == USER or values.get("is_active") is False)
    if losing_admin and not _other_admins(db, user):
        raise SetupError("The partner needs at least one active admin.", 409)
    if "name" in values:
        user.name = " ".join(str(values["name"] or "").split())[:255] or None
    if "mobile" in values:
        user.mobile = _mobile(db, values["mobile"], but=user.id)
    if values.get("role") is not None:
        user.partner_role = _role(values["role"])
    if values.get("is_active") is not None:
        if not user.partner_only:
            raise SetupError("This person also has their own MediScan account. Ask MediScan to remove their "
                             "partner access.", 409)
        user.is_active = bool(values["is_active"])
    db.flush()
    return user


def reset_password(user: User, password: str) -> None:
    if not user.partner_only:
        raise SetupError("This person also has their own MediScan account, and changes its password there.", 409)
    logins.set_password(user, password, temporary=True)
