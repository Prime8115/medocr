"""How well a partner's own field is read on each of its documents: samples
with the right value, and the accuracy measured on them (docs/PARTNER_API.md)."""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint

from app.database import Base
from app.models.base import TimestampMixin
from app.models.partner_scan import BigId, Json

PENDING, IN_TRAINING, ACTIVE, NEEDS_SAMPLES = "PENDING", "TRAINING", "ACTIVE", "NEEDS_SAMPLES"


class FieldTraining(Base, TimestampMixin):
    """One field on one document type."""
    __tablename__ = "field_trainings"
    __table_args__ = (UniqueConstraint("document_id", "field_code", name="uq_field_training"),)

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("partner_documents.id"), nullable=False, index=True)
    field_code = Column(String(64), nullable=False)
    status = Column(String(20), nullable=False, default=PENDING)
    sample_count = Column(Integer, nullable=False, default=0)
    accuracy = Column(Float, nullable=True)            # percent, on the samples
    message = Column(String(300), nullable=True)
    # Labels and column headings the samples showed the field printed under.
    labels = Column(Json, nullable=True)
    # An admin chose to return the field before it reached its target.
    forced = Column(Boolean, nullable=False, default=False)
    started_at = Column(DateTime(timezone=True), nullable=True)
    completed_at = Column(DateTime(timezone=True), nullable=True)


class FieldTrainingSample(Base, TimestampMixin):
    """A document with the right value of the field: uploaded by an admin, or a
    scan whose value someone confirmed."""
    __tablename__ = "field_training_samples"

    id = Column(Integer, primary_key=True)
    training_id = Column(Integer, ForeignKey("field_trainings.id"), nullable=False, index=True)
    source = Column(String(20), nullable=False)        # ADMIN_UPLOAD | CONFIRMED_SCAN
    scan_id = Column(BigId, ForeignKey("partner_scans.id"), nullable=True)
    storage_ref = Column(String(512), nullable=True)
    file_name = Column(String(200), nullable=True)
    content_type = Column(String(50), nullable=True)
    # The value, or for an item field one for each row, top to bottom.
    expected = Column(Json, nullable=False)
    # The page text, columns and AI answer, so that it can be judged again with
    # what later samples teach; None until it has been read.
    reading = Column(Json, nullable=True)
    found = Column(Json, nullable=True)
    correct = Column(Boolean, nullable=True)
    # What this sample taught: the label or heading the value stands under.
    label = Column(String(120), nullable=True)
    error = Column(String(300), nullable=True)
    run_after = Column(DateTime(timezone=True), nullable=True)
    tries = Column(Integer, nullable=False, default=0)
    created_by = Column(String(32), nullable=True)
