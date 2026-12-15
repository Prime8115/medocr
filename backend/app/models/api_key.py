"""A key an organisation gives another program (MRBuddy, say) to use the
invoice API for one of its workspaces, without a person's password.

Only a hash of the key is stored; the key itself is shown once, when it is
made. A key acts for the admin who made it, in its one workspace, and stops
working when it is revoked or that admin is deactivated.
"""
from sqlalchemy import Column, DateTime, ForeignKey, String

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid


class ApiKey(Base, TimestampMixin):
    __tablename__ = "api_keys"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=False, index=True)
    shop_id = Column(String(32), ForeignKey("shops.id"), nullable=False, index=True)
    user_id = Column(String(32), ForeignKey("users.id"), nullable=False)
    name = Column(String(120), nullable=False)
    # The first characters, shown in lists so a key can be recognised.
    prefix = Column(String(16), nullable=False)
    key_hash = Column(String(64), nullable=False, unique=True, index=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    revoked_at = Column(DateTime(timezone=True), nullable=True)
    # The software the key's uploads are for, when the organisation uses several.
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=True)
