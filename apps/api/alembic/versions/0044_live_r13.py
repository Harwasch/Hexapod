"""Device identity, soft deletion, direct joins for live places."""

from alembic import op

revision = "0044_live_r13"
down_revision = "0043_places"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # All additive and nullable or defaulted. Older machines keep working.
    # Device columns hold a SHA-256 of the phone's install UUID, never the value.
    op.execute("""
    ALTER TABLE scenes ADD COLUMN deleted_at timestamptz;
    ALTER TABLE scene_scans
      ADD COLUMN deleted_at timestamptz,
      ADD COLUMN device_hash varchar(64),
      ADD COLUMN joined boolean NOT NULL DEFAULT false;
    CREATE INDEX ix_scene_scans_device_hash ON scene_scans(device_hash);
    ALTER TABLE scene_sensors ADD COLUMN device_hash varchar(64);
    CREATE TABLE capture_devices (
      capture_id uuid PRIMARY KEY REFERENCES captures ON DELETE CASCADE,
      device_hash varchar(64) NOT NULL);
    CREATE INDEX ix_capture_devices_device_hash ON capture_devices(device_hash);
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE capture_devices;
    ALTER TABLE scene_sensors DROP COLUMN device_hash;
    DROP INDEX ix_scene_scans_device_hash;
    ALTER TABLE scene_scans DROP COLUMN joined, DROP COLUMN device_hash, DROP COLUMN deleted_at;
    ALTER TABLE scenes DROP COLUMN deleted_at;
    """)
