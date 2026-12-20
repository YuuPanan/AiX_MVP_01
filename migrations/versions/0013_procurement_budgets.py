"""Store monthly procurement budgets and the source order for a repeat purchase."""

from alembic import op
import sqlalchemy as sa


revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("rfqs", sa.Column("reorder_of_order_id", sa.String(36), nullable=True))
    op.create_foreign_key("fk_rfqs_reorder_of_order", "rfqs", "orders", ["reorder_of_order_id"], ["id"])
    op.create_table(
        "procurement_budgets",
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), primary_key=True),
        sa.Column("month", sa.Date(), primary_key=True),
        sa.Column("currency", sa.String(3), primary_key=True),
        sa.Column("amount", sa.Numeric(23, 2), nullable=False),
        sa.CheckConstraint("currency IN ('CNY', 'USD')", name="ck_procurement_budgets_currency"),
        sa.CheckConstraint("EXTRACT(DAY FROM month) = 1", name="ck_procurement_budgets_month"),
        sa.CheckConstraint("amount >= 0", name="ck_procurement_budgets_amount"),
    )


def downgrade():
    op.drop_table("procurement_budgets")
    op.drop_constraint("fk_rfqs_reorder_of_order", "rfqs", type_="foreignkey")
    op.drop_column("rfqs", "reorder_of_order_id")
