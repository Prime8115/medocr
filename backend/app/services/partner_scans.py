"""A partner's scan from upload to confirmation (models/partner_scan.py,
docs/PARTNER_API.md).

The reading itself is an ordinary document, read by the same queue as every
other bill. A scan stands above it: known by the partner's WAUID, it keeps an
answer for every attempt, and every change of its status in a numbered feed.
"""
from __future__ import annotations

import concurrent.futures as cf
import copy
import logging
import re
import types
from datetime import timedelta
from typing import Callable, Dict, List, Optional

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import settings
from app.core.partner_auth import ApiCaller, ApiError
from app.models.document import Document
from app.models.organization import Organization
from app.models.partner import Partner
from app.models.partner_portal import PartnerDocument
from app.models.partner_scan import (
    CONFIRMED, FAILED, PROCESSING, RECHECK_IN_PROGRESS, RECHECK_REQUIRED, RECHECKED, SUCCESS, PartnerScan,
    ScanAttempt, ScanChange, ScanFile, ScanRecheck,
)
from app.models.shop import Shop
from app.models.user import User
from app.services import (
    corrections, field_config, field_training, intake, invoice_fields, jobs, licensing, lifecycle, original_source, partner_fields,
    partner_setup, scan_result, scan_webhooks,
)
from app.services.logins import now
from app.services.storage import storage

log = logging.getLogger(__name__)

WAUID = re.compile(r"[A-Za-z0-9_-]{1,50}")
CHANGES_KEPT = timedelta(days=90)
_FEED_LOCK = 7_215_001

_pool = cf.ThreadPoolExecutor(max_workers=settings.ocr_max_concurrent_jobs + 4, thread_name_prefix="partner-scan")


def launch(work: Callable, *args) -> None:
    """Start work now, on its own thread. All of it is also written down in the
    database, so what a dying process leaves is picked up by the worker."""
    def run():
        try:
            work(*args)
        except Exception:  # noqa: BLE001
            log.exception("partner scan work failed: %s%r", getattr(work, "__name__", work), args)

    try:
        _pool.submit(run)
    except RuntimeError:   # shutting down
        pass


# --- the feed -----------------------------------------------------------------------------------

def set_status(db: Session, scan: PartnerScan, status: str, reason: str) -> None:
    """Every change of status goes through here, and into the feed. Readers go
    on from the last number they saw, so numbers must become visible in order:
    one transaction at a time takes a number, and holds the turn until it
    commits. Call it late, and commit soon after."""
    if db.get_bind().dialect.name == "postgresql":
        db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": _FEED_LOCK})
    old, scan.status, scan.status_changed_at = scan.status, status, now()
    db.add(ScanChange(partner_id=scan.partner_id, software_id=scan.software_id, environment=scan.environment,
                      scan_id=scan.id, wauid=scan.wauid, attempt_no=scan.attempt_no,
                      old_status=None if reason == "UPLOAD" else old, new_status=status, reason=reason,
                      changed_at=scan.status_changed_at))
    db.flush()


# --- the partner's client -----------------------------------------------------------------------------

def client_workspace(db: Session, partner: Partner, code: str, name: str, environment: str) -> Shop:
    """Where this client's scans live. The first scan with a new code makes the
    client: an organisation of the partner's, with a workspace for LIVE scans
    and another for UAT ones, so that tests never teach real readings."""
    org = db.query(Organization).filter(Organization.partner_id == partner.id,
                                        Organization.partner_client_code == code).first()
    if org is None:
        # A client the partner already brought to MediScan, under the same code.
        known = (db.query(Organization).join(Shop, Shop.org_id == Organization.id)
                 .filter(Organization.partner_id == partner.id, Shop.erp_ref == code,
                         Organization.partner_client_code.is_(None)).order_by(Organization.created_at).first())
        try:
            with db.begin_nested():
                if known is not None:
                    known.partner_client_code, org = code, known
                else:
                    org = Organization(name=name, plan=licensing.DEFAULT_PLAN, is_active=True,
                                       partner_id=partner.id, partner_client_code=code)
                    db.add(org)
                db.flush()
        except IntegrityError:   # another upload made it a moment ago
            org = db.query(Organization).filter(Organization.partner_id == partner.id,
                                                Organization.partner_client_code == code).one()
    if not org.is_active:
        raise ApiError(403, "CLIENT_COMPANY_SUSPENDED", f"Client {code} is suspended in MediScan.")
    try:
        licensing.check_can_scan(org)
    except licensing.LicenceError as exc:
        raise ApiError(403, "CLIENT_COMPANY_SUSPENDED", f"Client {code}: {exc}")
    if org.name != name and not db.query(User.id).filter(User.org_id == org.id).first():
        org.name = name   # the partner's latest name for a client only it manages
    shop = db.query(Shop).filter(Shop.org_id == org.id, Shop.api_environment == environment).order_by(
        Shop.created_at).first()
    if shop is None:
        from app.services.hierarchy import first_company

        shop = Shop(name=f"{name} (partner scans{', UAT' if environment == 'UAT' else ''})"[:255], org_id=org.id,
                    erp_ref=code, company_id=first_company(db, org).id, api_environment=environment)
        db.add(shop)
        db.flush()
    return shop


