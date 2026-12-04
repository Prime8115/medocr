"""Usage and quality analytics, end to end, for any set of workspaces.

One pass over a period gathers each workspace's numbers - documents read,
pages, how each was read, whether it arrived verified, what reviewers
corrected, approvals and their turnaround, what reached the ERP, AI calls and
tokens, problem reports and active users. Those per-workspace blocks then add
up to an organisation (a client) and to the whole platform, so every level
shows the same measures and the parts always sum to the whole.

Who sees what is decided by the API (app/api/analytics.py): the platform
admin sees every client; an organisation's admin sees its own workspaces.
"""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from statistics import median
from typing import Dict, Iterable, List, Optional

from sqlalchemy.orm import Session, load_only

from app.models.audit_log import AuditLog
from app.models.document import Document
from app.models.document_correction import DocumentCorrection
from app.models.organization import Organization
from app.models.push_delivery import PushDelivery
from app.models.shop import Shop
from app.models.user import User

MAX_DAYS = 366
FREE_READERS = ("pdf_parser", "tesseract")
DELIVERY_STATES = ("imported", "received", "file_written", "queued", "failed")


@dataclass
class Period:
    start: date
    end: date            # inclusive

    @property
    def since(self) -> datetime:
        return datetime.combine(self.start, time.min, tzinfo=timezone.utc)

    @property
    def until(self) -> datetime:
        return datetime.combine(self.end + timedelta(days=1), time.min, tzinfo=timezone.utc)

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def as_dict(self) -> dict:
        return {"from": self.start.isoformat(), "to": self.end.isoformat(), "days": self.days}


def period(days: Optional[int] = None, start: Optional[date] = None, end: Optional[date] = None,
           today: Optional[date] = None) -> Period:
    """The days asked for: an explicit range, or the last `days` (30 by default)."""
    today = today or datetime.now(timezone.utc).date()
    end = min(end or today, today)
    if start is None:
        start = end - timedelta(days=max(1, min(days or 30, MAX_DAYS)) - 1)
    if start > end:
        raise ValueError("The start date is after the end date.")
    if (end - start).days + 1 > MAX_DAYS:
        raise ValueError(f"Choose at most {MAX_DAYS} days.")
    return Period(start, end)


