"""The partner API's scans (docs/PARTNER_API.md): send a document, get its
result, have it checked again, confirm it, and follow what changed."""
import asyncio
import json
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Literal, Optional
from urllib.parse import quote

import jwt
from fastapi import APIRouter, Depends, File, Form, Query, Request, Response, UploadFile
from fastapi.responses import JSONResponse
from pydantic import Field, ValidationError
from sqlalchemy import or_
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.partner_v1 import Body, check_business_type, find_document
from app.config import settings
from app.core.partner_auth import ApiCaller, ApiError, PartnerRoute, api_caller, hold, limiter
from app.database import get_db
from app.models.partner_api import POLLING, PartnerApiClient
from app.models.partner_portal import PartnerBusinessType, PartnerDocument
from app.models.partner_scan import (
    FAILED, PROCESSING, RECHECK_IN_PROGRESS, SCAN_STATUSES, PartnerScan, ScanAttempt, ScanFile, ScanRecheck,
)
from app.services import api_clients, partner_dashboard, partner_scans, scan_rechecks
from app.services.logins import aware, now
from app.services.partner_dashboard import day_start
from app.services.partner_setup import SetupError

router = APIRouter(route_class=PartnerRoute)

LINK_MINUTES = 15
_LINK = "partner_file"
_BUSY = (PROCESSING, RECHECK_IN_PROGRESS)


def india(moment: Optional[datetime]) -> Optional[str]:
    return aware(moment).astimezone(api_clients.INDIA).isoformat(timespec="seconds") if moment else None


# --- what goes in -------------------------------------------------------------------------------------

class SoftwareInfo(Body):
    software_name: str = Field(min_length=1, max_length=100)
    software_version: str = Field(min_length=1, max_length=30)
    client_company_code: str = Field(min_length=1, max_length=30)
    client_company_name: str = Field(min_length=1, max_length=150)
    branch_code: Optional[str] = Field(None, max_length=30)
    user_code: str = Field(min_length=1, max_length=30)
    user_name: str = Field(min_length=1, max_length=100)
    machine_name: Optional[str] = Field(None, max_length=100)
    device_id: Optional[str] = Field(None, max_length=100)
    financial_year: Optional[str] = Field(None, max_length=20)
    reference_no: Optional[str] = Field(None, max_length=100)
    extra: Optional[Dict[str, Any]] = None


class Person(Body):
    user_code: str = Field(min_length=1, max_length=30)
    user_name: Optional[str] = Field(None, max_length=100)


class RecheckField(Body):
    field_id: int
    row_no: Optional[int] = None
    user_value: Optional[str] = Field(None, max_length=500)


class RecheckIn(Body):
    level: Literal["DOCUMENT", "FIELD"]
    reason: Optional[str] = Field(None, max_length=300)
    requested_by: Optional[Person] = None
    fields: List[RecheckField] = []
    wait_seconds: Optional[int] = Field(None, ge=0, le=30)


class FinalValue(Body):
    field_id: int
    value: Optional[str] = Field(None, max_length=500)


class FinalRow(Body):
    row_no: int = Field(ge=1)
    fields: List[FinalValue]


class ConfirmIn(Body):
    confirmed_by: Person
    header: List[FinalValue] = []
    details: List[FinalRow] = []
    erp_voucher_no: Optional[str] = Field(None, max_length=100)


def _parse(model, text: str, name: str):
    try:
        return model.model_validate(json.loads(text))
    except json.JSONDecodeError:
        raise ApiError(400, "INVALID_REQUEST", f"{name} is not valid JSON.")
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:5])
        raise ApiError(400, "INVALID_REQUEST", f"{name}: {problems}")


# --- what goes out -------------------------------------------------------------------------------------

def _base_url(request: Request) -> str:
    if settings.public_base_url:
        return settings.public_base_url.rstrip("/")
    scheme = (request.headers.get("x-forwarded-proto") or request.url.scheme).split(",")[0].strip()
    return f"{'https' if scheme == 'https' else 'http'}://{request.headers.get('host') or request.url.netloc}"


def file_link(request: Request, scan: PartnerScan) -> str:
    """A link to the file that works for a few minutes, without a token."""
    sig = jwt.encode({"typ": _LINK, "scan": scan.id, "exp": now() + timedelta(minutes=LINK_MINUTES)},
                     settings.jwt_secret, algorithm=settings.jwt_algorithm)
    return f"{_base_url(request)}/api/partner/v1/files/{sig}"


