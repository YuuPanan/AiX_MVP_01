"""Persist the pilot intake and product pause switches."""

from alembic import op
import sqlalchemy as sa


revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("products", sa.Column("paused_at", sa.DateTime(timezone=True), nullable=True))
    intake = op.create_table(
        "pilot_intake",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=False),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("id = 1", name="ck_pilot_intake_singleton"),
    )
    op.bulk_insert(intake, [{"id": 1, "paused": False}])


def downgrade():
    op.drop_table("pilot_intake")
    op.drop_column("products", "paused_at")
