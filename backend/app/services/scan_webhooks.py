"""Callbacks to a partner's server when a scan or a recheck is finished: signed,
and tried again after 1 minute, 5 minutes, 30 minutes and 2 hours."""
from __future__ import annotations

import json
import logging
import time
from datetime import timedelta
from typing import List

import requests
from sqlalchemy import update
from sqlalchemy.orm import Session

from app.config import settings
from app.models.partner_api import BOTH, WEBHOOK, PartnerApiClient
from app.models.partner_scan import PartnerScan, ScanWebhook
from app.services import sealed
from app.services.api_clients import INDIA
from app.services.connectors.signing import SIGNATURE_HEADER, sign
from app.services.connectors.webhook import WebhookURLError, check_webhook_url
from app.services.logins import now

log = logging.getLogger(__name__)

TIMESTAMP_HEADER = "X-MediScan-Timestamp"
RETRY_AFTER = [timedelta(minutes=1), timedelta(minutes=5), timedelta(minutes=30), timedelta(hours=2)]
# Longer than one try can take: whoever holds a delivery has died by then.
_HELD_FOR = timedelta(minutes=2)

SCAN_COMPLETED, RECHECK_COMPLETED, SCAN_FAILED = "SCAN_COMPLETED", "RECHECK_COMPLETED", "SCAN_FAILED"


def enqueue(db: Session, scan: PartnerScan, event: str) -> None:
    """Queue the callback, when this key's results are delivered by webhook."""
    client = db.get(PartnerApiClient, scan.api_client_id)
    url = scan.callback_url or client.webhook_url
    if client.delivery_mode not in (WEBHOOK, BOTH) or not url:
        return
    body = {"event": event, "wauid": scan.wauid, "scanId": scan.id, "status": scan.status,
            "attemptNo": scan.attempt_no, "timestamp": now().astimezone(INDIA).isoformat(timespec="seconds")}
    db.add(ScanWebhook(scan_id=scan.id, event=event, target_url=url, body=json.dumps(body), status="PENDING",
                       attempts=0, next_try_at=now()))


def due(db: Session, limit: int = 50) -> List[int]:
    return [i for (i,) in db.query(ScanWebhook.id).filter(
        ScanWebhook.status == "PENDING", ScanWebhook.next_try_at <= now()).order_by(ScanWebhook.id).limit(limit)]


def headers(secret: str, body: str) -> dict:
    stamp = str(int(time.time()))
    return {"Content-Type": "application/json", TIMESTAMP_HEADER: stamp,
            SIGNATURE_HEADER: sign(secret, f"{stamp}.{body}".encode())}


def _post(url: str, body: str, secret: str):
    """(HTTP status or None, what went wrong or None)."""
    try:
        # Checked again now: a name may have come to point inside our network.
        check_webhook_url(url, allow_private=settings.webhook_allow_private_hosts)
        r = requests.post(url, data=body.encode(), headers=headers(secret, body), timeout=10, allow_redirects=False)
    except WebhookURLError as exc:
        return None, str(exc)
    except requests.exceptions.Timeout:
        return None, "No answer within 10 seconds"
    except requests.exceptions.SSLError:
        return None, "The HTTPS certificate is not valid"
    except requests.exceptions.RequestException as exc:
        return None, f"Could not connect ({type(exc).__name__})"
    return r.status_code, None if 200 <= r.status_code < 300 else (r.reason or "Refused")


def deliver(webhook_id: int) -> bool:
    """Try one callback now, if it is due and nobody else is trying it."""
    from app.api import documents as documents_api

    db = documents_api.SessionLocal()
    try:
        held = db.execute(update(ScanWebhook).where(
            ScanWebhook.id == webhook_id, ScanWebhook.status == "PENDING", ScanWebhook.next_try_at <= now())
            .values(next_try_at=now() + _HELD_FOR, attempts=ScanWebhook.attempts + 1)
            .execution_options(synchronize_session=False))
        db.commit()
        if not held.rowcount:
            return False
        row = db.get(ScanWebhook, webhook_id)
        client = db.get(PartnerApiClient, db.get(PartnerScan, row.scan_id).api_client_id)
        url, body, secret = row.target_url, row.body, sealed.unseal(client.webhook_secret_enc)
        db.commit()   # no connection is held while their server answers
        status, wrong = _post(url, body, secret) if secret else (None, "Make a new webhook signing secret")
        row = db.get(ScanWebhook, webhook_id)
        row.last_http_status, row.last_error = status, wrong and wrong[:300]
        if wrong is None:
            row.status, row.delivered_at, row.next_try_at = "DELIVERED", now(), None
        elif row.attempts > len(RETRY_AFTER):
            row.status, row.next_try_at = "FAILED", None
            log.warning("webhook %s to a partner gave up: %s", webhook_id, wrong)
        else:
            row.next_try_at = now() + RETRY_AFTER[row.attempts - 1]
        db.commit()
        return wrong is None
    finally:
        db.close()


def retry(db: Session, row: ScanWebhook) -> None:
    """Someone asked for a delivery that had given up to be tried again."""
    row.status, row.attempts, row.next_try_at = "PENDING", 0, now()
