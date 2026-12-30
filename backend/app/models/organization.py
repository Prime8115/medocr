"""The customer company (organisation) and which workspaces each user may open.

An organisation holds the licence (app/services/licensing.py) and owns one or
more workspaces - the `shops` table, each with its own bills, suppliers and
settings. A user belongs to one organisation; `users.shop_id` is their login
default, while the signed session selects the workspace for each request.
See docs/ORG_USER_MANAGEMENT_PRD.md.
"""
from sqlalchemy import Boolean, Column, Date, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import relationship

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class Organization(Base, TimestampMixin):
    __tablename__ = "organizations"
    __table_args__ = (UniqueConstraint("partner_id", "partner_client_code", name="uq_org_partner_client_code"),)

    id = Column(String(32), primary_key=True, default=gen_uuid)
    name = Column(String(255), nullable=False)
    plan = Column(String(32), nullable=False, default="solo")
    valid_until = Column(Date, nullable=True)        # none = no expiry
    is_active = Column(Boolean, nullable=False, default=True)
    # The ERP partner that brought this client, if any (models/partner.py).
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=True, index=True)
    # The partner's own code for this client (CMP001), once its server has
    # sent one of the client's documents.
    partner_client_code = Column(String(30), nullable=True)

    workspaces = relationship("Shop", back_populates="organization")
    partner = relationship("Partner", back_populates="organizations")


class UserWorkspace(Base):
    """A member's access to a workspace. Org admins open every workspace of
    their organisation without a row here."""
    __tablename__ = "user_workspaces"

    user_id = Column(String(32), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    shop_id = Column(String(32), ForeignKey("shops.id", ondelete="CASCADE"), primary_key=True)
