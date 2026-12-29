"""The partner's dashboard of its scans (docs/PARTNER_API.md). Any of the
partner's logins may look; only admins send a callback again."""
import json
from datetime import date
from typing import Literal, Optional
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.api.partner_scans_v1 import attempt_view, file_response
from app.core.deps import require_partner_admin, require_partner_user
from app.core.partner_auth import ApiError
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.partner_scan import SCAN_STATUSES, PartnerScan, ScanAttempt, ScanRecheck, ScanWebhook
from app.services import partner_dashboard as dashboard
from app.services import partner_scans, scan_webhooks, source

router = APIRouter()

Environment = Literal["LIVE", "UAT"]
_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def filters(start: Optional[date] = Query(None, alias="from"), end: Optional[date] = Query(None, alias="to"),
            environment: Environment = "LIVE", business_type_id: Optional[int] = None,
            document_id: Optional[int] = None, software_id: Optional[str] = None,
            client_code: Optional[str] = None, branch_code: Optional[str] = None, user_code: Optional[str] = None,
            status: Optional[str] = None, search: Optional[str] = Query(None, max_length=100)) -> dashboard.Filters:
    f = dashboard.Filters(start, end, environment, business_type_id, document_id, software_id, client_code,
                          branch_code, user_code, status or None, search)
    if f.status and f.status not in SCAN_STATUSES:
        raise HTTPException(status_code=422, detail="Unknown status.")
    try:
        f.period()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    return f


def _download(data: bytes, name: str, media_type: str) -> Response:
    return Response(data, media_type=media_type, headers={
        "Content-Disposition": f"attachment; filename*=UTF-8''{quote(name)}", "Cache-Control": "private, no-store"})


@router.get("/summary")
def summary(f=Depends(filters), db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return dashboard.summary(db, ctx[1].id, f)


@router.get("/options")
def options(db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return dashboard.options(db, ctx[1].id)


@router.get("/fields")
def fields_report(f=Depends(filters), db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return dashboard.fields_report(db, ctx[1].id, f)


@router.get("/rechecks")
def open_rechecks(environment: Environment = "LIVE", db: Session = Depends(get_db),
                  ctx=Depends(require_partner_user)):
    return dashboard.open_rechecks(db, ctx[1].id, environment)


@router.get("/deliveries")
def deliveries(environment: Environment = "LIVE", db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return dashboard.deliveries(db, ctx[1].id, environment)


@router.post("/deliveries/{webhook_id}/retry")
def retry_delivery(webhook_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_admin)):
    row = db.get(ScanWebhook, webhook_id)
    if row is None or dashboard.find(db, ctx[1].id, row.scan_id) is None:
        raise HTTPException(status_code=404, detail="Delivery not found.")
    if row.status == "DELIVERED":
        raise HTTPException(status_code=409, detail="This callback was already taken.")
    scan_webhooks.retry(db, row)
    db.commit()
    partner_scans.launch(scan_webhooks.deliver, webhook_id)
    return {"status": "ok"}


@router.get("/scans")
def scans(page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=200), f=Depends(filters),
          db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    return dashboard.page_of(db, ctx[1].id, f, page, page_size)


@router.get("/export")
def export(kind: Literal["csv", "xlsx"] = "xlsx", f=Depends(filters), db: Session = Depends(get_db),
           ctx=Depends(require_partner_user)):
    start, end = f.period()
    return _download(dashboard.export(db, ctx[1].id, f, kind), f"mediscan-scans-{start}-to-{end}.{kind}",
                     "text/csv; charset=utf-8" if kind == "csv" else _XLSX)


def _scan(db: Session, partner, scan_id: int) -> PartnerScan:
    scan = dashboard.find(db, partner.id, scan_id)
    if scan is None:
        raise HTTPException(status_code=404, detail="Scan not found.")
    return scan


@router.get("/scans/{scan_id}")
def one_scan(scan_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    user, partner = ctx
    out = dashboard.detail(db, _scan(db, partner, scan_id))
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="partner.scan_opened", target=str(scan_id)))
    db.commit()
    return out


@router.get("/scans/{scan_id}/page")
def scan_page(scan_id: int, page: int = Query(1, ge=1), db: Session = Depends(get_db),
              ctx=Depends(require_partner_user)):
    """A page of the newest file, as a picture."""
    file = partner_scans.latest_file(db, _scan(db, ctx[1], scan_id))
    if file is None:
        raise HTTPException(status_code=404, detail="There is no file.")
    try:
        return source.preview(partner_scans.load_file(file), page)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=410, detail="This page could not be displayed.")


@router.get("/scans/{scan_id}/locate")
def locate(scan_id: int, field_id: int, row: Optional[int] = Query(None, ge=1), db: Session = Depends(get_db),
           ctx=Depends(require_partner_user)):
    """Where a value stands on the page: {page, x, y, w, h} in shares of it, or null."""
    return {"box": dashboard.locate(db, _scan(db, ctx[1], scan_id), field_id, row)}


@router.get("/scans/{scan_id}/file")
def scan_file(scan_id: int, db: Session = Depends(get_db), ctx=Depends(require_partner_user)):
    user, partner = ctx
    file = partner_scans.latest_file(db, _scan(db, partner, scan_id))
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="partner.scan_file_opened", target=str(scan_id)))
    db.commit()
    try:
        return file_response(file)
    except ApiError as exc:
        raise HTTPException(status_code=exc.status, detail=exc.message)


@router.get("/scans/{scan_id}/export")
def export_scan(scan_id: int, kind: Literal["json", "xlsx"] = "json", db: Session = Depends(get_db),
                ctx=Depends(require_partner_user)):
    """Its result as data: every attempt as JSON, or the present one as Excel."""
    scan = _scan(db, ctx[1], scan_id)
    if kind == "xlsx":
        return _download(dashboard.scan_excel(dashboard.detail(db, scan)), f"{scan.wauid}.xlsx", _XLSX)
    rechecks = {r.attempt_no: r for r in db.query(ScanRecheck).filter(ScanRecheck.scan_id == scan.id)}
    rows = db.query(ScanAttempt).filter(ScanAttempt.scan_id == scan.id).order_by(ScanAttempt.attempt_no)
    body = {"wauid": scan.wauid, "scanId": scan.id, "status": scan.status, "final": scan.final_result,
            "attempts": [attempt_view(db, scan, a, rechecks.get(a.attempt_no)) for a in rows]}
    return _download(json.dumps(body, ensure_ascii=False, indent=2).encode(), f"{scan.wauid}.json",
                     "application/json")
