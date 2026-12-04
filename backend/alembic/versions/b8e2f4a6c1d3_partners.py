"""ERP partners: a partner's client organisations, its admins, and each
workspace's ID in the ERP.

Revision ID: b8e2f4a6c1d3
Revises: a7d3e9c1f4b2
"""
from alembic import op
import sqlalchemy as sa


revision = "b8e2f4a6c1d3"
down_revision = "a7d3e9c1f4b2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "partners",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("connection", sa.JSON(), nullable=True),
        sa.Column("secret_ref", sa.String(length=255), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.add_column(sa.Column("partner_id", sa.String(length=32), nullable=True))
        batch_op.create_index("ix_organizations_partner_id", ["partner_id"])
        batch_op.create_foreign_key("fk_organizations_partner_id", "partners", ["partner_id"], ["id"])
    with op.batch_alter_table("users") as batch_op:
        batch_op.add_column(sa.Column("partner_id", sa.String(length=32), nullable=True))
        batch_op.create_index("ix_users_partner_id", ["partner_id"])
        batch_op.create_foreign_key("fk_users_partner_id", "partners", ["partner_id"], ["id"])
    with op.batch_alter_table("shops") as batch_op:
        batch_op.add_column(sa.Column("erp_ref", sa.String(length=128), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("shops") as batch_op:
        batch_op.drop_column("erp_ref")
    with op.batch_alter_table("users") as batch_op:
        batch_op.drop_constraint("fk_users_partner_id", type_="foreignkey")
        batch_op.drop_index("ix_users_partner_id")
        batch_op.drop_column("partner_id")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_constraint("fk_organizations_partner_id", type_="foreignkey")
        batch_op.drop_index("ix_organizations_partner_id")
        batch_op.drop_column("partner_id")
    op.drop_table("partners")
