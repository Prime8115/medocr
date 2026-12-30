from sqlalchemy import Column, ForeignKey, String, JSON
from sqlalchemy.orm import relationship

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class Shop(Base, TimestampMixin):
    __tablename__ = "shops"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    name = Column(String(255), nullable=False)
    settings = Column(JSON, default=dict)
    # The organisation this workspace belongs to (models/organization.py).
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=True, index=True)
    # The client's own ID in its ERP, sent with every delivery so the ERP
    # knows whose purchase it is.
    erp_ref = Column(String(128), nullable=True)
    # The client company this location belongs to (models/hierarchy.py).
    company_id = Column(String(32), ForeignKey("companies.id"), nullable=True, index=True)

    # UAT or LIVE when this workspace holds what the partner API sent for the
    # client: test documents never teach the real ones.
    api_environment = Column(String(10), nullable=True)

    organization = relationship("Organization", back_populates="workspaces")

    users = relationship("User", back_populates="shop", cascade="all, delete-orphan")
