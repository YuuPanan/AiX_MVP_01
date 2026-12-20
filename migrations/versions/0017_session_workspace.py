"""Pin each authenticated session to a single organization and workspace."""

from alembic import op
import sqlalchemy as sa


revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    # Existing tokens must reselect an authorized workspace before accessing business data.
    op.add_column("auth_sessions", sa.Column("organization_id", sa.String(36), nullable=True))
    op.add_column("auth_sessions", sa.Column("workspace", sa.String(20), nullable=True))


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup instead of re-enabling unscoped sessions")
