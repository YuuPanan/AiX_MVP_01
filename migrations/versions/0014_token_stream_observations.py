"""Keep stream mode and upstream latency observations with the usage ledger."""

from alembic import op
import sqlalchemy as sa


revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("token_usage", sa.Column("streamed", sa.Boolean(), nullable=False, server_default=sa.false()))
    op.add_column("token_usage", sa.Column("upstream_headers_ms", sa.Integer(), nullable=True))
    op.add_column("token_usage", sa.Column("first_content_ms", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("token_usage", "first_content_ms")
    op.drop_column("token_usage", "upstream_headers_ms")
    op.drop_column("token_usage", "streamed")