# --- files -----------------------------------------------------------------------------------------

def prepare(data: bytes, content_type: Optional[str], filename: Optional[str]) -> intake.Prepared:
    if not data:
        raise ApiError(400, "INVALID_REQUEST", "The file is empty.")
    if len(data) > settings.partner_max_upload_mb * 1024 * 1024:
        raise ApiError(400, "FILE_TOO_LARGE", f"The file is larger than {settings.partner_max_upload_mb} MB.")
    try:
        return intake.prepare(data, content_type, filename)
    except intake.UploadRejected as exc:
        if exc.reason in ("unsupported_type", "heic_unsupported"):
            raise ApiError(400, "INVALID_FILE_TYPE", exc.message)
        raise ApiError(422, "UNREADABLE_DOCUMENT", exc.message)


def _keep_file(db: Session, scan: PartnerScan, attempt_no: int, data: bytes, filename: Optional[str],
               prepared: intake.Prepared, image_ref: str) -> None:
    """The file as sent, encrypted when the server has a key for that."""
    kind = intake.sniff(data) or prepared.content_type
    ref = original_source.save(data, prepared.filename)
    if ref is None:
        ref = image_ref if prepared.data == data else storage.save(data, prepared.filename, kind)
    name = re.sub(r"[\x00-\x1f\"\\/]+", "_", (filename or prepared.filename).replace("\\", "/").rsplit("/", 1)[-1])
    db.add(ScanFile(scan_id=scan.id, attempt_no=attempt_no, storage_ref=ref, file_name=name[:200], content_type=kind,
                    size_bytes=len(data), page_count=prepared.input_pages, sha256=prepared.sha256))


def load_file(row: ScanFile) -> bytes:
    if row.storage_ref.endswith(".msrc"):
        return original_source.load(row.storage_ref, row.sha256)
    return storage.load(row.storage_ref)


def latest_file(db: Session, scan: PartnerScan, attempt_no: Optional[int] = None) -> Optional[ScanFile]:
    """The file an attempt read: its own, or the last one sent before it."""
    return (db.query(ScanFile).filter(ScanFile.scan_id == scan.id,
                                      ScanFile.attempt_no <= (attempt_no or scan.attempt_no))
            .order_by(ScanFile.id.desc()).first())


def _new_document(db: Session, shop_id: str, software_id: str, document_type_id: int,
                  prepared: intake.Prepared) -> Document:
    doc = Document(shop_id=shop_id, doc_type="invoice", requested_doc_type="invoice", status=lifecycle.QUEUED,
                   image_ref=storage.save(prepared.data, prepared.filename, prepared.content_type),
                   content_hash=prepared.sha256, software_id=software_id, partner_document_id=document_type_id,
                   source_manifest={
                       "version": 1, "input_pages": prepared.input_pages, "processed_pages": len(prepared.page_map),
                       "page_map": prepared.page_map,
                       "removed_pages": sorted(set(range(1, prepared.input_pages + 1)) - set(prepared.page_map)),
                       "transformations": prepared.notes, "quality_warnings": prepared.quality_warnings,
                       "source_mime": prepared.content_type, "processed_mime": prepared.content_type,
                       "original_available": False})
    db.add(doc)
    db.flush()
    return doc


# --- upload ------------------------------------------------------------------------------------------

def find(db: Session, caller: ApiCaller, wauid: str, lock: bool = False) -> PartnerScan:
    """The scan with this WAUID, if this key may see it: its own software's, in
    its own environment."""
    q = db.query(PartnerScan).filter(
        PartnerScan.partner_id == caller.partner.id, PartnerScan.environment == caller.client.environment,
        PartnerScan.software_id == caller.software.id, PartnerScan.wauid == wauid)
    scan = (q.with_for_update().populate_existing() if lock else q).first()
    if scan is None:
        raise ApiError(404, "WAUID_NOT_FOUND", f"There is no scan with WAUID {wauid}.")
    return scan


