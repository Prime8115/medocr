"""Manual review of rechecks, and training of partners' own fields.

Revision ID: c8f2a6d4e1b3
Revises: b6e1c4a8d2f9
"""
from alembic import op
import sqlalchemy as sa


revision = "c8f2a6d4e1b3"
down_revision = "b6e1c4a8d2f9"
branch_labels = None
depends_on = None

BigId = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    with op.batch_alter_table("partners") as batch_op:
        batch_op.add_column(sa.Column("review_enabled", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.create_table(
        "field_trainings",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("document_id", sa.Integer(), sa.ForeignKey("partner_documents.id"), nullable=False),
        sa.Column("field_code", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("sample_count", sa.Integer(), nullable=False),
        sa.Column("accuracy", sa.Float(), nullable=True),
        sa.Column("message", sa.String(length=300), nullable=True),
        sa.Column("labels", sa.JSON(), nullable=True),
        sa.Column("forced", sa.Boolean(), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("document_id", "field_code", name="uq_field_training"),
    )
    op.create_index("ix_field_trainings_document_id", "field_trainings", ["document_id"])
    op.create_table(
        "field_training_samples",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("training_id", sa.Integer(), sa.ForeignKey("field_trainings.id"), nullable=False),
        sa.Column("source", sa.String(length=20), nullable=False),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=True),
        sa.Column("storage_ref", sa.String(length=512), nullable=True),
        sa.Column("file_name", sa.String(length=200), nullable=True),
        sa.Column("content_type", sa.String(length=50), nullable=True),
        sa.Column("expected", sa.JSON(), nullable=False),
        sa.Column("reading", sa.JSON(), nullable=True),
        sa.Column("found", sa.JSON(), nullable=True),
        sa.Column("correct", sa.Boolean(), nullable=True),
        sa.Column("label", sa.String(length=120), nullable=True),
        sa.Column("error", sa.String(length=300), nullable=True),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tries", sa.Integer(), nullable=False),
        sa.Column("created_by", sa.String(length=32), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_field_training_samples_training_id", "field_training_samples", ["training_id"])


def downgrade() -> None:
    op.drop_index("ix_field_training_samples_training_id", table_name="field_training_samples")
    op.drop_table("field_training_samples")
    op.drop_index("ix_field_trainings_document_id", table_name="field_trainings")
    op.drop_table("field_trainings")
    with op.batch_alter_table("partners") as batch_op:
        batch_op.drop_column("review_enabled")
