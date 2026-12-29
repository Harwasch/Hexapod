"""Reclaim abandoned collection without ever retrying an authorized call."""

import sqlalchemy as sa

from alembic import op

revision = "0076_draw_heartbeat"
down_revision = "0075_draw_views"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("draw_views", sa.Column("heartbeat", sa.DateTime(timezone=True)))


def downgrade() -> None:
    op.drop_column("draw_views", "heartbeat")
