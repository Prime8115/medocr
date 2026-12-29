"""Document endpoints — DB-backed, authenticated, shop-scoped, with a real
lifecycle state machine and human-correction (PATCH) support.
"""
import logging
import hashlib
import threading
import time
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Literal, Optional

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    Query,
    UploadFile,
)
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError
from starlette.concurrency import run_in_threadpool

from app.config import settings
from app.core.deps import get_current_user, require_owner, require_scan_licence
from app.database import SessionLocal, get_db
from app.models.audit_log import AuditLog
from app.models.connector import Connector
from app.models.base import gen_uuid
from app.models.document import Document
from app.models.inventory import InventoryItem
from app.models.job import OcrJob
from app.models.user import User
from app.models.tally_export import TallyExport
from app.schemas.connector import DeliveryOut
from app.schemas.document import (
    DocumentOut,
    DocumentPart,
    DocumentReport,
    DocumentReportAck,
    DocumentResponse,
    DocumentUpdate,
    ApproveRequest,
    ChooseRequest,
    RecheckRequest,
)
from app.schemas.extraction import validate_fields
from app.schemas.tally_export import TallyExportOut, TallyImportReport
from app.services import corrections, intake, jobs, lifecycle, supplier_profile
from app.services.connectors import service as connector_service
from app.services.connectors.payload import build_push_payload
from app.services.connectors import tally_purchase
from app.services.inventory.matching import enrich_payload_with_matches
from app.services.ocr import OCRError, process_document
from app.services.ocr.key_pool import next_quota_reset
from app.services.ocr.postprocess import postprocess_fields
from app.services.ocr.choices import pending as pending_choices
from app.services.ocr.verify import open_checks, reverify
from app.services.supplier_choices import apply_remembered, decide
from app.services.supplier_coverage import arrival as arrival_snapshot
from app.services.supplier_coverage import coverage as supplier_coverage
from app.services.shop_identity import own_identity, set_own_gstins
from app.services.supplier_labels import apply_learned, changed_paths, learn_from_edit
from app.services.telemetry import extraction_health, health_warnings
from app.services.storage import storage

router = APIRouter()

log = logging.getLogger(__name__)

ALLOWED_DOC_TYPES = {"prescription", "invoice"}

# Bounds how many scans are read at once in this process, so a burst of uploads
# queues here instead of hammering the AI all at once.
_ocr_semaphore = threading.Semaphore(settings.ocr_max_concurrent_jobs)


# Marks a scan put back in the queue because the AI was busy, so the app can say
# it is waiting rather than reading.
WAITING_PROGRESS = "waiting"


def _requeue_delay(attempt: int) -> float:
    return min(
        settings.ocr_busy_requeue_max_delay,
        settings.ocr_busy_requeue_base_delay * (2 ** attempt),
    )


def run_job(job_id: str) -> None:
    """Read one queued scan. Safe to call from anywhere, any number of times,
    in any number of processes: only the caller that claims the job does the
    work.

    Called straight after an upload (so a scan starts at once) and by the worker
    for anything still due - a busy-AI retry whose wait is over, or a scan whose
    process died and whose lease ran out. The work lives in the ocr_jobs table,
    so a restart or deploy can no longer lose it.
    """
    # A slot first, then the claim: a job left waiting for a slot stays in the
    # queue for the worker, rather than being held by a thread doing nothing.
    if not _ocr_semaphore.acquire(timeout=120):
        return
    db = SessionLocal()
    try:
        if jobs.claim(db, job_id):
            _process_job(db, db.get(OcrJob, job_id))
    finally:
        jobs.let_go(job_id)
        db.close()
        _ocr_semaphore.release()


def _process_job(db: Session, job: OcrJob) -> None:
    job_id, document_id = job.id, job.document_id
    doc = db.get(Document, document_id)
    if not doc:
        jobs.finish(db, job_id, ok=False, error="document no longer exists")
        db.commit()
        return
    if doc.status == lifecycle.CANCELLED:
        jobs.finish(db, job_id, ok=False, error="cancelled")
        db.commit()
        return

    # A scan whose process died on it this many times running is taking the
    # process down with it (out of memory on a huge file, say). Stop retrying it.
    if job.attempts > settings.ocr_job_max_attempts:
        cause = f"Gave up after {job.attempts - 1} attempts that never finished (the process died each time)"
        log.error("document %s: %s", document_id, cause)
        if jobs.finish(db, job_id, ok=False, error=cause):
            _mark_failed(db, document_id, FAILED_MESSAGE, cause=cause)
        else:
            db.rollback()
        return

    try:
        data = storage.load(doc.image_ref)
    except Exception as exc:  # noqa: BLE001 - nothing to read, not even locally
        _fail_job(db, job_id, document_id, FAILED_MESSAGE, f"Stored file could not be loaded: {exc}")
        return

    if lifecycle.can_transition(doc.status, lifecycle.PROCESSING):
        doc.status = lifecycle.PROCESSING
        doc.progress = None  # no longer waiting
        db.commit()

    # Persist progress for long PDFs so the app can show "page 12/60".
    def _on_progress(done: int, total: int):
        if total > 1:
            d = db.get(Document, document_id)
            if d:
                d.progress = f"{done}/{total}"
                db.commit()

    failure: Optional[Exception] = None
    try:
        result = process_document(document_id, data, job.content_type, job.doc_type, on_progress=_on_progress,
                                  own_gstins=_buyer(db, doc),
                                  lessons=_shop_lessons(db, doc.shop_id))
    except OCRError as exc:
        db.rollback()
        if exc.kind == "busy" and _requeue_when_busy(db, job_id, exc):
            return
        failure = exc
    except Exception as exc:  # noqa: BLE001 — never leave "processing"
        db.rollback()
        log.exception("document %s: extraction crashed", document_id)
        failure = exc

    cause = None
    if failure is not None:
        # The AI could not read it. Never a dead end: read its text ourselves
        # and hand it to the pharmacist to complete, flagged for manual entry.
        cause = str(failure) if isinstance(failure, OCRError) else f"Unexpected error: {failure}"
        result = _manual_entry(document_id, data, job, cause)
        if result is None:
            _fail_job(db, job_id, document_id, _public_message(failure), cause)
            return

    if doc.partner_document_id and cause is None:
        result = _ask_partner_fields(db, doc, result, data, job.content_type)
    _save_result(db, job_id, document_id, result, cause)


def _ask_partner_fields(db: Session, doc: Document, result: dict, data: bytes, content_type: str) -> dict:
    """The partner's own fields its labels do not find, asked of the AI
    (services/custom_ai.py) before the result is saved."""
    from app.services import custom_ai, field_config

    config = field_config.for_document(db, doc)
    learned = _learned_labels(db, doc)
    db.commit()   # nothing is held in the database while the AI answers
    return custom_ai.fill(result, config, learned, data, content_type)


def _learned_labels(db: Session, doc: Document) -> dict:
    from app.models.shop import Shop

    shop = db.get(Shop, doc.shop_id)
    return ((shop.settings or {}) if shop else {}).get("custom_field_labels") or {}


def _buyer(db: Session, doc: Document) -> dict:
    """The shop's own GSTINs: it is the buyer on every bill but the ones a
    partner's client issues itself (a sales invoice)."""
    from app.services.partner_setup import issued_by_client

    return {} if issued_by_client(db, doc.partner_document_id) else own_identity(db, doc.shop_id)


def _shop_lessons(db: Session, shop_id: str) -> dict:
    """What this shop has taught the reader about its suppliers' columns - never
    a reason to fail a read."""
    try:
        return supplier_profile.lessons_for_shop(db, shop_id)
    except Exception:  # noqa: BLE001
        log.exception("could not load supplier lessons; reading without them")
        return {}


