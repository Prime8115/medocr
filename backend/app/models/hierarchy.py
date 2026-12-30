"""The structure above and below a workspace (docs/HIERARCHY.md):

    Partner ─┬─ Software products (PDISPLUS, Drugplus, MRBuddy...)
             └─ Clients (organisations) ─┬─ Software they use (many)
                                         └─ Companies ── Locations (workspaces) ── Customers

A client that registered directly has no partner and the same tree below it.
A location is a workspace (models/shop.py): where bills are scanned.
"""
from sqlalchemy import Boolean, Column, ForeignKey, Integer, String, Text, UniqueConstraint

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class SoftwareProduct(Base, TimestampMixin):
    """A partner's software that its clients use - and, later, the default
    field settings for every client using it."""
    __tablename__ = "software_products"
    __table_args__ = (UniqueConstraint("partner_id", "code", name="uq_software_partner_code"),)

    id = Column(String(32), primary_key=True, default=gen_uuid)
    number = Column(Integer, nullable=True, unique=True)
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=False, index=True)
    # What this software scans (models/partner_portal.py).
    business_type_id = Column(Integer, ForeignKey("partner_business_types.id"), nullable=True, index=True)
    code = Column(String(64), nullable=False)
    name = Column(String(255), nullable=False)
    description = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)


class ClientSoftware(Base, TimestampMixin):
    """A client organisation uses this software."""
    __tablename__ = "client_software"
    __table_args__ = (UniqueConstraint("org_id", "software_id", name="uq_client_software"),)

    id = Column(String(32), primary_key=True, default=gen_uuid)
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=False, index=True)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False, index=True)


class Company(Base, TimestampMixin):
    """A legal entity of a client - its own name and GSTIN - with locations."""
    __tablename__ = "companies"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    gstin = Column(String(15), nullable=True)
    pan = Column(String(10), nullable=True)
    address = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)


class Customer(Base, TimestampMixin):
    """A customer of one location."""
    __tablename__ = "customers"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    shop_id = Column(String(32), ForeignKey("shops.id"), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    code = Column(String(64), nullable=True)
    gstin = Column(String(15), nullable=True)
    mobile = Column(String(20), nullable=True)
    email = Column(String(255), nullable=True)
    address = Column(Text, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
