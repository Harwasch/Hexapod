"""One reservation and its result per idempotent draw request."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0075_draw_views"
down_revision = "0070_placement_attempts"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "draw_views",
        sa.Column("id", sa.UUID, primary_key=True),
        sa.Column(
            "scene_id", sa.UUID, sa.ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("idempotency_key", sa.UUID, nullable=False),
        sa.Column("request", JSONB, nullable=False),
        sa.Column("camera", JSONB, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("stage", sa.String, nullable=False),
        sa.Column("lease", sa.UUID),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("heartbeat", sa.DateTime(timezone=True)),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.Column("reserved_micros", sa.BigInteger, nullable=False),
        sa.Column("cost_micros", sa.BigInteger),
        sa.Column("seconds", sa.Float),
        sa.Column("model_version", sa.String),
        sa.Column("error_code", sa.String),
        sa.Column("skipped", JSONB, nullable=False),
        sa.Column("source_sensor_ids", sa.ARRAY(sa.UUID), nullable=False),
        sa.Column("score", sa.String),
        sa.Column("real_photo_offset_ms", sa.BigInteger),
        sa.UniqueConstraint("scene_id", "idempotency_key"),
    )
    op.create_index("ix_draw_views_created_at", "draw_views", ["created_at"])


def downgrade() -> None:
    op.drop_table("draw_views")
