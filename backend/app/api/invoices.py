"""The invoice API for partner apps (MRBuddy and others): upload a bill, follow
its reading, get and correct the result, approve, list and cancel.

These are thin calls over the same steps the MediScan apps use
(api/documents.py), so a bill behaves the same whichever app it came from.
Fields are named by code (services/invoice_fields.py), the same names the
export columns use. Sign in with a user's token (POST /v1/auth/login) or with
an API key an organisation admin made for one workspace (header X-API-Key).
See docs/INVOICE_API.md.
"""
from __future__ import annotations

from datetime import date, datetime, time, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.security import APIKeyHeader, OAuth2PasswordBearer
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api import documents as docs_api
from app.core.deps import CurrentUser, get_current_user
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.organization import Organization
from app.models.push_delivery import PushDelivery
from app.models.connector import Connector
from app.models.user import User
from app.schemas.document import ApproveRequest, DocumentUpdate
from app.services import api_keys, invoice_fields, jobs, lifecycle

router = APIRouter()

_bearer = OAuth2PasswordBearer(tokenUrl="/v1/auth/login", auto_error=False)
_key_header = APIKeyHeader(name="X-API-Key", auto_error=False,
                           description="An API key an organisation admin made for one workspace.")

_UNAUTHORISED = HTTPException(status_code=status.HTTP_401_UNAUTHORIZED,
                              detail="Sign in with a bearer token or an X-API-Key.",
                              headers={"WWW-Authenticate": "Bearer"})
_READY = {lifecycle.NEEDS_REVIEW, lifecycle.APPROVED, lifecycle.PUSHED}


def invoice_user(token: Optional[str] = Depends(_bearer), key: Optional[str] = Depends(_key_header),
                 db: Session = Depends(get_db)) -> CurrentUser:
    """The caller: the admin an API key acts for, in the key's workspace, or a
    signed-in user."""
    if key:
        record = api_keys.find(db, key)
        if record is None:
            raise HTTPException(status_code=401, detail="This API key is not valid or was revoked.")
        user = db.get(User, record.user_id)
        org = db.get(Organization, record.org_id)
        if (user is None or not user.is_active or user.org_id != record.org_id or user.role != "owner"
                or org is None):
            raise HTTPException(status_code=401, detail="This API key no longer has access. Make a new one.")
        if not org.is_active:
            raise HTTPException(status_code=403, detail="This organisation is inactive. Contact MediScan support.")
        caller = CurrentUser(user, record.shop_id)
        if record.software_id:
            from app.models.hierarchy import SoftwareProduct

            product = db.get(SoftwareProduct, record.software_id)
            object.__setattr__(caller, "api_software_code", product.code if product else None)
        return caller
    if token:
        return get_current_user(token, db)
    raise _UNAUTHORISED


def _scan_allowed(db: Session, user: CurrentUser) -> None:
    from app.services.licensing import LicenceError, check_can_scan

    try:
        check_can_scan(db.get(Organization, user.org_id) if user.org_id else None)
    except LicenceError as exc:
        raise HTTPException(status_code=403, detail=str(exc))


def _invoice(db: Session, user: CurrentUser, invoice_id: str) -> Document:
    doc = docs_api._get_owned_document(invoice_id, db, user)
    if doc.doc_type != "invoice" and doc.status in _READY:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return doc


# --- response shapes (Swagger shows these) -----------------------------------------

class Leaf(BaseModel):
    value: Optional[str] = None
    confidence: Optional[float] = None


class UploadOut(BaseModel):
    invoice_id: str = Field(..., examples=["doc_45e970964bb4"])
    invoice_ids: List[str] = Field(..., description="Every invoice the file held; a PDF can hold several.")
    status: str = Field(..., examples=["queued"])
    duplicate: bool = Field(False, description="The same file was uploaded before; invoice_id is that earlier one.")
    message: Optional[str] = None


