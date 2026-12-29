from sqlalchemy import Column, String, Float, Integer, JSON, ForeignKey, Index, Text

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


def gen_doc_id() -> str:
    return "doc_" + gen_uuid()[:12]


# Lifecycle: queued -> processing -> needs_review -> approved -> pushed
#            (any stage) -> failed
class Document(Base, TimestampMixin):
    __tablename__ = "documents"

    id = Column(String(40), primary_key=True, default=gen_doc_id)
    shop_id = Column(String(32), ForeignKey("shops.id"), nullable=False, index=True)
    doc_type = Column(String(32), default="prescription", nullable=False)  # prescription | invoice
    # The type the user picked at upload; NULL means "Auto". doc_type above holds
    # a placeholder until the scan is read, so it must never stand in for this:
    # a retry that did so forced Auto-uploaded invoices through the prescription
    # reader.
    requested_doc_type = Column(String(32), nullable=True)
    status = Column(String(32), default="queued", nullable=False, index=True)
    # SHA-256 of the file as uploaded: the same file sent twice opens the
    # earlier scan.
    content_hash = Column(String(64), nullable=True)
    image_ref = Column(String(512), nullable=True)
    # Optional encrypted bytes of the upload exactly as received. image_ref
    # continues to name the prepared file read by OCR and old clients.
    original_ref = Column(String(512), nullable=True)
    source_manifest = Column(JSON, nullable=True)
    overall_confidence = Column(Float, nullable=True)
    payload = Column(JSON, nullable=True)  # extracted structured data
    progress = Column(String(16), nullable=True)  # e.g. "12/60" while processing
    error = Column(Text, nullable=True)
    created_by = Column(String(32), ForeignKey("users.id"), nullable=True)
    # The software this bill is for: its field settings apply (models/field_config.py).
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=True)
    # The partner's document type: its field mapping decides instead
    # (models/partner_portal.py).
    partner_document_id = Column(Integer, ForeignKey("partner_documents.id"), nullable=True)
    # A PDF holding several invoices or credit notes becomes one document
    # each: they share upload_id, and part_no counts them (1..part_count) in
    # page order, so each part can show where the others are.
    upload_id = Column(String(40), nullable=True, index=True)
    part_no = Column(Integer, nullable=True)
    part_count = Column(Integer, nullable=True)
    # The file's pages this part was cut from, as "2-7".
    part_pages = Column(String(32), nullable=True)

    __table_args__ = (Index("ix_documents_shop_content_hash", "shop_id", "content_hash"),)