@dataclass
class Block:
    """One scope's numbers for the period. Blocks add up."""
    documents: int = 0
    pages: int = 0
    line_items: int = 0
    by_type: Counter = field(default_factory=Counter)
    by_status: Counter = field(default_factory=Counter)
    by_reader: Counter = field(default_factory=Counter)
    read: int = 0                 # finished reading (has a verdict)
    verified_on_arrival: int = 0
    approved: int = 0             # approved or sent on
    corrections: int = 0
    corrected_documents: set = field(default_factory=set)
    deliveries: Counter = field(default_factory=Counter)
    ai_documents: int = 0
    ai_calls: int = 0
    ai_tokens: int = 0
    ai_seconds: float = 0.0
    reports: int = 0
    users: set = field(default_factory=set)
    turnaround: List[float] = field(default_factory=list)   # minutes, upload to first approval
    daily: Dict[str, Counter] = field(default_factory=lambda: defaultdict(Counter))
    last_activity: Optional[datetime] = None

    def add(self, other: "Block") -> "Block":
        for name in ("documents", "pages", "line_items", "read", "verified_on_arrival", "approved",
                     "corrections", "ai_documents", "ai_calls", "ai_tokens", "ai_seconds", "reports"):
            setattr(self, name, getattr(self, name) + getattr(other, name))
        for name in ("by_type", "by_status", "by_reader", "deliveries"):
            getattr(self, name).update(getattr(other, name))
        self.corrected_documents |= other.corrected_documents
        self.users |= other.users
        self.turnaround += other.turnaround
        for day, counts in other.daily.items():
            self.daily[day].update(counts)
        if other.last_activity and (not self.last_activity or other.last_activity > self.last_activity):
            self.last_activity = other.last_activity
        return self

    def as_dict(self, with_daily: bool = False, period_: Optional[Period] = None) -> dict:
        read = self.read or 0
        free = sum(n for k, n in self.by_reader.items() if k in FREE_READERS)
        out = {
            "documents": self.documents,
            "pages": self.pages,
            "line_items": self.line_items,
            "by_type": dict(self.by_type),
            "by_status": dict(self.by_status),
            "by_reader": dict(self.by_reader),
            "free_reader_share": _ratio(free, sum(self.by_reader.values())),
            "read": read,
            "verified_on_arrival": self.verified_on_arrival,
            "verified_rate": _ratio(self.verified_on_arrival, read),
            "approved": self.approved,
            "approval_rate": _ratio(self.approved, self.documents),
            "failed": self.by_status.get("failed", 0),
            "corrections": self.corrections,
            "corrected_documents": len(self.corrected_documents),
            "deliveries": {"total": sum(self.deliveries.values()),
                           **{s: self.deliveries.get(s, 0) for s in DELIVERY_STATES}},
            "ai": {"documents": self.ai_documents, "calls": self.ai_calls,
                   "tokens": self.ai_tokens, "seconds": round(self.ai_seconds, 1)},
            "reports": self.reports,
            "active_users": len(self.users),
            "turnaround_minutes_median": round(median(self.turnaround), 1) if self.turnaround else None,
            "last_activity": self.last_activity.isoformat() if self.last_activity else None,
        }
        if with_daily and period_:
            out["daily"] = [
                {"date": d.isoformat(), **{k: self.daily.get(d.isoformat(), Counter()).get(k, 0)
                                           for k in ("uploaded", "approved", "failed")}}
                for d in (period_.start + timedelta(days=i) for i in range(period_.days))
            ]
        return out


def _ratio(part: int, whole: int) -> Optional[float]:
    return round(part / whole, 4) if whole else None


def _aware(moment: Optional[datetime]) -> Optional[datetime]:
    if moment is None:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def _touch(block: Block, moment: Optional[datetime]) -> None:
    moment = _aware(moment)
    if moment and (not block.last_activity or moment > block.last_activity):
        block.last_activity = moment