class StatusOut(BaseModel):
    invoice_id: str
    status: str = Field(..., description="queued, processing, needs_review, approved, pushed, failed or cancelled")
    ready: bool = Field(..., description="True once the reading can be fetched.")
    progress: Optional[str] = Field(None, examples=["3/12"], description="Pages read so far on a long PDF.")
    message: Optional[str] = None


class CheckOut(BaseModel):
    id: str
    label: str
    message: Optional[str] = None


class DetailLine(BaseModel):
    line: int
    fields: Dict[str, Leaf]
    extras: List[Dict[str, Any]] = Field([], description="Columns the bill printed that have no field of their own.")


class ResultOut(BaseModel):
    invoice_id: str
    status: str
    software: Optional[str] = Field(None, description="Code of the software whose field settings apply.")
    document_kind: Optional[str] = Field(None, examples=["invoice", "credit_note"])
    overall_confidence: Optional[float] = None
    header: Dict[str, Leaf]
    details: List[DetailLine]
    open_checks: List[CheckOut] = Field([], description="Checks that failed; each must be confirmed to approve.")
    missing_mandatory: List[str] = Field([], description="Codes of mandatory fields left empty; fill them in to approve.")


class ResultUpdate(BaseModel):
    header: Optional[Dict[str, Optional[str]]] = Field(
        None, examples=[{"invoice_no": "INV-1001", "po_no": "PO-2026-1052"}],
        description="Header fields to change, by code. Fields not named stay as they are.")
    details: Optional[List[Dict[str, Any]]] = Field(
        None, examples=[[{"line": 1, "batch_no": "PK01"}, {"description": "NEW ITEM", "quantity": "10"}]],
        description="The whole list of lines. {'line': n, ...} changes that line; an entry without 'line' "
                    "is a new line; lines left out are removed.")


class ApproveIn(BaseModel):
    acknowledged: List[str] = Field([], description="Ids of open checks confirmed against the paper.")


class CancelIn(BaseModel):
    reason: Optional[str] = Field(None, max_length=500)


class SummaryOut(BaseModel):
    invoice_id: str
    status: str
    uploaded_at: datetime
    supplier: Optional[str] = None
    supplier_gstin: Optional[str] = None
    invoice_no: Optional[str] = None
    invoice_date: Optional[str] = None
    final_amount: Optional[str] = None
    line_count: int = 0
    part_no: Optional[int] = None
    part_count: Optional[int] = None


class HistoryOut(BaseModel):
    total: int
    items: List[SummaryOut]


class DeliveryView(BaseModel):
    connection: Optional[str] = None
    state: Optional[str] = None
    reference: Optional[str] = Field(None, description="The voucher number the software gave, if any.")
    message: Optional[str] = None
    at: Optional[datetime] = None


class DetailsOut(SummaryOut):
    result: Optional[ResultOut] = None
    pages: Optional[int] = None
    other_parts: List[str] = Field([], description="Other invoices cut from the same uploaded file.")
    deliveries: List[DeliveryView] = []
    cancelled: Optional[Dict[str, Any]] = None


# --- building the views --------------------------------------------------------------

def _value(fields: dict, section: str, key: str) -> Optional[str]:
    leaf = (fields.get(section) or {}).get(key)
    value = leaf.get("value") if isinstance(leaf, dict) else None
    return None if value in (None, "") else str(value)


def _summary(doc: Document) -> dict:
    fields = (doc.payload or {}).get("fields") or {}
    return {"invoice_id": doc.id, "status": doc.status, "uploaded_at": doc.created_at,
            "supplier": _value(fields, "supplier", "name"), "supplier_gstin": _value(fields, "supplier", "gstin"),
            "invoice_no": _value(fields, "invoice", "invoice_no"),
            "invoice_date": _value(fields, "invoice", "invoice_date"),
            "final_amount": _value(fields, "invoice", "total_amount"),
            "line_count": len(fields.get("line_items") or []),
            "part_no": doc.part_no, "part_count": doc.part_count}


