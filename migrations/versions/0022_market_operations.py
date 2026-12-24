"""Independent market controls, exception ownership and restricted operator duties."""

from alembic import op
import sqlalchemy as sa


revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("users", sa.Column("operator_duty", sa.String(16), nullable=True))
    op.create_check_constraint(
        "ck_users_operator_duty", "users",
        "operator_duty IS NULL OR (is_operator AND operator_duty IN ('operations', 'finance', 'disabled'))",
    )
    markets = op.create_table(
        "market_intake",
        sa.Column("market", sa.String(16), primary_key=True),
        sa.Column("paused", sa.Boolean(), nullable=False),
        sa.Column("reason", sa.String(500)),
        sa.Column("updated_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("market IN ('TOKEN_API', 'COMPUTE')", name="ck_market_intake_market"),
    )
    op.bulk_insert(markets, [{"market": market, "paused": False} for market in ("TOKEN_API", "COMPUTE")])
    op.create_table(
        "exception_followups",
        sa.Column("order_id", sa.String(36), sa.ForeignKey("orders.id"), primary_key=True),
        sa.Column("kind", sa.String(36), primary_key=True),
        sa.Column("opened_at", sa.DateTime(timezone=True), primary_key=True),
        sa.Column("record_id", sa.String(36), primary_key=True),
        sa.Column("owner_id", sa.String(36), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("due_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("next_step", sa.String(500), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.CheckConstraint("version > 0 AND length(btrim(next_step)) > 0", name="ck_exception_followups_version_step"),
    )


def downgrade():
    op.execute("LOCK TABLE users, market_intake, exception_followups IN ACCESS EXCLUSIVE MODE")
    if op.get_bind().scalar(sa.text("""
        SELECT EXISTS (SELECT FROM users WHERE operator_duty IS NOT NULL)
            OR EXISTS (SELECT FROM market_intake WHERE paused OR reason IS NOT NULL OR updated_at IS NOT NULL)
            OR EXISTS (SELECT FROM exception_followups)
    """)):
        raise RuntimeError("Downgrade would discard operator duties, market settings or exception follow-ups")
    op.drop_table("exception_followups")
    op.drop_table("market_intake")
    op.drop_constraint("ck_users_operator_duty", "users", type_="check")
    op.drop_column("users", "operator_duty")
