"""What a partner sees of its scans: totals, trends, lists, one scan in full,
how well each field is read, and what was not delivered (docs/PARTNER_API.md)."""
from __future__ import annotations

import csv
import io
from collections import Counter
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from datetime import time as day_time
from typing import Dict, List, Optional

from sqlalchemy import func, or_
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.hierarchy import SoftwareProduct
from app.models.organization import Organization
from app.models.partner_api import PartnerApiClient
from app.models.partner_portal import PartnerBusinessType, PartnerDocument
from app.models.partner_scan import (
    CONFIRMED, FAILED, PROCESSING, RECHECK_IN_PROGRESS, RECHECK_REQUIRED, RECHECKED, SUCCESS, PartnerScan,
    ScanAttempt, ScanFile, ScanRecheck, ScanWebhook,
)
from app.services import field_training, partner_scans, partner_setup, scan_locate, scan_result
from app.services.api_clients import INDIA
from app.services.logins import aware, now

MOST_DAYS = 366
MOST_EXPORTED = 20_000
BUCKETS = {SUCCESS: "success", RECHECKED: "success", CONFIRMED: "success", RECHECK_REQUIRED: "recheck",
           RECHECK_IN_PROGRESS: "recheck", PROCESSING: "processing", FAILED: "failed"}


def day_start(day: date) -> datetime:
    return datetime.combine(day, day_time.min, tzinfo=INDIA).astimezone(timezone.utc)


def stamp(moment: Optional[datetime]) -> Optional[str]:
    return aware(moment).astimezone(INDIA).isoformat(timespec="seconds") if moment else None


@dataclass
class Filters:
    start: Optional[date] = None
    end: Optional[date] = None
    environment: Optional[str] = "LIVE"
    business_type_id: Optional[int] = None
    document_id: Optional[int] = None
    software_id: Optional[str] = None
    client_code: Optional[str] = None
    branch_code: Optional[str] = None
    user_code: Optional[str] = None
    status: Optional[str] = None
    search: Optional[str] = None

    def period(self) -> tuple:
        end = self.end or datetime.now(INDIA).date()
        start = self.start or end - timedelta(days=29)
        if start > end:
            raise ValueError("The period ends before it begins.")
        if (end - start).days >= MOST_DAYS:
            raise ValueError("A period is at most a year.")
        return start, end


def query(db: Session, partner_id: str, f: Filters, *columns):
    start, end = f.period()
    q = (db.query(*columns) if columns else db.query(PartnerScan)).filter(
        PartnerScan.partner_id == partner_id, PartnerScan.created_at >= day_start(start),
        PartnerScan.created_at < day_start(end + timedelta(days=1)))
    for column, wanted in ((PartnerScan.environment, f.environment), (PartnerScan.business_type_id, f.business_type_id),
                           (PartnerScan.document_type_id, f.document_id), (PartnerScan.software_id, f.software_id),
                           (PartnerScan.client_code, f.client_code), (PartnerScan.branch_code, f.branch_code),
                           (PartnerScan.user_code, f.user_code), (PartnerScan.status, f.status)):
        if wanted:
            q = q.filter(column == wanted)
    if f.search and f.search.strip():
        needle = f"%{f.search.strip()}%"
        q = q.filter(or_(PartnerScan.wauid.ilike(needle), PartnerScan.reference_no.ilike(needle)))
    return q


# --- totals ------------------------------------------------------------------------------------------------

def _blank() -> dict:
    return {"uploaded": 0, "success": 0, "recheck": 0, "processing": 0, "failed": 0}


def _average(values: List[float]) -> Optional[float]:
    return round(sum(values) / len(values), 1) if values else None


