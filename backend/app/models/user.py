from sqlalchemy import Boolean, Column, DateTime, ForeignKey, Integer, String
from sqlalchemy.orm import relationship

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class User(Base, TimestampMixin):
    __tablename__ = "users"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    # Login-default workspace. Each signed session selects its workspace in JWT.
    shop_id = Column(String(32), ForeignKey("shops.id"), nullable=False, index=True)
    # The organisation the user belongs to; "owner" is its admin, "staff" a member.
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=True, index=True)
    email = Column(String(255), unique=True, nullable=False, index=True)
    hashed_password = Column(String(255), nullable=False)
    role = Column(String(32), default="staff", nullable=False)  # "owner" | "staff"
    is_active = Column(Boolean, default=True, nullable=False)
    is_platform_admin = Column(Boolean, default=False, nullable=False)
    # Admin of an ERP partner's client list (models/partner.py), on top of
    # this user's own organisation and workspaces.
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=True, index=True)
    # Within the partner: "admin" changes its setup, "user" only looks.
    # Empty is an admin from before there were roles.
    partner_role = Column(String(16), nullable=True)
    # A login made only for the partner's portal: no bills, no licence seat.
    partner_only = Column(Boolean, default=False, nullable=False)
    name = Column(String(255), nullable=True)
    mobile = Column(String(20), nullable=True, unique=True)
    must_change_password = Column(Boolean, default=False, nullable=False)
    failed_logins = Column(Integer, default=0, nullable=False)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    last_login_at = Column(DateTime(timezone=True), nullable=True)

    shop = relationship("Shop", back_populates="users")
