"""What a partner sets up in its portal before its software scans anything
(docs/PARTNER_API.md):

    Partner ── Business types (MFR, DIST, FF) ─┬─ Software products
                                               └─ Documents (SALES_INV, GRN...) ── the fields each returns

These tables have numeric ids: partner programs know a business type, a
document or a field by its number as well as by its code.
"""
from sqlalchemy import Boolean, Column, DateTime, Float, ForeignKey, Integer, String, UniqueConstraint

from app.database import Base
from app.models.base import TimestampMixin

DEFAULT_THRESHOLD = 85.0
DEFAULT_MAX_RECHECKS = 3


class PartnerBusinessType(Base, TimestampMixin):
    __tablename__ = "partner_business_types"
    __table_args__ = (UniqueConstraint("partner_id", "code", name="uq_business_type_partner_code"),)

    id = Column(Integer, primary_key=True)
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=False, index=True)
    code = Column(String(10), nullable=False)
    name = Column(String(100), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)


class PartnerDocument(Base, TimestampMixin):
    """A kind of document one business type scans, with its own field mapping."""
    __tablename__ = "partner_documents"
    __table_args__ = (UniqueConstraint("business_type_id", "code", name="uq_partner_document_code"),)

    id = Column(Integer, primary_key=True)
    business_type_id = Column(Integer, ForeignKey("partner_business_types.id"), nullable=False, index=True)
    code = Column(String(30), nullable=False)
    name = Column(String(100), nullable=False)
    # Percent: a field read with less confidence asks for a recheck.
    confidence_threshold = Column(Float, nullable=False, default=DEFAULT_THRESHOLD)
    max_rechecks = Column(Integer, nullable=False, default=DEFAULT_MAX_RECHECKS)
    # A sales invoice is issued BY the client, a purchase invoice TO it. The
    # reader uses the client's own GSTIN to find the buyer, so it must know.
    issued_by_client = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)


class DocumentFieldMapping(Base, TimestampMixin):
    """A field this document returns: whether it must be there, and its place
    among the header fields or among the detail fields."""
    __tablename__ = "document_field_mappings"
    __table_args__ = (UniqueConstraint("document_id", "field_code", name="uq_document_field"),)

    id = Column(Integer, primary_key=True)
    document_id = Column(Integer, ForeignKey("partner_documents.id"), nullable=False, index=True)
    field_code = Column(String(64), nullable=False)
    mandatory = Column(Boolean, nullable=False, default=False)
    sequence = Column(Integer, nullable=False, default=1)


class PasswordReset(Base, TimestampMixin):
    """A one-time code emailed to a user who forgot their password."""
    __tablename__ = "password_resets"

    id = Column(Integer, primary_key=True)
    user_id = Column(String(32), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    code_hash = Column(String(64), nullable=False)
    expires_at = Column(DateTime(timezone=True), nullable=False)
    used_at = Column(DateTime(timezone=True), nullable=True)
    attempts = Column(Integer, nullable=False, default=0)
