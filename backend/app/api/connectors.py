"""Connector configuration API (owner-managed) + test round-trip + delivery logs.

An ERP connects by webhook: MediScan POSTs each approved document to the
ERP's HTTPS endpoint, signed with a shared secret (docs/ERP_WEBHOOK_PARTNER_GUIDE.md).
SohamERP is one named choice of that same contract, which requires the
signature; any other ERP or software uses it as it is.
"""
import secrets
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.config import settings
from app.core.deps import get_current_user, require_owner
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.push_delivery import PushDelivery
from app.models.tally_export import TallyExport
from app.models.user import User
from app.schemas.connector import (
    ConnectorCreate,
    ConnectorOut,
    ConnectorTestOut,
    ConnectorUpdate,
    DeliveryOut,
)
from app.services.connectors.registry import CONNECTOR_TYPES, build_connector
from app.services import agent_release
from app.services.connectors import mapping
from app.services.connectors.webhook import WebhookURLError, check_webhook_url, explain

router = APIRouter()

# The ERPs a webhook may be set up for. SohamERP's receiver verifies every
# request's signature, so its connector always carries a secret.
ERPS = (
    {"id": "sohamerp", "label": "SohamERP", "requires_secret": True},
    {"id": "other", "label": "Other ERP or software (webhook)", "requires_secret": False},
)
_ERP_IDS = {e["id"] for e in ERPS}


@router.get("/options")
def connector_options(user: User = Depends(get_current_user)):
    """Available connector types, ERPs, export formats, and mapping profiles for the UI."""
    return {
        "types": list(CONNECTOR_TYPES),
        "erps": list(ERPS),
        "formats": mapping.AVAILABLE_FORMATS,
        "profiles": mapping.AVAILABLE_PROFILES,
        "private_hosts_allowed": settings.webhook_allow_private_hosts,
        # For the column editor: every field a column may use, and each
        # ready-made profile's columns to start from.
        "fields": [{"key": k, "label": label, "level": level} for k, label, level in mapping.INVOICE_FIELDS],
        "profile_columns": {name: prof.get("invoice", []) for name, prof in mapping.PROFILES.items()},
        # The desktop agent release shop PCs should run, and where to get it.
        "agent_latest_version": settings.agent_latest_version,
        "agent_download_url": agent_release.download_url(),
    }


@router.get("/extra-columns")
def extra_columns(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Printed columns MediScan has no name for, as seen on this workspace's
    recent bills, most frequent first - each usable in a column list as
    "extra:<heading>"."""
    from collections import Counter

    from app.models.document import Document

    seen: Counter = Counter()
    docs = (db.query(Document.payload).filter(Document.shop_id == user.shop_id, Document.doc_type == "invoice")
            .order_by(Document.created_at.desc()).limit(200).all())
    for (payload,) in docs:
        for item in ((payload or {}).get("fields") or {}).get("line_items") or []:
            for extra in (item or {}).get("extras") or []:
                label = " ".join(str((extra or {}).get("label") or "").split())
                if label:
                    seen[label] += 1
    return [{"label": label, "field": mapping.extra_key(label), "lines": n} for label, n in seen.most_common(50)]


def _columns(config: dict) -> dict:
    """The config with its column list checked; a refused list is a 400."""
    if "columns" in config:
        try:
            config["columns"] = mapping.check_columns(config.get("columns")) or None
        except mapping.ColumnsError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
    return config


def _to_out(model: Connector, secret: str | None = None) -> ConnectorOut:
    return ConnectorOut(
        id=model.id,
        type=model.type,
        name=model.name,
        config=model.config or {},
        enabled=model.enabled,
        has_secret=bool(model.secret_ref),
        created_at=model.created_at,
        secret=secret,
    )


def _get_owned(connector_id: str, db: Session, user: User) -> Connector:
    c = (
        db.query(Connector)
        .filter(Connector.id == connector_id, Connector.shop_id == user.shop_id,
                Connector.removed_at.is_(None))
        .first()
    )
    if not c:
        raise HTTPException(status_code=404, detail="Connector not found")
    return c


def _new_secret() -> str:
    return secrets.token_urlsafe(32)


def _webhook_config(config: dict) -> dict:
    """A webhook's settings, checked: a usable URL and a known ERP."""
    config = dict(config or {})
    try:
        config["url"] = check_webhook_url(config.get("url"), allow_private=settings.webhook_allow_private_hosts)
    except WebhookURLError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    erp = config.get("erp") or "other"
    if erp not in _ERP_IDS:
        raise HTTPException(status_code=400, detail=f"erp must be one of {sorted(_ERP_IDS)}")
    config["erp"] = erp
    return config


def _requires_secret(config: dict) -> bool:
    return any(e["id"] == (config or {}).get("erp") and e["requires_secret"] for e in ERPS)


@router.post("/", response_model=ConnectorOut, status_code=201)
def create_connector(body: ConnectorCreate, db: Session = Depends(get_db), user: User = Depends(require_owner)):
    if body.type not in CONNECTOR_TYPES:
        raise HTTPException(status_code=400, detail=f"type must be one of {CONNECTOR_TYPES}")

    config = _columns(dict(body.config or {}))
    secret = (body.secret or "").strip() or None
    shown = None
    if body.type == "webhook":
        config = _webhook_config(config)
        if body.generate_secret or (not secret and _requires_secret(config)):
            secret = shown = _new_secret()
    else:
        secret = None
    # Desktop agents get a one-time pairing code.
    if body.type == "desktop_agent":
        config.setdefault("pairing_code", secrets.token_hex(4).upper())
        config.setdefault("paired", False)

    connector = Connector(
        shop_id=user.shop_id,
        type=body.type,
        name=body.name.strip(),
        config=config,
        secret_ref=secret,
        enabled=body.enabled,
    )
    db.add(connector)
    db.flush()
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="connector.created", target=connector.id))
    db.commit()
    db.refresh(connector)
    return _to_out(connector, shown)


