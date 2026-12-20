"""Record capacity review separately from verified Compute funds."""

from alembic import op
import sqlalchemy as sa


revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("order_payments", sa.Column("compute_capacity_review", sa.String(32), nullable=True))


def downgrade():
    op.drop_column("order_payments", "compute_capacity_review")
