"""Checking a partner's scan again, whole or by field (docs/PARTNER_API.md).

A document recheck reads the document again - the clearer file, if one was
sent - and then asks about each field still in doubt on its own. A field
recheck asks only about the fields named. Each question is the same narrow one
a reviewer can ask (services/recheck.py), and its answer must be printed on the
page wherever the page's text can be read.
"""
from __future__ import annotations

import copy
import json
import logging
from datetime import timedelta
from typing import Dict, List, Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.core.partner_auth import ApiError
from app.models.document import Document
from app.models.partner import Partner
from app.models.partner_portal import PartnerDocument
from app.models.partner_scan import (
    CONFIRMED, FAILED, PROCESSING, RECHECK_IN_PROGRESS, RECHECKED, PartnerScan, ScanAttempt, ScanRecheck,
)
from app.services import intake, invoice_fields, jobs, lifecycle, partner_fields, partner_scans, partner_setup
from app.services import recheck as rechecking
from app.services import scan_result, scan_webhooks
from app.services.logins import now
from app.services.storage import storage

log = logging.getLogger(__name__)

FIELD, DOCUMENT = "FIELD", "DOCUMENT"
IN_PROGRESS, OPEN, COMPLETED = "IN_PROGRESS", "OPEN", "COMPLETED"
MOST_FIELDS = 12          # questions one recheck may ask
TRIES = 3
_LEASE = timedelta(minutes=5)
_LATER = timedelta(minutes=1)


# --- asking for one ------------------------------------------------------------------------------------

def request(db: Session, scan: PartnerScan, *, level: str, fields: List[dict], reason: Optional[str],
            user_code: Optional[str], user_name: Optional[str], upload: Optional[tuple] = None) -> ScanRecheck:
    """Start a recheck of a locked scan. Asked again for the one already
    running - after a timeout, say - it is that one."""
    if scan.status == CONFIRMED:
        raise ApiError(409, "ALREADY_CONFIRMED", f"{scan.wauid} is already confirmed.")
    if scan.status == PROCESSING:
        raise ApiError(409, "STILL_PROCESSING", f"{scan.wauid} is still being read. Wait for its result.")
    config = partner_setup.config_of(db, scan.document_type_id)
    wanted = _wanted(scan, db, config, fields) if level == FIELD else None
    if scan.status == RECHECK_IN_PROGRESS:
        running = (db.query(ScanRecheck).filter(ScanRecheck.scan_id == scan.id, ScanRecheck.status != COMPLETED)
                   .order_by(ScanRecheck.id.desc()).first())
        if running and running.level == level and running.fields == wanted and upload is None:
            return running
        raise ApiError(409, "STILL_PROCESSING", f"{scan.wauid} is already being rechecked. Wait for its result.")
    if level == FIELD and scan.status == FAILED:
        raise ApiError(409, "SCAN_FAILED", "Nothing was read from this document. Ask for a DOCUMENT recheck.")
    limit = db.get(PartnerDocument, scan.document_type_id).max_rechecks
    if partner_scans.rechecks_used(db, scan) >= limit:
        raise ApiError(409, "RECHECK_LIMIT_REACHED", f"{scan.wauid} has had its {limit} recheck(s).")

    doc = db.get(Document, scan.document_id)
    scan.attempt_no += 1
    db.add(ScanAttempt(scan_id=scan.id, attempt_no=scan.attempt_no, trigger=f"RECHECK_{level}"))
    recheck = ScanRecheck(scan_id=scan.id, level=level, fields=wanted, reason=(reason or "")[:300] or None,
                          requested_by_code=(user_code or "")[:30] or None,
                          requested_by_name=(user_name or "")[:100] or None, status=IN_PROGRESS,
                          reading=level == DOCUMENT, run_after=now(), attempt_no=scan.attempt_no)
    db.add(recheck)
    db.flush()
    job = None
    if level == DOCUMENT:
        if upload is not None:
            data, content_type, filename = upload
            prepared = partner_scans.prepare(data, content_type, filename)
            doc = partner_scans._new_document(db, scan.shop_id, scan.software_id, scan.document_type_id, prepared)
            partner_scans._keep_file(db, scan, scan.attempt_no, data, filename, prepared, doc.image_ref)
            scan.document_id, scan.page_count = doc.id, prepared.input_pages
        doc.status, doc.error, doc.progress = lifecycle.QUEUED, None, None
        job = jobs.enqueue(db, doc.id, jobs.infer_content_type(doc.image_ref), "invoice")
    recheck_id, job_id = recheck.id, job.id if job else None
    partner_scans.set_status(db, scan, RECHECK_IN_PROGRESS, "RECHECK_REQUESTED")
    db.commit()
    if job_id:
        partner_scans._read(job_id)
    else:
        partner_scans.launch(run, recheck_id)
    return db.get(ScanRecheck, recheck_id)


