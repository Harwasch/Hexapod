"""Keep staff authority separate from organization memberships."""

from alembic import op
from app import account_migration as online

revision = "0081_staff"
down_revision = "0080_billing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    online.boundary()
    online.step(_schema, "people IN SHARE ROW EXCLUSIVE")


def _schema() -> None:
    op.execute("""
        CREATE TABLE staff (
            person_id uuid PRIMARY KEY REFERENCES people(id) ON DELETE CASCADE,
            role varchar(16) NOT NULL CHECK (role IN ('support','operator','admin'))
        )
    """)


def downgrade() -> None:
    op.drop_table("staff")