def _result(doc: Document, db: Optional[Session] = None) -> ResultOut:
    from app.services import field_config
    from app.services.ocr.choices import pending as pending_choices
    from app.services.ocr.verify import open_checks

    payload = doc.payload or {}
    config = field_config.for_document(db, doc) if db is not None else None
    fields = payload.get("fields") or {}
    missing = [m["code"] for m in field_config.missing_mandatory(fields, config)]
    fields = field_config.filter_fields(fields, config)
    meta = payload.get("meta") or {}
    checks = [CheckOut(id=c["id"], label=c.get("label") or c["id"], message=c.get("message"))
              for c in open_checks(meta.get("verification")) if not str(c.get("id", "")).startswith("choice_")]
    checks += [CheckOut(id=c["id"], label=c.get("label") or c["id"], message="Choose before approving.")
               for c in pending_choices(meta)]
    header = invoice_fields.header_of(fields, fields.get("custom"))
    details = invoice_fields.details_of(fields)
    if config:
        off = field_config.disabled_codes(config)
        header = {code: leaf for code, leaf in header.items() if code not in off}
        custom_header, custom_detail = field_config.custom_codes(config)
        for code in custom_header:
            header.setdefault(code, {"value": None, "confidence": None})
        for line in details:
            line["fields"] = {code: leaf for code, leaf in line["fields"].items() if code not in off}
            for code in custom_detail:
                line["fields"].setdefault(code, {"value": None, "confidence": None})
    software = None
    if config and db is not None:
        from app.models.hierarchy import SoftwareProduct

        product = db.get(SoftwareProduct, doc.software_id)
        software = product.code if product else None
    return ResultOut(invoice_id=doc.id, status=doc.status, software=software, document_kind=meta.get("document_kind"),
                     overall_confidence=doc.overall_confidence, header=header, details=details,
                     open_checks=checks, missing_mandatory=missing)


def _not_ready(doc: Document) -> None:
    if doc.status not in _READY:
        detail = {lifecycle.FAILED: doc.error or "This invoice could not be read. Process it again.",
                  lifecycle.CANCELLED: "This invoice was cancelled."}.get(
            doc.status, "This invoice is still being read. Check its status and try again shortly.")
        raise HTTPException(status_code=409, detail=detail)


# --- the nine calls ---------------------------------------------------------------------

