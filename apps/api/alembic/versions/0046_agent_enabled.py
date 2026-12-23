"""Enable modeling by default for existing places and older scene writers."""

import sqlalchemy as sa

from alembic import op

revision = "0046_agent_enabled"
down_revision = "0045_bundle_segments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "scenes", sa.Column("agent_enabled", sa.Boolean(), nullable=False, server_default=sa.true())
    )


def downgrade() -> None:
    op.drop_column("scenes", "agent_enabled")