def _improve(db: Session, what: str, step, result: dict) -> dict:
    """Apply something this shop taught us to a finished reading. If it fails,
    the reading is kept as it was - a lesson that cannot be applied is never a
    reason to fail a scan that was read. Run in a savepoint, so a database
    error inside it is undone alone, not with the result being saved."""
    import copy

    before = copy.deepcopy(result)
    try:
        with db.begin_nested():
            return step(result)
    except Exception:  # noqa: BLE001
        log.exception("could not apply %s; the reading is kept as read", what)
        return before


def _save_result(db: Session, job_id: str, document_id: str, result: dict, cause: Optional[str]) -> None:
    """Store a finished reading and close its job."""
    try:
        # Result and job close in one transaction, and only if this process
        # still holds the job - otherwise whoever took it over owns the outcome.
        if not jobs.finish(db, job_id, ok=True, error=cause):
            db.rollback()
            log.warning("document %s: lease lost while reading; result discarded", document_id)
            return
        doc = db.get(Document, document_id)
        # What this shop has taught us about this supplier: where it prints the
        # fields reviewers had to fill in, and the choices they made.
        if result.get("doc_type") == "invoice":
            shop_id = doc.shop_id
            result = _improve(db, "learned supplier labels",
                              lambda r: apply_learned(db, shop_id, "invoice", r), result)
            result = _improve(db, "remembered choices",
                              lambda r: apply_remembered(db, shop_id, "invoice", r), result)
            # How it looked before anyone touched it - for the supplier report.
            result = _improve(db, "the arrival snapshot", _with_arrival, result)
            _improve(db, "lesson counts",
                     lambda r: supplier_profile.record_outcome(db, shop_id, r.get("meta")) or r, result)
            # A forced new reading of identical bytes can reuse the human's
            # corrections without pretending they are a rule for all invoices.
            from app.services.exact_replay import apply as replay_exact_file
            result = _improve(db, "exact-file corrections",
                              lambda r: replay_exact_file(db, doc, r), result)
            from app.services.supplier_item_names import apply as apply_item_names
            result = _improve(db, "approved supplier item names",
                              lambda r: apply_item_names(db, doc, r), result)
        from app.services.ocr.coverage import record_source_page_count

        result = record_source_page_count(result, doc.source_manifest)
        from app.services.field_config import annotate

        if result.get("doc_type") == "invoice":
            result = _improve(db, "custom fields", lambda r: _read_custom_fields(db, doc, r), result)
        result = annotate(db, doc, result)
        doc.payload = result
        doc.doc_type = result.get("doc_type", doc.doc_type)
        doc.overall_confidence = (result.get("meta") or {}).get("overall_confidence")
        # Cancelled while it was being read: the reading is kept, the bill
        # stays cancelled.
        if doc.status != lifecycle.CANCELLED:
            doc.status = lifecycle.NEEDS_REVIEW
        doc.progress = None
        doc.error = None
        if cause:
            db.add(AuditLog(shop_id=doc.shop_id, actor_id=None, action="document.manual_entry",
                            target=doc.id, detail={"cause": cause[:2000]}))
        _tell_partner(db, doc)
        db.commit()
    except Exception as exc:  # noqa: BLE001
        db.rollback()
        log.exception("document %s: could not save the result", document_id)
        _fail_job(db, job_id, document_id, FAILED_MESSAGE, f"Could not save the result: {exc}")
        return
    _partner_follow_up(document_id)


def _tell_partner(db: Session, doc: Document) -> None:
    """A document its partner sent: its scan takes the outcome, in the same
    transaction as the document itself."""
    if doc.partner_document_id:
        from app.services import partner_scans

        partner_scans.document_done(db, doc)


def _partner_follow_up(document_id: str) -> None:
    """What comes after that is saved: callbacks, the rest of a recheck."""
    from app.services import partner_scans

    partner_scans.follow_up(document_id)


def _read_custom_fields(db: Session, doc: Document, result: dict) -> dict:
    """The custom fields this bill's software enables, found where the bill
    prints them (services/custom_fields.py)."""
    from app.services import custom_fields, field_config

    config = field_config.for_document(db, doc)
    return custom_fields.read(result, config, _learned_labels(db, doc)) if config else result


def _learn_custom_fields(db: Session, doc: Document) -> list:
    """An approved bill: where its supplier prints the custom values a reviewer
    entered, and the values as Field Master samples. Never fails an approval."""
    import copy

    from app.models.field_config import FieldDefinition
    from app.models.shop import Shop
    from app.services import custom_fields, field_config

    try:
        config = field_config.for_document(db, doc)
        if not config:
            return []
        shop = db.get(Shop, doc.shop_id)
        settings = copy.deepcopy(shop.settings or {})
        learned = settings.setdefault("custom_field_labels", {})
        out = custom_fields.learn(doc.payload or {}, config, learned)
        if out:
            shop.settings = settings
        partner_ids = {None}
        from app.models.hierarchy import SoftwareProduct

        product = db.get(SoftwareProduct, doc.software_id)
        if product:
            partner_ids.add(product.partner_id)
        for code, values in custom_fields.approved_samples(doc.payload or {}, config).items():
            for field in db.query(FieldDefinition).filter(FieldDefinition.code == code,
                                                          FieldDefinition.is_builtin.is_(False)).all():
                if field.partner_id not in partner_ids:
                    continue
                samples = list(field.sample_values or [])
                for value in values:
                    if value not in samples:
                        samples.append(value)
                field.sample_values = samples[-10:]
        return out
    except Exception:  # noqa: BLE001
        log.exception("document %s: could not learn its custom fields", doc.id)
        return []


def _with_arrival(result: dict) -> dict:
    result.setdefault("meta", {})["arrival"] = arrival_snapshot(result.get("meta"))
    return corrections.keep_original(result)


def give_up_overdue(job_id: str) -> None:
    """A read that has run past its deadline: the scan goes to the pharmacist
    for manual entry, with its text, instead of spinning for ever. Should the
    stuck read finish later, its result is discarded - this closes the job."""
    db = SessionLocal()
    try:
        job = db.get(OcrJob, job_id)
        if not job:
            return
        cause = (f"Reading took longer than {settings.ocr_job_deadline_seconds / 60:.0f} minutes "
                 "and was stopped")
        log.error("document %s: %s", job.document_id, cause)
        doc = db.get(Document, job.document_id)
        try:
            data = storage.load(doc.image_ref) if doc else None
        except Exception:  # noqa: BLE001
            data = None
        result = _manual_entry(job.document_id, data, job, cause) if data is not None else None
        if result is None:
            _fail_job(db, job_id, job.document_id, FAILED_MESSAGE, cause)
        else:
            _save_result(db, job_id, job.document_id, result, cause)
    finally:
        db.close()


def _manual_entry(document_id: str, data: bytes, job: OcrJob, cause: str) -> Optional[dict]:
    """The manual-entry fallback, or None when it is off or itself fails."""
    if not settings.ocr_fallback_enabled:
        return None
    from app.services.ocr.fallback import fallback_payload

    try:
        return fallback_payload(document_id, data, job.content_type, job.doc_type, cause)
    except Exception:  # noqa: BLE001
        log.exception("document %s: manual-entry fallback failed too", document_id)
        return None


def _fail_job(db: Session, job_id: str, document_id: str, message: str, cause: str) -> None:
    log.warning("document %s failed: %s", document_id, cause)
    if jobs.finish(db, job_id, ok=False, error=cause):
        _mark_failed(db, document_id, message, cause=cause)
    else:
        db.rollback()