def _wanted(scan: PartnerScan, db: Session, config: Dict[str, dict], fields: List[dict]) -> List[dict]:
    codes = partner_scans.field_codes(config)
    rows = len(((db.get(Document, scan.document_id).payload or {}).get("fields") or {}).get("line_items") or [])
    out = []
    for f in fields:
        code, row = codes.get(f["field_id"]), f.get("row_no")
        if code is None:
            raise ApiError(400, "INVALID_REQUEST", f"This document has no field {f['field_id']}.")
        if config[code]["field_type"] == "header":
            row = None
        elif row is None or not 1 <= row <= rows:
            raise ApiError(400, "INVALID_REQUEST",
                           f"{partner_fields.api_name(code, config[code]['api_name'])} needs a rowNo from 1 to {rows}.")
        item = {"code": code, "row": row, "userValue": (str(f.get("user_value") or "").strip() or None)}
        if item not in out:
            out.append(item)
    if not out:
        raise ApiError(400, "INVALID_REQUEST", "Name the fields to recheck, or ask for a DOCUMENT recheck.")
    if len(out) > MOST_FIELDS:
        raise ApiError(400, "INVALID_REQUEST",
                       f"Recheck up to {MOST_FIELDS} fields at a time, or the whole document.")
    return out


# --- running it -------------------------------------------------------------------------------------------

def due(db: Session, limit: int = 20) -> List[int]:
    return [i for (i,) in db.query(ScanRecheck.id).filter(
        ScanRecheck.status == IN_PROGRESS, ScanRecheck.reading.is_(False), ScanRecheck.run_after <= now())
        .order_by(ScanRecheck.id).limit(limit)]


def run(recheck_id: int) -> None:
    """Do one recheck that is due, unless someone else has it."""
    from app.api import documents as documents_api

    if not documents_api._ocr_semaphore.acquire(timeout=120):
        return   # the worker comes back to it
    db = documents_api.SessionLocal()
    try:
        held = db.execute(update(ScanRecheck).where(
            ScanRecheck.id == recheck_id, ScanRecheck.status == IN_PROGRESS, ScanRecheck.reading.is_(False),
            ScanRecheck.run_after <= now()).values(run_after=now() + _LEASE, tries=ScanRecheck.tries + 1)
            .execution_options(synchronize_session=False))
        db.commit()
        if held.rowcount:
            _run(db, db.get(ScanRecheck, recheck_id))
    finally:
        db.close()
        documents_api._ocr_semaphore.release()


def _run(db: Session, recheck: ScanRecheck) -> None:
    recheck_id, last_try = recheck.id, recheck.tries >= TRIES
    scan = db.get(PartnerScan, recheck.scan_id)
    scan_id, doc = scan.id, db.get(Document, scan.document_id)
    if doc.status == lifecycle.FAILED:
        _finish(db, recheck_id, scan_id, {})
        return
    config, _, _ = partner_scans.settings_of(db, scan)
    if recheck.level == FIELD:
        wanted = list(recheck.fields or [])
    else:
        # Whatever the new reading still leaves in doubt.
        codes = partner_scans.field_codes(config)
        wanted = [{"code": codes[e["fieldId"]], "row": row, "userValue": None}
                  for row, e in scan_result.every(partner_scans.answer(db, scan, doc))
                  if e["fieldStatus"] in (scan_result.LOW, scan_result.INVALID)
                  or (e["fieldStatus"] == scan_result.MISSING and e["mandatory"])][:MOST_FIELDS]
    fields, page_text = copy.deepcopy((doc.payload or {}).get("fields") or {}), (
        (doc.payload or {}).get("meta") or {}).get("page_text")
    image_ref = doc.image_ref
    db.commit()   # nothing is held in the database while the AI answers

    answers, busy = {}, False
    if wanted:
        try:
            data, kind = storage.load(image_ref), jobs.infer_content_type(image_ref)
            for item in wanted:
                found = ask(fields, page_text, config, item, data, kind)
                if found:
                    answers[(item["row"], item["code"])] = found
        except Exception as exc:  # noqa: BLE001 - the AI is busy or down; what it answered is kept
            busy = True
            log.warning("recheck %s: %s", recheck_id, str(exc)[:200])
    if busy and not last_try:
        db.query(ScanRecheck).filter(ScanRecheck.id == recheck_id, ScanRecheck.status == IN_PROGRESS).update(
            {"run_after": now() + _LATER}, synchronize_session=False)
        db.commit()
        return
    _finish(db, recheck_id, scan_id, answers, unanswered=busy)


