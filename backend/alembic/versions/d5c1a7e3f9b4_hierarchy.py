"""Partner contacts, software products, the software each client uses,
client companies with their locations, and each location's customers.

Every existing organisation gets one company, named after it, holding all
its workspaces - so every location sits in a company from the start.

Revision ID: d5c1a7e3f9b4
Revises: c3a9e5f1b7d2
"""
import uuid
from datetime import datetime, timezone

from alembic import op
import sqlalchemy as sa


revision = "d5c1a7e3f9b4"
down_revision = "c3a9e5f1b7d2"
branch_labels = None
depends_on = None


def _stamps():
    return [sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade() -> None:
    with op.batch_alter_table("partners") as batch_op:
        batch_op.add_column(sa.Column("contact_person", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("email", sa.String(length=255), nullable=True))
        batch_op.add_column(sa.Column("mobile", sa.String(length=20), nullable=True))

    op.create_table(
        "software_products",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("partner_id", sa.String(length=32), sa.ForeignKey("partners.id"), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
        sa.UniqueConstraint("partner_id", "code", name="uq_software_partner_code"),
    )
    op.create_index("ix_software_products_partner_id", "software_products", ["partner_id"])

    op.create_table(
        "client_software",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("software_id", sa.String(length=32), sa.ForeignKey("software_products.id"), nullable=False),
        *_stamps(),
        sa.UniqueConstraint("org_id", "software_id", name="uq_client_software"),
    )
    op.create_index("ix_client_software_org_id", "client_software", ["org_id"])
    op.create_index("ix_client_software_software_id", "client_software", ["software_id"])

    op.create_table(
        "companies",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("org_id", sa.String(length=32), sa.ForeignKey("organizations.id"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("gstin", sa.String(length=15), nullable=True),
        sa.Column("pan", sa.String(length=10), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
    )
    op.create_index("ix_companies_org_id", "companies", ["org_id"])

    op.create_table(
        "customers",
        sa.Column("id", sa.String(length=32), primary_key=True),
        sa.Column("shop_id", sa.String(length=32), sa.ForeignKey("shops.id"), nullable=False),
        sa.Column("name", sa.String(length=255), nullable=False),
        sa.Column("code", sa.String(length=64), nullable=True),
        sa.Column("gstin", sa.String(length=15), nullable=True),
        sa.Column("mobile", sa.String(length=20), nullable=True),
        sa.Column("email", sa.String(length=255), nullable=True),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
        *_stamps(),
    )
    op.create_index("ix_customers_shop_id", "customers", ["shop_id"])

    with op.batch_alter_table("shops") as batch_op:
        batch_op.add_column(sa.Column("company_id", sa.String(length=32), nullable=True))
        batch_op.create_index("ix_shops_company_id", ["company_id"])
        batch_op.create_foreign_key("fk_shops_company_id", "companies", ["company_id"], ["id"])

    # One company per existing organisation, holding all its workspaces.
    bind = op.get_bind()
    now = datetime.now(timezone.utc)
    orgs = bind.execute(sa.text("SELECT id, name FROM organizations")).fetchall()
    for org_id, name in orgs:
        company_id = uuid.uuid4().hex
        bind.execute(sa.text("INSERT INTO companies (id, org_id, name, is_active, created_at, updated_at) "
                             "VALUES (:id, :org, :name, :active, :now, :now)"),
                     {"id": company_id, "org": org_id, "name": name or "Company", "active": True, "now": now})
        bind.execute(sa.text("UPDATE shops SET company_id = :company WHERE org_id = :org"),
                     {"company": company_id, "org": org_id})


def downgrade() -> None:
    with op.batch_alter_table("shops") as batch_op:
        batch_op.drop_constraint("fk_shops_company_id", type_="foreignkey")
        batch_op.drop_index("ix_shops_company_id")
        batch_op.drop_column("company_id")
    op.drop_index("ix_customers_shop_id", table_name="customers")
    op.drop_table("customers")
    op.drop_index("ix_companies_org_id", table_name="companies")
    op.drop_table("companies")
    op.drop_index("ix_client_software_software_id", table_name="client_software")
    op.drop_index("ix_client_software_org_id", table_name="client_software")
    op.drop_table("client_software")
    op.drop_index("ix_software_products_partner_id", table_name="software_products")
    op.drop_table("software_products")
    with op.batch_alter_table("partners") as batch_op:
        batch_op.drop_column("mobile")
        batch_op.drop_column("email")
        batch_op.drop_column("contact_person")
