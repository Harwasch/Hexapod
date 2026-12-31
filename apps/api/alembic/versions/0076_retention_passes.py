"""When the retention purge last finished, so a deploy does not restart its clock."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0076_retention_passes"
down_revision = "0075_draw_views"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "retention_passes",
        sa.Column("id", sa.SmallInteger, primary_key=True, autoincrement=False),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("counts", JSONB, nullable=False),
        sa.CheckConstraint("id = 1", name="ck_retention_passes_one_row"),
    )


def downgrade() -> None:
    op.drop_table("retention_passes")
