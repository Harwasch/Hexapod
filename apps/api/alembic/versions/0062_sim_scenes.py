"""Each place's physics scene for the Simulator's robots, and the queue that builds it."""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0062_sim_scenes"
down_revision = "0061_agent_consent"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "sim_scenes",
        sa.Column(
            "scene_id",
            sa.Uuid(),
            sa.ForeignKey("scenes.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("requested_at", sa.DateTime(timezone=True)),
        sa.Column("claimed_at", sa.DateTime(timezone=True)),
        sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("failed", sa.String(64)),
        sa.Column("error", sa.String(500)),
        sa.Column("building", sa.String(64)),
        sa.Column("objects", postgresql.JSONB(), nullable=False, server_default="{}"),
        sa.Column("manifest", sa.LargeBinary()),
        sa.Column("report", postgresql.JSONB()),
        sa.Column("built_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "sim_scenes_waiting",
        "sim_scenes",
        ["requested_at"],
        postgresql_where=sa.text("requested_at IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("sim_scenes_waiting", table_name="sim_scenes")
    op.drop_table("sim_scenes")