def _already(db: Session, caller: ApiCaller, wauid: str, sha256: str) -> Optional[PartnerScan]:
    scan = db.query(PartnerScan).filter(
        PartnerScan.partner_id == caller.partner.id, PartnerScan.environment == caller.client.environment,
        PartnerScan.wauid == wauid).first()
    if scan is None:
        return None
    first = db.query(ScanFile).filter(ScanFile.scan_id == scan.id).order_by(ScanFile.id).first()
    if scan.software_id != caller.software.id or first is None or first.sha256 != sha256:
        raise ApiError(409, "WAUID_ALREADY_USED", f"WAUID {wauid} already used with a different file.")
    return scan


def upload(db: Session, caller: ApiCaller, document_type: PartnerDocument, wauid: str, info: dict,
           data: bytes, content_type: Optional[str], filename: Optional[str], callback_url: Optional[str]):
    """(scan, whether it was sent before). A new one is stored and its reading started."""
    import hashlib

    if not WAUID.fullmatch(wauid or ""):
        raise ApiError(400, "INVALID_WAUID", "A WAUID is 1 to 50 letters, digits, '-' and '_'.")
    if not any(s["enabled"] for s in partner_setup.config_of(db, document_type.id).values()):
        raise ApiError(422, "DOC_NOT_CONFIGURED", f"{document_type.name} has no fields mapped yet.")
    sha256 = hashlib.sha256(data).hexdigest()
    earlier = _already(db, caller, wauid, sha256)
    if earlier is not None:
        return earlier, True
    prepared = prepare(data, content_type, filename)
    shop = client_workspace(db, caller.partner, info["client_code"], info.pop("client_name"),
                            caller.client.environment)
    doc = _new_document(db, shop.id, caller.software.id, document_type.id, prepared)
    scan = PartnerScan(
        partner_id=caller.partner.id, software_id=caller.software.id, api_client_id=caller.client.id,
        environment=caller.client.environment, business_type_id=caller.business_type.id,
        document_type_id=document_type.id, wauid=wauid, org_id=shop.org_id, shop_id=shop.id, document_id=doc.id,
        status=PROCESSING, attempt_no=1, page_count=prepared.input_pages, callback_url=callback_url,
        request_ip=(caller.ip or "")[:50] or None, **info)
    try:
        with db.begin_nested():
            db.add(scan)
            db.flush()
    except IntegrityError:   # the same WAUID, sent twice at once
        db.rollback()
        earlier = _already(db, caller, wauid, sha256)
        if earlier is None:
            raise
        return earlier, True
    _keep_file(db, scan, 1, data, filename, prepared, doc.image_ref)
    db.add(ScanAttempt(scan_id=scan.id, attempt_no=1, trigger="UPLOAD"))
    job = jobs.enqueue(db, doc.id, prepared.content_type, "invoice")
    set_status(db, scan, PROCESSING, "UPLOAD")
    job_id = job.id
    db.commit()
    _read(job_id)
    return scan, False


def _read(job_id: str) -> None:
    from app.api import documents as documents_api

    launch(documents_api.run_job, job_id)


# --- when a reading is finished ----------------------------------------------------------------------

def settings_of(db: Session, scan: PartnerScan):
    """(field settings, threshold in percent, custom fields' accuracy)."""
    row = db.get(PartnerDocument, scan.document_type_id)
    config = partner_setup.config_of(db, row.id)
    return config, row.confidence_threshold, field_training.measured(db, row.id, config)


def answer(db: Session, scan: PartnerScan, doc: Document) -> dict:
    config, threshold, trained = settings_of(db, scan)
    payload = doc.payload or {}
    return scan_result.build(payload.get("fields") or {}, payload.get("meta") or {}, config, threshold, trained)


def attempt_of(db: Session, scan: PartnerScan, number: Optional[int] = None) -> Optional[ScanAttempt]:
    return db.query(ScanAttempt).filter(ScanAttempt.scan_id == scan.id,
                                        ScanAttempt.attempt_no == (number or scan.attempt_no)).first()


def last_answer(db: Session, scan: PartnerScan) -> Optional[ScanAttempt]:
    """The newest attempt that has given its answer."""
    return (db.query(ScanAttempt).filter(ScanAttempt.scan_id == scan.id, ScanAttempt.result.isnot(None),
                                         ScanAttempt.completed_at.isnot(None))
            .order_by(ScanAttempt.attempt_no.desc()).first())


