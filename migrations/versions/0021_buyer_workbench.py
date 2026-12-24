"""Buyer preferences, confirmed supply and RFQ constraints, and external refund dates."""

from alembic import op
import sqlalchemy as sa


revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("supplier_regions", sa.JSON(), nullable=True))
    op.add_column("organizations", sa.Column("procurement_regions", sa.JSON(), nullable=True))
    op.add_column("suppliers", sa.Column("introduction", sa.String(500), nullable=True))
    op.add_column("products", sa.Column("region_scope", sa.JSON(), nullable=True))
    op.add_column("rfqs", sa.Column("required_deployment_country", sa.String(2), nullable=True))
    op.add_column("order_refunds", sa.Column("received_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    # Keep the emptiness check and column removal atomic even if a writer races maintenance.
    op.execute("LOCK TABLE users, organizations, suppliers, products, rfqs, order_refunds IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM users WHERE supplier_regions IS NOT NULL)
            OR EXISTS (SELECT FROM organizations WHERE procurement_regions IS NOT NULL)
            OR EXISTS (SELECT FROM suppliers WHERE introduction IS NOT NULL)
            OR EXISTS (SELECT FROM products WHERE region_scope IS NOT NULL)
            OR EXISTS (SELECT FROM rfqs WHERE required_deployment_country IS NOT NULL)
            OR EXISTS (SELECT FROM order_refunds WHERE received_at IS NOT NULL)
    """)):
        raise RuntimeError("Downgrade would discard purchasing regions, RFQ restrictions, introductions or refund dates")
    op.drop_column("order_refunds", "received_at")
    op.drop_column("rfqs", "required_deployment_country")
    op.drop_column("products", "region_scope")
    op.drop_column("suppliers", "introduction")
    op.drop_column("organizations", "procurement_regions")
    op.drop_column("users", "supplier_regions")