def _requeue_when_busy(db: Session, job_id: str, exc: OCRError) -> bool:
    """Put a scan the AI was too busy to read back in the queue, due after a
    wait. Returns False when it has already waited as long as we allow - or
    when the day's AI quota is gone and waiting for it is switched off
    (OCR_DAILY_QUOTA_MODE=manual_entry): the pharmacist gets the scan for manual
    entry now rather than tomorrow."""
    daily = getattr(exc, "daily_quota", False)
    if daily and settings.ocr_daily_quota_mode != "wait":
        return False
    job = db.get(OcrJob, job_id)
    attempt = job.busy_attempts or 0
    if attempt >= settings.ocr_busy_requeue_attempts:
        return False
    doc = db.get(Document, job.document_id)
    if not doc or not lifecycle.can_transition(doc.status, lifecycle.QUEUED):
        return False
    # Never sooner than Gemini said to come back - an earlier try is only refused again.
    delay = max(_requeue_delay(attempt), getattr(exc, "retry_after", None) or 0.0)
    if daily:
        delay = max(delay, next_quota_reset() - time.time())
    if not jobs.defer(db, job_id, delay, str(exc)):
        db.rollback()
        return True  # no longer ours: whoever holds it decides
    doc.status = lifecycle.QUEUED
    doc.progress = WAITING_PROGRESS
    db.commit()
    log.info("document %s: AI busy, re-queued for %.0fs (attempt %d)", doc.id, delay, attempt + 1)
    return True


def run_due_jobs(now=None, limit: int = 50) -> int:
    """Run every job due now (or by `now`), one after another, in this thread.
    How tests stand in for time passing; the worker runs jobs in parallel."""
    db = SessionLocal()
    try:
        ids = jobs.due_job_ids(db, limit, now=now)
    finally:
        db.close()
    ran = 0
    for job_id in ids:
        db = SessionLocal()
        try:
            if jobs.claim(db, job_id, now=now):
                with _ocr_semaphore:
                    _process_job(db, db.get(OcrJob, job_id))
                ran += 1
        finally:
            jobs.let_go(job_id)
            db.close()
    return ran


def _enqueue_and_start(
    db: Session, background_tasks: BackgroundTasks, doc: Document, content_type: str, doc_type: Optional[str]
) -> None:
    job = jobs.enqueue(db, doc.id, content_type, doc_type)
    db.commit()
    # Start at once rather than waiting for the worker's next pass. If this
    # process dies first, the job is still in the table and the worker or the
    # startup recovery picks it up.
    background_tasks.add_task(run_job, job.id)


# What the pharmacist sees when a scan fails. The real cause - Gemini's own
# error, a quota, a key - means nothing to them and is not theirs to act on, so
# it goes to the server log and the audit log, never to the app.
# By the time a scan fails as busy it has already waited in the queue for about
# ten minutes, so this is most likely the day's AI quota running out.
BUSY_MESSAGE = "The AI service is busy right now. Please try again in a few minutes."
FAILED_MESSAGE = "We couldn't read this document. Please try again."


def _public_message(exc: Exception) -> str:
    if isinstance(exc, OCRError) and exc.kind == "busy":
        return BUSY_MESSAGE
    return FAILED_MESSAGE


def _mark_failed(db: Session, document_id: str, message: str, cause: Optional[str] = None):
    doc = db.get(Document, document_id)
    if doc and doc.status == lifecycle.CANCELLED:
        db.commit()   # the job is closed; a cancelled bill stays cancelled
        return
    if doc:
        doc.status = lifecycle.FAILED
        doc.progress = None
        doc.error = message
        if cause:
            # Kept where an operator can query it after the server log rotates.
            db.add(AuditLog(shop_id=doc.shop_id, actor_id=None, action="document.failed",
                            target=doc.id, detail={"cause": cause[:2000]}))
        _tell_partner(db, doc)
        db.commit()
        _partner_follow_up(document_id)


@router.post("/", response_model=DocumentResponse)
async def submit_document(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    doc_type: Optional[str] = Form(None),
    allow_duplicate: bool = Form(False),
    software: Optional[str] = Form(None, description="Code of the software this bill is for, when the "
                                                     "organisation uses several (field settings apply)."),
    db: Session = Depends(get_db),
    user: User = Depends(require_scan_licence),
):
    """Submit a document (image/PDF) for OCR. doc_type optional (auto-detected).

    The file is checked first (services/intake.py): one that cannot be read is
    refused now, with the reason, rather than failing later in the queue. The
    same file uploaded again opens the earlier scan unless `allow_duplicate`.
    A PDF holding several invoices becomes one document per invoice.
    """
    if doc_type and doc_type not in ALLOWED_DOC_TYPES:
        raise HTTPException(status_code=400, detail="doc_type must be 'prescription' or 'invoice'.")
    from app.services import field_config

    try:
        software_product = field_config.software_for_upload(db, user.org_id, software)
    except field_config.FieldConfigError as exc:
        raise HTTPException(status_code=422, detail=str(exc))

    data = await file.read()
    if not data:
        raise HTTPException(status_code=400, detail="Empty file.")
    if len(data) > settings.max_upload_mb * 1024 * 1024:
        raise HTTPException(status_code=413, detail=f"File exceeds {settings.max_upload_mb} MB.")

    # Checking, cleaning and splitting a PDF is CPU work, and this handler runs
    # on the server's event loop: done inline, one large upload stalled every
    # other request - the app's polling included - until it finished. It runs
    # on a worker thread instead.
    try:
        prepared = await run_in_threadpool(intake.prepare, data, file.content_type, file.filename)
    except intake.UploadRejected as exc:
        log.info("upload refused (%s): %s", exc.reason, file.filename)
        raise HTTPException(status_code=400, detail=exc.message)
    if prepared.notes:
        log.info("upload %s: %s", file.filename, "; ".join(prepared.notes))

    refreshing_saved_corrections = False
    if not allow_duplicate:
        earlier = _earlier_scan(db, user.shop_id, prepared.sha256)
        if earlier is not None:
            # Every bill the file held, not only the first: the rest are as
            # much "the earlier scan" as it is.
            prior_parts = _parts_of(db, earlier) or [earlier]
            from app.services.exact_replay import has_unapplied
            refreshing_saved_corrections = any(has_unapplied(db, part) for part in prior_parts)
            if not refreshing_saved_corrections:
                ids = [p.id for p in prior_parts]
                reviewed = _has_human_review(db, ids)
                combined = any(((p.payload or {}).get("meta") or {}).get("exact_file_corrections")
                               for p in prior_parts)
                message = ("This file was already scanned. Opening the reading with your saved corrections; "
                           "please review them against the page."
                           if combined and not reviewed else
                           "This file was already scanned. Opening your saved review; no new extraction was run."
                           if reviewed else
                           "This file was already scanned. Opening the existing reading; no new extraction was run.")
                if len(ids) > 1:
                    message += f" Its {len(ids)} bills are linked at the top."
                return DocumentResponse(
                    document_id=ids[0], status=earlier.status, duplicate=True,
                    reused_reviewed=reviewed, document_ids=ids, message=message,
                )

    parts = [prepared.data]
    groups: list = []
    if prepared.content_type == intake.PDF and settings.upload_split_invoices:
        groups = await run_in_threadpool(intake.invoice_groups, prepared.data)
        if len(groups) > 1:
            parts = await run_in_threadpool(
                lambda: [intake.pdf_pages(prepared.data, pages) for pages in groups])
            log.info("upload %s: %d invoices in one PDF, one document each", file.filename, len(parts))

    upload_id = "up_" + gen_uuid()[:12] if len(parts) > 1 else None
    # The same encrypted original is shared by all parts. With no configured
    # key this stays None; existing storage and OCR behavior are unchanged.
    from app.services import original_source
    original_ref = await run_in_threadpool(original_source.save, data, prepared.filename)
    removed_pages = sorted(set(range(1, prepared.input_pages + 1)) - set(prepared.page_map))
    docs = []
    for i, part in enumerate(parts):
        name = prepared.filename if len(parts) == 1 else prepared.filename.replace(".pdf", f"_{i + 1}.pdf")
        page_map = ([prepared.page_map[p] for p in groups[i]] if len(parts) > 1
                    else prepared.page_map)
        doc = Document(
            shop_id=user.shop_id,
            doc_type=doc_type or "prescription",
            requested_doc_type=doc_type,
            status=lifecycle.QUEUED,
            image_ref=storage.save(part, name, prepared.content_type),
            original_ref=original_ref,
            source_manifest={
                "version": 1,
                "input_pages": prepared.input_pages,
                "processed_pages": len(page_map),
                "page_map": page_map,
                "removed_pages": removed_pages,
                "transformations": prepared.notes,
                "quality_warnings": prepared.quality_warnings,
                "source_mime": intake.sniff(data),
                "processed_mime": prepared.content_type,
                "original_available": bool(original_ref),
            },
            content_hash=prepared.sha256,
            created_by=user.id,
            software_id=software_product.id if software_product else None,
        )
        if upload_id:
            doc.upload_id, doc.part_no, doc.part_count = upload_id, i + 1, len(parts)
            doc.part_pages = _page_span([source_page - 1 for source_page in page_map])
        db.add(doc)
        db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.submitted", target=doc.id))
        docs.append(doc)
    db.commit()

    for doc in docs:
        db.refresh(doc)
        _enqueue_and_start(db, background_tasks, doc, prepared.content_type, doc_type)
    message = None
    if len(docs) > 1:
        message = (f"This PDF held {len(docs)} bills - each is scanned as its own document. "
                   f"Each one shows the others at the top.")
    elif refreshing_saved_corrections:
        message = "Refreshing this file and combining your saved corrections. Please review the result."
    elif prepared.pages_removed:
        message = f"{prepared.pages_removed} blank page(s) were left out."
    return DocumentResponse(
        document_id=docs[0].id, status=docs[0].status, document_ids=[d.id for d in docs], message=message,
    )