def summary(db: Session, partner_id: str, f: Filters) -> dict:
    start, end = f.period()
    rows = query(db, partner_id, f, PartnerScan.created_at, PartnerScan.status, PartnerScan.document_type_id,
                 PartnerScan.overall_confidence, PartnerScan.field_counts).all()
    total, statuses, sure = _blank(), Counter(), []
    days = {start + timedelta(days=n): _blank() for n in range((end - start).days + 1)}
    kinds: Dict[int, dict] = {}
    for created, status, kind, confidence, counts in rows:
        bucket, day = BUCKETS[status], aware(created).astimezone(INDIA).date()
        k = kinds.setdefault(kind, {**_blank(), "sure": [], "fields": Counter()})
        for box in (total, days[day], k):
            box["uploaded"] += 1
            box[bucket] += 1
        statuses[status] += 1
        if confidence is not None:
            sure.append(confidence)
            k["sure"].append(confidence)
        for code, c in (counts or {}).items():
            k["fields"][code] += c[5]
    views = {d["id"]: d for d in partner_setup.document_views(db, partner_id)}
    names = {d["code"]: d["name"] for d in partner_setup.available_fields(db, partner_id)} if kinds else {}
    db.commit()
    documents = []
    for kind, k in sorted(kinds.items()):
        worst = next(((c, n) for c, n in k["fields"].most_common(1) if n), None)
        documents.append({
            "document_id": kind, "document": views[kind]["name"], "document_code": views[kind]["code"],
            "business_type": views[kind]["business_type"], "business_type_code": views[kind]["business_type_code"],
            **{b: k[b] for b in _blank()}, "average_confidence": _average(k["sure"]),
            "worst_field": names.get(worst[0], worst[0]) if worst else None,
            "worst_field_errors": worst[1] if worst else 0})
    return {"from": start.isoformat(), "to": end.isoformat(), "totals": {
                **total, "confirmed": statuses[CONFIRMED], "recheck_required": statuses[RECHECK_REQUIRED],
                "recheck_in_progress": statuses[RECHECK_IN_PROGRESS], "average_confidence": _average(sure)},
            "documents": documents,
            "daily": [{"date": day.isoformat(), **box} for day, box in days.items()]}


def fields_report(db: Session, partner_id: str, f: Filters) -> List[dict]:
    """How each field was read, for each document, the most troublesome first."""
    sums: Dict[tuple, List[int]] = {}
    for kind, counts in query(db, partner_id, f, PartnerScan.document_type_id, PartnerScan.field_counts):
        for code, c in (counts or {}).items():
            row = sums.setdefault((kind, code), [0] * 6)
            for i in range(6):
                row[i] += c[i]
    views = {d["id"]: d for d in partner_setup.document_views(db, partner_id)}
    out = []
    configs = {kind: partner_setup.config_of(db, kind) for kind in {k for k, _ in sums} | {
        d["id"] for d in views.values() if not f.document_id or d["id"] == f.document_id}}
    for kind, config in configs.items():
        if f.business_type_id and views[kind]["business_type_id"] != f.business_type_id:
            continue
        trainings = field_training.of_document(db, kind)
        for code, s in config.items():
            c = sums.get((kind, code))
            own = s["enabled"] and not s["is_builtin"]
            if c is None and not own:
                continue
            c = c or [0] * 6
            out.append({"document": views[kind]["name"], "business_type": views[kind]["business_type_code"],
                        "field": s["name"], "field_name": s["api_name"], "values": c[0], "missing": c[1],
                        "low_confidence": c[2], "invalid": c[3], "corrected": c[4],
                        "right": round(100 * (c[0] - c[5]) / c[0], 1) if c[0] else None,
                        "training": field_training.status_of(trainings.get(code)) if own else None,
                        "training_accuracy": trainings[code].accuracy if own and code in trainings else None})
    db.commit()
    return sorted(out, key=lambda r: (r["right"] is None, r["right"] or 0, r["field"]))


def options(db: Session, partner_id: str) -> dict:
    """What the filters can be set to: the setup, and the clients, branches and
    users seen on scans."""
    def seen(*columns):
        return db.query(*columns).filter(PartnerScan.partner_id == partner_id).distinct().order_by(columns[0]).limit(
            500).all()

    clients = (db.query(PartnerScan.client_code, Organization.name)
               .join(Organization, Organization.id == PartnerScan.org_id)
               .filter(PartnerScan.partner_id == partner_id).distinct().order_by(PartnerScan.client_code).limit(500))
    return {"business_types": [{"id": b.id, "name": b.name} for b in partner_setup.business_types(db, partner_id)],
            "documents": [{"id": d["id"], "name": d["name"], "business_type_id": d["business_type_id"],
                           "business_type": d["business_type"]} for d in partner_setup.document_views(db, partner_id)],
            "software": [{"id": s.id, "name": s.name} for s in db.query(SoftwareProduct).filter(
                SoftwareProduct.partner_id == partner_id).order_by(SoftwareProduct.name)],
            "clients": [{"code": code, "name": name} for code, name in clients],
            "branches": [b for (b,) in seen(PartnerScan.branch_code) if b],
            "users": [{"code": c, "name": n} for c, n in seen(PartnerScan.user_code, PartnerScan.user_name) if c]}


