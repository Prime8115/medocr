"""Training a partner's own fields (models/field_training.py).

Nothing is guessed about how well a field is read: it is measured. Each sample
is a document with the right value. MediScan reads it, compares, and learns the
label the value stands under. A sample is judged only with what the *other*
samples taught, so a field cannot score well by having seen the answers. With
enough samples at the target the field becomes active and is returned.
"""
from __future__ import annotations

import logging
from collections import Counter
from datetime import timedelta
from typing import Dict, List, Optional

from sqlalchemy import update
from sqlalchemy.orm import Session

from app.models.document import Document
from app.models.field_training import (
    ACTIVE, IN_TRAINING, NEEDS_SAMPLES, PENDING, FieldTraining, FieldTrainingSample,
)
from app.models.partner import Partner
from app.models.partner_portal import PartnerBusinessType, PartnerDocument
from app.models.partner_scan import PartnerScan
from app.models.user import User
from app.services import custom_ai, custom_fields, scan_result
from app.services.logins import now
from app.services.storage import storage

log = logging.getLogger(__name__)

TARGET = 90.0
FALLS_BACK = 75.0          # an active field this inaccurate goes back to training
ENOUGH = 10                # samples to judge a field by
JUDGED = 20                # the newest samples count
UNMEASURED = custom_fields.FOUND_CONFIDENCE * 100
UPLOADED, CONFIRMED = "ADMIN_UPLOAD", "CONFIRMED_SCAN"
_LEASE, _LATER, _TRIES = timedelta(minutes=10), timedelta(minutes=2), 5
_TEXT_KEPT = 20_000


def of_document(db: Session, document_id: int) -> Dict[str, FieldTraining]:
    return {t.field_code: t for t in db.query(FieldTraining).filter(FieldTraining.document_id == document_id)}


def ensure(db: Session, document_id: int, codes: List[str]) -> None:
    """A training for each of the partner's own fields a document now returns."""
    have = of_document(db, document_id)
    for code in codes:
        if code not in have:
            db.add(FieldTraining(document_id=document_id, field_code=code, status=PENDING, sample_count=0,
                                 forced=False, message="Waiting for samples"))
    db.flush()


def measured(db: Session, document_id: int, config: Dict[str, dict]) -> Dict[str, Optional[float]]:
    """For each of the partner's own fields: its accuracy in percent when it is
    returned, None while it is not."""
    rows = of_document(db, document_id)
    out = {}
    for code, s in config.items():
        if s["enabled"] and not s["is_builtin"]:
            t = rows.get(code)
            ready = t is not None and (t.status == ACTIVE or t.forced)
            out[code] = (t.accuracy if t.status == ACTIVE and t.accuracy else UNMEASURED) if ready else None
    return out


def status_of(t: Optional[FieldTraining]) -> str:
    return PENDING if t is None else ACTIVE if t.forced else t.status


# --- judging ----------------------------------------------------------------------------------------------

def _setting(db: Session, t: FieldTraining) -> dict:
    from app.services import partner_setup

    return partner_setup.config_of(db, t.document_id, taught=False)[t.field_code]


def _find(setting: dict, code: str, reading: dict, labels: List[str]):
    """What the reading gives under these labels, else what the AI said."""
    names = [*(setting.get("aliases") or []), *labels, setting["name"], code.replace("_", " ")]
    said = reading.get("ai")
    if setting["field_type"] == "header":
        return custom_fields.find_header(reading.get("page_text") or "", names, setting["data_type"]) or said
    rows = [custom_fields.find_column(columns, names) for columns in reading.get("columns") or []]
    said = said if isinstance(said, list) and len(said) == len(rows) else [None] * len(rows)
    return [a or b for a, b in zip(rows, said)]


def _right(setting: dict, code: str, found, expected) -> bool:
    kind = setting["data_type"]
    if setting["field_type"] == "header":
        return scan_result.same_value(code, kind, found, expected)
    return (isinstance(found, list) and len(found) == len(expected)
            and all(scan_result.same_value(code, kind, a, b) for a, b in zip(found, expected)))


def _teaches(setting: dict, reading: dict, expected) -> Optional[str]:
    """The label or column heading the right value stands under."""
    if setting["field_type"] == "header":
        text = str(expected or "").strip()
        label = custom_fields._label_before(reading.get("page_text") or "", text) if text else None
        return label and label[:120]
    under: Counter = Counter()
    for columns, value in zip(reading.get("columns") or [], expected):
        for heading in {str(e["label"]) for e in columns if value and str(e.get("value") or "").strip() == str(value)}:
            under[heading] += 1
    wanted = sum(1 for v in expected if v)
    best = under.most_common(2)
    if not best or best[0][1] < max(1, wanted * 0.8) or (len(best) > 1 and best[1][1] == best[0][1]):
        return None
    return best[0][0][:120]


def _hold(db: Session, training_id: int) -> FieldTraining:
    """The training, for this transaction alone. Taken before its samples are
    touched: two samples read at the same moment would each be measured without
    the other, and the count stay one short for good."""
    return db.query(FieldTraining).filter(FieldTraining.id == training_id).with_for_update().populate_existing().one()


