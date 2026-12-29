"""The partner API's keys: made, changed and regenerated in the portal; checked
at every token request and every call (models/partner_api.py)."""
from __future__ import annotations

import ipaddress
import logging
import re
import secrets
from datetime import date, datetime, timedelta
from typing import List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import hash_password, verify_password
from app.models.hierarchy import SoftwareProduct
from app.models.partner import Partner
from app.models.partner_api import BOTH, LIVE, POLLING, UAT, WEBHOOK, ApiAuthLog, PartnerApiClient, PartnerApiClientIp
from app.models.partner_portal import PartnerBusinessType
from app.services import sealed
from app.services.connectors.webhook import WebhookURLError, check_webhook_url
from app.services.logins import aware, now
from app.services.partner_setup import SetupError

log = logging.getLogger(__name__)

WRONG_SECRETS = 5
LOCKED_FOR = timedelta(minutes=15)
OLD_SECRET_LASTS = timedelta(days=7)
INDIA = ZoneInfo("Asia/Kolkata")

ENVIRONMENTS = (UAT, LIVE)
MODES = (WEBHOOK, POLLING, BOTH)


def today() -> date:
    return datetime.now(INDIA).date()


def record(db: Session, event: str, client: Optional[PartnerApiClient], *, attempted: Optional[str] = None,
           ip: Optional[str] = None, reason: Optional[str] = None) -> None:
    db.add(ApiAuthLog(api_client_id=client.id if client else None, event=event,
                      client_id_attempted=(attempted or (client.client_id if client else ""))[:60] or None,
                      request_ip=(ip or "")[:50] or None, reason=(reason or "")[:200] or None))


# --- what a partner admin sets ---------------------------------------------------------------

def clean_addresses(rows: List[dict], environment: str) -> List[dict]:
    """The addresses and ranges, checked. LIVE needs at least one, and none so
    wide that it stops meaning anything."""
    out = {}
    for row in rows or []:
        text = str(row.get("address") or "").strip()
        if not text:
            continue
        try:
            network = ipaddress.ip_network(text, strict=False)
        except ValueError:
            raise SetupError(f"Not an IP address or range: {text}")
        if network.prefixlen < (16 if network.version == 4 else 32):
            raise SetupError(f"{text} covers too many addresses.")
        plain = str(network.network_address) if network.num_addresses == 1 else str(network)
        out[plain] = {"address": plain, "description": " ".join(str(row.get("description") or "").split())[:100]
                      or None}
    if environment == LIVE and not out:
        raise SetupError("A LIVE key needs the IP address of your server.")
    return list(out.values())


def _set_addresses(db: Session, client: PartnerApiClient, rows: List[dict]) -> None:
    db.query(PartnerApiClientIp).filter(PartnerApiClientIp.api_client_id == client.id).delete()
    for row in rows:
        db.add(PartnerApiClientIp(api_client_id=client.id, **row))


def addresses(db: Session, client: PartnerApiClient) -> List[PartnerApiClientIp]:
    return (db.query(PartnerApiClientIp).filter(PartnerApiClientIp.api_client_id == client.id)
            .order_by(PartnerApiClientIp.id).all())


def check_url(url: Optional[str]) -> Optional[str]:
    """A callback address MediScan may post to: https, and not a private one."""
    text = (url or "").strip()
    if not text:
        return None
    if len(text) > 300:
        raise SetupError("The webhook URL is at most 300 characters.")
    try:
        check_webhook_url(text, allow_private=settings.webhook_allow_private_hosts)
    except WebhookURLError as exc:
        raise SetupError(str(exc))
    if not text.lower().startswith("https://") and not settings.webhook_allow_private_hosts:
        raise SetupError("The webhook URL must start with https://.")
    return text


def _mode(value: Optional[str]) -> str:
    if value not in MODES:
        raise SetupError(f"Results are delivered by {', '.join(MODES)}.")
    return value


def _expiry(value: Optional[date]) -> Optional[date]:
    if value is not None and value < today():
        raise SetupError("The expiry date has passed.")
    return value