def _earlier_scan(db: Session, shop_id: str, sha256: str) -> Optional[Document]:
    """Prefer a corrected/reviewed complete upload over an unreviewed rescan."""
    docs = (db.query(Document)
            .filter(Document.shop_id == shop_id, Document.content_hash == sha256)
            .order_by(Document.created_at.desc()).all())
    groups = {}
    for doc in docs:
        groups.setdefault(doc.upload_id or doc.id, []).append(doc)
    ids = [doc.id for doc in docs]
    edited = {target for (target,) in db.query(AuditLog.target).filter(
        AuditLog.shop_id == shop_id, AuditLog.action == "document.edited",
        AuditLog.target.in_(ids)).all()} if ids else set()
    candidates = []
    for parts in groups.values():
        if any(part.status == lifecycle.FAILED for part in parts):
            continue
        ordered = sorted(parts, key=lambda part: part.part_no or 1)
        reviewed = any(part.id in edited or part.status in (lifecycle.APPROVED, lifecycle.PUSHED)
                       for part in parts)
        latest = max(part.updated_at or part.created_at for part in parts)
        combined = any(((part.payload or {}).get("meta") or {}).get("exact_file_corrections")
                       for part in parts)
        candidates.append((combined, reviewed, latest, ordered[0]))
    return max(candidates, key=lambda row: (row[0], row[1], row[2]))[3] if candidates else None


def _has_human_review(db: Session, ids: list[str]) -> bool:
    if not ids:
        return False
    return bool(db.query(AuditLog.id).filter(AuditLog.action == "document.edited",
                AuditLog.target.in_(ids)).first()) or bool(db.query(Document.id).filter(
                    Document.id.in_(ids), Document.status.in_((lifecycle.APPROVED, lifecycle.PUSHED))).first())


@router.post("/{document_id}/retry", response_model=DocumentResponse)
def retry_document(
    document_id: str,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db),
    user: User = Depends(require_scan_licence),
):
    """Re-run OCR on a document's stored image (e.g. after an 'AI busy' failure)
    without needing to photograph it again."""
    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.FAILED, lifecycle.NEEDS_REVIEW):
        raise HTTPException(status_code=409, detail="Only failed or unreviewed documents can be re-run.")
    if not doc.image_ref:
        raise HTTPException(status_code=400, detail="No stored image to re-process.")

    try:
        storage.load(doc.image_ref)  # fail now, not in the background, if it is gone
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=410, detail="Stored image is no longer available.")

    doc.status = lifecycle.QUEUED
    doc.error = None
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.retried", target=doc.id))
    db.commit()

    # The user's own choice, or None to detect again - never doc_type, which for
    # an Auto upload that failed is only a placeholder.
    _enqueue_and_start(
        db, background_tasks, doc, jobs.infer_content_type(doc.image_ref), doc.requested_doc_type
    )
    return DocumentResponse(document_id=doc.id, status=lifecycle.QUEUED)