def retry_after(db: Session, scan: PartnerScan) -> int:
    if scan.status == RECHECK_IN_PROGRESS and db.query(ScanRecheck.id).filter(
            ScanRecheck.scan_id == scan.id, ScanRecheck.status == scan_rechecks.OPEN).first():
        return 300   # a person is looking at it
    return 5 if (now() - aware(scan.status_changed_at)).total_seconds() < 60 else 30


def scan_view(db: Session, request: Request, scan: PartnerScan) -> dict:
    """The scan with its newest answer. While a recheck runs that is still the
    answer of the attempt before, which `resultAttemptNo` says."""
    attempt = partner_scans.last_answer(db, scan)
    result = scan.final_result or (attempt.result if attempt and scan.status != FAILED else None) or {}
    out = {"scanId": scan.id, "wauid": scan.wauid,
           "businessType": db.get(PartnerBusinessType, scan.business_type_id).code,
           "documentCode": db.get(PartnerDocument, scan.document_type_id).code, "status": scan.status,
           "attemptNo": scan.attempt_no, "resultAttemptNo": attempt.attempt_no if result else None,
           "overallConfidence": result.get("overallConfidence"), "pages": scan.page_count,
           "header": result.get("header") or [], "details": result.get("details") or [],
           "validations": result.get("validations") or [], "documentUrl": file_link(request, scan),
           "uploadedOn": india(scan.created_at),
           "processedOn": india(attempt.completed_at) if result else None}
    if scan.status == FAILED:
        out["error"] = {"code": scan.error_code, "message": scan.error_message}
    if scan.confirmed_at:
        out.update(confirmedOn=india(scan.confirmed_at), confirmedBy=scan.confirmed_by,
                   erpVoucherNo=scan.erp_voucher_no)
    if scan.status in _BUSY:
        out["retryAfterSeconds"] = retry_after(db, scan)
    return out


def _fetched(db: Session, scan: PartnerScan) -> None:
    if scan.status not in _BUSY and (scan.result_fetched_at is None
                                     or aware(scan.result_fetched_at) < aware(scan.status_changed_at)):
        db.query(PartnerScan).filter(PartnerScan.id == scan.id).update({"result_fetched_at": now()},
                                                                       synchronize_session=False)
    db.commit()


async def _until_done(db: Session, scan_id: int, seconds: float) -> None:
    """Wait for the scan to be no longer busy, or for the time to be up.
    Nothing is held while waiting: neither a thread nor a database connection."""
    ends = time.monotonic() + seconds

    def busy() -> bool:
        status = db.get(PartnerScan, scan_id, populate_existing=True).status
        # A recheck left to a person takes far longer than anyone waits here.
        person = status == RECHECK_IN_PROGRESS and db.query(ScanRecheck.id).filter(
            ScanRecheck.scan_id == scan_id, ScanRecheck.status == scan_rechecks.OPEN).first()
        db.commit()
        return status in _BUSY and not person

    while await run_in_threadpool(busy):
        left = ends - time.monotonic()
        if left <= 0:
            return
        await asyncio.sleep(min(0.5, left))


# --- upload ----------------------------------------------------------------------------------------------

