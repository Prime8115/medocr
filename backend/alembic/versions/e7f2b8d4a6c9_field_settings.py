"""Field Master, software field settings, client overrides and their history;
the software a bill and an API key are for.

Revision ID: e7f2b8d4a6c9
Revises: d5c1a7e3f9b4
"""
from alembic import op
import sqlalchemy as sa


revision = "e7f2b8d4a6c9"
down_revision = "d5c1a7e3f9b4"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "field_definitions",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=True),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("field_type", sa.String(length=16), nullable=False),
        sa.Column("data_type", sa.String(length=16), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("aliases", sa.JSON(), nullable=True),
        sa.Column("sample_values", sa.JSON(), nullable=True),
        sa.Column("default_requirement", sa.String(length=16), nullable=False),
        sa.Column("enabled_by_default", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_builtin", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
    )
    op.create_index("ix_field_definitions_partner_id", "field_definitions", ["partner_id"])
    op.create_index("ix_field_definitions_code", "field_definitions", ["code"])

    op.create_table(
        "software_field_settings",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        sa.Column("field_code", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("requirement", sa.String(length=16), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("software_id", "field_code", name="uq_software_field"),
    )
    op.create_index("ix_software_field_settings_software_id", "software_field_settings", ["software_id"])

    op.create_table(
        "client_field_overrides",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        sa.Column("field_code", sa.String(length=64), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=True),
        sa.Column("requirement", sa.String(length=16), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("org_id", "software_id", "field_code", name="uq_client_field"),
    )
    op.create_index("ix_client_field_overrides_org_id", "client_field_overrides", ["org_id"])
    op.create_index("ix_client_field_overrides_software_id", "client_field_overrides", ["software_id"])

    op.create_table(
        "field_setting_changes",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("scope", sa.String(length=16), nullable=False),
        sa.Column("field_code", sa.String(length=64), nullable=False),
        sa.Column("software_id", sa.String(length=32), nullable=True),
        sa.Column("org_id", sa.String(length=32), nullable=True),
        sa.Column("before", sa.JSON(), nullable=True),
        sa.Column("after", sa.JSON(), nullable=True),
        sa.Column("actor_id", sa.String(length=32), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_field_setting_changes_field_code", "field_setting_changes", ["field_code"])
    op.create_index("ix_field_setting_changes_software_id", "field_setting_changes", ["software_id"])
    op.create_index("ix_field_setting_changes_org_id", "field_setting_changes", ["org_id"])

    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("software_id", sa.String(length=32), nullable=True))
        batch_op.create_foreign_key("fk_documents_software_id", "software_products", ["software_id"], ["id"])
    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.add_column(sa.Column("software_id", sa.String(length=32), nullable=True))
        batch_op.create_foreign_key("fk_api_keys_software_id", "software_products", ["software_id"], ["id"])


def downgrade() -> None:
    with op.batch_alter_table("api_keys") as batch_op:
        batch_op.drop_constraint("fk_api_keys_software_id", type_="foreignkey")
        batch_op.drop_column("software_id")
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("fk_documents_software_id", type_="foreignkey")
        batch_op.drop_column("software_id")
    for index, table in (("ix_field_setting_changes_org_id", "field_setting_changes"),
                         ("ix_field_setting_changes_software_id", "field_setting_changes"),
                         ("ix_field_setting_changes_field_code", "field_setting_changes")):
        op.drop_index(index, table_name=table)
    op.drop_table("field_setting_changes")
    op.drop_index("ix_client_field_overrides_software_id", table_name="client_field_overrides")
    op.drop_index("ix_client_field_overrides_org_id", table_name="client_field_overrides")
    op.drop_table("client_field_overrides")
    op.drop_index("ix_software_field_settings_software_id", table_name="software_field_settings")
    op.drop_table("software_field_settings")
    op.drop_index("ix_field_definitions_code", table_name="field_definitions")
    op.drop_index("ix_field_definitions_partner_id", table_name="field_definitions")
    op.drop_table("field_definitions")