def _new_client_id(db: Session, partner: Partner, business_type: PartnerBusinessType, environment: str) -> str:
    who = re.sub(r"[^a-z0-9]+", "", (partner.code or partner.name or "").lower())[:20] or f"p{partner.number}"
    base = f"ms_{who}_{business_type.code}_{environment}".lower().replace("-", "")
    taken = {c for (c,) in db.query(PartnerApiClient.client_id).filter(PartnerApiClient.client_id.like(f"{base}%"))}
    n, name = 1, base
    while name in taken:
        n += 1
        name = f"{base}_{n}"
    return name


def _one_key(db: Session, software_id: str, environment: str, but: Optional[int] = None) -> None:
    other = db.query(PartnerApiClient).filter(
        PartnerApiClient.software_id == software_id, PartnerApiClient.environment == environment,
        PartnerApiClient.is_active.is_(True), PartnerApiClient.id != (but or 0)).first()
    if other:
        raise SetupError(f"{other.client_id} is already this software's {environment} key. "
                         "Regenerate its secret, or disable it first.", 409)


def create(db: Session, partner: Partner, *, software: SoftwareProduct, environment: str, ips: List[dict],
           webhook_url: Optional[str], delivery_mode: str, expires_on: Optional[date], actor_id: str):
    """The new key, its secret and its webhook secret - both shown only now."""
    if environment not in ENVIRONMENTS:
        raise SetupError("The environment is UAT or LIVE.")
    business_type = db.get(PartnerBusinessType, software.business_type_id) if software.business_type_id else None
    if business_type is None:
        raise SetupError(f"Give {software.name} a business type first.")
    _one_key(db, software.id, environment)
    url, mode = check_url(webhook_url), _mode(delivery_mode)
    if mode == WEBHOOK and not url:
        raise SetupError("Delivery by webhook needs a webhook URL.")
    allowed = clean_addresses(ips, environment)
    secret, webhook_secret = secrets.token_urlsafe(32), secrets.token_urlsafe(32)
    client = PartnerApiClient(
        client_id=_new_client_id(db, partner, business_type, environment), partner_id=partner.id,
        software_id=software.id, environment=environment, secret_hash=hash_password(secret), token_version=1,
        delivery_mode=mode, webhook_url=url, webhook_secret_enc=sealed.seal(webhook_secret),
        expires_on=_expiry(expires_on), is_active=True, failed_count=0, created_by=actor_id)
    db.add(client)
    db.flush()
    _set_addresses(db, client, allowed)
    record(db, "CREATED", client, reason=f"by user {actor_id}")
    db.flush()
    return client, secret, webhook_secret


def change(db: Session, client: PartnerApiClient, values: dict, actor_id: str) -> None:
    if "ips" in values:
        _set_addresses(db, client, clean_addresses(values["ips"], client.environment))
        record(db, "IP_CHANGED", client, reason=f"by user {actor_id}")
    if "webhook_url" in values:
        client.webhook_url = check_url(values["webhook_url"])
    if values.get("delivery_mode") is not None:
        client.delivery_mode = _mode(values["delivery_mode"])
    if client.delivery_mode == WEBHOOK and not client.webhook_url:
        raise SetupError("Delivery by webhook needs a webhook URL.")
    if "expires_on" in values:
        client.expires_on = _expiry(values["expires_on"])
    active = values.get("is_active")
    if active is not None and bool(active) != client.is_active:
        if active:
            _one_key(db, client.software_id, client.environment, but=client.id)
            client.failed_count, client.locked_until = 0, None
        else:
            client.token_version += 1   # every token it was given stops now
        client.is_active = bool(active)
        record(db, "ENABLED" if active else "DISABLED", client, reason=f"by user {actor_id}")
    db.flush()


def regenerate(db: Session, client: PartnerApiClient, actor_id: str, keep_old: bool = True) -> str:
    """A new secret. The old one works for another week, unless it leaked."""
    secret = secrets.token_urlsafe(32)
    client.previous_secret_hash = client.secret_hash if keep_old else None
    client.previous_secret_until = now() + OLD_SECRET_LASTS if keep_old else None
    client.secret_hash = hash_password(secret)
    client.token_version += 1
    client.failed_count, client.locked_until = 0, None
    record(db, "SECRET_REGENERATED", client,
           reason=f"by user {actor_id}" + ("" if keep_old else "; the old secret stopped at once"))
    db.flush()
    return secret


