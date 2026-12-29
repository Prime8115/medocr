"""An ERP partner that brings its own clients to MediScan - SohamERP, say.

A partner's admins onboard and suspend their client organisations, give each
workspace the ERP's own client ID, connect it to the partner's receiver in
one step, and see their clients' usage. They never open a client's bills, and
plans and validity stay with MediScan's platform admin.
See docs/PARTNER_TIER.md.
"""
from sqlalchemy import Boolean, Column, ForeignKey, Integer, JSON, String
from sqlalchemy.orm import relationship

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class Partner(Base, TimestampMixin):
    __tablename__ = "partners"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    # The number and short code the partner's programs know it by.
    number = Column(Integer, nullable=True, unique=True)
    code = Column(String(20), nullable=True, unique=True)
    name = Column(String(255), nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    # Who to talk to at the partner (the registration screen).
    contact_person = Column(String(255), nullable=True)
    email = Column(String(255), nullable=True)
    mobile = Column(String(20), nullable=True)
    # The partner's ERP receiver: {"url": ..., "profile": ...}. The URL may
    # carry {erp_ref} and {workspace_id}, filled in per client workspace.
    connection = Column(JSON, default=dict)
    # The webhook signing secret every client connection uses, so the
    # partner verifies all its clients with one key.
    secret_ref = Column(String(255), nullable=True)
    # MediScan's people check what an automatic recheck leaves in doubt. On only
    # when someone is there to do it: a recheck then waits for them.
    review_enabled = Column(Boolean, nullable=False, default=False)
    # The workspace the partner's own portal logins belong to. It holds no
    # bills, and those logins use no licence seat.
    portal_shop_id = Column(String(32), ForeignKey("shops.id", use_alter=True, name="fk_partners_portal_shop"),
                            nullable=True)

    organizations = relationship("Organization", back_populates="partner")