def judge(db: Session, t: FieldTraining) -> None:
    """Measure the field again on its newest samples and set its status."""
    samples = (db.query(FieldTrainingSample).filter(FieldTrainingSample.training_id == t.id,
                                                    FieldTrainingSample.reading.isnot(None))
               .order_by(FieldTrainingSample.id.desc()).limit(JUDGED).all())
    setting = _setting(db, t)
    for s in samples:
        others = list(dict.fromkeys(o.label for o in samples if o.id != s.id and o.label))
        s.found = _find(setting, t.field_code, s.reading, others)
        s.correct = _right(setting, t.field_code, s.found, s.expected)
    t.labels = list(dict.fromkeys(s.label for s in samples if s.label))[:12] or None
    count, right, before = len(samples), sum(1 for s in samples if s.correct), t.status
    t.sample_count = count
    t.accuracy = round(100 * right / count, 1) if count else None
    if not count:
        t.status, t.message = PENDING, "Waiting for samples"
    elif count >= ENOUGH and t.accuracy >= TARGET or before == ACTIVE and t.accuracy >= FALLS_BACK:
        t.status, t.message = ACTIVE, None
    elif count >= JUDGED:
        t.status = NEEDS_SAMPLES
        t.message = (f"{t.accuracy:g}% on the last {count} samples; the target is {TARGET:g}%. "
                     "Improve the hint, or add clearer samples.")
    else:
        t.status = IN_TRAINING
        t.message = (f"Needs about {ENOUGH - count} more sample(s)" if count < ENOUGH else
                     f"{t.accuracy:g}% so far; the target is {TARGET:g}%")
    if count and t.started_at is None:
        t.started_at = now()
    if t.status != before:
        t.completed_at = now() if t.status in (ACTIVE, NEEDS_SAMPLES) else None
        if t.status in (ACTIVE, NEEDS_SAMPLES) or before == ACTIVE:
            _tell(db, t)
    db.flush()


def _reading(payload: dict, code: str) -> dict:
    meta = payload.get("meta") or {}
    lines = (payload.get("fields") or {}).get("line_items") or []
    return {"page_text": str(meta.get("page_text") or meta.get("raw_text") or "")[:_TEXT_KEPT],
            "columns": [[{"label": e.get("label"), "value": e.get("value")} for e in (item or {}).get("extras") or []
                         if isinstance(e, dict) and e.get("label")] for item in lines],
            "ai": (meta.get("custom_ai") or {}).get(code)}


# --- samples --------------------------------------------------------------------------------------------------

def add_upload(db: Session, t: FieldTraining, prepared, filename: str, expected: List[str],
               user_id: str) -> FieldTrainingSample:
    setting = _setting(db, t)
    sample = FieldTrainingSample(
        training_id=t.id, source=UPLOADED, storage_ref=storage.save(prepared.data, prepared.filename,
                                                                   prepared.content_type),
        file_name=filename[:200], content_type=prepared.content_type, run_after=now(), tries=0, created_by=user_id,
        expected=expected[0] if setting["field_type"] == "header" else expected)
    db.add(sample)
    if t.status == PENDING:
        t.status, t.started_at, t.message = IN_TRAINING, now(), "Reading the samples"
    db.flush()
    return sample


def due(db: Session, limit: int = 5) -> List[int]:
    return [i for (i,) in db.query(FieldTrainingSample.id).filter(
        FieldTrainingSample.reading.is_(None), FieldTrainingSample.run_after <= now())
        .order_by(FieldTrainingSample.id).limit(limit)]


def run(sample_id: int) -> None:
    """Read one uploaded sample and measure its field again."""
    from app.api import documents as documents_api

    if not documents_api._ocr_semaphore.acquire(timeout=120):
        return
    db = documents_api.SessionLocal()
    try:
        held = db.execute(update(FieldTrainingSample).where(
            FieldTrainingSample.id == sample_id, FieldTrainingSample.reading.is_(None),
            FieldTrainingSample.run_after <= now()).values(
            run_after=now() + _LEASE, tries=FieldTrainingSample.tries + 1)
            .execution_options(synchronize_session=False))
        db.commit()
        if not held.rowcount:
            return
        sample = db.get(FieldTrainingSample, sample_id)
        t = db.get(FieldTraining, sample.training_id)
        code, setting, ref, kind = t.field_code, _setting(db, t), sample.storage_ref, sample.content_type
        db.commit()   # nothing is held while it is read
        try:
            data = storage.load(ref)
            payload = documents_api.process_document(f"sample_{sample_id}", data, kind, "invoice")
            payload = custom_ai.fill(payload, {code: setting}, {}, data, kind)
        except Exception as exc:  # noqa: BLE001
            log.warning("training sample %s could not be read: %s", sample_id, str(exc)[:200])
            sample = db.get(FieldTrainingSample, sample_id)
            tired = sample.tries >= _TRIES
            sample.run_after = None if tired else now() + _LATER * sample.tries
            sample.error = "This sample could not be read." if tired else "Waiting to be read"
            db.commit()
            return
        sample = db.get(FieldTrainingSample, sample_id)
        _judge_with(db, sample, _reading(payload, code), setting)
        db.commit()
    finally:
        db.close()
        documents_api._ocr_semaphore.release()