@router.get("/", response_model=list[ConnectorOut])
def list_connectors(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = (db.query(Connector)
            .filter(Connector.shop_id == user.shop_id, Connector.removed_at.is_(None))
            .order_by(Connector.created_at)
            .all())
    return [_to_out(r) for r in rows]


@router.get("/{connector_id}", response_model=ConnectorOut)
def get_connector(connector_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    return _to_out(_get_owned(connector_id, db, user))


@router.patch("/{connector_id}", response_model=ConnectorOut)
def update_connector(
    connector_id: str, body: ConnectorUpdate, db: Session = Depends(get_db), user: User = Depends(require_owner)
):
    c = _get_owned(connector_id, db, user)
    config = c.config or {}
    if body.config is not None:
        # Partial: the URL may change without resending the ERP choice.
        config = _columns({**config, **body.config})
        if (c.config or {}).get("format") == "tally_prime_xml" and config.get("format") != "tally_prime_xml"                 and db.query(TallyExport.id).filter(TallyExport.connector_id == connector_id).first():
            raise HTTPException(status_code=409, detail="This Tally connector has an export history. "
                                                        "Disable it instead of changing its format.")
        if c.type == "webhook":
            config = _webhook_config(config)
    secret = c.secret_ref
    if body.secret is not None:
        secret = body.secret.strip() or None
    if c.type == "webhook" and not secret and _requires_secret(config):
        raise HTTPException(status_code=400, detail="A SohamERP connection needs a signing secret.")
    if body.name is not None:
        if not body.name.strip():
            raise HTTPException(status_code=400, detail="Enter a name.")
        c.name = body.name.strip()
    c.config = config
    c.secret_ref = secret
    if body.enabled is not None:
        c.enabled = body.enabled
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="connector.updated", target=c.id))
    db.commit()
    db.refresh(c)
    return _to_out(c)


@router.post("/{connector_id}/secret", response_model=ConnectorOut)
def rotate_secret(connector_id: str, db: Session = Depends(get_db), user: User = Depends(require_owner)):
    """Make a new signing secret, shown once. The ERP must be given it before the next send."""
    c = _get_owned(connector_id, db, user)
    if c.type != "webhook":
        raise HTTPException(status_code=400, detail="Only a webhook connection is signed.")
    secret = _new_secret()
    c.secret_ref = secret
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="connector.secret_rotated", target=c.id))
    db.commit()
    db.refresh(c)
    return _to_out(c, secret)


@router.delete("/{connector_id}", status_code=204)
def delete_connector(connector_id: str, db: Session = Depends(get_db), user: User = Depends(require_owner)):
    """Remove a connection.

    One that already sent or exported documents is kept, hidden and disabled,
    with its secret cleared: the review screen's delivery receipts and the
    Tally export history still name it. Otherwise it is deleted outright.
    """
    c = _get_owned(connector_id, db, user)
    history = (db.query(PushDelivery.id).filter(PushDelivery.connector_id == connector_id).first()
               or db.query(TallyExport.id).filter(TallyExport.connector_id == connector_id).first())
    if history:
        c.removed_at = datetime.now(timezone.utc)
        c.enabled = False
        c.secret_ref = None
        config = dict(c.config or {})
        config.pop("pairing_code", None)
        c.config = config
    else:
        db.delete(c)
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="connector.deleted", target=connector_id,
                    detail={"kept_for_history": bool(history)}))
    db.commit()
    return None


@router.post("/{connector_id}/test", response_model=ConnectorTestOut)
def test_connector(connector_id: str, db: Session = Depends(get_db), user: User = Depends(require_owner)):
    """Send one test.ping and say plainly what happened."""
    c = _get_owned(connector_id, db, user)
    impl = build_connector(c)
    result = impl.test()
    return ConnectorTestOut(
        status=result.status,
        ok=result.ok,
        message=explain(result) if c.type == "webhook" else (
            "Connected." if result.ok else (result.response_body or "The test failed.")),
        response_code=result.response_code,
        response_body=result.response_body,
        attempts=result.attempts,
    )


@router.get("/{connector_id}/deliveries", response_model=list[DeliveryOut])
def connector_deliveries(
    connector_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)
):
    connector = _get_owned(connector_id, db, user)  # tenancy check
    rows = (
        db.query(PushDelivery)
        .filter(PushDelivery.connector_id == connector_id)
        .order_by(PushDelivery.created_at.desc())
        .limit(100)
        .all()
    )
    return [DeliveryOut.model_validate(r).plain(connector.type) for r in rows]
