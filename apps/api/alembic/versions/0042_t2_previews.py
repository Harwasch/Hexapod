"""Fetch immutable preview bytes separately from scene snapshots."""

from alembic import op

revision = "0042_t2"
down_revision = "0041"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE scene_previews (
      scene_id uuid REFERENCES scenes ON DELETE CASCADE, version integer,
      content bytea NOT NULL, PRIMARY KEY(scene_id, version))
    """)


def downgrade() -> None:
    op.execute("DROP TABLE scene_previews")