def workspace_blocks(db: Session, shop_ids: Optional[Iterable[str]], p: Period) -> Dict[str, Block]:
    """Each workspace's block for the period. `shop_ids` None means every workspace."""
    ids = None if shop_ids is None else list(shop_ids)
    blocks: Dict[str, Block] = defaultdict(Block)
    if ids is not None and not ids:
        return blocks

    def scoped(query, column):
        return query if ids is None else query.filter(column.in_(ids))

    created: Dict[str, datetime] = {}
    docs = scoped(db.query(Document), Document.shop_id).filter(
        Document.created_at >= p.since, Document.created_at < p.until).options(
        load_only(Document.id, Document.shop_id, Document.doc_type, Document.status, Document.payload,
                  Document.created_by, Document.created_at, Document.source_manifest))
    for doc in docs.yield_per(200):
        b = blocks[doc.shop_id]
        b.documents += 1
        b.by_type[doc.doc_type or "unknown"] += 1
        b.by_status[doc.status or "unknown"] += 1
        payload = doc.payload if isinstance(doc.payload, dict) else {}
        meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
        fields = payload.get("fields") if isinstance(payload.get("fields"), dict) else {}
        manifest = doc.source_manifest if isinstance(doc.source_manifest, dict) else {}
        pages = meta.get("pages") or manifest.get("input_pages") or 0
        b.pages += pages if isinstance(pages, int) else 0
        items = fields.get("line_items") or fields.get("medications") or []
        b.line_items += len(items) if isinstance(items, list) else 0
        if meta.get("pipeline"):
            b.by_reader[str(meta["pipeline"])] += 1
        verdict = (meta.get("verification") or {}).get("verdict") if isinstance(meta.get("verification"), dict) else None
        if verdict:
            b.read += 1
            b.verified_on_arrival += verdict == "verified"
        if doc.status in ("approved", "pushed"):
            b.approved += 1
        calls = meta.get("ai_calls") if isinstance(meta.get("ai_calls"), dict) else None
        if calls:
            b.ai_documents += 1
            b.ai_calls += int(calls.get("count") or 0)
            b.ai_tokens += int(calls.get("total_tokens") or 0)
            b.ai_seconds += float(calls.get("seconds") or 0)
        if doc.created_by:
            b.users.add(doc.created_by)
        day = _aware(doc.created_at).date().isoformat()
        b.daily[day]["uploaded"] += 1
        if doc.status == "failed":
            b.daily[day]["failed"] += 1
        created[doc.id] = _aware(doc.created_at)
        _touch(b, doc.created_at)

    # Approvals in the period: turnaround from upload, and the daily count.
    approvals = scoped(db.query(AuditLog), AuditLog.shop_id).filter(
        AuditLog.action == "document.approved", AuditLog.created_at >= p.since, AuditLog.created_at < p.until
    ).options(load_only(AuditLog.shop_id, AuditLog.target, AuditLog.created_at, AuditLog.actor_id))
    first_approval: Dict[str, tuple] = {}
    for row in approvals.yield_per(500):
        if not row.shop_id:
            continue
        b = blocks[row.shop_id]
        b.daily[_aware(row.created_at).date().isoformat()]["approved"] += 1
        if row.actor_id:
            b.users.add(row.actor_id)
        _touch(b, row.created_at)
        at = _aware(row.created_at)
        if row.target and (row.target not in first_approval or at < first_approval[row.target][1]):
            first_approval[row.target] = (row.shop_id, at)
    for doc_id, (shop_id, at) in first_approval.items():
        if doc_id in created:
            blocks[shop_id].turnaround.append(max(0.0, (at - created[doc_id]).total_seconds() / 60))

    reports = scoped(db.query(AuditLog), AuditLog.shop_id).filter(
        AuditLog.action == "document.reported", AuditLog.created_at >= p.since, AuditLog.created_at < p.until
    ).options(load_only(AuditLog.shop_id))
    for row in reports.yield_per(500):
        if row.shop_id:
            blocks[row.shop_id].reports += 1

    corrections = scoped(db.query(DocumentCorrection), DocumentCorrection.shop_id).filter(
        DocumentCorrection.created_at >= p.since, DocumentCorrection.created_at < p.until
    ).options(load_only(DocumentCorrection.shop_id, DocumentCorrection.document_id,
                        DocumentCorrection.corrected_by, DocumentCorrection.created_at))
    for row in corrections.yield_per(500):
        b = blocks[row.shop_id]
        b.corrections += 1
        b.corrected_documents.add(row.document_id)
        if row.corrected_by:
            b.users.add(row.corrected_by)

    deliveries = scoped(db.query(PushDelivery.delivery_state, PushDelivery.status, Document.shop_id)
                        .join(Document, Document.id == PushDelivery.document_id), Document.shop_id).filter(
        PushDelivery.created_at >= p.since, PushDelivery.created_at < p.until)
    for state, status, shop_id in deliveries.yield_per(500):
        blocks[shop_id].deliveries[state or ("failed" if status == "failed" else "received")] += 1
    return blocks


def _seats(db: Session, shop_ids: List[str]) -> int:
    return db.query(User).filter(User.shop_id.in_(shop_ids), User.is_active.is_(True)).count() if shop_ids else 0


