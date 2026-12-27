"""Accounts, and an owner on every place, upload and site.

Everything that exists belongs to the founder account. The column default keeps
today's writers (operator token, phone key, paired browsers: all the founder's)
working unchanged; customer routes set the owner explicitly.

down_revision is 0055 on this branch. Rebase onto 0056_mesh_reuse when that lands.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0057_owners"
down_revision = "0055_upload_progress"
branch_labels = None
depends_on = None

FOUNDER = "00000000-0000-0000-0000-00000000f001"
OWNED = ("scenes", "captures", "sites")


def upgrade() -> None:
    op.create_table(
        "accounts",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("principal_id", sa.String(64), unique=True),
        sa.Column("email", sa.String(320)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True)),
    )
    op.execute(
        sa.text("INSERT INTO accounts (id) VALUES (CAST(:id AS uuid))").bindparams(id=FOUNDER)
    )
    for table in OWNED:
        # A constant default: Postgres stores it once, so this rewrites no rows.
        op.add_column(
            table,
            sa.Column(
                "owner_id",
                postgresql.UUID(as_uuid=True),
                sa.ForeignKey("accounts.id", ondelete="RESTRICT"),
                nullable=False,
                server_default=sa.text(f"'{FOUNDER}'::uuid"),
            ),
        )
        op.create_index(f"ix_{table}_owner_id", table, ["owner_id"])


def downgrade() -> None:
    for table in OWNED:
        op.drop_index(f"ix_{table}_owner_id", table)
        op.drop_column(table, "owner_id")
    op.drop_table("accounts")
