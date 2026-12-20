"""Keep one normalized cover per product, separate from transaction evidence."""

from alembic import op
import sqlalchemy as sa


revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("cover_image", sa.LargeBinary(), nullable=True))


def downgrade():
    if op.get_bind().scalar(sa.text("SELECT EXISTS (SELECT FROM products WHERE cover_image IS NOT NULL)")):
        raise RuntimeError("Downgrade would discard product covers")
    op.drop_column("products", "cover_image")
