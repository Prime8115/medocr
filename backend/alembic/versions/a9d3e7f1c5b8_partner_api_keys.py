"""Partner API keys, the addresses they work from, and their log.

Revision ID: a9d3e7f1c5b8
Revises: f4a8c2e6b1d7
"""
from alembic import op
import sqlalchemy as sa


revision = "a9d3e7f1c5b8"
down_revision = "f4a8c2e6b1d7"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    op.create_table(
        "partner_api_clients",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("client_id", sa.String(length=60), nullable=False, unique=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        sa.Column("environment", sa.String(length=10), nullable=False),
        sa.Column("secret_hash", sa.String(length=200), nullable=False),
        sa.Column("previous_secret_hash", sa.String(length=200), nullable=True),
        sa.Column("previous_secret_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("token_version", sa.Integer(), nullable=False),
        sa.Column("delivery_mode", sa.String(length=10), nullable=False),
        sa.Column("webhook_url", sa.String(length=300), nullable=True),
        sa.Column("webhook_secret_enc", sa.Text(), nullable=True),
        sa.Column("expires_on", sa.Date(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        sa.Column("failed_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("locked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("last_used_ip", sa.String(length=50), nullable=True),
        sa.Column("warned_expiry", sa.Date(), nullable=True),
        sa.Column("created_by", sa.String(length=32), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_partner_api_clients_partner_id", "partner_api_clients", ["partner_id"])
    op.create_index("ix_partner_api_clients_software_id", "partner_api_clients", ["software_id"])
    op.create_table(
        "partner_api_client_ips",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("api_client_id", sa.Integer(), sa.ForeignKey("partner_api_clients.id"), nullable=False),
        sa.Column("address", sa.String(length=50), nullable=False),
        sa.Column("description", sa.String(length=100), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_partner_api_client_ips_api_client_id", "partner_api_client_ips", ["api_client_id"])
    op.create_table(
        "api_auth_log",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("api_client_id", sa.Integer(), sa.ForeignKey("partner_api_clients.id"), nullable=True),
        sa.Column("client_id_attempted", sa.String(length=60), nullable=True),
        sa.Column("event", sa.String(length=30), nullable=False),
        sa.Column("request_ip", sa.String(length=50), nullable=True),
        sa.Column("reason", sa.String(length=200), nullable=True),
        *_stamps(),
    )
    op.create_index("ix_api_auth_log_api_client_id", "api_auth_log", ["api_client_id"])


def downgrade() -> None:
    op.drop_index("ix_api_auth_log_api_client_id", table_name="api_auth_log")
    op.drop_table("api_auth_log")
    op.drop_index("ix_partner_api_client_ips_api_client_id", table_name="partner_api_client_ips")
    op.drop_table("partner_api_client_ips")
    op.drop_index("ix_partner_api_clients_software_id", table_name="partner_api_clients")
    op.drop_index("ix_partner_api_clients_partner_id", table_name="partner_api_clients")
    op.drop_table("partner_api_clients")