def org_report(db: Session, org: Organization, p: Period, shop_ids: Optional[List[str]] = None) -> dict:
    """One client: its totals and each workspace (institute) beside them."""
    from app.services.licensing import summary

    shops = db.query(Shop).filter(Shop.org_id == org.id).order_by(Shop.name).all()
    if shop_ids is not None:
        shops = [s for s in shops if s.id in set(shop_ids)]
    blocks = workspace_blocks(db, [s.id for s in shops], p)
    total = Block()
    institutes = []
    for shop in shops:
        block = blocks.get(shop.id, Block())
        total.add(block)
        institutes.append({"id": shop.id, "name": shop.name, "stats": block.as_dict()})
    return {"period": p.as_dict(), "org": summary(db, org), "totals": total.as_dict(True, p),
            "institutes": institutes}


def solo_report(db: Session, shop: Shop, p: Period) -> dict:
    """A workspace outside any organisation (an older single-shop account)."""
    block = workspace_blocks(db, [shop.id], p).get(shop.id, Block())
    return {"period": p.as_dict(), "org": None, "totals": block.as_dict(True, p),
            "institutes": [{"id": shop.id, "name": shop.name, "stats": block.as_dict()}]}


def partner_report(db: Session, partner, p: Period) -> dict:
    """An ERP partner's clients: totals and one line per client. Counts only,
    never a bill."""
    from app.services.licensing import summary

    orgs = db.query(Organization).filter(Organization.partner_id == partner.id).order_by(Organization.name).all()
    shops = db.query(Shop).filter(Shop.org_id.in_([o.id for o in orgs])).all() if orgs else []
    blocks = workspace_blocks(db, [s.id for s in shops], p) if shops else {}
    by_org: Dict[str, List[Shop]] = defaultdict(list)
    for shop in shops:
        by_org[shop.org_id].append(shop)
    total = Block()
    clients = []
    for org in orgs:
        block = Block()
        for shop in by_org.get(org.id, []):
            block.add(blocks.get(shop.id, Block()))
        total.add(block)
        clients.append({"id": org.id, "kind": "organisation", "name": org.name, "licence": summary(db, org),
                        "workspaces": len(by_org.get(org.id, [])), "stats": block.as_dict()})
    return {"period": p.as_dict(), "totals": total.as_dict(True, p), "clients": clients,
            "partner": {"id": partner.id, "name": partner.name, "clients": len(orgs),
                        "workspaces": len(shops),
                        "clients_with_activity": sum(1 for c in clients if c["stats"]["documents"])}}


def platform_report(db: Session, p: Period) -> dict:
    """Every client: overall totals and each client's line, for the platform admin."""
    from app.services.licensing import summary

    blocks = workspace_blocks(db, None, p)
    shops = db.query(Shop).all()
    by_org: Dict[Optional[str], List[Shop]] = defaultdict(list)
    for shop in shops:
        by_org[shop.org_id].append(shop)
    total = Block()
    clients = []
    for org in db.query(Organization).order_by(Organization.name).all():
        block = Block()
        for shop in by_org.get(org.id, []):
            block.add(blocks.get(shop.id, Block()))
        total.add(block)
        clients.append({"id": org.id, "kind": "organisation", "name": org.name, "licence": summary(db, org),
                        "workspaces": len(by_org.get(org.id, [])), "stats": block.as_dict()})
    # Older accounts with no organisation: each is its own client line.
    for shop in sorted(by_org.get(None, []), key=lambda s: s.name or ""):
        block = blocks.get(shop.id, Block())
        total.add(block)
        clients.append({"id": shop.id, "kind": "workspace", "name": shop.name, "licence": None,
                        "workspaces": 1, "seats": _seats(db, [shop.id]), "stats": block.as_dict()})
    return {
        "period": p.as_dict(),
        "totals": total.as_dict(True, p),
        "clients": clients,
        "platform": {
            "organisations": sum(1 for c in clients if c["kind"] == "organisation"),
            "active_organisations": sum(1 for c in clients if c["kind"] == "organisation"
                                        and c["licence"]["is_active"] and not c["licence"]["expired"]),
            "workspaces": len(shops),
            "users": db.query(User).filter(User.is_active.is_(True)).count(),
            "clients_with_activity": sum(1 for c in clients if c["stats"]["documents"]),
        },
    }