def _finish(db: Session, recheck_id: int, scan_id: int, answers: dict, unanswered: bool = False) -> None:
    scan = db.query(PartnerScan).filter(PartnerScan.id == scan_id).with_for_update().populate_existing().one()
    recheck = db.get(ScanRecheck, recheck_id)
    if recheck.status != IN_PROGRESS or scan.status != RECHECK_IN_PROGRESS:
        db.rollback()   # finished by someone else meanwhile
        return
    doc = db.get(Document, scan.document_id)
    config, _, _ = partner_scans.settings_of(db, scan)
    if answers:
        fields = copy.deepcopy(doc.payload["fields"])
        for (row, code), (value, confidence) in answers.items():
            partner_scans.set_leaf(fields, config, code, row, value, confidence)
        partner_scans.recalculate(db, doc, fields)
    result = partner_scans.answer(db, scan, doc) if doc.status != lifecycle.FAILED else None
    if result is not None and unanswered:
        result["validations"].append({"code": "NOT_RECHECKED", "message":
                                      "Some fields could not be checked again just now. Their values are as before."})
    partner = db.get(Partner, scan.partner_id)
    if partner.review_enabled and (result is None or result["validations"]
                                   or not scan_result.found_anything(result)):
        # Still in doubt: someone at MediScan looks at it, and it waits for them.
        recheck.status = OPEN
        db.commit()
        return
    settle(db, scan, recheck, doc, result, scan_result.AUTO_RECHECK, "AUTO")


def settle(db: Session, scan: PartnerScan, recheck: ScanRecheck, doc: Document, result: Optional[dict], by,
           processed_by: str) -> None:
    """The recheck is over: its answer beside the one before it."""
    recheck.status, recheck.completed_at = COMPLETED, now()
    reason = "MANUAL_REVIEW" if processed_by == "MANUAL_REVIEW" else "AUTO_PROCESSING"
    if result is None or not scan_result.found_anything(result):
        partner_scans.close_attempt(db, scan, None, FAILED, reason, scan_webhooks.SCAN_FAILED, processed_by,
                                    error=partner_scans.failure_of(doc))
    else:
        before = partner_scans.last_answer(db, scan)
        result["changedFields"] = scan_result.compare(before.result if before else None, result, by)
        partner_scans.close_attempt(db, scan, result, RECHECKED, reason, scan_webhooks.RECHECK_COMPLETED,
                                    processed_by)
    scan_id = scan.id
    db.commit()
    partner_scans.send_callbacks(scan_id)


# --- one question ---------------------------------------------------------------------------------------------

def ask(fields: dict, page_text: Optional[str], config: Dict[str, dict], item: dict, data: bytes,
        content_type: str) -> Optional[tuple]:
    """(value, confidence) for one field, or None to leave it as it is."""
    from app.services.ocr import get_provider

    code, row, hint = item["code"], item["row"], item["userValue"]
    setting = config[code]
    current = _current(fields, code, row, setting)
    if code == partner_fields.GST_AMOUNT:
        found, printed = _ask_gst(get_provider(), fields, page_text, row, data, content_type)
    elif setting["is_builtin"]:
        path = invoice_fields.HEADER_PATHS[code] if row is None else f"line_items[{row - 1}].{code}"
        try:
            result = rechecking.recheck(get_provider(), fields, page_text, path, data, content_type)
        except rechecking.RecheckError:
            return _from_hint(setting, code, hint, current)
        found, printed = result.get("found"), result.get("on_page")
    else:
        found, printed = _ask_custom(get_provider(), fields, page_text, code, setting, row, current, data,
                                     content_type)
    return decide(code, setting, current, found, printed, hint)


def _current(fields: dict, code: str, row: Optional[int], setting: dict) -> dict:
    from app.services import field_config

    if row is None:
        leaf = field_config._header_leaf(fields, code, setting["is_builtin"])
    else:
        leaf = field_config._detail_leaf(fields["line_items"][row - 1] or {}, code, setting["is_builtin"])
    return leaf if isinstance(leaf, dict) else {"value": None, "confidence": None}


