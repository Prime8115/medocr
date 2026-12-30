"""The partner API (docs/PARTNER_API.md): a partner's server gets a token for
one of its software products, learns what it can scan, and scans."""
from typing import Optional

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel
from sqlalchemy.orm import Session

from app.core.partner_auth import (
    TOKEN_MINUTES, ApiCaller, ApiError, PartnerRoute, api_caller, caller_ip, hold, make_token,
)
from app.database import get_db
from app.models.hierarchy import SoftwareProduct
from app.models.partner import Partner
from app.models.partner_api import PartnerApiClient
from app.models.partner_portal import PartnerBusinessType, PartnerDocument
from app.services import api_clients, field_training, partner_fields, partner_setup
from app.services.logins import aware, now

router = APIRouter(route_class=PartnerRoute)


class Body(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class TokenIn(Body):
    client_id: str = Field(min_length=1, max_length=60)
    client_secret: str = Field(min_length=1, max_length=200)


@router.post("/auth/token")
def token(body: TokenIn, request: Request, db: Session = Depends(get_db)):
    """An access token for one key. Keep it and use it for every call until it
    is about to expire."""
    ip = caller_ip(request)
    hold(("token", ip), 30, 60, "Too many token requests. Reuse the token you have.")
    client = db.query(PartnerApiClient).filter(PartnerApiClient.client_id == body.client_id.strip()).first()

    def refuse(status: int, code: str, message: str, event: str, reason: str):
        api_clients.record(db, event, client, attempted=body.client_id, ip=ip, reason=reason)
        db.commit()
        raise ApiError(status, code, message)

    if client is None:
        refuse(401, "INVALID_CREDENTIALS", "Wrong client ID or secret.", "AUTH_FAILED", "Unknown Client ID")
    # The address first: a stranger who knows a key's ID must not be able to
    # lock it with wrong secrets.
    if not api_clients.ip_allowed(db, client, ip):
        refuse(403, "IP_NOT_ALLOWED", f"Calls from {ip} are not allowed for this key.", "IP_BLOCKED",
               "IP not in whitelist")
    if client.locked_until and aware(client.locked_until) > now():
        refuse(401, "CLIENT_LOCKED", "Too many wrong secrets. This key is locked for 15 minutes.", "LOCKED",
               "Tried while locked")
    if not api_clients.secret_matches(client, body.client_secret):
        client.failed_count += 1
        if client.failed_count >= api_clients.WRONG_SECRETS:
            client.failed_count, client.locked_until = 0, now() + api_clients.LOCKED_FOR
            api_clients.record(db, "LOCKED", client, ip=ip, reason="Five wrong secrets in a row")
        refuse(401, "INVALID_CREDENTIALS", "Wrong client ID or secret.", "AUTH_FAILED", "Wrong secret")
    reason = api_clients.stopped(db, client)
    if reason:
        refuse(403, "CLIENT_DISABLED", reason, "AUTH_FAILED", reason)

    partner = db.get(Partner, client.partner_id)
    software = db.get(SoftwareProduct, client.software_id)
    business_type = db.get(PartnerBusinessType, software.business_type_id)
    client.failed_count, client.locked_until = 0, None
    api_clients.used(client, ip)
    api_clients.record(db, "TOKEN_ISSUED", client, ip=ip)
    db.commit()
    return {"accessToken": make_token(client, partner, software, business_type), "tokenType": "Bearer",
            "expiresIn": TOKEN_MINUTES * 60, "partnerId": partner.number,
            "software": {"id": software.number, "code": software.code, "name": software.name},
            "businessType": {"id": business_type.id, "code": business_type.code, "name": business_type.name},
            "environment": client.environment}


# --- what this key can scan -------------------------------------------------------------------------

@router.get("/business-types")
def business_types(caller: ApiCaller = Depends(api_caller)):
    b = caller.business_type
    return {"businessTypes": [{"id": b.id, "code": b.code, "name": b.name}]}


def check_business_type(caller: ApiCaller, code: Optional[str]) -> None:
    if code is not None and code.strip().upper() != caller.business_type.code:
        raise ApiError(403, "BUSINESS_TYPE_NOT_ALLOWED",
                       f"This key is for business type {caller.business_type.code}, not {code.strip()}.")


def find_document(db: Session, caller: ApiCaller, code: Optional[str]) -> PartnerDocument:
    row = db.query(PartnerDocument).filter(
        PartnerDocument.business_type_id == caller.business_type.id,
        PartnerDocument.code == str(code or "").strip().upper(), PartnerDocument.is_active.is_(True)).first()
    if row is None:
        raise ApiError(404, "DOCUMENT_NOT_FOUND",
                       f"{caller.business_type.code} has no document type with code {code}.")
    return row


@router.get("/documents")
def documents(business_type_code: Optional[str] = Query(None, alias="businessTypeCode"),
              caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    check_business_type(caller, business_type_code)
    rows = partner_setup.document_views(db, caller.partner.id, caller.business_type.id)
    return {"documents": [
        {"documentId": d["id"], "documentCode": d["code"], "documentName": d["name"],
         "businessTypeCode": d["business_type_code"], "confidenceThreshold": d["confidence_threshold"],
         "maxRecheckAttempts": d["max_rechecks"], "mappedFields": d["fields"],
         "mandatoryFields": d["mandatory_fields"], "configured": d["fields"] > 0}
        for d in rows if d["is_active"]]}


@router.get("/documents/{document_code}/fields")
def document_fields(document_code: str, business_type_code: Optional[str] = Query(None, alias="businessTypeCode"),
                    caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """The fields a scan of this document returns, in order."""
    check_business_type(caller, business_type_code)
    row = find_document(db, caller, document_code)
    config = partner_setup.config_of(db, row.id)
    trainings = field_training.of_document(db, row.id)

    def training(code: str, s: dict) -> dict:
        t = trainings.get(code)
        return {"trainingStatus": "ACTIVE" if s["is_builtin"] else field_training.status_of(t),
                "accuracy": t.accuracy if t and not s["is_builtin"] else None}

    return {"documentCode": row.code, "documentName": row.name, "businessTypeCode": caller.business_type.code,
            "confidenceThreshold": row.confidence_threshold, "fields": [
                {"fieldId": s["number"], "fieldName": partner_fields.api_name(code, s["api_name"]),
                 "fieldCode": partner_fields.api_code(code), "displayName": s["name"],
                 "fieldType": "Header" if s["field_type"] == "header" else "Details",
                 "dataType": partner_fields.api_type(code, s["data_type"]),
                 "format": "MM/YY" if code == "expiry" else None, "mandatory": s["requirement"] == "mandatory",
                 "sequenceNo": s["sequence"], **training(code, s)}
                for code, s in config.items() if s["enabled"]]}



# Added after every other route, so that a wrong path gets the API's own error.
fallback = APIRouter(route_class=PartnerRoute)


@fallback.api_route("/{path:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"], include_in_schema=False)
def nothing_here(path: str):
    raise ApiError(404, "INVALID_REQUEST", f"There is nothing at /{path}.")
