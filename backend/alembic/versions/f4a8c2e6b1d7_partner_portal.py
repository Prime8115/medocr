"""Partner portal: business types, document types and their field mapping,
partner users, and the numbers partner programs know things by.

Revision ID: f4a8c2e6b1d7
Revises: e7f2b8d4a6c9
"""
from alembic import op
import sqlalchemy as sa


revision = "f4a8c2e6b1d7"
down_revision = "e7f2b8d4a6c9"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def _number(table: str, where: str = "", start: int = 1) -> None:
    """Number the rows already there, oldest first."""
    db = op.get_bind()
    rows = db.execute(sa.text(f"SELECT id FROM {table} {where} ORDER BY created_at, id")).fetchall()
    for n, (row_id,) in enumerate(rows, start=start):
        db.execute(sa.text(f"UPDATE {table} SET number = :n WHERE id = :id"), {"n": n, "id": row_id})


def upgrade() -> None:
    op.create_table(
        "partner_business_types",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("code", sa.String(length=10), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
        sa.UniqueConstraint("partner_id", "code", name="uq_business_type_partner_code"),
    )
    op.create_index("ix_partner_business_types_partner_id", "partner_business_types", ["partner_id"])
    op.create_table(
        "partner_documents",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("business_type_id", sa.Integer(), sa.ForeignKey("partner_business_types.id"), nullable=False),
        sa.Column("code", sa.String(length=30), nullable=False),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("confidence_threshold", sa.Float(), nullable=False),
        sa.Column("max_rechecks", sa.Integer(), nullable=False),
        sa.Column("issued_by_client", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
        sa.UniqueConstraint("business_type_id", "code", name="uq_partner_document_code"),
    )
    op.create_index("ix_partner_documents_business_type_id", "partner_documents", ["business_type_id"])
    op.create_table(
        "document_field_mappings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("partner_documents.id"), nullable=False),
        sa.Column("field_code", sa.String(length=64), nullable=False),
        sa.Column("mandatory", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("sequence", sa.Integer(), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("document_id", "field_code", name="uq_document_field"),
    )
    op.create_index("ix_document_field_mappings_document_id", "document_field_mappings", ["document_id"])
    op.create_table(
        "password_resets",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("user_id", sa.String(length=32), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
        sa.Column("code_hash", sa.String(length=64), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        *_stamps(),
    )
    op.create_index("ix_password_resets_user_id", "password_resets", ["user_id"])

    with op.batch_alter_table("partners") as batch_op:
        batch_op.add_column(sa.Column("number", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("code", sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column("portal_shop_id", sa.String(length=32), nullable=True))
        batch_op.create_unique_constraint("uq_partners_number", ["number"])
        batch_op.create_unique_constraint("uq_partners_code", ["code"])
        batch_op.create_foreign_key("fk_partners_portal_shop", "shops", ["portal_shop_id"], ["id"])
    with op.batch_alter_table("software_products") as batch_op:
        batch_op.add_column(sa.Column("number", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("business_type_id", sa.Integer(), nullable=True))
        batch_op.create_unique_constraint("uq_software_products_number", ["number"])
        batch_op.create_foreign_key("fk_software_products_business_type", "partner_business_types",
                                    ["business_type_id"], ["id"])
        batch_op.create_index("ix_software_products_business_type_id", ["business_type_id"])
    with op.batch_alter_table("field_definitions") as batch_op:
        batch_op.add_column(sa.Column("number", sa.Integer(), nullable=True))
        batch_op.add_column(sa.Column("api_name", sa.String(length=64), nullable=True))
        batch_op.add_column(sa.Column("validation_rule", sa.String(length=200), nullable=True))
        batch_op.create_unique_constraint("uq_field_definitions_number", ["number"])
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("partner_role", sa.String(length=16), nullable=True))
        batch_op.add_column(sa.Column("partner_only", sa.Boolean(), nullable=False, server_default=sa.false()))
        batch_op.add_column(sa.Column("name", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("mobile", sa.String(length=20), nullable=True))
        batch_op.add_column(sa.Column("must_change_password", sa.Boolean(), nullable=False,
                                      server_default=sa.false()))
        batch_op.add_column(sa.Column("failed_logins", sa.Integer(), nullable=False, server_default="0"))
        batch_op.add_column(sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column("last_login_at", sa.DateTime(timezone=True), nullable=True))
        batch_op.create_unique_constraint("uq_users_mobile", ["mobile"])
    with op.batch_alter_table("documents") as batch_op:
        batch_op.add_column(sa.Column("partner_document_id", sa.Integer(), nullable=True))
        batch_op.create_foreign_key("fk_documents_partner_document", "partner_documents",
                                    ["partner_document_id"], ["id"])

    _number("partners")
    _number("software_products")
    # Built-in fields take their fixed numbers when the server next lists them.
    _number("field_definitions", "WHERE is_builtin = false" if op.get_bind().dialect.name == "postgresql"
            else "WHERE is_builtin = 0", start=1001)


def downgrade() -> None:
    with op.batch_alter_table("documents") as batch_op:
        batch_op.drop_constraint("fk_documents_partner_document", type_="foreignkey")
        batch_op.drop_column("partner_document_id")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("uq_users_mobile", type_="unique")
        for column in ("last_login_at", "locked_until", "failed_logins", "must_change_password", "mobile", "name",
                       "partner_only", "partner_role"):
            batch_op.drop_column(column)
    with op.batch_alter_table("field_definitions") as batch_op:
        batch_op.drop_constraint("uq_field_definitions_number", type_="unique")
        for column in ("validation_rule", "api_name", "number"):
            batch_op.drop_column(column)
    with op.batch_alter_table("software_products") as batch_op:
        batch_op.drop_index("ix_software_products_business_type_id")
        batch_op.drop_constraint("fk_software_products_business_type", type_="foreignkey")
        batch_op.drop_constraint("uq_software_products_number", type_="unique")
        batch_op.drop_column("business_type_id")
        batch_op.drop_column("number")
    with op.batch_alter_table("partners") as batch_op:
        batch_op.drop_constraint("fk_partners_portal_shop", type_="foreignkey")
        batch_op.drop_constraint("uq_partners_code", type_="unique")
        batch_op.drop_constraint("uq_partners_number", type_="unique")
        for column in ("portal_shop_id", "code", "number"):
            batch_op.drop_column(column)
    op.drop_index("ix_password_resets_user_id", table_name="password_resets")
    op.drop_table("password_resets")
    op.drop_index("ix_document_field_mappings_document_id", table_name="document_field_mappings")
    op.drop_table("document_field_mappings")
    op.drop_index("ix_partner_documents_business_type_id", table_name="partner_documents")
    op.drop_table("partner_documents")
    op.drop_index("ix_partner_business_types_partner_id", table_name="partner_business_types")
    op.drop_table("partner_business_types")