@router.get("/", response_model=list[DocumentOut])
def list_documents(
    status_filter: Optional[str] = Query(None, alias="status"),
    doc_type: Optional[str] = Query(None),
    limit: int = Query(50, le=200),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """List documents for the caller's shop only (tenancy enforced). What a
    partner's server sent is followed in the partner's portal, not here."""
    q = db.query(Document).filter(Document.shop_id == user.shop_id, Document.partner_document_id.is_(None))
    if status_filter:
        q = q.filter(Document.status == status_filter)
    if doc_type:
        q = q.filter(Document.doc_type == doc_type)
    return q.order_by(Document.created_at.desc()).offset(offset).limit(limit).all()


@router.get("/stats")
def extraction_stats(
    days: int = Query(30, ge=1, le=365),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """How the extraction pipeline is doing for this shop, over a window.

    Declared before `/{document_id}` so the literal path wins the route match.
    """
    since = datetime.now(timezone.utc) - timedelta(days=days)
    docs = (
        db.query(Document)
        .filter(Document.shop_id == user.shop_id, Document.created_at >= since)
        .all()
    )
    reported = {
        row.target
        for row in db.query(AuditLog)
        .filter(
            AuditLog.shop_id == user.shop_id,
            AuditLog.action == "document.reported",
            AuditLog.created_at >= since,
        )
        .all()
        if row.target
    }
    health = extraction_health(docs, reported)
    health["window_days"] = days
    health["warnings"] = health_warnings(health)
    return health


@router.get("/suppliers")
def supplier_report(
    days: int = Query(90, ge=1, le=730),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """How well each supplier's bills are read, the ones needing attention first.

    Declared before `/{document_id}` so the literal path wins the route match.
    """
    from app.models.supplier_choice import SupplierChoice
    from app.models.supplier_label import SupplierLabel

    since = datetime.now(timezone.utc) - timedelta(days=days)
    docs = (db.query(Document)
            .filter(Document.shop_id == user.shop_id, Document.doc_type == "invoice",
                    Document.created_at >= since)
            .all())
    edits = (db.query(AuditLog)
             .filter(AuditLog.shop_id == user.shop_id, AuditLog.action == "document.edited",
                     AuditLog.created_at >= since)
             .all())
    labels = db.query(SupplierLabel).filter(SupplierLabel.shop_id == user.shop_id).all()
    choices = db.query(SupplierChoice).filter(SupplierChoice.shop_id == user.shop_id).all()
    return {"window_days": days, "suppliers": supplier_coverage(docs, edits, labels, choices)}


@router.get("/suppliers/lessons")
def supplier_lessons(
    gstin: Optional[str] = Query(None, min_length=15, max_length=15),
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """What the reader has learned about each supplier's columns from this
    shop's corrections - and how each lesson is doing."""
    return {"lessons": supplier_profile.lessons_view(db, user.shop_id, gstin.upper() if gstin else None)}


@router.delete("/suppliers/lessons/{lesson_id}")
def forget_supplier_lesson(lesson_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Forget a lesson the reviewer knows to be wrong."""
    from app.models.supplier_column_lesson import SupplierColumnLesson

    row = db.query(SupplierColumnLesson).filter_by(id=lesson_id, shop_id=user.shop_id).first()
    if row is None:
        raise HTTPException(status_code=404, detail="No such lesson.")
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="supplier.lesson_forgotten", target=row.id,
                    detail={"supplier_gstin": row.supplier_gstin, "field": row.field, "kind": row.kind,
                            "heading": row.heading_printed}))
    db.delete(row)
    db.commit()
    return {"deleted": lesson_id}


def _get_owned_document(document_id: str, db: Session, user: User) -> Document:
    doc = (
        db.query(Document)
        .filter(Document.id == document_id, Document.shop_id == user.shop_id,
                Document.partner_document_id.is_(None))
        .first()
    )
    if not doc:
        raise HTTPException(status_code=404, detail="Document not found")
    return doc


@router.get("/{document_id}/diagnostics")
def document_diagnostics(
    document_id: str,
    db: Session = Depends(get_db),
    user: User = Depends(require_owner),
):
    """Why a scan failed, for whoever is diagnosing it - never shown in the app.

    The pharmacist only ever sees a plain message; the real cause (the AI's own
    error, a quota, a validation failure) is kept in the audit log. Reading it
    used to need a shell on the server; this returns it to the shop's owner over
    the API they already log in to. Owner-only, and scoped to their own shop.
    """
    doc = _get_owned_document(document_id, db, user)
    failures = (
        db.query(AuditLog)
        .filter(AuditLog.action == "document.failed", AuditLog.target == doc.id)
        .order_by(AuditLog.created_at.desc())
        .limit(10)
        .all()
    )
    meta = (doc.payload or {}).get("meta") or {}
    return {
        "document_id": doc.id,
        "status": doc.status,
        "doc_type": doc.doc_type,
        "requested_doc_type": doc.requested_doc_type,
        "image_ref": doc.image_ref,
        "progress": doc.progress,
        "pipeline": meta.get("pipeline"),
        "failures": [
            {"at": f.created_at.isoformat() if f.created_at else None, "cause": (f.detail or {}).get("cause")}
            for f in failures
        ],
    }


@router.get("/{document_id}", response_model=DocumentOut)
def get_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_document(document_id, db, user)
    out = DocumentOut.model_validate(doc)
    out.parts = [_part_summary(p) for p in _parts_of(db, doc)]
    return out


@router.get("/{document_id}/source")
def source_page(document_id: str, page: int = Query(1, ge=1),
                view: Literal["processed", "original"] = "processed",
                db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """An owned document's bounded page image for checking the OCR reading."""
    doc = _get_owned_document(document_id, db, user)
    return render_source_page(doc, page, view)


def render_source_page(doc: Document, page: int, view: Literal["processed", "original"] = "processed"):
    """Render an already-authorized document; callers enforce their own scope."""
    from app.services import source
    from starlette.responses import JSONResponse

    if not doc.image_ref:
        raise HTTPException(status_code=410, detail="The source file is unavailable.")
    manifest = doc.source_manifest or {}
    page_map = manifest.get("page_map") or []
    if page_map and page > len(page_map):
        raise HTTPException(status_code=422, detail="That page is not in this document.")
    try:
        if view == "original":
            if not doc.original_ref or not page_map:
                raise HTTPException(status_code=410, detail="The original upload is unavailable.")
            from app.services import original_source
            data = original_source.load(doc.original_ref, doc.content_hash)
            source_page_number = page_map[page - 1]
        else:
            data = storage.load(doc.image_ref)
            source_page_number = page
    except HTTPException:
        raise
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=410, detail="The source file is unavailable.")
    try:
        result = source.preview(data, source_page_number)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except Exception:  # noqa: BLE001
        log.exception("could not render a source page for document %s", doc.id)
        raise HTTPException(status_code=422, detail="This source page could not be displayed.")
    result.update({"page": page, "pages": len(page_map) if page_map else result["pages"],
                   "source_page": page_map[page - 1] if page_map else page,
                   "source_pages": manifest.get("input_pages", result["pages"]),
                   "view": view, "original_available": bool(doc.original_ref)})
    return JSONResponse(result, headers={"Cache-Control": "private, no-store"})


def _tally_config(db: Session, user: User, connector_id: str, *, require_enabled: bool = True) -> dict:
    connector = (db.query(Connector)
                 .filter(Connector.id == connector_id, Connector.shop_id == user.shop_id,
                         Connector.type == "file_export").first())
    if not connector or (require_enabled and not connector.enabled) or (connector.config or {}).get("format") != "tally_prime_xml":
        raise HTTPException(status_code=404, detail="Tally purchase connector not found.")
    return connector.config or {}


@router.get("/{document_id}/tally/preflight")
def tally_preflight(document_id: str, connector_id: str,
                    db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Show specific blockers before an approved invoice is exported to Tally."""
    doc = _get_owned_document(document_id, db, user)
    config = _tally_config(db, user, connector_id)
    return tally_purchase.assess(build_push_payload(doc), config)


@router.get("/{document_id}/tally/download")
def tally_download(document_id: str, connector_id: str,
                   db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Offer one approved voucher; downloading does not mean Tally imported it."""
    from starlette.responses import Response

    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.APPROVED, lifecycle.PUSHED):
        raise HTTPException(status_code=409, detail="Approve the invoice before exporting it to Tally.")
    config = _tally_config(db, user, connector_id)
    payload = build_push_payload(doc)
    check = tally_purchase.assess(payload, config)
    if not check["ready"]:
        raise HTTPException(status_code=409, detail=check)
    xml = tally_purchase.render(payload, config)
    xml_sha256 = hashlib.sha256(xml.encode("utf-8")).hexdigest()
    export = (db.query(TallyExport)
              .filter(TallyExport.document_id == doc.id, TallyExport.connector_id == connector_id)
              .with_for_update().first())
    if export and export.status == "reported_imported":
        raise HTTPException(status_code=409, detail="This invoice was reported imported into Tally. Check its voucher before exporting again.")
    if export and export.status == "downloaded":
        raise HTTPException(status_code=409, detail="A Tally XML was already downloaded. Check Tally and record its outcome before trying again.")
    if export:
        export.revision += 1
        export.download_count += 1
        export.xml_sha256 = xml_sha256
        export.idempotency_key = hashlib.sha256(f"{doc.id}:{connector_id}:{xml_sha256}".encode()).hexdigest()
        export.line_count = check["line_count"]
        export.total_amount = check["invoice_total"]
        export.status = "downloaded"
        export.exported_by = user.id
        export.reported_by = None
        export.reported_at = None
        export.external_reference = None
        export.report_reason = None
    else:
        export = TallyExport(
            shop_id=user.shop_id, document_id=doc.id, connector_id=connector_id,
            status="downloaded", xml_sha256=xml_sha256,
            idempotency_key=hashlib.sha256(f"{doc.id}:{connector_id}:{xml_sha256}".encode()).hexdigest(),
            revision=1, download_count=1, line_count=check["line_count"],
            total_amount=check["invoice_total"], exported_by=user.id,
        )
        db.add(export)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=409, detail="Another Tally export started. Refresh and check its status.")
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.tally_exported",
                    target=doc.id, detail={"connector_id": connector_id, "export_id": export.id,
                                           "revision": export.revision, "xml_sha256": xml_sha256}))
    db.commit()
    return Response(xml, media_type="application/xml", headers={
        "Content-Disposition": f'attachment; filename="{doc.id}_tally_purchase_r{export.revision}.xml"',
        "Cache-Control": "private, no-store",
    })


@router.get("/{document_id}/tally/export-status", response_model=Optional[TallyExportOut])
def tally_export_status(document_id: str, connector_id: str,
                        db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    doc = _get_owned_document(document_id, db, user)
    _tally_config(db, user, connector_id, require_enabled=False)
    return (db.query(TallyExport)
            .filter(TallyExport.document_id == doc.id, TallyExport.connector_id == connector_id)
            .first())


@router.post("/{document_id}/tally/report", response_model=TallyExportOut)
def tally_report(document_id: str, connector_id: str, body: TallyImportReport,
                 db: Session = Depends(get_db), user: User = Depends(require_owner)):
    """Owner reports the observed Tally outcome; this is not an API acknowledgement."""
    doc = _get_owned_document(document_id, db, user)
    _tally_config(db, user, connector_id, require_enabled=False)
    export = (db.query(TallyExport)
              .filter(TallyExport.document_id == doc.id, TallyExport.connector_id == connector_id)
              .with_for_update().first())
    if not export:
        raise HTTPException(status_code=409, detail="Download the approved Tally XML before recording an import outcome.")
    reference = (body.external_reference or "").strip()
    reason = (body.reason or "").strip()
    if export.status != "downloaded":
        if (export.status == "reported_imported" and body.outcome == "imported"
                and reference == export.external_reference
                and body.imported_line_count == export.line_count
                and body.imported_total == export.total_amount
                and body.rows_and_batches_checked):
            return export
        if export.status == "not_imported" and body.outcome == "not_imported" and reason == export.report_reason:
            return export
        raise HTTPException(status_code=409, detail="This export already has an outcome. Refresh before changing it.")
    if body.outcome == "imported":
        if not reference or body.imported_line_count is None or not body.imported_total or not body.rows_and_batches_checked:
            raise HTTPException(status_code=422, detail="Enter the Tally voucher reference and matching row count and total, then confirm rows, quantities and batches.")
        try:
            reported_total = Decimal(body.imported_total)
            expected_total = Decimal(export.total_amount)
        except InvalidOperation:
            raise HTTPException(status_code=422, detail="Enter a numeric total shown in Tally.")
        if not reported_total.is_finite() or body.imported_line_count != export.line_count or reported_total != expected_total:
            raise HTTPException(status_code=409, detail="Tally rows or total differ from the downloaded invoice. Resolve the difference before marking imported.")
        export.status = "reported_imported"
        export.external_reference = reference
    else:
        if not reason:
            raise HTTPException(status_code=422, detail="Record why this XML was not imported before retrying.")
        export.status = "not_imported"
        export.report_reason = reason
    export.reported_by = user.id
    export.reported_at = datetime.now(timezone.utc)
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.tally_outcome_reported",
                    target=doc.id, detail={"connector_id": connector_id, "export_id": export.id,
                                           "revision": export.revision, "status": export.status,
                                           "external_reference": export.external_reference,
                                           "reason": export.report_reason,
                                           "xml_sha256": export.xml_sha256,
                                           "line_count": export.line_count,
                                           "total_amount": export.total_amount}))
    db.commit()
    db.refresh(export)
    return export


