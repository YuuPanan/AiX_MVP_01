"""Preserve the configured Token gateway profile and review reason per call."""

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("token_usage", sa.Column("gateway_profile", sa.JSON(), nullable=True))
    op.add_column("token_usage", sa.Column("review_reason", sa.String(24), nullable=True))


def downgrade():
    op.drop_column("token_usage", "review_reason")
    op.drop_column("token_usage", "gateway_profile")
