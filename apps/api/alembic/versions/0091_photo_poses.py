"""Scan cameras in the coordinates of one build's surface."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0091_photo_poses"
down_revision = "0090_scan_request_videos"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "photo_poses",
        sa.Column(
            "job_id", sa.Uuid, sa.ForeignKey("jobs.id", ondelete="CASCADE"), primary_key=True
        ),
        sa.Column(
            "capture_id",
            sa.Uuid,
            sa.ForeignKey("captures.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("frame_us", sa.BigInteger, primary_key=True),
        sa.Column("frame_index", sa.Integer, nullable=False),
        sa.Column("device_ms", sa.BigInteger),
        sa.Column("element_id", sa.String),
        sa.Column("first", sa.Boolean, nullable=False),
        sa.Column("status", sa.String, nullable=False),
        sa.Column("pose", JSONB),
        sa.Column("lens", JSONB),
        sa.Column("delta", JSONB),
    )


def downgrade() -> None:
    op.drop_table("photo_poses")
