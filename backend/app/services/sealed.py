"""Secrets the server must be able to read back - a webhook signing secret -
encrypted in the database, so a copy of the database alone does not give them."""
import base64
import hashlib

from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.config import settings


def _box() -> MultiFernet:
    """The server's encryption keys, then one made from its JWT secret, which
    every install has. The first encrypts; all of them can read."""
    keys = [k.strip().encode() for k in settings.source_encryption_keys.split(",") if k.strip()]
    keys.append(base64.urlsafe_b64encode(hashlib.sha256(b"sealed:" + settings.jwt_secret.encode()).digest()))
    return MultiFernet([Fernet(k) for k in keys])


def seal(text: str) -> str:
    return _box().encrypt(text.encode()).decode()


def unseal(sealed: str | None) -> str | None:
    """The secret, or None when no key the server has now can read it."""
    if not sealed:
        return None
    try:
        return _box().decrypt(sealed.encode()).decode()
    except InvalidToken:
        return None