@router.post("/scan/upload")
async def upload(request: Request, file: UploadFile = File(...),
                 business_type_code: str = Form(alias="businessTypeCode"),
                 document_code: str = Form(alias="documentCode"), wauid: str = Form(),
                 software_info: str = Form(alias="softwareInfo", description="JSON"),
                 callback_url: Optional[str] = Form(None, alias="callbackUrl"),
                 wait_seconds: Optional[int] = Form(None, alias="waitSeconds", ge=0, le=30),
                 caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """Send a document. The result comes in the answer when it is ready in
    time; otherwise the status is PROCESSING, and it follows."""
    info = _parse(SoftwareInfo, software_info, "softwareInfo")
    if info.extra and len(json.dumps(info.extra)) > 4000:
        raise ApiError(400, "INVALID_REQUEST", "softwareInfo.extra is at most 4000 characters.")
    data = await file.read(settings.partner_max_upload_mb * 1024 * 1024 + 1)

    def store():
        check_business_type(caller, business_type_code)
        document_type = find_document(db, caller, document_code)
        url = _callback(caller, callback_url)
        scan, duplicate = partner_scans.upload(db, caller, document_type, wauid.strip(), {
            "software_name": info.software_name, "software_version": info.software_version,
            "client_code": info.client_company_code.strip(),
            "client_name": " ".join(info.client_company_name.split()), "branch_code": info.branch_code,
            "user_code": info.user_code, "user_name": info.user_name,
            "machine": info.machine_name or info.device_id, "financial_year": info.financial_year,
            "reference_no": info.reference_no, "extra": info.extra}, data, file.content_type, file.filename, url)

        return scan.id, duplicate

    scan_id, duplicate = await run_in_threadpool(store)
    await _until_done(db, scan_id, settings.partner_upload_wait_seconds if wait_seconds is None else wait_seconds)

    def answer():
        scan = db.get(PartnerScan, scan_id)
        out = {**scan_view(db, request, scan), "duplicate": duplicate}
        _fetched(db, scan)
        return out

    body = await run_in_threadpool(answer)
    return JSONResponse(body, status_code=202 if body["status"] in _BUSY else 200)


def _callback(caller: ApiCaller, url: Optional[str]) -> Optional[str]:
    if not (url or "").strip() or caller.client.delivery_mode == POLLING:
        return None
    try:
        return api_clients.check_url(url)
    except SetupError as exc:
        raise ApiError(400, "INVALID_REQUEST", f"callbackUrl: {exc}")


# --- reading ------------------------------------------------------------------------------------------------

@router.get("/scan/{wauid}")
def result(wauid: str, request: Request, caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    scan = partner_scans.find(db, caller, wauid)
    out = scan_view(db, request, scan)
    _fetched(db, scan)
    return out


@router.get("/scan/{wauid}/status")
def scan_status(wauid: str, caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """A light look, for a user waiting on screen. Once in 5 seconds for each WAUID."""
    hold(("status", caller.client.id, wauid), 1, 4.5, "Ask for this status once in 5 seconds.")
    scan = partner_scans.find(db, caller, wauid)
    busy = scan.status in _BUSY
    return {"wauid": scan.wauid, "status": scan.status, "attemptNo": scan.attempt_no,
            "lastStatusChangedOn": india(scan.status_changed_at), "resultReady": not busy,
            "retryAfterSeconds": retry_after(db, scan) if busy else None}


@router.get("/scan/{wauid}/attempts")
def attempts(wauid: str, caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """Every attempt with its own values, and the rechecks that asked for them."""
    scan = partner_scans.find(db, caller, wauid)
    rechecks = {r.attempt_no: r for r in db.query(ScanRecheck).filter(ScanRecheck.scan_id == scan.id)}
    rows = db.query(ScanAttempt).filter(ScanAttempt.scan_id == scan.id).order_by(ScanAttempt.attempt_no)
    return {"wauid": scan.wauid, "status": scan.status,
            "attempts": [attempt_view(db, scan, a, rechecks.get(a.attempt_no)) for a in rows]}


def attempt_view(db: Session, scan: PartnerScan, a: ScanAttempt, recheck: Optional[ScanRecheck]) -> dict:
    result = a.result or {}
    out = {"attemptNo": a.attempt_no, "trigger": a.trigger, "processedBy": a.processed_by, "status": a.status,
           "overallConfidence": a.overall_confidence, "startedOn": india(a.created_at),
           "completedOn": india(a.completed_at), "header": result.get("header") or [],
           "details": result.get("details") or [], "validations": result.get("validations") or []}
    if recheck:
        numbers = recheck_numbers(db, scan)
        out["recheck"] = {"recheckId": recheck.id, "level": recheck.level, "reason": recheck.reason,
                          "status": recheck.status, "requestedBy": recheck.requested_by_name
                          or recheck.requested_by_code, "requestedOn": india(recheck.created_at),
                          "completedOn": india(recheck.completed_at),
                          "fields": [{"fieldId": numbers.get(f["code"]), "rowNo": f["row"],
                                      "userValue": f["userValue"]} for f in recheck.fields or []] or None}
        out["changedFields"] = result.get("changedFields") or []
    return out


def recheck_numbers(db: Session, scan: PartnerScan) -> dict:
    from app.services.partner_setup import config_of

    return {code: s["number"] for code, s in config_of(db, scan.document_type_id).items()}


@router.get("/scans/changes")
def changes(after_change_id: int = Query(0, alias="afterChangeId", ge=0), limit: int = Query(200, ge=1, le=500),
            caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """Every change of status after a change ID, for this key's software. Once a
    minute, or at once while hasMore is true."""
    key = ("changes", caller.client.id)
    hold(key, 1, 55, "Read the changes once a minute.")
    rows = partner_scans.changes_after(db, caller, after_change_id, limit + 1)
    more, rows = len(rows) > limit, rows[:limit]
    if more:
        limiter.forget(key)
    return {"changes": [{"changeId": c.id, "wauid": c.wauid, "status": c.new_status, "previousStatus": c.old_status,
                         "attemptNo": c.attempt_no, "changeReason": c.reason, "changedOn": india(c.changed_at)}
                        for c in rows],
            "nextAfterChangeId": rows[-1].id if rows else after_change_id, "hasMore": more}


@router.get("/scans")
def scans(from_date: Optional[date] = Query(None, alias="from"), to_date: Optional[date] = Query(None, alias="to"),
          document_code: Optional[str] = Query(None, alias="documentCode"), status: Optional[str] = Query(None),
          client_code: Optional[str] = Query(None, alias="clientCompanyCode"),
          search: Optional[str] = Query(None, max_length=100), page: int = Query(1, ge=1),
          page_size: int = Query(50, alias="pageSize", ge=1, le=200),
          caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """This software's scans, newest first. Days are Indian days."""
    q = db.query(PartnerScan).filter(PartnerScan.partner_id == caller.partner.id,
                                     PartnerScan.software_id == caller.software.id,
                                     PartnerScan.environment == caller.client.environment)
    if from_date:
        q = q.filter(PartnerScan.created_at >= day_start(from_date))
    if to_date:
        q = q.filter(PartnerScan.created_at < day_start(to_date + timedelta(days=1)))
    if document_code:
        codes = db.query(PartnerDocument.id).filter(
            PartnerDocument.business_type_id == caller.business_type.id,
            PartnerDocument.code == document_code.strip().upper())
        q = q.filter(PartnerScan.document_type_id.in_(codes.scalar_subquery()))
    if status:
        if status.upper() not in SCAN_STATUSES:
            raise ApiError(400, "INVALID_REQUEST", f"status is one of {', '.join(SCAN_STATUSES)}.")
        q = q.filter(PartnerScan.status == status.upper())
    if client_code:
        q = q.filter(PartnerScan.client_code == client_code.strip())
    if search and search.strip():
        needle = f"%{search.strip()}%"
        q = q.filter(or_(PartnerScan.wauid.ilike(needle), PartnerScan.reference_no.ilike(needle)))
    total = q.count()
    names = {d.id: d.code for d in db.query(PartnerDocument).filter(
        PartnerDocument.business_type_id == caller.business_type.id)}
    rows = q.order_by(PartnerScan.id.desc()).offset((page - 1) * page_size).limit(page_size).all()
    return {"total": total, "page": page, "pageSize": page_size, "scans": [
        {"scanId": s.id, "wauid": s.wauid, "documentCode": names.get(s.document_type_id), "status": s.status,
         "attemptNo": s.attempt_no, "overallConfidence": s.overall_confidence, "pages": s.page_count,
         "clientCompanyCode": s.client_code, "branchCode": s.branch_code, "userCode": s.user_code,
         "referenceNo": s.reference_no, "uploadedOn": india(s.created_at),
         "lastStatusChangedOn": india(s.status_changed_at), "erpVoucherNo": s.erp_voucher_no} for s in rows]}


@router.get("/dashboard/summary")
def dashboard_summary(from_date: Optional[date] = Query(None, alias="from"),
                      to_date: Optional[date] = Query(None, alias="to"),
                      caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """The portal's numbers for this key's software: the last 30 days unless said."""
    try:
        out = partner_dashboard.summary(db, caller.partner.id, partner_dashboard.Filters(
            from_date, to_date, caller.client.environment, software_id=caller.software.id))
    except ValueError as exc:
        raise ApiError(400, "INVALID_REQUEST", str(exc))
    t = out["totals"]
    return {"from": out["from"], "to": out["to"], "total": t["uploaded"], "success": t["success"],
            "confirmed": t["confirmed"], "recheckRequired": t["recheck_required"],
            "recheckInProgress": t["recheck_in_progress"], "processing": t["processing"], "failed": t["failed"],
            "averageConfidence": t["average_confidence"], "documents": [
                {"businessTypeCode": d["business_type_code"], "documentCode": d["document_code"],
                 "documentName": d["document"], "total": d["uploaded"], "success": d["success"],
                 "recheck": d["recheck"], "processing": d["processing"], "failed": d["failed"],
                 "averageConfidence": d["average_confidence"]} for d in out["documents"]]}


# --- the file ----------------------------------------------------------------------------------------------

def file_response(row: Optional[ScanFile]) -> Response:
    if row is None:
        raise ApiError(404, "INVALID_REQUEST", "There is no file for this attempt.")
    try:
        data = partner_scans.load_file(row)
    except Exception:  # noqa: BLE001
        raise ApiError(404, "INVALID_REQUEST", "The stored file is no longer available.")
    return Response(data, media_type=row.content_type, headers={
        "Content-Disposition": f"inline; filename*=UTF-8''{quote(row.file_name)}",
        # Shown, never run: a file someone sent is not a page of ours.
        "Content-Security-Policy": "sandbox; default-src 'none'; style-src 'unsafe-inline'",
        "X-Content-Type-Options": "nosniff", "Cache-Control": "private, no-store"})


@router.get("/scan/{wauid}/file")
def scan_file(wauid: str, attempt_no: Optional[int] = Query(None, alias="attemptNo", ge=1),
              caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """The file as it was sent; the latest one, or the one an attempt read."""
    return file_response(partner_scans.latest_file(db, partner_scans.find(db, caller, wauid), attempt_no))


@router.get("/files/{sig}")
def linked_file(sig: str, db: Session = Depends(get_db)):
    try:
        claims = jwt.decode(sig, settings.jwt_secret, algorithms=[settings.jwt_algorithm])
    except jwt.PyJWTError:
        claims = {}
    scan = db.get(PartnerScan, claims.get("scan") or 0) if claims.get("typ") == _LINK else None
    if scan is None or api_clients.stopped(db, db.get(PartnerApiClient, scan.api_client_id)):
        raise ApiError(404, "INVALID_REQUEST", "This link has expired. Get the result again for a new one.")
    return file_response(partner_scans.latest_file(db, scan))


# --- recheck and confirm --------------------------------------------------------------------------------------

@router.post("/scan/{wauid}/recheck")
async def recheck(wauid: str, request: Request, caller: ApiCaller = Depends(api_caller),
                  db: Session = Depends(get_db)):
    """Check again: JSON, or multipart/form-data with a clearer file for a
    DOCUMENT recheck. 200 with the result when it is ready within waitSeconds,
    else 202."""
    file = None
    if (request.headers.get("content-type") or "").lower().startswith("multipart/form-data"):
        form = await request.form()
        file = form.get("file")
        raw: Dict[str, Any] = {k: v for k, v in form.items() if isinstance(v, str) and v != ""}
        for key in ("fields", "requestedBy"):
            if key in raw:
                try:
                    raw[key] = json.loads(raw[key])
                except json.JSONDecodeError:
                    raise ApiError(400, "INVALID_REQUEST", f"{key} is not valid JSON.")
        body = _parse(RecheckIn, json.dumps(raw), "The request")
    else:
        body = _parse(RecheckIn, (await request.body()).decode("utf-8", "replace") or "{}", "The request")
    sent = None
    if file is not None and not isinstance(file, str):
        if body.level != "DOCUMENT":
            raise ApiError(400, "INVALID_REQUEST", "A new file goes with a DOCUMENT recheck.")
        sent = (await file.read(settings.partner_max_upload_mb * 1024 * 1024 + 1), file.content_type, file.filename)

    def start():
        scan = partner_scans.find(db, caller, wauid, lock=True)
        who = body.requested_by
        row = scan_rechecks.request(
            db, scan, level=body.level, fields=[f.model_dump() for f in body.fields], reason=body.reason,
            user_code=who.user_code if who else None, user_name=who.user_name if who else None, upload=sent)
        return scan.id, row.id, row.attempt_no

    scan_id, recheck_id, attempt_no = await run_in_threadpool(start)
    if body.wait_seconds:
        await _until_done(db, scan_id, body.wait_seconds)

    def answer():
        s = db.get(PartnerScan, scan_id, populate_existing=True)
        if s.status in _BUSY or not body.wait_seconds:
            out = {"wauid": s.wauid, "recheckId": recheck_id, "status": RECHECK_IN_PROGRESS,
                   "attemptNo": attempt_no, "retryAfterSeconds": retry_after(db, s)}
            db.commit()
            return out, 202
        attempt = partner_scans.attempt_of(db, s)
        out = {**scan_view(db, request, s), "recheckId": recheck_id,
               "changedFields": ((attempt.result if attempt else None) or {}).get("changedFields") or []}
        _fetched(db, s)
        return out, 200

    out, status = await run_in_threadpool(answer)
    return JSONResponse(out, status_code=status)


@router.post("/scan/{wauid}/confirm")
def confirm(wauid: str, body: ConfirmIn, caller: ApiCaller = Depends(api_caller), db: Session = Depends(get_db)):
    """The user accepted the result. Send only the values they changed."""
    scan = partner_scans.find(db, caller, wauid, lock=True)
    partner_scans.confirm(db, scan, [f.model_dump() for f in body.header], [r.model_dump() for r in body.details],
                          body.confirmed_by.user_code, body.erp_voucher_no)
    db.commit()
    return {"wauid": scan.wauid, "status": scan.status, "confirmedOn": india(scan.confirmed_at),
            "erpVoucherNo": scan.erp_voucher_no}
