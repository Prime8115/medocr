"""Scans sent through the partner API: files, attempts, rechecks, the feed of
changes and webhook deliveries; the partner's code for a client.

Revision ID: b6e1c4a8d2f9
Revises: a9d3e7f1c5b8
"""
from alembic import op
import sqlalchemy as sa


revision = "b6e1c4a8d2f9"
down_revision = "a9d3e7f1c5b8"
branch_labels = None
depends_on = None

BigId = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.add_column(sa.Column("partner_client_code", sa.String(length=30), nullable=True))
        batch_op.create_unique_constraint("uq_org_partner_client_code", ["partner_id", "partner_client_code"])
    with op.batch_alter_table("shops") as batch_op:
        batch_op.add_column(sa.Column("api_environment", sa.String(length=10), nullable=True))
    op.create_table(
        "partner_scans",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        sa.Column("api_client_id", sa.Integer(), sa.ForeignKey("partner_api_clients.id"), nullable=False),
        sa.Column("environment", sa.String(length=10), nullable=False),
        sa.Column("business_type_id", sa.Integer(), sa.ForeignKey("partner_business_types.id"), nullable=False),
        sa.Column("document_type_id", sa.Integer(), sa.ForeignKey("partner_documents.id"), nullable=False),
        sa.Column("wauid", sa.String(length=50), nullable=False),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("shop_id", sa.String(length=32), sa.ForeignKey("shops.id"), nullable=False),
        sa.Column("document_id", sa.String(length=40), sa.ForeignKey("documents.id"), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("status_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("overall_confidence", sa.Float(), nullable=True),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("error_code", sa.String(length=40), nullable=True),
        sa.Column("error_message", sa.String(length=300), nullable=True),
        sa.Column("final_result", sa.JSON(), nullable=True),
        sa.Column("field_counts", sa.JSON(), nullable=True),
        sa.Column("callback_url", sa.String(length=300), nullable=True),
        sa.Column("request_ip", sa.String(length=50), nullable=True),
        sa.Column("client_code", sa.String(length=30), nullable=False),
        sa.Column("branch_code", sa.String(length=30), nullable=True),
        sa.Column("user_code", sa.String(length=30), nullable=True),
        sa.Column("user_name", sa.String(length=100), nullable=True),
        sa.Column("machine", sa.String(length=100), nullable=True),
        sa.Column("software_name", sa.String(length=100), nullable=True),
        sa.Column("software_version", sa.String(length=30), nullable=True),
        sa.Column("financial_year", sa.String(length=20), nullable=True),
        sa.Column("reference_no", sa.String(length=100), nullable=True),
        sa.Column("extra", sa.JSON(), nullable=True),
        sa.Column("result_fetched_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("confirmed_by", sa.String(length=30), nullable=True),
        sa.Column("erp_voucher_no", sa.String(length=100), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("partner_id", "environment", "wauid", name="uq_partner_scan_wauid"),
    )
    op.create_index("ix_partner_scans_document_id", "partner_scans", ["document_id"])
    op.create_index("ix_partner_scans_partner_client", "partner_scans", ["partner_id", "org_id"])
    op.create_index("ix_partner_scans_partner_created", "partner_scans", ["partner_id", "created_at"])
    op.create_index("ix_partner_scans_partner_type_status", "partner_scans",
                    ["partner_id", "document_type_id", "status"])
    op.create_index("ix_partner_scans_status", "partner_scans", ["status"])
    op.create_table(
        "scan_files",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("storage_ref", sa.String(length=512), nullable=False),
        sa.Column("file_name", sa.String(length=200), nullable=False),
        sa.Column("content_type", sa.String(length=50), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False),
        sa.Column("page_count", sa.Integer(), nullable=True),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        *_stamps(),
    )
    op.create_index("ix_scan_files_scan_id", "scan_files", ["scan_id"])
    op.create_table(
        "scan_attempts",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("trigger", sa.String(length=20), nullable=False),
        sa.Column("processed_by", sa.String(length=20), nullable=False),
        sa.Column("status", sa.String(length=30), nullable=False),
        sa.Column("overall_confidence", sa.Float(), nullable=True),
        sa.Column("result", sa.JSON(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
        sa.UniqueConstraint("scan_id", "attempt_no", name="uq_scan_attempt"),
    )
    op.create_index("ix_scan_attempts_scan_id", "scan_attempts", ["scan_id"])
    op.create_table(
        "scan_rechecks",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=False),
        sa.Column("level", sa.String(length=10), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=True),
        sa.Column("reason", sa.String(length=300), nullable=True),
        sa.Column("requested_by_code", sa.String(length=30), nullable=True),
        sa.Column("requested_by_name", sa.String(length=100), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("reading", sa.Boolean(), nullable=False),
        sa.Column("run_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("tries", sa.Integer(), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("reviewed_by", sa.String(length=32), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_scan_rechecks_scan_id", "scan_rechecks", ["scan_id"])
    op.create_index("ix_scan_rechecks_status", "scan_rechecks", ["status"])
    op.create_table(
        "scan_changes",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        sa.Column("environment", sa.String(length=10), nullable=False),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=False),
        sa.Column("wauid", sa.String(length=50), nullable=False),
        sa.Column("attempt_no", sa.Integer(), nullable=False),
        sa.Column("old_status", sa.String(length=30), nullable=True),
        sa.Column("new_status", sa.String(length=30), nullable=False),
        sa.Column("reason", sa.String(length=30), nullable=False),
        sa.Column("changed_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_scan_changes_changed_at", "scan_changes", ["changed_at"])
    op.create_index("ix_scan_changes_feed", "scan_changes", ["software_id", "environment", "id"])
    op.create_index("ix_scan_changes_scan_id", "scan_changes", ["scan_id"])
    op.create_table(
        "scan_webhooks",
        sa.Column("id", BigId, primary_key=True),
        sa.Column("scan_id", BigId, sa.ForeignKey("partner_scans.id"), nullable=False),
        sa.Column("event", sa.String(length=30), nullable=False),
        sa.Column("target_url", sa.String(length=300), nullable=False),
        sa.Column("body", sa.Text(), nullable=False),
        sa.Column("status", sa.String(length=20), nullable=False),
        sa.Column("attempts", sa.Integer(), nullable=False),
        sa.Column("last_http_status", sa.Integer(), nullable=True),
        sa.Column("last_error", sa.String(length=300), nullable=True),
        sa.Column("next_try_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("delivered_at", sa.DateTime(timezone=True), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_scan_webhooks_due", "scan_webhooks", ["status", "next_try_at"])
    op.create_index("ix_scan_webhooks_scan_id", "scan_webhooks", ["scan_id"])


def downgrade() -> None:
    op.drop_index("ix_scan_webhooks_due", table_name="scan_webhooks")
    op.drop_index("ix_scan_webhooks_scan_id", table_name="scan_webhooks")
    op.drop_table("scan_webhooks")
    op.drop_index("ix_scan_changes_changed_at", table_name="scan_changes")
    op.drop_index("ix_scan_changes_feed", table_name="scan_changes")
    op.drop_index("ix_scan_changes_scan_id", table_name="scan_changes")
    op.drop_table("scan_changes")
    op.drop_index("ix_scan_rechecks_scan_id", table_name="scan_rechecks")
    op.drop_index("ix_scan_rechecks_status", table_name="scan_rechecks")
    op.drop_table("scan_rechecks")
    op.drop_index("ix_scan_attempts_scan_id", table_name="scan_attempts")
    op.drop_table("scan_attempts")
    op.drop_index("ix_scan_files_scan_id", table_name="scan_files")
    op.drop_table("scan_files")
    op.drop_index("ix_partner_scans_document_id", table_name="partner_scans")
    op.drop_index("ix_partner_scans_partner_client", table_name="partner_scans")
    op.drop_index("ix_partner_scans_partner_created", table_name="partner_scans")
    op.drop_index("ix_partner_scans_partner_type_status", table_name="partner_scans")
    op.drop_index("ix_partner_scans_status", table_name="partner_scans")
    op.drop_table("partner_scans")
    with op.batch_alter_table("shops") as batch_op:
        batch_op.drop_column("api_environment")
    with op.batch_alter_table("organizations") as batch_op:
        batch_op.drop_constraint("uq_org_partner_client_code", type_="unique")
        batch_op.drop_column("partner_client_code")