def _judge_with(db: Session, sample: FieldTrainingSample, reading: dict, setting: dict) -> None:
    t = _hold(db, sample.training_id)
    sample.reading, sample.run_after, sample.error = reading, None, None
    sample.label = _teaches(setting, reading, sample.expected)
    db.flush()
    judge(db, t)


def from_scan(db: Session, scan: PartnerScan, doc: Document, code: str, expected, user_id: Optional[str]) -> None:
    """A scan whose right value is known. Judged by what was read from it."""
    t = of_document(db, scan.document_type_id).get(code)
    if t is None:
        return
    t = _hold(db, t.id)
    db.query(FieldTrainingSample).filter(FieldTrainingSample.training_id == t.id,
                                         FieldTrainingSample.scan_id == scan.id).delete()
    sample = FieldTrainingSample(training_id=t.id, source=CONFIRMED, scan_id=scan.id, expected=expected, tries=0,
                                 created_by=user_id)
    db.add(sample)
    db.flush()
    _judge_with(db, sample, _reading(doc.payload or {}, code), _setting(db, t))


def from_confirmation(db: Session, scan: PartnerScan, doc: Document, config: Dict[str, dict], given: set) -> None:
    """A confirmed LIVE scan is a sample for each of the partner's own fields it
    settles: one the user gave, or one that was shown and accepted. Never stops
    a confirmation."""
    if scan.environment != "LIVE":
        return
    try:
        with db.begin_nested():
            shown = {c for c, sure in measured(db, scan.document_type_id, config).items() if sure is not None}
            fields = (doc.payload or {}).get("fields") or {}
            for code, s in config.items():
                if s["is_builtin"] or not s["enabled"] or code not in shown | given:
                    continue
                if s["field_type"] == "header":
                    leaf = ((fields.get("custom") or {}).get("header") or {}).get(code) or {}
                    expected = str(leaf.get("value") or "").strip()
                    settled = bool(expected)
                else:
                    expected = [str(((i.get("custom") or {}).get(code) or {}).get("value") or "").strip()
                                for i in fields.get("line_items") or []]
                    settled = any(expected)
                if settled:
                    from_scan(db, scan, doc, code, expected, None)
    except Exception:  # noqa: BLE001
        log.exception("scan %s: could not be used as a training sample", scan.id)


def remove(db: Session, sample: FieldTrainingSample) -> None:
    t = _hold(db, sample.training_id)
    db.delete(sample)
    db.flush()
    judge(db, t)


# --- telling the partner ----------------------------------------------------------------------------------------

def people(db: Session, partner: Partner) -> List[str]:
    """Who hears about the partner's setup: its contact and its admins."""
    admins = db.query(User).filter(User.partner_id == partner.id, User.is_active.is_(True)).all()
    everyone = [partner.email, *(u.email for u in admins if u.partner_role != "user")]
    return list(dict.fromkeys(e for e in everyone if e))


def _tell(db: Session, t: FieldTraining) -> None:
    from app.services import mailer, partner_scans

    document = db.get(PartnerDocument, t.document_id)
    b = db.get(PartnerBusinessType, document.business_type_id)
    where, name = f"{b.name} › {document.name}", _setting(db, t)["name"]
    if t.status == ACTIVE:
        subject = f"{name} is ready on {where}"
        text = (f"MediScan now reads {name} on {where} with {t.accuracy:g}% accuracy over {t.sample_count} samples, "
                "and returns it to your software.")
    else:
        subject = f"{name} needs more samples on {where}"
        text = f"{name} on {where}: {t.message or 'it is no longer read well enough, and is back in training'}."
    to = people(db, db.get(Partner, b.partner_id))
    partner_scans.launch(mailer.send, to, f"MediScan: {subject}", text)


# --- what the portal shows -----------------------------------------------------------------------------------------

def view(db: Session, t: FieldTraining) -> dict:
    waiting = db.query(FieldTrainingSample.id).filter(FieldTrainingSample.training_id == t.id,
                                                      FieldTrainingSample.reading.is_(None)).count()
    return {"id": t.id, "document_id": t.document_id, "field_code": t.field_code, "status": t.status,
            "returned": status_of(t) == ACTIVE, "forced": bool(t.forced), "accuracy": t.accuracy,
            "target": TARGET, "samples": t.sample_count, "waiting": waiting, "enough": ENOUGH,
            "message": t.message, "labels": list(t.labels or [])}


def sample_view(s: FieldTrainingSample) -> dict:
    return {"id": s.id, "source": s.source, "file_name": s.file_name, "scan_id": s.scan_id, "expected": s.expected,
            "found": s.found, "correct": s.correct, "label": s.label, "error": s.error,
            "waiting": s.reading is None and s.run_after is not None,
            "added_at": s.created_at.isoformat() if s.created_at else None}
