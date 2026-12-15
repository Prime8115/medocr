"""Make, find and revoke the keys other programs use for the invoice API
(models/api_key.py). A key is shown once; only its SHA-256 is kept."""
from __future__ import annotations

import hashlib
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional, Tuple

from sqlalchemy.orm import Session

from app.models.api_key import ApiKey

PREFIX = "msk_"
# A key's last use is recorded at most this often, not on every request.
_TOUCH_EVERY = timedelta(minutes=5)


def _hash(key: str) -> str:
    return hashlib.sha256(key.encode("utf-8")).hexdigest()


def create(db: Session, org_id: str, shop_id: str, user_id: str, name: str) -> Tuple[ApiKey, str]:
    """A new key and its text - the only time the text exists."""
    key = PREFIX + secrets.token_urlsafe(30)
    record = ApiKey(org_id=org_id, shop_id=shop_id, user_id=user_id, name=name.strip()[:120],
                    prefix=key[:12], key_hash=_hash(key))
    db.add(record)
    db.flush()
    return record, key


def find(db: Session, key: str) -> Optional[ApiKey]:
    """The live key with this text, or None."""
    if not key or not key.startswith(PREFIX):
        return None
    record = db.query(ApiKey).filter(ApiKey.key_hash == _hash(key)).first()
    if record is None or record.revoked_at is not None:
        return None
    now = datetime.now(timezone.utc)
    last = record.last_used_at
    if last is not None and last.tzinfo is None:
        last = last.replace(tzinfo=timezone.utc)
    if last is None or now - last > _TOUCH_EVERY:
        record.last_used_at = now
        db.commit()
    return record


def revoke(record: ApiKey) -> None:
    if record.revoked_at is None:
        record.revoked_at = datetime.now(timezone.utc)


def view(record: ApiKey, workspace_name: Optional[str] = None) -> dict:
    return {"id": record.id, "name": record.name, "prefix": record.prefix,
            "workspace_id": record.shop_id, "workspace_name": workspace_name, "software_id": record.software_id,
            "created_at": record.created_at.isoformat() if record.created_at else None,
            "last_used_at": record.last_used_at.isoformat() if record.last_used_at else None,
            "revoked": record.revoked_at is not None}
