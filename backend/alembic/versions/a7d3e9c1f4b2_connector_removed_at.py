"""Remove a connector without losing the deliveries it already made.

Revision ID: a7d3e9c1f4b2
Revises: c3f9a1e7b5d2
"""
from alembic import op
import sqlalchemy as sa


revision = "a7d3e9c1f4b2"
down_revision = "c3f9a1e7b5d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table("connectors") as batch_op:
        batch_op.add_column(sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True))


def downgrade() -> None:
    with op.batch_alter_table("connectors") as batch_op:
        batch_op.drop_column("removed_at")