@router.post("/upload", response_model=UploadOut, summary="Upload an invoice (PDF or photo)")
async def upload_invoice(background_tasks: BackgroundTasks, file: UploadFile = File(...),
                         allow_duplicate: bool = Form(False),
                         software: Optional[str] = Form(None, description="Code of the software this invoice is "
                                                        "for, when the client uses several."),
                         db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    """Reading starts as soon as the file is accepted; follow it with the status
    call. A file uploaded before returns the earlier invoice unless
    `allow_duplicate` is true. A PDF holding several invoices gives one each."""
    _scan_allowed(db, user)
    key_software = getattr(user, "api_software_code", None)
    out = await docs_api.submit_document(background_tasks, file=file, doc_type="invoice",
                                         allow_duplicate=allow_duplicate, software=software or key_software,
                                         db=db, user=user)
    return UploadOut(invoice_id=out.document_id, invoice_ids=out.document_ids or [out.document_id],
                     status=out.status, duplicate=out.duplicate, message=out.message)


class ProcessIn(BaseModel):
    reprocess: bool = Field(False, description="Read an invoice that was already read again from its file.")


@router.post("/{invoice_id}/process", response_model=StatusOut, summary="Start (or restart) reading")
def process_invoice(invoice_id: str, background_tasks: BackgroundTasks, body: Optional[ProcessIn] = None,
                    db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    """Reading starts on upload, so this only reports where it is - unless the
    reading failed, or `reprocess` asks to read a finished one again."""
    doc = _invoice(db, user, invoice_id)
    if doc.status == lifecycle.CANCELLED:
        raise HTTPException(status_code=409, detail="This invoice was cancelled.")
    again = doc.status == lifecycle.FAILED or (body is not None and body.reprocess
                                               and doc.status == lifecycle.NEEDS_REVIEW)
    if body is not None and body.reprocess and doc.status in (lifecycle.APPROVED, lifecycle.PUSHED):
        raise HTTPException(status_code=409, detail="An approved invoice is not read again.")
    if again:
        _scan_allowed(db, user)
        docs_api.retry_document(invoice_id, background_tasks, db=db, user=user)
        db.refresh(doc)
    return invoice_status(invoice_id, db=db, user=user)


@router.get("/history", response_model=HistoryOut, summary="Invoices uploaded before")
def invoice_history(status_filter: Optional[str] = Query(None, alias="status"),
                    from_date: Optional[date] = Query(None, description="Uploaded on or after (YYYY-MM-DD)."),
                    to_date: Optional[date] = Query(None, description="Uploaded on or before (YYYY-MM-DD)."),
                    search: Optional[str] = Query(None, description="Part of a supplier name, GSTIN or invoice number."),
                    limit: int = Query(50, ge=1, le=200), offset: int = Query(0, ge=0),
                    db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    """Newest first. Cancelled invoices are listed only when asked for with
    status=cancelled."""
    q = db.query(Document).filter(Document.shop_id == user.shop_id, Document.doc_type == "invoice",
                                  Document.partner_document_id.is_(None))
    if status_filter:
        q = q.filter(Document.status == status_filter)
    else:
        q = q.filter(Document.status != lifecycle.CANCELLED)
    if from_date:
        q = q.filter(Document.created_at >= datetime.combine(from_date, time.min, tzinfo=timezone.utc))
    if to_date:
        q = q.filter(Document.created_at <= datetime.combine(to_date, time.max, tzinfo=timezone.utc))
    q = q.order_by(Document.created_at.desc())
    if search and search.strip():
        needle = search.strip().upper()
        rows = [s for s in (_summary(d) for d in q.limit(2000).all())
                if any(needle in str(s.get(k) or "").upper() for k in ("supplier", "supplier_gstin", "invoice_no"))]
        return HistoryOut(total=len(rows), items=[SummaryOut(**r) for r in rows[offset:offset + limit]])
    total = q.count()
    return HistoryOut(total=total, items=[SummaryOut(**_summary(d)) for d in q.offset(offset).limit(limit).all()])


@router.get("/{invoice_id}/status", response_model=StatusOut, summary="Processing status")
def invoice_status(invoice_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    doc = _invoice(db, user, invoice_id)
    message = doc.error if doc.status == lifecycle.FAILED else None
    progress = doc.progress if doc.progress and "/" in doc.progress else None
    return StatusOut(invoice_id=doc.id, status=doc.status, ready=doc.status in _READY,
                     progress=progress, message=message)


@router.get("/{invoice_id}/result", response_model=ResultOut, summary="The reading: header and detail fields")
def invoice_result(invoice_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    doc = _invoice(db, user, invoice_id)
    _not_ready(doc)
    return _result(doc, db)


@router.put("/{invoice_id}/result", response_model=ResultOut, summary="Correct the reading")
def update_invoice_result(invoice_id: str, body: ResultUpdate, db: Session = Depends(get_db),
                          user: CurrentUser = Depends(invoice_user)):
    """Saving re-runs the bill's checks. An approved invoice that is changed
    goes back to needs_review and must be approved again."""
    doc = _invoice(db, user, invoice_id)
    _not_ready(doc)
    from app.services import field_config

    fields = (doc.payload or {}).get("fields") or {}
    custom_header, custom_detail = field_config.custom_codes(field_config.for_document(db, doc))
    try:
        changed = invoice_fields.apply_changes(fields, body.header, body.details,
                                               header_extra=custom_header, detail_extra=custom_detail)
    except invoice_fields.UnknownField as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    docs_api.update_document(invoice_id, DocumentUpdate(fields=changed), db=db, user=user)
    db.refresh(doc)
    return _result(doc, db)


@router.post("/{invoice_id}/approve", response_model=StatusOut, summary="Approve a verified invoice")
def approve_invoice(invoice_id: str, body: Optional[ApproveIn] = None, db: Session = Depends(get_db),
                    user: CurrentUser = Depends(invoice_user)):
    """Every open check must be listed in `acknowledged` - confirmed against the
    paper - or the approval is refused (409) with the checks still open."""
    _invoice(db, user, invoice_id)
    docs_api.approve_document(invoice_id, ApproveRequest(acknowledged=(body.acknowledged if body else [])),
                              db=db, user=user)
    return invoice_status(invoice_id, db=db, user=user)


@router.get("/{invoice_id}", response_model=DetailsOut, summary="Everything about one invoice")
def invoice_details(invoice_id: str, db: Session = Depends(get_db), user: CurrentUser = Depends(invoice_user)):
    from app.services.source import page_total
    from app.services.connectors.webhook import delivery_message

    doc = _invoice(db, user, invoice_id)
    out = DetailsOut(**_summary(doc))
    if doc.status in _READY:
        out.result = _result(doc, db)
    out.pages = (doc.source_manifest or {}).get("processed_pages")
    if out.pages is None and doc.image_ref:
        try:
            from app.services.storage import storage

            out.pages = page_total(storage.load(doc.image_ref))
        except Exception:  # noqa: BLE001 - the count is a convenience
            out.pages = None
    out.other_parts = [p.id for p in docs_api._parts_of(db, doc) if p.id != doc.id]
    for delivery in db.query(PushDelivery).filter(PushDelivery.document_id == doc.id).all():
        connector = db.get(Connector, delivery.connector_id)
        kind = connector.type if connector else None
        out.deliveries.append(DeliveryView(
            connection=connector.name if connector else None, state=delivery.delivery_state or delivery.status,
            reference=delivery.external_reference, at=delivery.updated_at or delivery.created_at,
            message=delivery_message(kind, delivery.status, delivery.delivery_state, delivery.response_code,
                                     delivery.response_body, delivery.external_reference)))
    if doc.status == lifecycle.CANCELLED:
        entry = (db.query(AuditLog).filter(AuditLog.target == doc.id, AuditLog.action == "document.cancelled")
                 .order_by(AuditLog.created_at.desc()).first())
        out.cancelled = {"at": entry.created_at.isoformat() if entry and entry.created_at else None,
                         "reason": ((entry.detail or {}).get("reason") if entry else None)}
    return out


@router.post("/{invoice_id}/cancel", response_model=StatusOut, summary="Cancel an invoice")
def cancel_invoice(invoice_id: str, body: Optional[CancelIn] = None, db: Session = Depends(get_db),
                   user: CurrentUser = Depends(invoice_user)):
    """The invoice is kept, marked cancelled, and leaves the history list. One
    already sent to the shop's software is cancelled there instead (409)."""
    doc = _invoice(db, user, invoice_id)
    if doc.status == lifecycle.CANCELLED:
        return invoice_status(invoice_id, db=db, user=user)
    if not lifecycle.can_transition(doc.status, lifecycle.CANCELLED):
        raise HTTPException(status_code=409, detail="This invoice was already sent to your software. "
                                                    "Cancel it there.")
    jobs.cancel(db, doc.id)
    doc.status = lifecycle.CANCELLED
    doc.progress = None
    reason = (body.reason or "").strip() if body else ""
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.cancelled", target=doc.id,
                    detail={"reason": reason[:500]} if reason else None))
    db.commit()
    return invoice_status(invoice_id, db=db, user=user)
