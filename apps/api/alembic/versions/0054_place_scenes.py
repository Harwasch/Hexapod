"""One place, many scenes: scan placement, links between scans, and undoable moves.

A scene is a connected group of scans in one place (`scene_group`). `placement` says how
a scan's pose in the place frame is known: `locked` (measured by vision), `relocalized`
(ARKit relocalized into an earlier scan's saved world map), `hand` (set by a person) or
`approximate` (GPS and compass). Unregistered visits become approximate and are shown.
"""

import os

import sqlalchemy as sa

from alembic import op

revision = "0054_place_scenes"
down_revision = "0052_scan_upgrades"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE scene_scans
          ADD COLUMN scene_group uuid,
          ADD COLUMN placement varchar NOT NULL DEFAULT 'locked',
          ADD COLUMN uncertainty_m double precision,
          ADD COLUMN uncertainty_deg double precision,
          ADD COLUMN latitude double precision,
          ADD COLUMN longitude double precision,
          ADD COLUMN location_accuracy_m double precision,
          ADD COLUMN heading_deg double precision,
          ADD COLUMN heading_accuracy_deg double precision,
          ADD COLUMN ar_session_id varchar(64),
          ADD COLUMN previous_scan_id uuid REFERENCES scene_scans(id) ON DELETE SET NULL,
          ADD COLUMN relocalized_at timestamptz,
          ADD COLUMN realigned_at timestamptz,
          ADD COLUMN walked_m double precision,
          ADD COLUMN tracking_resets integer,
          ADD CONSTRAINT scene_scans_placement
            CHECK (placement IN ('locked', 'relocalized', 'hand', 'approximate'));
        UPDATE scene_scans SET scene_group = id WHERE scene_group IS NULL;
        UPDATE scene_scans SET placement = 'approximate', uncertainty_deg = 180
          WHERE result = 'unregistered';
        CREATE INDEX scene_scans_group ON scene_scans(scene_id, scene_group);

        CREATE TABLE place_links (
          id uuid PRIMARY KEY,
          scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
          a_scan_id uuid NOT NULL REFERENCES scene_scans(id) ON DELETE CASCADE,
          b_scan_id uuid NOT NULL REFERENCES scene_scans(id) ON DELETE CASCADE,
          kind varchar NOT NULL CHECK (kind IN ('vision', 'start', 'relocalized')),
          transform jsonb NOT NULL,
          sigma_m double precision NOT NULL,
          sigma_deg double precision NOT NULL,
          stats jsonb NOT NULL DEFAULT '{}',
          batch_id uuid,
          created_at timestamptz NOT NULL,
          removed_at timestamptz,
          removed_reason varchar,
          CHECK (a_scan_id <> b_scan_id)
        );
        CREATE INDEX place_links_place ON place_links(scene_id);

        CREATE TABLE scene_placements (
          id uuid PRIMARY KEY,
          scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
          batch_id uuid NOT NULL,
          scan_id uuid NOT NULL REFERENCES scene_scans(id) ON DELETE CASCADE,
          reason varchar NOT NULL,
          before jsonb NOT NULL,
          after jsonb NOT NULL,
          created_at timestamptz NOT NULL,
          undone_at timestamptz
        );
        CREATE INDEX scene_placements_batch ON scene_placements(scene_id, batch_id);
        CREATE INDEX scene_placements_scan ON scene_placements(scan_id, created_at);

        CREATE TABLE scene_nudges (
          id uuid PRIMARY KEY,
          scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
          scene_group uuid NOT NULL,
          anchor_scan_id uuid NOT NULL REFERENCES scene_scans(id) ON DELETE CASCADE,
          pose jsonb NOT NULL,
          sigma_m double precision NOT NULL,
          sigma_deg double precision NOT NULL,
          batch_id uuid NOT NULL,
          created_at timestamptz NOT NULL,
          superseded_at timestamptz,
          undone_at timestamptz
        );
        CREATE INDEX scene_nudges_group ON scene_nudges(scene_id, scene_group);
    """)


def downgrade() -> None:
    bind = op.get_bind()
    present = bind.scalar(sa.text("SELECT to_regclass('place_links') IS NOT NULL"))
    if (
        present
        and os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1"
        and bind.scalar(
            sa.text(
                "SELECT EXISTS (SELECT FROM place_links) OR EXISTS (SELECT FROM scene_placements)"
                " OR EXISTS (SELECT FROM scene_nudges)"
            )
        )
    ):
        raise RuntimeError("0054 downgrade would drop scene links and placement history")
    op.execute("""
        DROP TABLE IF EXISTS scene_nudges;
        DROP TABLE IF EXISTS scene_placements;
        DROP TABLE IF EXISTS place_links;
        DROP INDEX IF EXISTS scene_scans_group;
        ALTER TABLE scene_scans
          DROP CONSTRAINT IF EXISTS scene_scans_placement,
          DROP COLUMN IF EXISTS scene_group, DROP COLUMN IF EXISTS placement,
          DROP COLUMN IF EXISTS uncertainty_m, DROP COLUMN IF EXISTS uncertainty_deg,
          DROP COLUMN IF EXISTS latitude, DROP COLUMN IF EXISTS longitude,
          DROP COLUMN IF EXISTS location_accuracy_m, DROP COLUMN IF EXISTS heading_deg,
          DROP COLUMN IF EXISTS heading_accuracy_deg, DROP COLUMN IF EXISTS ar_session_id,
          DROP COLUMN IF EXISTS previous_scan_id, DROP COLUMN IF EXISTS relocalized_at,
          DROP COLUMN IF EXISTS realigned_at, DROP COLUMN IF EXISTS walked_m,
          DROP COLUMN IF EXISTS tracking_resets;
    """)
