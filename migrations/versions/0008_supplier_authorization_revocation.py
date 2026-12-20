"""Record irreversible revocation of supplier authorization evidence."""

from alembic import op
import sqlalchemy as sa


revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("supplier_evidence", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))


def downgrade():
    op.drop_column("supplier_evidence", "revoked_at")
