"""Documents a partner's server sent through the partner API, what was read
from each, and every change of its state (docs/PARTNER_API.md)."""
from sqlalchemy import (
    JSON, BigInteger, Boolean, Column, DateTime, Float, ForeignKey, Index, Integer, String, Text, UniqueConstraint,
)

from app.database import Base
from app.models.base import TimestampMixin, utcnow

# BIGINT in PostgreSQL; SQLite counts up only a column that is plainly INTEGER.
BigId = BigInteger().with_variant(Integer, "sqlite")

# Nothing is NULL, not the JSON word null, so that "has no answer" can be asked for.
Json = JSON(none_as_null=True)

PROCESSING = "PROCESSING"
SUCCESS = "SUCCESS"
RECHECK_REQUIRED = "RECHECK_REQUIRED"
RECHECK_IN_PROGRESS = "RECHECK_IN_PROGRESS"
RECHECKED = "RECHECKED"
CONFIRMED = "CONFIRMED"
FAILED = "FAILED"
SCAN_STATUSES = (PROCESSING, SUCCESS, RECHECK_REQUIRED, RECHECK_IN_PROGRESS, RECHECKED, CONFIRMED, FAILED)


class PartnerScan(Base, TimestampMixin):
    """One uploaded document, known to the partner by its WAUID."""
    __tablename__ = "partner_scans"
    __table_args__ = (
        UniqueConstraint("partner_id", "environment", "wauid", name="uq_partner_scan_wauid"),
        Index("ix_partner_scans_partner_created", "partner_id", "created_at"),
        Index("ix_partner_scans_partner_type_status", "partner_id", "document_type_id", "status"),
        Index("ix_partner_scans_partner_client", "partner_id", "org_id"),
    )

    id = Column(BigId, primary_key=True)
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=False)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False)
    api_client_id = Column(Integer, ForeignKey("partner_api_clients.id"), nullable=False)
    environment = Column(String(10), nullable=False)
    business_type_id = Column(Integer, ForeignKey("partner_business_types.id"), nullable=False)
    document_type_id = Column(Integer, ForeignKey("partner_documents.id"), nullable=False)
    wauid = Column(String(50), nullable=False)
    # The partner's client, and the workspace its scans live in.
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=False)
    shop_id = Column(String(32), ForeignKey("shops.id"), nullable=False)
    # What is read now: a recheck with a new file moves on to a new document.
    document_id = Column(String(40), ForeignKey("documents.id"), nullable=False, index=True)

    status = Column(String(30), nullable=False, index=True)
    status_changed_at = Column(DateTime(timezone=True), nullable=False, default=utcnow)
    attempt_no = Column(Integer, nullable=False, default=1)
    overall_confidence = Column(Float, nullable=True)       # percent
    page_count = Column(Integer, nullable=True)
    error_code = Column(String(40), nullable=True)
    error_message = Column(String(300), nullable=True)
    # The accepted values, once confirmed, in the shape of an attempt's result.
    final_result = Column(Json, nullable=True)
    # {field code: [values, missing, low confidence, invalid, corrected, any of
    # these]}, for the reports.
    field_counts = Column(Json, nullable=True)

    callback_url = Column(String(300), nullable=True)
    request_ip = Column(String(50), nullable=True)
    client_code = Column(String(30), nullable=False)
    branch_code = Column(String(30), nullable=True)
    user_code = Column(String(30), nullable=True)
    user_name = Column(String(100), nullable=True)
    machine = Column(String(100), nullable=True)
    software_name = Column(String(100), nullable=True)
    software_version = Column(String(30), nullable=True)
    financial_year = Column(String(20), nullable=True)
    reference_no = Column(String(100), nullable=True)
    extra = Column(Json, nullable=True)

    result_fetched_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_at = Column(DateTime(timezone=True), nullable=True)
    confirmed_by = Column(String(30), nullable=True)
    erp_voucher_no = Column(String(100), nullable=True)