def close_attempt(db: Session, scan: PartnerScan, result: Optional[dict], status: str, reason: str, event: str,
                  processed_by: str = "AUTO", error: Optional[tuple] = None) -> None:
    """An attempt is over: its answer, the scan's new status, and the callback."""
    attempt = attempt_of(db, scan)
    attempt.status, attempt.completed_at, attempt.processed_by = status, now(), processed_by
    attempt.result = result
    scan.overall_confidence = attempt.overall_confidence = (result or {}).get("overallConfidence")
    scan.error_code, scan.error_message = error or (None, None)
    count(db, scan, result)
    set_status(db, scan, status, reason)
    scan_webhooks.enqueue(db, scan, event)


def count(db: Session, scan: PartnerScan, result: Optional[dict]) -> None:
    numbers = {s["number"]: code for code, s in partner_setup.config_of(db, scan.document_type_id).items()}
    scan.field_counts = scan_result.counts(result, numbers) if result else None


def failure_of(doc: Document) -> tuple:
    if doc.status == lifecycle.FAILED or ((doc.payload or {}).get("meta") or {}).get("needs_manual_entry"):
        return ("READING_UNAVAILABLE", "MediScan could not read this document just now. "
                                       "Ask for a document recheck in a while.")
    return ("UNREADABLE_DOCUMENT", "None of the mapped fields could be read. Scan the document again, clearly and "
                                   "in full.")


def document_done(db: Session, doc: Document) -> None:
    """Called as a document's reading is saved, or fails. Never raises: a scan
    left behind is settled by the worker's next pass."""
    try:
        with db.begin_nested():
            scan = (db.query(PartnerScan).filter(PartnerScan.document_id == doc.id).with_for_update()
                    .populate_existing().first())
            if scan is not None:
                _settle(db, scan, doc)
    except Exception:  # noqa: BLE001
        log.exception("document %s: its partner scan could not be settled", doc.id)


def _settle(db: Session, scan: PartnerScan, doc: Document) -> None:
    if doc.status not in (lifecycle.NEEDS_REVIEW, lifecycle.FAILED):
        return
    if scan.status == RECHECK_IN_PROGRESS:
        # The document was read again for a recheck, which goes on from here.
        db.query(ScanRecheck).filter(ScanRecheck.scan_id == scan.id, ScanRecheck.status == "IN_PROGRESS",
                                     ScanRecheck.reading.is_(True)).update(
            {"reading": False, "run_after": now()}, synchronize_session=False)
        return
    if scan.status != PROCESSING:
        return
    result = answer(db, scan, doc) if doc.status == lifecycle.NEEDS_REVIEW else None
    if result is None or not scan_result.found_anything(result):
        close_attempt(db, scan, None, FAILED, "AUTO_PROCESSING", scan_webhooks.SCAN_FAILED, error=failure_of(doc))
    else:
        close_attempt(db, scan, result, RECHECK_REQUIRED if result["validations"] else SUCCESS, "AUTO_PROCESSING",
                      scan_webhooks.SCAN_COMPLETED)


def follow_up(document_id: str) -> None:
    """After a reading is saved: send its callbacks and go on with its recheck."""
    from app.api import documents as documents_api
    from app.services import scan_rechecks

    db = documents_api.SessionLocal()
    try:
        scan = db.query(PartnerScan).filter(PartnerScan.document_id == document_id).first()
        if scan is None:
            return
        scan_id = scan.id
        due = [i for (i,) in db.query(ScanRecheck.id).filter(
            ScanRecheck.scan_id == scan_id, ScanRecheck.status == "IN_PROGRESS", ScanRecheck.reading.is_(False))]
    finally:
        db.close()
    send_callbacks(scan_id)
    for recheck_id in due:
        launch(scan_rechecks.run, recheck_id)


def send_callbacks(scan_id: int) -> None:
    from app.api import documents as documents_api
    from app.models.partner_scan import ScanWebhook

    db = documents_api.SessionLocal()
    try:
        waiting = [i for (i,) in db.query(ScanWebhook.id).filter(
            ScanWebhook.scan_id == scan_id, ScanWebhook.status == "PENDING", ScanWebhook.next_try_at <= now())]
    finally:
        db.close()
    for webhook_id in waiting:
        launch(scan_webhooks.deliver, webhook_id)


# --- confirmation --------------------------------------------------------------------------------------

