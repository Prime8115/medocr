"""The keys a partner's server calls the partner API with, and the record of
their use (docs/PARTNER_API.md)."""
from sqlalchemy import Boolean, Column, Date, DateTime, ForeignKey, Integer, String, Text

from app.database import Base
from app.models.base import TimestampMixin

UAT, LIVE = "UAT", "LIVE"
WEBHOOK, POLLING, BOTH = "WEBHOOK", "POLLING", "BOTH"


class PartnerApiClient(Base, TimestampMixin):
    """One key: for one software product, on UAT or LIVE."""
    __tablename__ = "partner_api_clients"

    id = Column(Integer, primary_key=True)
    client_id = Column(String(60), nullable=False, unique=True)
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=False, index=True)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False, index=True)
    environment = Column(String(10), nullable=False)
    # bcrypt. The secret itself is shown once. After a new one is made the old
    # one works a week longer, so the partner's server can change over.
    secret_hash = Column(String(200), nullable=False)
    previous_secret_hash = Column(String(200), nullable=True)
    previous_secret_until = Column(DateTime(timezone=True), nullable=True)
    # Carried in every token: raising it ends all tokens given so far.
    token_version = Column(Integer, nullable=False, default=1)
    delivery_mode = Column(String(10), nullable=False, default=BOTH)
    webhook_url = Column(String(300), nullable=True)
    webhook_secret_enc = Column(Text, nullable=True)
    expires_on = Column(Date, nullable=True)
    is_active = Column(Boolean, nullable=False, default=True)
    failed_count = Column(Integer, nullable=False, default=0)
    locked_until = Column(DateTime(timezone=True), nullable=True)
    last_used_at = Column(DateTime(timezone=True), nullable=True)
    last_used_ip = Column(String(50), nullable=True)
    # The expiry date the partner was last warned about.
    warned_expiry = Column(Date, nullable=True)
    created_by = Column(String(32), nullable=True)


class PartnerApiClientIp(Base, TimestampMixin):
    """An address or range a key may be used from. None listed: from anywhere
    (UAT only)."""
    __tablename__ = "partner_api_client_ips"

    id = Column(Integer, primary_key=True)
    api_client_id = Column(Integer, ForeignKey("partner_api_clients.id"), nullable=False, index=True)
    address = Column(String(50), nullable=False)
    description = Column(String(100), nullable=True)


class ApiAuthLog(Base, TimestampMixin):
    """Tokens given and refused, and changes to keys."""
    __tablename__ = "api_auth_log"

    id = Column(Integer, primary_key=True)
    api_client_id = Column(Integer, ForeignKey("partner_api_clients.id"), nullable=True, index=True)
    client_id_attempted = Column(String(60), nullable=True)
    event = Column(String(30), nullable=False)
    request_ip = Column(String(50), nullable=True)
    reason = Column(String(200), nullable=True)