class ScanFile(Base, TimestampMixin):
    """A file as it was sent: the first upload, or a clearer one with a recheck."""
    __tablename__ = "scan_files"

    id = Column(BigId, primary_key=True)
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=False, index=True)
    attempt_no = Column(Integer, nullable=False)
    storage_ref = Column(String(512), nullable=False)
    file_name = Column(String(200), nullable=False)
    content_type = Column(String(50), nullable=False)
    size_bytes = Column(BigInteger, nullable=False)
    page_count = Column(Integer, nullable=True)
    sha256 = Column(String(64), nullable=False)


class ScanAttempt(Base, TimestampMixin):
    """One processing of a scan and what it gave."""
    __tablename__ = "scan_attempts"
    __table_args__ = (UniqueConstraint("scan_id", "attempt_no", name="uq_scan_attempt"),)

    id = Column(BigId, primary_key=True)
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=False, index=True)
    attempt_no = Column(Integer, nullable=False)
    trigger = Column(String(20), nullable=False)       # UPLOAD | RECHECK_DOCUMENT | RECHECK_FIELD
    processed_by = Column(String(20), nullable=False, default="AUTO")   # AUTO | MANUAL_REVIEW
    status = Column(String(30), nullable=False, default=PROCESSING)
    overall_confidence = Column(Float, nullable=True)
    # {"header": [...], "details": [...], "validations": [...]}, as the API gives it.
    result = Column(Json, nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class ScanRecheck(Base, TimestampMixin):
    """A request to check again: the whole document or some fields."""
    __tablename__ = "scan_rechecks"

    id = Column(BigId, primary_key=True)
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=False, index=True)
    level = Column(String(10), nullable=False)         # DOCUMENT | FIELD
    # [{"code", "row", "userValue"}] for FIELD
    fields = Column(Json, nullable=True)
    reason = Column(String(300), nullable=True)
    requested_by_code = Column(String(30), nullable=True)
    requested_by_name = Column(String(100), nullable=True)
    # IN_PROGRESS while it runs; OPEN while it waits for a person; then COMPLETED.
    status = Column(String(20), nullable=False, default="IN_PROGRESS", index=True)
    # Reading the document again comes first, when the recheck needs it.
    reading = Column(Boolean, nullable=False, default=False)
    # When it is next due. Whoever runs it moves this on first, so that it is
    # taken up again if their process dies.
    run_after = Column(DateTime(timezone=True), nullable=True)
    tries = Column(Integer, nullable=False, default=0)
    attempt_no = Column(Integer, nullable=False)
    completed_at = Column(DateTime(timezone=True), nullable=True)
    reviewed_by = Column(String(32), nullable=True)


class ScanChange(Base):
    """Every change of a scan's status, numbered in the order they happened.
    A partner reads on from the last number it saw."""
    __tablename__ = "scan_changes"
    __table_args__ = (Index("ix_scan_changes_feed", "software_id", "environment", "id"),)

    id = Column(BigId, primary_key=True)
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=False)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False)
    environment = Column(String(10), nullable=False)
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=False, index=True)
    wauid = Column(String(50), nullable=False)
    attempt_no = Column(Integer, nullable=False)
    old_status = Column(String(30), nullable=True)
    new_status = Column(String(30), nullable=False)
    reason = Column(String(30), nullable=False)
    changed_at = Column(DateTime(timezone=True), nullable=False, default=utcnow, index=True)


class ScanWebhook(Base, TimestampMixin):
    """A callback to the partner's server, tried again until it is taken."""
    __tablename__ = "scan_webhooks"
    __table_args__ = (Index("ix_scan_webhooks_due", "status", "next_try_at"),)

    id = Column(BigId, primary_key=True)
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=False, index=True)
    event = Column(String(30), nullable=False)
    target_url = Column(String(300), nullable=False)
    body = Column(Text, nullable=False)
    status = Column(String(20), nullable=False, default="PENDING")   # PENDING | DELIVERED | FAILED
    attempts = Column(Integer, nullable=False, default=0)
    last_http_status = Column(Integer, nullable=True)
    last_error = Column(String(300), nullable=True)
    next_try_at = Column(DateTime(timezone=True), nullable=True)
    delivered_at = Column(DateTime(timezone=True), nullable=True)
