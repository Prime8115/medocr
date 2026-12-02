"""Analytics: the platform admin's view of every client, and each
organisation admin's view of their own institutes (workspaces).

Numbers come from services/analytics.py; this module only decides scope.
"""
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.core.deps import CurrentUser, require_owner, require_platform_admin
from app.database import get_db
from app.models.organization import Organization
from app.models.shop import Shop
from app.services import analytics

router = APIRouter()


def _period(days: Optional[int], start: Optional[date], end: Optional[date]) -> analytics.Period:
    try:
        return analytics.period(days, start, end)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))


_DAYS = Query(None, ge=1, le=analytics.MAX_DAYS, description="The last N days (default 30)")
_FROM = Query(None, alias="from", description="First day, YYYY-MM-DD")
_TO = Query(None, alias="to", description="Last day, YYYY-MM-DD")


@router.get("/platform/analytics")
def platform_analytics(days: Optional[int] = _DAYS, start: Optional[date] = _FROM, end: Optional[date] = _TO,
                       db: Session = Depends(get_db), user: CurrentUser = Depends(require_platform_admin)):
    """Overall numbers and one line per client."""
    return analytics.platform_report(db, _period(days, start, end))


@router.get("/platform/analytics/clients/{client_id}")
def client_analytics(client_id: str, days: Optional[int] = _DAYS, start: Optional[date] = _FROM,
                     end: Optional[date] = _TO, db: Session = Depends(get_db),
                     user: CurrentUser = Depends(require_platform_admin)):
    """One client, institute by institute. A client is an organisation, or an
    older single workspace with none."""
    p = _period(days, start, end)
    org = db.get(Organization, client_id)
    if org is not None:
        return analytics.org_report(db, org, p)
    shop = db.get(Shop, client_id)
    if shop is not None and shop.org_id is None:
        return analytics.solo_report(db, shop, p)
    raise HTTPException(status_code=404, detail="Client not found")


@router.get("/org/analytics")
def org_analytics(days: Optional[int] = _DAYS, start: Optional[date] = _FROM, end: Optional[date] = _TO,
                  db: Session = Depends(get_db), user: CurrentUser = Depends(require_owner)):
    """The signed-in admin's organisation, institute by institute."""
    p = _period(days, start, end)
    if user.org_id:
        org = db.get(Organization, user.org_id)
        if org is None:
            raise HTTPException(status_code=404, detail="Organisation not found")
        return analytics.org_report(db, org, p)
    return analytics.solo_report(db, db.get(Shop, user.shop_id), p)
