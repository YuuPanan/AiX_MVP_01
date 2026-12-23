"""Keep optional public comparisons separate from immutable commercial specifications."""

from alembic import op
import sqlalchemy as sa


revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("market_info", sa.JSON(), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM products WHERE market_info IS NOT NULL)")):
        raise RuntimeError("Downgrade would discard product market information")
    op.drop_column("products", "market_info")
