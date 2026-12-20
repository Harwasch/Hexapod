"""Separate observation time from the immutable record of learning it."""

from alembic import op

revision = "0042_t4"
down_revision = "0042_t3"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    ALTER TABLE scene_versions ADD COLUMN effective_at timestamptz, ADD COLUMN event_id uuid;
    UPDATE scene_versions SET effective_at = created_at;
    UPDATE scene_versions r SET effective_at = e.time, event_id = e.id
      FROM scene_events e WHERE r.scene_id = e.scene_id AND r.version = e.version;
    ALTER TABLE scene_versions ALTER COLUMN effective_at SET NOT NULL;
    CREATE INDEX scene_history ON scene_versions(scene_id, element_id, effective_at, version);
    ALTER TABLE scene_events ADD COLUMN revises uuid UNIQUE REFERENCES scene_events(id);
    ALTER TABLE scene_sensors ADD COLUMN registered_at timestamptz, ADD COLUMN retired_at timestamptz;
    UPDATE scene_sensors s SET registered_at = sc.created_at FROM scenes sc WHERE sc.id=s.scene_id;
    UPDATE scene_sensors SET retired_at = now() WHERE retired;
    ALTER TABLE scene_sensors ALTER COLUMN registered_at SET NOT NULL;
    """)


def downgrade() -> None:
    op.execute("""
    ALTER TABLE scene_sensors DROP COLUMN registered_at, DROP COLUMN retired_at;
    ALTER TABLE scene_events DROP COLUMN revises;
    ALTER TABLE scene_versions DROP COLUMN effective_at, DROP COLUMN event_id;
    """)
