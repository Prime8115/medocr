"""MediScan's people checking what an automatic recheck left in doubt
(docs/PARTNER_API.md). They compare the document with what was read, correct
it, and the recheck is finished with their values."""
from __future__ import annotations

import copy
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.partner import Partner
from app.models.partner_portal import PartnerBusinessType, PartnerDocument
from app.models.partner_scan import RECHECK_IN_PROGRESS, PartnerScan, ScanRecheck
from app.services import lifecycle, partner_scans, scan_rechecks, scan_result
from app.services.logins import aware, now

CHECKED = 0.99


def waiting(db: Session) -> List[dict]:
    """Every recheck waiting for a person, the longest wait first."""
    rows = (db.query(ScanRecheck, PartnerScan).join(PartnerScan, PartnerScan.id == ScanRecheck.scan_id)
            .filter(ScanRecheck.status == scan_rechecks.OPEN).order_by(ScanRecheck.created_at, ScanRecheck.id).all())
    return [_line(db, recheck, scan) for recheck, scan in rows]


def _line(db: Session, recheck: ScanRecheck, scan: PartnerScan) -> dict:
    document = db.get(PartnerDocument, scan.document_type_id)
    minutes = int((now() - aware(recheck.created_at)).total_seconds() // 60)
    return {"id": recheck.id, "scan_id": scan.id, "wauid": scan.wauid, "partner": db.get(Partner, scan.partner_id).name,
            "environment": scan.environment, "document": document.name,
            "business_type": db.get(PartnerBusinessType, document.business_type_id).name,
            "client_code": scan.client_code, "level": recheck.level, "reason": recheck.reason,
            "attempt_no": recheck.attempt_no, "pages": scan.page_count,
            "requested_by": recheck.requested_by_name or recheck.requested_by_code,
            "requested_at": aware(recheck.created_at).isoformat(), "waiting_minutes": minutes}


def find(db: Session, recheck_id: int, lock: bool = False):
    """(recheck, scan, document), or None when nobody waits for it any more."""
    recheck = db.get(ScanRecheck, recheck_id)
    if recheck is None:
        return None
    q = db.query(PartnerScan).filter(PartnerScan.id == recheck.scan_id)
    scan = (q.with_for_update().populate_existing() if lock else q).one()
    db.refresh(recheck)
    if recheck.status != scan_rechecks.OPEN or scan.status != RECHECK_IN_PROGRESS:
        return None
    return recheck, scan, db.get(Document, scan.document_id)


def detail(db: Session, recheck: ScanRecheck, scan: PartnerScan, doc: Document) -> dict:
    """What the reviewer sees: the present reading, and what the user asked."""
    config, threshold, _ = partner_scans.settings_of(db, scan)
    names = {s["number"]: s["name"] for s in config.values()}
    codes = {code: s["number"] for code, s in config.items()}
    result = partner_scans.answer(db, scan, doc)
    for _, entry in scan_result.every(result):
        entry["name"] = names.get(entry["fieldId"])
    return {**_line(db, recheck, scan), "threshold": threshold, "result": result,
            "asked": [{"fieldId": codes.get(f["code"]), "rowNo": f["row"], "userValue": f["userValue"]}
                      for f in recheck.fields or []]}


def complete(db: Session, recheck: ScanRecheck, scan: PartnerScan, doc: Document, header: List[dict],
             details: List[dict], user_id: str) -> None:
    """Finish the recheck with the reviewer's values. What was in doubt and they
    left as it is, they have compared with the document."""
    config, _, _ = partner_scans.settings_of(db, scan)
    given = set()
    if doc.status != lifecycle.FAILED or header or details:
        fields = copy.deepcopy((doc.payload or {}).get("fields") or {})
        given = partner_scans.apply_values(fields, config, header, details)
        partner_scans.recalculate(db, doc, fields)
        codes = partner_scans.field_codes(config)
        seen = copy.deepcopy(doc.payload["fields"])
        for row, e in scan_result.every(partner_scans.answer(db, scan, doc)):
            if e["fieldStatus"] == scan_result.LOW:
                partner_scans.set_leaf(seen, config, codes[e["fieldId"]], row, e["value"], CHECKED)
        # Set last: the checks lower what they question, and a person has now answered them.
        doc.payload = {**doc.payload, "fields": seen}
        if doc.status == lifecycle.FAILED:
            doc.status, doc.error = lifecycle.NEEDS_REVIEW, None
    given_ids = {(row, config[code]["number"]) for row, code in given}
    recheck.reviewed_by = user_id
    result = partner_scans.answer(db, scan, doc)
    scan_rechecks.settle(db, scan, recheck, doc, result, lambda row, field_id: (
        scan_result.REVIEW if (row, field_id) in given_ids else scan_result.AUTO_RECHECK), "MANUAL_REVIEW")


def nobody_there(db: Session, partner: Partner) -> int:
    """Review was switched off: what waited for a person is finished as it is."""
    ids = [i for (i,) in db.query(ScanRecheck.id).join(PartnerScan, PartnerScan.id == ScanRecheck.scan_id).filter(
        PartnerScan.partner_id == partner.id, ScanRecheck.status == scan_rechecks.OPEN)]
    for recheck_id in ids:
        found = find(db, recheck_id, lock=True)
        if found is None:
            db.rollback()
            continue
        recheck, scan, doc = found
        result: Optional[dict] = None if doc.status == lifecycle.FAILED else partner_scans.answer(db, scan, doc)
        scan_rechecks.settle(db, scan, recheck, doc, result, scan_result.AUTO_RECHECK, "AUTO")
    return len(ids)
