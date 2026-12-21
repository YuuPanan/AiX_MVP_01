"""Keep independent read receipts without rewriting the message or event history."""

from alembic import op
import sqlalchemy as sa


revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "inbox_reads",
        sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id"), primary_key=True),
        sa.Column("organization_id", sa.String(36), sa.ForeignKey("organizations.id"), primary_key=True),
        sa.Column("workspace", sa.String(8), primary_key=True),
        sa.Column("kind", sa.String(7), primary_key=True),
        sa.Column("item_id", sa.BigInteger(), primary_key=True),
    )
    # No historical read state exists. Start current members with the existing backlog cleared.
    for side in ("buyer", "supplier"):
        op.execute(f"""
            INSERT INTO inbox_reads (user_id, organization_id, workspace, kind, item_id)
            SELECT m.user_id, m.organization_id, '{side}', 'message', msg.id
            FROM memberships m JOIN rfqs r ON r.{side}_organization_id = m.organization_id
            JOIN rfq_messages msg ON msg.rfq_id = r.id
            WHERE m.role IN ('OWNER', '{side.upper()}') AND msg.sender_side <> '{side.upper()}'
            UNION ALL
            SELECT m.user_id, m.organization_id, '{side}', 'system', e.id
            FROM memberships m JOIN orders o ON o.{side}_organization_id = m.organization_id
            JOIN audit_logs e ON e.entity_type = 'order' AND e.entity_id = o.id
            WHERE m.role IN ('OWNER', '{side.upper()}') AND e.action IN (
                'COMPUTE_RESERVATION_HELD', 'COMPUTE_RESERVATION_CONFIRMED', 'COMPUTE_RESERVATION_RELEASED',
                'COMPUTE_SLA_EVENT', 'COMPUTE_CAPACITY_REVIEW', 'COMPUTE_CAPACITY_REVIEW_RESOLVED',
                'GPU_REFUND_REVIEW', 'GPU_REFUND_REVIEW_RESOLVED', 'TOKEN_CALL_REVIEW_REQUIRED', 'TOKEN_CALL_RECONCILED'
            )
        """)


def downgrade():
    op.drop_table("inbox_reads")
