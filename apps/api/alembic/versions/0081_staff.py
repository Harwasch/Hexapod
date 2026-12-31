"""Keep staff authority separate from organization memberships."""

from alembic import op

revision = "0081_staff"
down_revision = "0080_billing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE staff (
            person_id uuid PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
            role varchar(16) NOT NULL CHECK (role IN ('support','operator','admin'))
        )
    """)


def downgrade() -> None:
    op.drop_table("staff")
