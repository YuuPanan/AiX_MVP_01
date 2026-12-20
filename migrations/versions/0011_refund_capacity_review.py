"""Track confirmation and post-opening GPU refund review separately."""

from alembic import op
import sqlalchemy as sa


revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("order_refunds", sa.Column("confirmed_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("order_refunds", sa.Column("capacity_review", sa.String(12), nullable=True))


def downgrade():
    op.drop_column("order_refunds", "capacity_review")
    op.drop_column("order_refunds", "confirmed_at")
