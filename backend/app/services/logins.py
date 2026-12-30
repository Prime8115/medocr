"""Signing in: by email or mobile, a pause after repeated wrong passwords, and
a one-time code by email for a forgotten password."""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import hash_password
from app.models.partner_portal import PasswordReset
from app.models.user import User

WRONG_PASSWORDS = 5
LOCKED_FOR = timedelta(minutes=15)
CODE_LASTS = timedelta(minutes=15)
CODES_PER_HOUR = 3
CODE_TRIES = 5


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(moment: Optional[datetime]) -> Optional[datetime]:
    """SQLite hands back times without their zone; they are all UTC."""
    return moment.replace(tzinfo=timezone.utc) if moment is not None and moment.tzinfo is None else moment


def clean_mobile(value: Optional[str]) -> Optional[str]:
    """An Indian mobile as its ten digits; any other number with its country code."""
    digits = re.sub(r"\D", "", str(value or ""))
    if not digits:
        return None
    if len(digits) == 12 and digits.startswith("91"):
        digits = digits[2:]
    elif len(digits) == 11 and digits.startswith("0"):
        digits = digits[1:]
    if not 8 <= len(digits) <= 15:
        raise ValueError(f"Not a mobile number: {value}")
    return digits


def find(db: Session, login: str) -> Optional[User]:
    login = str(login or "").strip()
    if "@" in login:
        return db.query(User).filter(func.lower(User.email) == login.lower()).first()
    try:
        mobile = clean_mobile(login)
    except ValueError:
        return None
    return db.query(User).filter(User.mobile == mobile).first() if mobile else None


def locked(user: User) -> bool:
    """Partner logins are paused after repeated wrong passwords. Shop logins
    are not: anyone who knows a shop's email could keep it from its bills."""
    return bool(user.partner_id and user.locked_until and aware(user.locked_until) > now())


def wrong_password(user: User) -> None:
    if not user.partner_id:
        return
    user.failed_logins = (user.failed_logins or 0) + 1
    if user.failed_logins >= WRONG_PASSWORDS:
        user.locked_until, user.failed_logins = now() + LOCKED_FOR, 0


def signed_in(user: User) -> None:
    user.failed_logins, user.locked_until, user.last_login_at = 0, None, now()


def set_password(user: User, password: str, temporary: bool = False) -> None:
    user.hashed_password = hash_password(password)
    user.must_change_password = temporary
    user.failed_logins, user.locked_until = 0, None


# --- a forgotten password --------------------------------------------------------------

def _code_hash(user_id: str, code: str) -> str:
    return hmac.new(settings.jwt_secret.encode(), f"{user_id}:{code}".encode(), hashlib.sha256).hexdigest()


def new_code(db: Session, user: User) -> Optional[str]:
    """A code to email, or None when this user has had enough of them this hour."""
    recent = (db.query(PasswordReset).filter(PasswordReset.user_id == user.id,
                                             PasswordReset.created_at > now() - timedelta(hours=1)).count())
    if recent >= CODES_PER_HOUR:
        return None
    # Only the newest code works.
    db.query(PasswordReset).filter(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None)).update(
        {"used_at": now()}, synchronize_session=False)
    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(PasswordReset(user_id=user.id, code_hash=_code_hash(user.id, code), expires_at=now() + CODE_LASTS))
    db.flush()
    return code


def use_code(db: Session, user: User, code: str) -> bool:
    row = (db.query(PasswordReset).filter(PasswordReset.user_id == user.id, PasswordReset.used_at.is_(None))
           .order_by(PasswordReset.id.desc()).with_for_update().first())
    if row is None or aware(row.expires_at) < now() or row.attempts >= CODE_TRIES:
        return False
    row.attempts += 1
    if not hmac.compare_digest(row.code_hash, _code_hash(user.id, str(code or "").strip())):
        return False
    row.used_at = now()
    return True