def _parts_of(db: Session, doc: Document) -> list:
    """Every document cut from the same uploaded PDF as this one, in page
    order - none when the file held one bill."""
    if not doc.upload_id:
        return []
    return (
        db.query(Document)
        .filter(Document.shop_id == doc.shop_id, Document.upload_id == doc.upload_id)
        .order_by(Document.part_no.asc())
        .all()
    )


def _part_summary(doc: Document) -> DocumentPart:
    fields = (doc.payload or {}).get("fields") or {}
    head = fields.get("invoice") or {}

    def value(key):
        leaf = head.get(key)
        return (leaf.get("value") if isinstance(leaf, dict) else leaf) or None

    return DocumentPart(id=doc.id, part_no=doc.part_no, pages=doc.part_pages, status=doc.status,
                        number=value("invoice_no"), total=value("total_amount"))


def _page_span(pages: list) -> str:
    """0-based page indexes as the file's page numbers: [1, 2, 3] -> "2-4"."""
    first, last = min(pages) + 1, max(pages) + 1
    if last - first + 1 == len(pages):
        return str(first) if first == last else f"{first}-{last}"
    return ",".join(str(p + 1) for p in sorted(pages))[:32]


@router.patch("/{document_id}", response_model=DocumentOut)
def update_document(
    document_id: str,
    body: DocumentUpdate,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Persist human corrections to the extracted fields."""
    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.NEEDS_REVIEW, lifecycle.APPROVED, lifecycle.PUSHED):
        raise HTTPException(status_code=409, detail=f"Cannot edit a document in '{doc.status}' state.")

    try:
        clean = validate_fields(doc.doc_type, body.fields)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    clean = postprocess_fields(doc.doc_type, clean)

    old_payload = doc.payload or {}
    payload = dict(old_payload)
    # Re-run every check against the corrected data, so a fixed figure turns
    # its check green and a mistyped one turns it red.
    payload["meta"] = reverify(doc.doc_type, old_payload, clean)
    payload["fields"] = clean
    # Compared cleaned the same way, so normalising alone is not a "change".
    try:
        old_clean = postprocess_fields(doc.doc_type,
                                       validate_fields(doc.doc_type, old_payload.get("fields") or {}))
    except Exception:  # noqa: BLE001 - an old payload the schema now refuses
        old_clean = old_payload.get("fields") or {}
    changed = changed_paths(old_clean, clean)
    # Each changed value, kept with what was read - the material lessons are
    # learned from (services/corrections.py).
    corrections.record(db, user.shop_id, doc.id, old_payload, old_clean, clean, user.id)
    # ...and what they teach about this supplier's columns, against the reading
    # as it arrived (its columns are what the lessons are about).
    original = ((old_payload.get("meta") or {}).get("original_fields")) or old_clean
    # Some workspaces learn only from approved bills: the edit is kept as a
    # correction now and teaches the supplier rules when the bill is approved.
    deferred = doc.doc_type == "invoice" and learns_after_approval(db, user.shop_id)
    column_lessons = (supplier_profile.learn_from_edit(db, user.shop_id, old_payload, original, clean, user.id)
                      if doc.doc_type == "invoice" and not deferred else [])
    # Where the reviewer found what we missed, so this supplier's next bill is read there.
    learned = (learn_from_edit(db, user.shop_id, old_payload, clean, user.id)
               if doc.doc_type == "invoice" and not deferred else [])
    if doc.doc_type == "invoice":
        from app.services.learning_feedback import for_edit, pending
        payload["meta"]["learning_feedback"] = (
            pending(old_clean, clean) if deferred
            else for_edit(old_payload, old_clean, clean, learned, column_lessons))
    from app.services.field_config import annotate

    doc.payload = annotate(db, doc, payload)
    # Editing reopens review; the state machine forbids editing from other states above.
    doc.status = lifecycle.NEEDS_REVIEW
    supplier = (clean.get("supplier") or {})
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.edited", target=doc.id,
                    detail={"changed": changed, "learned": learned + column_lessons,
                            "supplier_gstin": (supplier.get("gstin") or {}).get("value"),
                            "supplier_name": (supplier.get("name") or {}).get("value")}))
    db.commit()
    db.refresh(doc)
    return doc


@router.post("/{document_id}/report", response_model=DocumentReportAck)
def report_document(
    document_id: str,
    body: DocumentReport,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """A user telling us this extraction is wrong.

    Every field complaint so far arrived over WhatsApp and had to be reproduced
    from a description. This records what the pipeline actually produced next to
    the stored file, so a report can be turned straight into a test fixture.
    """
    doc = _get_owned_document(document_id, db, user)
    meta = (doc.payload or {}).get("meta") or {}
    fields = (doc.payload or {}).get("fields") or {}
    note = (body.note or "").strip()[:2000] or None

    detail = {
        "note": note,
        "doc_type": doc.doc_type,
        "status": doc.status,
        "image_ref": doc.image_ref,
        "pipeline": meta.get("pipeline"),
        "pages": meta.get("pages"),
        "item_count": meta.get("item_count"),
        "copies_detected": meta.get("copies_detected"),
        "duplicates_removed": meta.get("duplicates_removed"),
        "stated_item_count": meta.get("stated_item_count"),
        "line_items_total": meta.get("line_items_total"),
        "total_reconciles": meta.get("total_reconciles"),
        "printed_total": ((fields.get("invoice") or {}).get("total_amount") or {}).get("value"),
        "overall_confidence": doc.overall_confidence,
    }
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.reported",
                    target=doc.id, detail=detail))
    db.commit()

    # Loud on purpose: this is the signal we were missing.
    log.warning("document reported as wrong: %s detail=%s", doc.id, detail)
    return DocumentReportAck(
        document_id=doc.id,
        message="Thanks - we've logged this invoice for review.",
    )


@router.post("/{document_id}/choose", response_model=DocumentOut)
def choose_option(
    document_id: str,
    body: ChooseRequest,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """Answer one of the bill's ambiguous fields - see services/ocr/choices.py."""
    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.NEEDS_REVIEW, lifecycle.APPROVED):
        raise HTTPException(status_code=409, detail=f"Cannot change a document in '{doc.status}' state.")
    try:
        doc.payload = decide(db, user.shop_id, doc.doc_type, doc.payload or {}, body.choice,
                             body.option, user.id, remember=body.remember)
    except (StopIteration, IndexError, KeyError):
        raise HTTPException(status_code=422, detail="No such choice or option on this document.")
    doc.status = lifecycle.NEEDS_REVIEW
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.choice_made",
                    target=doc.id, detail={"choice": body.choice, "option": body.option,
                                           "remember": body.remember}))
    db.commit()
    db.refresh(doc)
    return doc


