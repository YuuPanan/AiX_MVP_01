"""Persist the business workspaces explicitly opened by independent accounts."""

from alembic import op
import sqlalchemy as sa


revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organizations", sa.Column("personal_access", sa.String(8), nullable=True))
    op.execute("""
        UPDATE organizations AS org
        SET personal_access = CASE WHEN EXISTS (
            SELECT 1 FROM suppliers WHERE organization_id = org.id
        ) THEN 'both' ELSE 'buyer' END
        WHERE org.personal_owner_id IS NOT NULL
    """)
    op.create_check_constraint(
        "ck_organizations_personal_access", "organizations",
        "(personal_owner_id IS NULL AND personal_access IS NULL) OR "
        "(personal_owner_id IS NOT NULL AND personal_access IS NOT NULL "
        "AND personal_access IN ('buyer', 'supplier', 'both'))",
    )


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to avoid granting purchasing to supplier-only accounts")
