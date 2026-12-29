"""MediScan's review queue of partners' rechecks (services/scan_reviews.py).
For MediScan's own people only."""
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.documents import render_source_page
from app.core.deps import require_platform_admin
from app.core.partner_auth import ApiError
from app.database import get_db
from app.models.audit_log import AuditLog
from app.models.user import User
from app.services import scan_reviews

router = APIRouter()

_GONE = "This recheck is no longer waiting. Someone else may have finished it."


class Value(BaseModel):
    field_id: int
    value: Optional[str] = Field(None, max_length=500)


class Row(BaseModel):
    row_no: int = Field(ge=1)
    fields: List[Value]


class Reviewed(BaseModel):
    """Only the values the reviewer changed."""
    header: List[Value] = []
    details: List[Row] = []


def _open(db: Session, recheck_id: int, lock: bool = False):
    found = scan_reviews.find(db, recheck_id, lock)
    if found is None:
        db.rollback()
        raise HTTPException(status_code=409, detail=_GONE)
    return found


@router.get("")
def list_reviews(db: Session = Depends(get_db), _: User = Depends(require_platform_admin)):
    return scan_reviews.waiting(db)


@router.get("/{recheck_id}")
def one_review(recheck_id: int, db: Session = Depends(get_db), me: User = Depends(require_platform_admin)):
    recheck, scan, doc = _open(db, recheck_id)
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.review_opened", target=str(scan.id)))
    out = scan_reviews.detail(db, recheck, scan, doc)
    db.commit()
    return out


@router.get("/{recheck_id}/source")
def review_page(recheck_id: int, page: int = Query(1, ge=1), db: Session = Depends(get_db),
                _: User = Depends(require_platform_admin)):
    return render_source_page(_open(db, recheck_id)[2], page)


@router.post("/{recheck_id}/complete")
def complete_review(recheck_id: int, body: Reviewed, db: Session = Depends(get_db),
                    me: User = Depends(require_platform_admin)):
    recheck, scan, doc = _open(db, recheck_id, lock=True)
    db.add(AuditLog(shop_id=me.shop_id, actor_id=me.id, action="platform.review_completed", target=str(scan.id),
                    detail={"fields": [v.field_id for v in body.header]
                            + [f"{r.row_no}:{v.field_id}" for r in body.details for v in r.fields]}))
    try:
        scan_reviews.complete(db, recheck, scan, doc, [v.model_dump() for v in body.header],
                              [r.model_dump() for r in body.details], me.id)
    except ApiError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=exc.message)
    except ValueError as exc:
        db.rollback()
        raise HTTPException(status_code=422, detail=str(exc)[:300])
    return {"wauid": scan.wauid, "status": scan.status}