def decide(code: str, setting: dict, current: dict, found: Optional[str], printed: Optional[bool],
           hint: Optional[str]) -> Optional[tuple]:
    """What to believe. `printed` is whether the value found stands in the
    page's own text: True, False, or None when the page is a picture."""
    kind = setting["data_type"]

    def same(a, b):
        return scan_result.same_value(code, kind, a, b)

    if found is not None and (printed is False or not scan_result.format_value(code, kind, found)[1]):
        found = None   # not on the page, or no such value: not an answer
    if found is None:
        return _from_hint(setting, code, hint, current)
    if hint and same(found, hint):
        return found, 0.99     # the user and the page agree
    if hint:
        # The user says one thing and the page another. The page's value stays, in doubt.
        return found, 0.6
    if printed:
        # A short figure ("10") can stand on the page for something else.
        return found, 0.97 if sum(ch.isalnum() for ch in found) >= 4 else 0.9
    if same(found, current.get("value")):
        return found, max(0.9, float(current.get("confidence") or 0))   # read twice, the same
    # A picture, read differently the second time. Asked about on its own, the
    # answer is better than a value that was doubtful or not there.
    return found, 0.9 if float(current.get("confidence") or 0) < 0.7 else 0.8


def _from_hint(setting: dict, code: str, hint: Optional[str], current: dict) -> Optional[tuple]:
    """The page gave nothing: the user's value is kept, unconfirmed, where there
    was none."""
    if hint and not str(current.get("value") or "").strip() \
            and scan_result.format_value(code, setting["data_type"], hint)[1]:
        return hint, 0.6
    return None


def _ask_gst(provider, fields, page_text, row, data, content_type):
    """The line's GST from its parts, each asked for on its own."""
    item = fields["line_items"][row - 1] or {}
    taxes = ["igst"] if any((item.get(f"igst_{p}") or {}).get("value") for p in ("amount", "percent")) \
        else ["cgst", "utgst" if (item.get("utgst_amount") or {}).get("value") else "sgst"]
    total, printed = scan_result.Decimal(0), True
    for tax in taxes:
        try:
            result = rechecking.recheck(provider, fields, page_text, f"line_items[{row - 1}].{tax}_amount", data,
                                        content_type)
        except rechecking.RecheckError:
            return None, None
        amount = scan_result._number(str(result.get("found") or ""))
        if amount is None:
            return None, None
        total += amount
        if printed and result.get("on_page") is not True:
            printed = result.get("on_page")
    return f"{total:.2f}", printed


def _ask_custom(provider, fields, page_text, code, setting, row, current, data, content_type):
    """The same question about a partner's own field, in the words of its hint."""
    what = f"the {setting['name']}"
    if setting.get("description"):
        what += f" ({setting['description'][:300]})"
    where = ""
    if row is not None:
        line = fields["line_items"][row - 1] or {}
        marks = [f"{k.replace('_', ' ')} {(line.get(k) or {}).get('value')!r}" for k in ("description", "batch_no")
                 if (line.get(k) or {}).get("value")]
        where = f"It is on item {row} of {len(fields['line_items'])}: {', '.join(marks)}.\n"
    labels = [a for a in setting.get("aliases") or [] if a]
    prompt = rechecking.PROMPT.format(
        what=what, where=where, current=json.dumps(current.get("value"), ensure_ascii=False),
        wordings="It is printed under headings such as: " + ", ".join(labels) + ".\n" if labels else "")
    # The page the line is on; for a header field, the pages headers are on.
    path = "invoice.invoice_no" if row is None else f"line_items[{row - 1}].description"
    try:
        shown, shown_type = rechecking._pages(data, content_type, fields, path)
    except rechecking.RecheckError:
        return None, None
    answer = provider.review_json(prompt, shown, shown_type)
    value = answer.get("value") if isinstance(answer, dict) else None
    value = str(value).strip() if value not in (None, "", "null") else None
    text = _text_of(shown, shown_type)
    return value, rechecking.printed_on_page(value, "text", text) if value and text else None


def _text_of(data: bytes, content_type: str) -> Optional[str]:
    """The page's own text; None for a picture, whose text is only another reading."""
    if content_type != intake.PDF:
        return None
    from app.services.ocr.pdf_utils import extract_text_pages, is_scanned_pdf

    if is_scanned_pdf(data):
        return None
    return "\n".join(extract_text_pages(data)).strip() or None
