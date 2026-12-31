"""Keep the last few automatic checks separate from shared calibration history."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0070_placement_attempts"
down_revision = "0069_live_gpu_calls"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "placement_attempts",
        sa.Column(
            "sensor_id",
            sa.UUID(),
            sa.ForeignKey("scene_sensors.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("attempts", JSONB, nullable=False),
    )


def downgrade() -> None:
    op.drop_table("placement_attempts")