# A recheck is one AI call: enough for every field a reviewer doubts, never a loop.
RECHECKS_PER_DOCUMENT = 30


@router.post("/{document_id}/recheck")
def recheck_field(
    document_id: str,
    body: RecheckRequest,
    db: Session = Depends(get_db),
    user: User = Depends(require_scan_licence),
):
    """Ask the AI again about ONE field the reviewer doubts (services/recheck.py).

    Answers with what the bill prints for it, the label beside it, and whether
    that value is on the page. Nothing is changed: an accepted value is saved
    through PATCH like any correction, so it is recorded and learned from.
    """
    from app.services import recheck as rechecking
    from app.services.ocr import get_provider

    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.NEEDS_REVIEW, lifecycle.APPROVED):
        raise HTTPException(status_code=409, detail=f"Cannot recheck a document in '{doc.status}' state.")
    if not doc.image_ref:
        raise HTTPException(status_code=400, detail="This document has no stored file to check against.")
    done = (db.query(AuditLog)
            .filter(AuditLog.action == "document.rechecked", AuditLog.target == doc.id).count())
    if done >= RECHECKS_PER_DOCUMENT:
        raise HTTPException(status_code=429, detail="This bill has been rechecked many times already. "
                                                    "Please correct the field by hand.")
    payload = doc.payload or {}
    fields = payload.get("fields") or {}
    try:
        rechecking.question(fields, body.path, doc.doc_type)
    except rechecking.RecheckError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    try:
        data = storage.load(doc.image_ref)
    except Exception:  # noqa: BLE001
        raise HTTPException(status_code=410, detail="Stored file is no longer available.")
    try:
        result = rechecking.recheck(get_provider(), fields, (payload.get("meta") or {}).get("page_text"),
                                    body.path, data, jobs.infer_content_type(doc.image_ref),
                                    doc_type=doc.doc_type, page=body.page)
    except rechecking.RecheckError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except OCRError as exc:
        log.warning("recheck %s %s: %s", doc.id, body.path, str(exc)[:200])
        raise HTTPException(status_code=503, detail=_public_message(exc))
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.rechecked", target=doc.id,
                    detail={k: result.get(k) for k in ("path", "current", "found", "on_page", "agrees")}))
    db.commit()
    return result


@router.post("/{document_id}/approve", response_model=DocumentOut)
def approve_document(
    document_id: str,
    body: Optional[ApproveRequest] = None,
    db: Session = Depends(get_db),
    user: User = Depends(get_current_user),
):
    doc = _get_owned_document(document_id, db, user)
    try:
        lifecycle.ensure_transition(doc.status, lifecycle.APPROVED)
    except lifecycle.InvalidTransition as exc:
        raise HTTPException(status_code=409, detail=str(exc))

    # Nothing is approved unseen. Every check that failed on this document must
    # be acknowledged by the reviewer - "I checked this against the paper" - and
    # each acknowledgement is recorded with who made it, and when.
    meta = (doc.payload or {}).get("meta") or {}
    # A choice is a decision, not a confirmation: it cannot be ticked away.
    undecided = pending_choices(meta)
    if undecided:
        names = "; ".join(c["label"] for c in undecided)
        raise HTTPException(status_code=409, detail={
            "message": f"Choose before approving: {names}.",
            "open_choices": [{"id": c["id"], "label": c["label"]} for c in undecided],
            "open_checks": [],
        })
    # A field this client's software needs cannot be ticked away: it is filled in.
    from app.services import field_config

    missing = field_config.missing_mandatory((doc.payload or {}).get("fields") or {},
                                             field_config.for_document(db, doc))
    if missing:
        names = "; ".join(m["name"] + (f" (line {', '.join(map(str, m['lines']))})" if m["lines"] else "")
                          for m in missing)
        raise HTTPException(status_code=409, detail={
            "message": f"Fill in before approving: {names}.",
            "missing_mandatory": missing, "open_checks": [],
        })
    verification = meta.get("verification")
    acknowledged = set((body.acknowledged if body else []) or [])
    still_open = [c for c in open_checks(verification)
                  if c["id"] not in acknowledged and not c["id"].startswith("choice_")]
    if still_open:
        names = "; ".join(c["label"] for c in still_open)
        raise HTTPException(status_code=409, detail={
            "message": f"{len(still_open)} check(s) must be confirmed against the paper "
                       f"before approving: {names}.",
            "open_checks": still_open,
        })
    newly = [c for c in open_checks(verification) if c["id"] in acknowledged]
    if newly:
        import copy

        payload = copy.deepcopy(doc.payload)
        record = payload["meta"]["verification"].setdefault("acknowledged", [])
        stamp = datetime.now(timezone.utc).isoformat()
        for check in newly:
            record.append({"id": check["id"], "by": user.id, "at": stamp})
            db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id,
                            action="document.check_acknowledged",
                            target=doc.id, detail={"check": check["id"], "label": check["label"]}))
        doc.payload = payload
    if doc.doc_type == "invoice" and doc.payload:
        import copy
        from app.services.ocr.coverage import summarize

        payload = copy.deepcopy(doc.payload)
        if (payload.get("meta") or {}).get("verification"):
            summarize(payload["meta"]["verification"])
        doc.payload = payload
    doc.status = lifecycle.APPROVED

    # Link line items to the shop's inventory (attach matched SKUs) so the pushed
    # data can update their stock directly.
    inv_items = db.query(InventoryItem).filter(InventoryItem.shop_id == user.shop_id).all()
    if inv_items and doc.payload:
        import copy

        payload = copy.deepcopy(doc.payload)  # deep copy so SQLAlchemy detects the change
        linked = enrich_payload_with_matches(payload, inv_items)
        if linked:
            payload.setdefault("meta", {})["inventory_linked"] = linked
        doc.payload = payload

    confirmed = _learn_from_approval(db, user, doc) if doc.doc_type == "invoice" else []
    if doc.doc_type == "invoice" and learns_after_approval(db, user.shop_id):
        confirmed += _learn_corrections_at_approval(db, user, doc)
    if doc.doc_type == "invoice" and doc.software_id:
        confirmed += _learn_custom_fields(db, doc)
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.approved", target=doc.id,
                    detail={"learned": confirmed} if confirmed else None))
    db.commit()
    db.refresh(doc)
    return doc


