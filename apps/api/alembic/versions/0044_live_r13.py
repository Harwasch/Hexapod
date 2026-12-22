"""Device identity, soft deletion, direct joins for live places.

The downgrade would drop installation bindings and deletion times, which
also makes trash visible again. It refuses while any exist unless
HEX_ALLOW_LOSSY_DOWNGRADE=1.
"""

import os

import sqlalchemy as sa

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


LOSSY = {
    "soft-deleted places or visits": (
        "SELECT EXISTS (SELECT FROM scenes WHERE deleted_at IS NOT NULL)"
        " OR EXISTS (SELECT FROM scene_scans WHERE deleted_at IS NOT NULL)"
    ),
    "installation bindings": (
        "SELECT EXISTS (SELECT FROM scene_scans WHERE device_hash IS NOT NULL)"
        " OR EXISTS (SELECT FROM scene_sensors WHERE device_hash IS NOT NULL)"
        " OR EXISTS (SELECT FROM capture_devices)"
    ),
    "direct joins": "SELECT EXISTS (SELECT FROM scene_scans WHERE joined)",
}


def downgrade() -> None:
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1":
        bind = op.get_bind()
        lost = [what for what, query in LOSSY.items() if bind.execute(sa.text(query)).scalar()]
        if lost:
            raise RuntimeError(
                "0044 downgrade would discard " + ", ".join(lost) + " (deleted items would "
                "reappear). Restore from a backup, or set HEX_ALLOW_LOSSY_DOWNGRADE=1."
            )
    op.execute("""
    DROP TABLE capture_devices;
    ALTER TABLE scene_sensors DROP COLUMN device_hash;
    DROP INDEX ix_scene_scans_device_hash;
    ALTER TABLE scene_scans DROP COLUMN joined, DROP COLUMN device_hash, DROP COLUMN deleted_at;
    ALTER TABLE scenes DROP COLUMN deleted_at;
    """)
