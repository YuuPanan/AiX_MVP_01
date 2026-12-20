"""Provision a private purchasing scope for each non-operator account."""

from alembic import op
import sqlalchemy as sa


revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("organizations", sa.Column("personal_owner_id", sa.String(36), nullable=True))
    op.create_foreign_key("fk_organizations_personal_owner_id", "organizations", "users", ["personal_owner_id"], ["id"])
    op.create_unique_constraint("uq_organizations_personal_owner_id", "organizations", ["personal_owner_id"])
    op.execute("""
        WITH personal AS (
            INSERT INTO organizations (id, name, personal_owner_id)
            SELECT gen_random_uuid()::text, '个人采购', id
            FROM users
            WHERE NOT is_operator
            RETURNING id, personal_owner_id
        )
        INSERT INTO memberships (organization_id, user_id, role)
        SELECT id, personal_owner_id, 'OWNER' FROM personal
    """)


def downgrade():
    op.execute("""
        DELETE FROM memberships
        WHERE organization_id IN (SELECT id FROM organizations WHERE personal_owner_id IS NOT NULL)
    """)
    # Existing purchase records keep their foreign keys and block deletion of a used scope.
    op.execute("DELETE FROM organizations WHERE personal_owner_id IS NOT NULL")
    op.drop_constraint("uq_organizations_personal_owner_id", "organizations", type_="unique")
    op.drop_constraint("fk_organizations_personal_owner_id", "organizations", type_="foreignkey")
    op.drop_column("organizations", "personal_owner_id")