def _learn_from_approval(db: Session, user: User, doc: Document) -> list:
    """An approval confirms the values the AI filled in from the bill's text
    (meta.gap_filled) and the reviewer left as they were - as good as the
    reviewer typing them. Where this supplier prints each is learned, so its
    next bill is read there without asking the AI. Never fails an approval."""
    import copy

    try:
        payload = doc.payload or {}
        meta = payload.get("meta") or {}
        fields = payload.get("fields") or {}
        verification = meta.get("verification") or {}
        if any(c.get("status") == "fail" for c in
               (verification.get("checks") or []) + (verification.get("review_requirements") or [])):
            # An exception acknowledgement approves this document; it does not
            # prove that its values are safe training examples for future bills.
            return []
        kept = []
        for filled in meta.get("gap_filled") or []:
            section, _, key = str(filled.get("path") or "").partition(".")
            now = ((fields.get(section) or {}).get(key) or {}).get("value")
            if now is not None and str(now).strip() == str(filled.get("value") or "").strip():
                kept.append((section, key))
        if not kept:
            return []
        # As if the reviewer had typed each one into an empty field.
        before = copy.deepcopy(payload)
        for section, key in kept:
            before.setdefault("fields", {}).setdefault(section, {})[key] = {"value": None, "confidence": None}
        with db.begin_nested():
            return learn_from_edit(db, user.shop_id, before, fields, user.id)
    except Exception:  # noqa: BLE001
        log.exception("document %s: could not learn from its approval", doc.id)
        return []


def learns_after_approval(db: Session, shop_id: str) -> bool:
    """Whether this workspace's corrections teach supplier rules only once the
    bill is approved. Its own setting when it has one; otherwise yes for a
    partner's client, whose requirements ask for approved corrections only."""
    from app.models.organization import Organization
    from app.models.shop import Shop

    shop = db.get(Shop, shop_id)
    chosen = ((shop.settings or {}) if shop else {}).get("learn_after_approval")
    if chosen is not None:
        return bool(chosen)
    org = db.get(Organization, shop.org_id) if shop and shop.org_id else None
    return bool(org and org.partner_id)


def _learn_corrections_at_approval(db: Session, user: User, doc: Document) -> list:
    """The reviewer's corrections, from the reading as it arrived to the bill
    as approved, teach this supplier's rules now. Never fails an approval."""
    import copy

    try:
        payload = doc.payload or {}
        meta = payload.get("meta") or {}
        approved = payload.get("fields") or {}
        original = meta.get("original_fields")
        if not isinstance(original, dict):
            return []
        try:
            original = postprocess_fields("invoice", validate_fields("invoice", original))
        except Exception:  # noqa: BLE001 - an old reading the schema now refuses
            pass
        if not changed_paths(original, approved):
            return []
        before = copy.deepcopy(payload)
        before["fields"] = original
        with db.begin_nested():
            columns = supplier_profile.learn_from_edit(db, user.shop_id, before, original, approved, user.id)
            labels = learn_from_edit(db, user.shop_id, before, approved, user.id)
        from app.services.learning_feedback import for_edit

        updated = copy.deepcopy(payload)
        updated.setdefault("meta", {})["learning_feedback"] = for_edit(before, original, approved, labels, columns)
        doc.payload = updated
        return labels + columns
    except Exception:  # noqa: BLE001
        log.exception("document %s: could not learn its corrections at approval", doc.id)
        return []


class PushResult(DocumentOut):
    deliveries: list[DeliveryOut] = []


@router.post("/{document_id}/push", response_model=PushResult)
def push_document(document_id: str, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    """Push approved data to the shop's external software via all enabled connectors.

    Idempotent per (document, connector): already-delivered/queued connectors are
    skipped, previously-failed ones are retried. The document becomes 'pushed' only
    when every automatic connector confirms delivery. A queued agent is not delivered yet;
    the manual Tally XML pilot is handled through its separate export flow.
    """
    doc = _get_owned_document(document_id, db, user)
    if doc.status not in (lifecycle.APPROVED, lifecycle.PUSHED):
        raise HTTPException(status_code=409, detail="Document must be approved before pushing.")

    connectors = (
        db.query(Connector)
        .filter(Connector.shop_id == user.shop_id, Connector.enabled.is_(True))
        .all()
    )
    if not any(not connector_service.is_manual_tally(c) for c in connectors):
        raise HTTPException(
            status_code=400,
            detail="No automatic connector is configured. Tally purchase XML must be downloaded and imported manually.",
        )

    try:
        deliveries = connector_service.push_document(db, doc)
    except connector_service.DeliveredVersionChanged as exc:
        db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.push_blocked",
                        target=doc.id, detail={"reason": "changed_after_delivery",
                                               "connector_id": exc.connector_id}))
        db.commit()
        raise HTTPException(
            status_code=409,
            detail="This document changed after an earlier delivery was sent or queued. "
                   "Check the receiving ERP entry before sending a corrected version; "
                   "automatic amendment is not available yet.",
        ) from exc
    db.add(AuditLog(shop_id=user.shop_id, actor_id=user.id, action="document.push_attempted", target=doc.id))

    if connector_service.all_ok(deliveries):
        if lifecycle.can_transition(doc.status, lifecycle.PUSHED) or doc.status == lifecycle.PUSHED:
            doc.status = lifecycle.PUSHED
    db.commit()
    db.refresh(doc)

    out = PushResult.model_validate(doc)
    connectors_by_id = {c.id: c for c in db.query(Connector).filter(Connector.shop_id == user.shop_id).all()}
    out.deliveries = []
    for delivery in deliveries:
        item = DeliveryOut.model_validate(delivery)
        connector = connectors_by_id.get(delivery.connector_id)
        if connector:
            item.connector_name = connector.name
            item.connector_type = connector.type
        out.deliveries.append(item.plain(item.connector_type))
    return out