def set_leaf(fields: dict, config: Dict[str, dict], code: str, row: Optional[int], value,
             confidence: Optional[float] = 1.0) -> None:
    """Put one value where the reading keeps it. A row number just past the
    last adds a row."""
    setting = config[code]
    raw = None if value is None else str(value).strip() or None
    leaf = {"value": raw, "confidence": confidence if raw else None}
    if setting["field_type"] == "header":
        if setting["is_builtin"]:
            section, _, key = invoice_fields.HEADER_PATHS[code].partition(".")
            fields.setdefault(section, {})[key] = leaf
        else:
            fields.setdefault("custom", {}).setdefault("header", {})[code] = leaf
        return
    items = fields.setdefault("line_items", [])
    if row == len(items) + 1:
        items.append({})
    item = items[row - 1]
    if not setting["is_builtin"]:
        custom = dict(item.get("custom") or {})
        custom[code] = leaf
        item["custom"] = custom
    elif code != partner_fields.GST_AMOUNT:
        item[code] = leaf
    else:
        _set_gst(item, raw, confidence)


def _set_gst(item: dict, raw: Optional[str], confidence: Optional[float]) -> None:
    """The line's whole GST, put back into the parts it is made of: IGST when
    the line has it, else half CGST and half SGST (or UTGST)."""
    def has(tax):
        return any((item.get(f"{tax}_{part}") or {}).get("value") for part in ("amount", "percent"))

    total = scan_result._number(raw) if raw else None
    if raw and total is None:
        raise ApiError(400, "INVALID_REQUEST", f"GstAmount is not a number: {raw}")
    if has("igst"):
        parts = {"igst": total}
    else:
        half = (total / 2).quantize(scan_result.Decimal("0.01")) if total is not None else None
        parts = {"cgst": half, ("utgst" if has("utgst") else "sgst"): None if total is None else total - half}
    for tax, amount in parts.items():
        item[f"{tax}_amount"] = {"value": None if amount is None else f"{amount:.2f}",
                                 "confidence": confidence if amount is not None else None}


def field_codes(config: Dict[str, dict]) -> Dict[int, str]:
    return {s["number"]: code for code, s in config.items() if s["enabled"]}


def recalculate(db: Session, doc: Document, fields: dict) -> None:
    """Store changed fields with every check run again on them."""
    from app.schemas.extraction import validate_fields
    from app.services.ocr.postprocess import postprocess_fields
    from app.services.ocr.verify import reverify

    old = doc.payload or {}
    clean = postprocess_fields("invoice", validate_fields("invoice", fields))
    payload = {**old, "doc_type": "invoice", "meta": reverify("invoice", old, clean), "fields": clean}
    doc.payload = field_config.annotate(db, doc, payload)


def apply_values(fields: dict, config: Dict[str, dict], header: List[dict], details: List[dict]) -> set:
    """Put the values a person gave into a reading. Returns {(row, code)}."""
    codes, given = field_codes(config), set()
    for entry in header:
        code = codes.get(entry["field_id"])
        if code is None or config[code]["field_type"] != "header":
            raise ApiError(400, "INVALID_REQUEST", f"{entry['field_id']} is not a header field of this document.")
        set_leaf(fields, config, code, None, entry["value"])
        given.add((None, code))
    for row in sorted(details, key=lambda r: r["row_no"]):
        if not 1 <= row["row_no"] <= len(fields.get("line_items") or []) + 1:
            raise ApiError(400, "INVALID_REQUEST", f"There is no row {row['row_no']}.")
        for entry in row["fields"]:
            code = codes.get(entry["field_id"])
            if code is None or config[code]["field_type"] == "header":
                raise ApiError(400, "INVALID_REQUEST", f"{entry['field_id']} is not an item field of this document.")
            set_leaf(fields, config, code, row["row_no"], entry["value"])
            given.add((row["row_no"], code))
    return given


