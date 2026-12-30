"""Which fields a bill's reading gives, per software and per client
(docs/FIELD_SETTINGS.md).

The Field Master lists every field: the ones MediScan reads (built in) and
custom ones an admin adds with their aliases. Each software product sets, for
each field, whether it is enabled and mandatory; a client may override any
field for one software. The effective setting is the client's override, else
the software's, else the Field Master's default.
"""
from sqlalchemy import JSON, Boolean, Column, ForeignKey, Integer, String, Text, UniqueConstraint

from app.database import Base
from app.models.base import TimestampMixin, gen_uuid

HEADER = "header"
DETAIL = "detail"
MANDATORY = "mandatory"
OPTIONAL = "optional"
DATA_TYPES = ("string", "number", "decimal", "date", "boolean")


class FieldDefinition(Base, TimestampMixin):
    __tablename__ = "field_definitions"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    # None: everyone's (MediScan's); otherwise a partner's own field.
    partner_id = Column(String(32), ForeignKey("partners.id"), nullable=True, index=True)
    # Its number and name in the partner API: 9, "ExpDate" (services/partner_fields.py).
    number = Column(Integer, nullable=True, unique=True)
    api_name = Column(String(64), nullable=True)
    code = Column(String(64), nullable=False, index=True)
    name = Column(String(255), nullable=False)
    field_type = Column(String(16), nullable=False)          # header | detail
    data_type = Column(String(16), nullable=False, default="string")
    description = Column(Text, nullable=True)
    aliases = Column(JSON, default=list)                      # how bills print it: "PO No.", "Order Ref."
    sample_values = Column(JSON, default=list)
    # A regular expression the whole value must match, for a custom field.
    validation_rule = Column(String(200), nullable=True)
    default_requirement = Column(String(16), nullable=False, default=OPTIONAL)
    # Built-in fields are on unless a software turns them off; a new custom
    # field is off until a software turns it on.
    enabled_by_default = Column(Boolean, nullable=False, default=False)
    is_builtin = Column(Boolean, nullable=False, default=False)
    is_active = Column(Boolean, nullable=False, default=True)


class SoftwareFieldSetting(Base, TimestampMixin):
    __tablename__ = "software_field_settings"
    __table_args__ = (UniqueConstraint("software_id", "field_code", name="uq_software_field"),)

    id = Column(String(32), primary_key=True, default=gen_uuid)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False, index=True)
    field_code = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=False, default=True)
    requirement = Column(String(16), nullable=False, default=OPTIONAL)


class ClientFieldOverride(Base, TimestampMixin):
    """A client's own setting for one field of one software. A None part
    follows the software's default."""
    __tablename__ = "client_field_overrides"
    __table_args__ = (UniqueConstraint("org_id", "software_id", "field_code", name="uq_client_field"),)

    id = Column(String(32), primary_key=True, default=gen_uuid)
    org_id = Column(String(32), ForeignKey("organizations.id"), nullable=False, index=True)
    software_id = Column(String(32), ForeignKey("software_products.id"), nullable=False, index=True)
    field_code = Column(String(64), nullable=False)
    enabled = Column(Boolean, nullable=True)
    requirement = Column(String(16), nullable=True)


class FieldSettingChange(Base, TimestampMixin):
    """The history of field settings: who changed what, from what, to what."""
    __tablename__ = "field_setting_changes"

    id = Column(String(32), primary_key=True, default=gen_uuid)
    scope = Column(String(16), nullable=False)        # master | software | client
    field_code = Column(String(64), nullable=False, index=True)
    software_id = Column(String(32), nullable=True, index=True)
    org_id = Column(String(32), nullable=True, index=True)
    before = Column(JSON, nullable=True)
    after = Column(JSON, nullable=True)
    actor_id = Column(String(32), nullable=True)
