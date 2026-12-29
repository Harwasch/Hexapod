"""Several live GPU calls at once: every running call by id, instead of a single slot."""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0069_live_gpu_calls"
down_revision = "0068_guest_account"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "live_gpu_days",
        sa.Column("reservations", JSONB, nullable=False, server_default=sa.text("'{}'::jsonb")),
    )


def downgrade() -> None:
    op.drop_column("live_gpu_days", "reservations")
