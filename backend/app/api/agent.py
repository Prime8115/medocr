"""Desktop-agent facing API: pair, poll pending deliveries, acknowledge."""
import re
from datetime import datetime, timedelta, timezone
from typing import Optional

import jwt
from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.config import settings
from app.core.security import create_agent_token, decode_access_token
from app.database import get_db
from app.models.connector import Connector
from app.models.push_delivery import PushDelivery
from app.models.document import Document
from app.schemas.connector import AgentDelivery, AgentPairRequest, AgentToken
from app.services import agent_release
from app.services.connectors.base import SUCCESS
from app.services.connectors.service import is_manual_tally

router = APIRouter()

_agent_scheme = OAuth2PasswordBearer(tokenUrl="/v1/agent/pair", auto_error=True)
_CRED_EXC = HTTPException(status_code=401, detail="Invalid agent token")


def get_agent_connector(token: str = Depends(_agent_scheme), db: Session = Depends(get_db)) -> Connector:
    try:
        payload = decode_access_token(token)
    except jwt.PyJWTError:
        raise _CRED_EXC
    if payload.get("type") != "agent":
        raise _CRED_EXC
    connector = db.get(Connector, payload.get("sub"))
    # A removed agent's token stops working, as when removal deleted the row.
    if not connector or connector.type != "desktop_agent" or connector.removed_at is not None:
        raise _CRED_EXC
    return connector


@router.post("/pair", response_model=AgentToken)
def pair_agent(body: AgentPairRequest, db: Session = Depends(get_db)):
    """Exchange a one-time pairing code for a long-lived agent token."""
    code = body.code.strip().upper()
    # Find an unpaired desktop_agent connector with this code.
    candidates = db.query(Connector).filter(Connector.type == "desktop_agent",
                                            Connector.removed_at.is_(None)).all()
    connector = next(
        (c for c in candidates if (c.config or {}).get("pairing_code", "").upper() == code and not (c.config or {}).get("paired")),
        None,
    )
    if not connector:
        raise HTTPException(status_code=400, detail="Invalid or already-used pairing code.")

    # Mark paired and invalidate the code.
    config = dict(connector.config or {})
    config["paired"] = True
    config.pop("pairing_code", None)
    connector.config = config
    db.commit()

    token = create_agent_token(connector.id, connector.shop_id)
    return AgentToken(agent_token=token, connector_id=connector.id)


def version_tuple(version: Optional[str]) -> tuple:
    """ "1.10.2" -> (1, 10, 2); anything else sorts first."""
    parts = re.findall(r"\d+", str(version or ""))[:3]
    return tuple(int(p) for p in parts) if parts else ()


def update_available(running: Optional[str]) -> bool:
    return bool(running) and version_tuple(running) < version_tuple(settings.agent_latest_version)


_SEEN_EVERY = timedelta(minutes=5)


def _record_agent(db: Session, connector: Connector, version: Optional[str]) -> None:
    """The agent's version and when it last polled, on its connection - written
    when the version changes or every five minutes, not on every poll."""
    config = dict(connector.config or {})
    now = datetime.now(timezone.utc)
    version = (version or "").strip()[:20] or None
    last = config.get("last_seen_at")
    try:
        stale = not last or now - datetime.fromisoformat(last) >= _SEEN_EVERY
    except ValueError:
        stale = True
    if version != config.get("agent_version") or stale:
        config["agent_version"] = version
        config["last_seen_at"] = now.isoformat(timespec="seconds")
        connector.config = config
        db.commit()


@router.get("/version")
def agent_version(connector: Connector = Depends(get_agent_connector),
                  x_mediscan_agent_version: Optional[str] = Header(None)):
    """The release this agent should run, and where to get it."""
    return {"latest": settings.agent_latest_version, "running": x_mediscan_agent_version,
            "update_available": update_available(x_mediscan_agent_version),
            "download_url": agent_release.download_url(), "sha256": agent_release.sha256()}


@router.get("/deliveries", response_model=list[AgentDelivery])
def poll_deliveries(connector: Connector = Depends(get_agent_connector), db: Session = Depends(get_db),
                    x_mediscan_agent_version: Optional[str] = Header(None)):
    """Pending deliveries queued for this agent."""
    _record_agent(db, connector, x_mediscan_agent_version)
    rows = (
        db.query(PushDelivery)
        .filter(PushDelivery.connector_id == connector.id, PushDelivery.status == "pending")
        .order_by(PushDelivery.created_at.asc())
        .limit(50)
        .all()
    )
    return [AgentDelivery(id=r.id, document_id=r.document_id, payload=r.request_payload) for r in rows]


@router.post("/deliveries/{delivery_id}/ack")
def ack_delivery(
    delivery_id: str, connector: Connector = Depends(get_agent_connector), db: Session = Depends(get_db)
):
    """Agent confirms a local file write; this does not prove ERP import."""
    delivery = db.get(PushDelivery, delivery_id)
    if not delivery or delivery.connector_id != connector.id:
        raise HTTPException(status_code=404, detail="Delivery not found")
    delivery.status = SUCCESS
    delivery.delivery_state = "file_written"
    db.flush()  # sessions disable autoflush; the all-delivered query must see this ack
    doc = db.get(Document, delivery.document_id)
    if doc and doc.status == "approved":
        enabled = [target for target in db.query(Connector).filter(
            Connector.shop_id == doc.shop_id, Connector.enabled.is_(True)).all()
            if not is_manual_tally(target)]
        if enabled and all(
            db.query(PushDelivery).filter(
                PushDelivery.idempotency_key == f"{doc.id}:{target.id}", PushDelivery.status == SUCCESS
            ).first() is not None for target in enabled
        ):
            doc.status = "pushed"
    db.commit()
    return {"status": "ok", "delivery_id": delivery_id}
