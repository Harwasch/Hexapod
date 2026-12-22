"""The live-preview GPU's seconds per UTC day, for its daily budget (POST /live/gpu)."""

from alembic import op

revision = "0048_live_gpu_budget"
down_revision = "0045_bundle_segments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive. One row per day, including one outstanding GPU reservation.
    op.execute("""
    CREATE TABLE live_gpu_days (
      day date PRIMARY KEY,
      seconds double precision NOT NULL DEFAULT 0 CHECK (seconds >= 0),
      calls integer NOT NULL DEFAULT 0,
      reservation uuid,
      reserved_until timestamptz,
      updated_at timestamptz NOT NULL DEFAULT now());
    """)


def downgrade() -> None:
    # Only a spending record: losing it re-opens today's budget, nothing else.
    op.execute("DROP TABLE live_gpu_days;")