# --- lists ---------------------------------------------------------------------------------------------------

def lines(db: Session, scans: List[PartnerScan]) -> List[dict]:
    documents = {d.id: d for d in db.query(PartnerDocument).filter(
        PartnerDocument.id.in_({s.document_type_id for s in scans} or {0}))}
    types = {b.id: b for b in db.query(PartnerBusinessType).filter(
        PartnerBusinessType.id.in_({s.business_type_id for s in scans} or {0}))}
    clients = {o.id: o.name for o in db.query(Organization).filter(
        Organization.id.in_({s.org_id for s in scans} or {""}))}
    return [{"id": s.id, "wauid": s.wauid, "uploaded_at": stamp(s.created_at), "environment": s.environment,
             "business_type": types[s.business_type_id].code, "document": documents[s.document_type_id].name,
             "software": " ".join(filter(None, [s.software_name, s.software_version])), "client_code": s.client_code,
             "client": clients.get(s.org_id), "branch": s.branch_code, "user": s.user_name or s.user_code,
             "reference_no": s.reference_no, "pages": s.page_count, "status": s.status, "attempts": s.attempt_no,
             "confidence": s.overall_confidence, "status_changed_at": stamp(s.status_changed_at),
             "waiting_minutes": int((now() - aware(s.status_changed_at)).total_seconds() // 60)}
            for s in scans]


def page_of(db: Session, partner_id: str, f: Filters, page: int, size: int) -> dict:
    q = query(db, partner_id, f)
    return {"total": q.count(), "page": page, "page_size": size, "scans": lines(
        db, q.order_by(PartnerScan.id.desc()).offset((page - 1) * size).limit(size).all())}


def open_rechecks(db: Session, partner_id: str, environment: str) -> List[dict]:
    """What still needs someone, the longest wait first."""
    return lines(db, db.query(PartnerScan).filter(
        PartnerScan.partner_id == partner_id, PartnerScan.environment == environment,
        PartnerScan.status.in_((RECHECK_REQUIRED, RECHECK_IN_PROGRESS)))
        .order_by(PartnerScan.status_changed_at, PartnerScan.id).limit(500).all())


def deliveries(db: Session, partner_id: str, environment: str) -> dict:
    """Callbacks not taken yet, and finished results nobody has read."""
    rows = (db.query(ScanWebhook, PartnerScan).join(PartnerScan, PartnerScan.id == ScanWebhook.scan_id)
            .filter(PartnerScan.partner_id == partner_id, PartnerScan.environment == environment))
    counts = dict(rows.with_entities(ScanWebhook.status, func.count(ScanWebhook.id)).group_by(ScanWebhook.status).all())
    latest = rows.order_by(ScanWebhook.status == "DELIVERED", ScanWebhook.id.desc()).limit(100).all()
    unread = (db.query(PartnerScan).filter(
        PartnerScan.partner_id == partner_id, PartnerScan.environment == environment,
        PartnerScan.status.in_((SUCCESS, RECHECK_REQUIRED, RECHECKED, FAILED)),
        or_(PartnerScan.result_fetched_at.is_(None), PartnerScan.result_fetched_at < PartnerScan.status_changed_at))
        .order_by(PartnerScan.status_changed_at).limit(200).all())
    return {"counts": {s.lower(): counts.get(s, 0) for s in ("PENDING", "DELIVERED", "FAILED")},
            "webhooks": [webhook_view(w, s) for w, s in latest], "unread": lines(db, unread)}


def webhook_view(w: ScanWebhook, scan: PartnerScan) -> dict:
    return {"id": w.id, "scan_id": scan.id, "wauid": scan.wauid, "event": w.event, "url": w.target_url,
            "status": w.status, "attempts": w.attempts, "http_status": w.last_http_status, "error": w.last_error,
            "next_try_at": stamp(w.next_try_at), "delivered_at": stamp(w.delivered_at), "made_at": stamp(w.created_at)}


# --- one scan ----------------------------------------------------------------------------------------------------

def find(db: Session, partner_id: str, scan_id: int) -> Optional[PartnerScan]:
    scan = db.get(PartnerScan, scan_id)
    return scan if scan is not None and scan.partner_id == partner_id else None


def detail(db: Session, scan: PartnerScan) -> dict:
    config = partner_setup.config_of(db, scan.document_type_id)
    names = {s["number"]: s["name"] for s in config.values()}
    codes = {code: s["number"] for code, s in config.items()}

    def named(result: Optional[dict]) -> Optional[dict]:
        for _, e in scan_result.every(result or {}):
            e["name"] = names.get(e["fieldId"], e["fieldName"])
        for e in (result or {}).get("changedFields") or []:
            e["name"] = names.get(e["fieldId"], e["fieldName"])
        return result

    attempts = db.query(ScanAttempt).filter(ScanAttempt.scan_id == scan.id).order_by(ScanAttempt.attempt_no).all()
    rechecks = {r.attempt_no: r for r in db.query(ScanRecheck).filter(ScanRecheck.scan_id == scan.id)}
    files = db.query(ScanFile).filter(ScanFile.scan_id == scan.id).order_by(ScanFile.id).all()
    last = partner_scans.last_answer(db, scan)
    client = db.get(PartnerApiClient, scan.api_client_id)
    history = []
    for a in attempts:
        r = rechecks.get(a.attempt_no)
        if r is None:
            continue
        history.append({
            "id": r.id, "attempt_no": a.attempt_no, "level": r.level, "reason": r.reason, "status": r.status,
            "asked": [{"name": names.get(codes.get(x["code"]), x["code"]), "row": x["row"], "user_value": x["userValue"]}
                      for x in r.fields or []],
            "by": r.requested_by_name or r.requested_by_code, "at": stamp(r.created_at),
            "completed_at": stamp(r.completed_at), "processed_by": a.processed_by if a.completed_at else None,
            "changes": (named(dict(a.result)) or {}).get("changedFields") or [] if a.result else []})
    webhooks = db.query(ScanWebhook).filter(ScanWebhook.scan_id == scan.id).order_by(ScanWebhook.id).all()
    return {**lines(db, [scan])[0],
            "result": named(scan.final_result or (last.result if last and scan.status != FAILED else None)),
            "result_attempt": last.attempt_no if last else None, "history": history,
            "error": scan.error_message if scan.status == FAILED else None,
            "file": {"name": files[-1].file_name, "type": files[-1].content_type, "bytes": files[-1].size_bytes,
                     "sent": len(files)} if files else None,
            "info": {"software_name": scan.software_name, "software_version": scan.software_version,
                     "machine": scan.machine, "financial_year": scan.financial_year, "user_code": scan.user_code,
                     "user_name": scan.user_name, "extra": scan.extra, "api_key": client.client_id,
                     "request_ip": scan.request_ip},
            "confirmed": {"at": stamp(scan.confirmed_at), "by": scan.confirmed_by, "voucher_no": scan.erp_voucher_no}
            if scan.confirmed_at else None,
            "fetched_at": stamp(scan.result_fetched_at), "webhooks": [webhook_view(w, scan) for w in webhooks]}


def locate(db: Session, scan: PartnerScan, field_id: int, row: Optional[int]) -> Optional[dict]:
    """Where a value of the present answer stands on the page, if it can be found."""
    from app.services import field_config

    config = partner_setup.config_of(db, scan.document_type_id)
    code = next((c for c, s in config.items() if s["number"] == field_id), None)
    file = partner_scans.latest_file(db, scan)
    fields = (db.get(Document, scan.document_id).payload or {}).get("fields") or {}
    items = fields.get("line_items") or []
    if code is None or file is None or (row is not None and not 1 <= row <= len(items)):
        return None
    setting, beside = config[code], None
    if setting["field_type"] == "header":
        leaf = field_config._header_leaf(fields, code, setting["is_builtin"])
    else:
        if row is None:
            return None
        item = items[row - 1] or {}
        leaf = field_config._detail_leaf(item, code, setting["is_builtin"])
        beside = [(item.get(k) or {}).get("value") for k in ("description", "batch_no") if k != code]
        beside = [b for b in beside if b] or None
    value = str((leaf or {}).get("value") or "").strip()
    if not value:
        return None
    shown = scan_result.format_value(code, setting["data_type"], value)[0]
    key, sha = file.storage_ref, file.sha256
    data = partner_scans.load_file(file)
    db.commit()   # looking may take a while
    return scan_locate.locate(f"{key}:{sha}", data, [value, shown or ""], beside)


# --- files to keep ---------------------------------------------------------------------------------------------------

_LIST = [("wauid", "WAUID"), ("uploaded_at", "Uploaded"), ("business_type", "Business type"), ("document", "Document"),
         ("software", "Software"), ("client_code", "Client code"), ("client", "Client"), ("branch", "Branch"),
         ("user", "User"), ("reference_no", "Reference no."), ("pages", "Pages"), ("status", "Status"),
         ("attempts", "Attempts"), ("confidence", "Accuracy %")]
_KINDS = [("business_type", "Business type"), ("document", "Document"), ("uploaded", "Uploaded"), ("success", "Success"),
          ("recheck", "Recheck"), ("processing", "Processing"), ("failed", "Failed"),
          ("average_confidence", "Average accuracy %"), ("worst_field", "Most troublesome field"),
          ("worst_field_errors", "Times")]


def safe(value):
    """A cell that a spreadsheet will not run as a formula."""
    text = value if isinstance(value, str) else None
    return "'" + text if text and text[0] in "=+-@\t\r" and scan_result._number(text) is None else value


def _table(columns: list, rows: List[dict]) -> List[list]:
    return [[title for _, title in columns]] + [[safe(r.get(key)) for key, _ in columns] for r in rows]


def as_csv(table: List[list]) -> bytes:
    out = io.StringIO()
    csv.writer(out).writerows([["" if v is None else v for v in row] for row in table])
    return ("\ufeff" + out.getvalue()).encode("utf-8")


def as_excel(sheets: Dict[str, List[list]]) -> bytes:
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    book.remove(book.active)
    for name, table in sheets.items():
        sheet = book.create_sheet(name[:31])
        for row in table:
            # XML has no place for most control characters.
            sheet.append(["".join(c for c in v if c >= " " or c in "\n\t") if isinstance(v, str) else v for v in row])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        sheet.freeze_panes = "A2"
        for i, title in enumerate(table[0], start=1):
            widest = max([len(str(title))] + [len(str(r[i - 1])) for r in table[1:200] if r[i - 1] is not None])
            sheet.column_dimensions[sheet.cell(1, i).column_letter].width = min(50, widest + 2)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def export(db: Session, partner_id: str, f: Filters, kind: str) -> bytes:
    """The list, and for Excel the summary by document too."""
    scans = query(db, partner_id, f).order_by(PartnerScan.id.desc()).limit(MOST_EXPORTED).all()
    table = _table(_LIST, lines(db, scans))
    if kind == "csv":
        return as_csv(table)
    return as_excel({"Scans": table, "Summary": _table(_KINDS, summary(db, partner_id, f)["documents"])})


def scan_excel(view: dict) -> bytes:
    """One scan: its header fields, its items, and what rechecks changed."""
    result = view["result"] or {"header": [], "details": []}
    header = [["Field", "Value", "Confidence %", "Status", "Before", "Corrected by"]] + [
        [e["name"], safe(e["value"]), e["confidence"], e["fieldStatus"], safe(e.get("previousValue")),
         e.get("correctedBy")] for e in result["header"]]
    columns = [e["name"] for e in result["details"][0]["fields"]] if result["details"] else []
    items = [["Row", *columns]] + [[r["rowNo"], *(safe(e["value"]) for e in r["fields"])] for r in result["details"]]
    history = [["Attempt", "Field", "Row", "Before", "After", "Corrected by", "Asked by", "When", "Reason"]] + [
        [h["attempt_no"], c["name"], c.get("rowNo"), safe(c["previousValue"]), safe(c["value"]), c["correctedBy"],
         safe(h["by"]), h["at"], safe(h["reason"])] for h in view["history"] for c in h["changes"]]
    return as_excel({"Header": header, "Items": items, "Rechecks": history})