def new_webhook_secret(db: Session, client: PartnerApiClient, actor_id: str) -> str:
    secret = secrets.token_urlsafe(32)
    client.webhook_secret_enc = sealed.seal(secret)
    record(db, "WEBHOOK_SECRET_CHANGED", client, reason=f"by user {actor_id}")
    db.flush()
    return secret


def view(db: Session, client: PartnerApiClient) -> dict:
    software = db.get(SoftwareProduct, client.software_id)
    business_type = db.get(PartnerBusinessType, software.business_type_id) if software.business_type_id else None

    def stamp(moment):
        return aware(moment).isoformat() if moment else None

    old = aware(client.previous_secret_until) if client.previous_secret_until else None
    return {"id": client.id, "client_id": client.client_id, "environment": client.environment,
            "software_id": software.id, "software": software.name, "software_code": software.code,
            "business_type": business_type.code if business_type else None, "is_active": bool(client.is_active),
            "ips": [{"address": ip.address, "description": ip.description} for ip in addresses(db, client)],
            "webhook_url": client.webhook_url, "delivery_mode": client.delivery_mode,
            "expires_on": client.expires_on.isoformat() if client.expires_on else None,
            "expired": bool(client.expires_on and client.expires_on < today()),
            "locked": bool(client.locked_until and aware(client.locked_until) > now()),
            "old_secret_until": stamp(old) if old and old > now() else None,
            "last_used_at": stamp(client.last_used_at), "last_used_ip": client.last_used_ip,
            "created_at": stamp(client.created_at)}


# --- checking a call -----------------------------------------------------------------------------

def ip_allowed(db: Session, client: PartnerApiClient, ip: Optional[str]) -> bool:
    rows = addresses(db, client)
    if not rows:
        return client.environment == UAT
    try:
        caller = ipaddress.ip_address(str(ip or ""))
    except ValueError:
        return False
    if getattr(caller, "ipv4_mapped", None):
        caller = caller.ipv4_mapped
    return any(caller in ipaddress.ip_network(row.address, strict=False) for row in rows)


def secret_matches(client: PartnerApiClient, secret: str) -> bool:
    if verify_password(secret, client.secret_hash):
        return True
    until = aware(client.previous_secret_until) if client.previous_secret_until else None
    return bool(client.previous_secret_hash and until and until > now()
                and verify_password(secret, client.previous_secret_hash))


def stopped(db: Session, client: PartnerApiClient) -> Optional[str]:
    """Why this key works no longer, or None."""
    if not client.is_active:
        return "This API key is disabled."
    if client.expires_on and client.expires_on < today():
        return f"This API key expired on {client.expires_on.isoformat()}."
    partner = db.get(Partner, client.partner_id)
    if not partner.is_active:
        return "This partner account is suspended."
    software = db.get(SoftwareProduct, client.software_id)
    business_type = db.get(PartnerBusinessType, software.business_type_id) if software.business_type_id else None
    if not software.is_active or business_type is None or not business_type.is_active:
        return "This key's software or business type is not active."
    return None


def used(client: PartnerApiClient, ip: Optional[str]) -> bool:
    """Note the call; at most once a minute, so that reading does not mean writing."""
    last = aware(client.last_used_at) if client.last_used_at else None
    if last and last > now() - timedelta(minutes=1) and client.last_used_ip == ip:
        return False
    client.last_used_at, client.last_used_ip = now(), (ip or "")[:50] or None
    return True


def warn_expiring(db: Session) -> int:
    """Tell each partner, once, about a key that expires within 30 days."""
    from app.services import field_training, mailer

    told = 0
    soon = today() + timedelta(days=30)
    for client in db.query(PartnerApiClient).filter(PartnerApiClient.is_active.is_(True),
                                                    PartnerApiClient.expires_on.isnot(None),
                                                    PartnerApiClient.expires_on <= soon,
                                                    PartnerApiClient.expires_on >= today()):
        if client.warned_expiry == client.expires_on:
            continue
        partner = db.get(Partner, client.partner_id)
        if mailer.send(field_training.people(db, partner), f"MediScan: API key {client.client_id} expires soon",
                       f"The MediScan API key {client.client_id} expires on {client.expires_on.isoformat()}. After that "
                       "your software's calls are refused.\n\nSet a later expiry date under API credentials in the "
                       "MediScan portal."):
            client.warned_expiry = client.expires_on
            db.commit()
            told += 1
    return told