def confirm(db: Session, scan: PartnerScan, header: List[dict], details: List[dict], user_code: str,
            voucher_no: Optional[str]) -> None:
    """The user accepted the result, with these corrections. The document is
    approved with them, and they teach the next reading."""
    if scan.status == CONFIRMED:
        raise ApiError(409, "ALREADY_CONFIRMED", f"{scan.wauid} is already confirmed.")
    if scan.status in (PROCESSING, RECHECK_IN_PROGRESS):
        raise ApiError(409, "STILL_PROCESSING", f"{scan.wauid} is still being checked. Wait for its result.")
    if scan.status == FAILED:
        raise ApiError(409, "SCAN_FAILED", f"{scan.wauid} was not read, so there is nothing to confirm.")
    doc = db.get(Document, scan.document_id)
    config = partner_setup.config_of(db, scan.document_type_id)
    fields = copy.deepcopy((doc.payload or {}).get("fields") or {})
    given = apply_values(fields, config, header, details)
    before = copy.deepcopy(doc.payload or {})
    try:
        recalculate(db, doc, fields)
    except ValueError as exc:
        raise ApiError(400, "INVALID_REQUEST", str(exc)[:300])
    corrections.record(db, doc.shop_id, doc.id, before, before.get("fields") or {}, doc.payload["fields"], None)
    doc.status = lifecycle.APPROVED
    _learn(db, doc)
    field_training.from_confirmation(db, scan, doc, config, {code for _, code in given})

    shown = answer(db, scan, doc)
    scan_result.compare((last_answer(db, scan) or ScanAttempt(result=None)).result, shown, scan_result.CONFIRM)
    shown["validations"] = []   # the user has accepted them
    scan.final_result, scan.overall_confidence = shown, shown["overallConfidence"]
    count(db, scan, shown)
    scan.confirmed_at, scan.confirmed_by, scan.erp_voucher_no = now(), user_code[:30], (voucher_no or "")[:100] or None
    set_status(db, scan, CONFIRMED, "CONFIRM")


def _learn(db: Session, doc: Document) -> None:
    from app.api import documents as documents_api

    nobody = types.SimpleNamespace(id=None, shop_id=doc.shop_id)
    documents_api._learn_from_approval(db, nobody, doc)
    documents_api._learn_corrections_at_approval(db, nobody, doc)
    documents_api._learn_custom_fields(db, doc)


# --- the worker's pass ---------------------------------------------------------------------------------

def tick() -> None:
    """Everything whose time has come, or whose process died before it."""
    from app.api import documents as documents_api
    from app.services import scan_rechecks

    db = documents_api.SessionLocal()
    try:
        webhooks = scan_webhooks.due(db)
        rechecks = scan_rechecks.due(db)
        samples = field_training.due(db)
        # Read, but not settled: its last step was interrupted.
        cut = now() - timedelta(minutes=1)
        stranded = [d for (d,) in db.query(PartnerScan.document_id).join(
            Document, Document.id == PartnerScan.document_id).filter(
            PartnerScan.status == PROCESSING, Document.updated_at < cut,
            Document.status.in_((lifecycle.NEEDS_REVIEW, lifecycle.FAILED))).limit(20)]
        stranded += [d for (d,) in db.query(PartnerScan.document_id).join(
            ScanRecheck, ScanRecheck.scan_id == PartnerScan.id).join(
            Document, Document.id == PartnerScan.document_id).filter(
            PartnerScan.status == RECHECK_IN_PROGRESS, ScanRecheck.reading.is_(True), Document.updated_at < cut,
            ScanRecheck.status == "IN_PROGRESS",
            Document.status.in_((lifecycle.NEEDS_REVIEW, lifecycle.FAILED))).limit(20)]
        for document_id in stranded:
            document_done(db, db.get(Document, document_id))
            db.commit()
    finally:
        db.close()
    for document_id in stranded:
        follow_up(document_id)
    for webhook_id in webhooks:
        launch(scan_webhooks.deliver, webhook_id)
    for recheck_id in rechecks:
        launch(scan_rechecks.run, recheck_id)
    for sample_id in samples:
        launch(field_training.run, sample_id)


def prune(db: Session) -> int:
    """Forget changes older than the feed promises to keep."""
    gone = db.query(ScanChange).filter(ScanChange.changed_at < now() - CHANGES_KEPT).delete(
        synchronize_session=False)
    db.commit()
    return gone


def changes_after(db: Session, caller: ApiCaller, after: int, limit: int) -> List[ScanChange]:
    return (db.query(ScanChange).filter(
        ScanChange.software_id == caller.software.id, ScanChange.environment == caller.client.environment,
        ScanChange.id > after).order_by(ScanChange.id).limit(limit).all())


def rechecks_used(db: Session, scan: PartnerScan) -> int:
    return db.query(func.count(ScanRecheck.id)).filter(ScanRecheck.scan_id == scan.id).scalar() or 0


def is_open(scan: PartnerScan) -> bool:
    return scan.status in (SUCCESS, RECHECK_REQUIRED, RECHECKED, FAILED)
