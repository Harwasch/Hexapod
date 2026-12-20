"""Retain scene IDs, rooms, baselines and clocks. Separate the recording lifetime."""

from alembic import op

revision = "0043_places"
down_revision = "0042_t5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    SET CONSTRAINTS ALL IMMEDIATE;
    ALTER TABLE scenes ADD COLUMN centre geography(Point,4326);
    CREATE INDEX places_nearby ON scenes USING gist(centre);
    CREATE TABLE scene_scans (
      id uuid PRIMARY KEY,
      scene_id uuid NOT NULL REFERENCES scenes ON DELETE CASCADE,
      sensor_id uuid UNIQUE REFERENCES scene_sensors ON DELETE SET NULL,
      started_at timestamptz NOT NULL, stopped_at timestamptz,
      capture_id uuid UNIQUE REFERENCES captures ON DELETE SET NULL,
      quality varchar CHECK (quality IN ('fast','high','max')),
      build_job_id uuid REFERENCES jobs ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
      pose jsonb NOT NULL DEFAULT '[0,0,0,0,0,0,1]',
      result varchar NOT NULL DEFAULT 'new', method varchar NOT NULL DEFAULT 'origin',
      seed jsonb, residuals jsonb NOT NULL DEFAULT '{}', anonymous boolean NOT NULL DEFAULT false
    );
    CREATE INDEX place_timeline ON scene_scans(scene_id, started_at);
    INSERT INTO scene_scans
      (id, scene_id, sensor_id, started_at, stopped_at, capture_id, quality, build_job_id, anonymous)
    SELECT coalesce(scan_id,gen_random_uuid()), s.id,
      (SELECT p.id FROM scene_sensors p WHERE p.scene_id=s.id AND p.kind='phone'
       ORDER BY p.registered_at,p.id LIMIT 1),
      created_at, stopped_at, capture_id, quality, build_job_id, scan_id IS NULL
    FROM scenes s;
    SET CONSTRAINTS ALL IMMEDIATE;
    ALTER TABLE scenes DROP COLUMN scan_id, DROP COLUMN stopped_at,
      DROP COLUMN quality, DROP COLUMN build_job_id, DROP COLUMN capture_id;
    """)


def downgrade() -> None:
    # The old schema cannot express a shared room. Keep the history on its
    # original UUID and give additional archives their own old-style scenes.
    op.execute("""
    ALTER TABLE scenes ADD COLUMN scan_id uuid UNIQUE, ADD COLUMN stopped_at timestamptz,
      ADD COLUMN quality varchar CHECK (quality IN ('fast','high','max')),
      ADD COLUMN build_job_id uuid REFERENCES jobs ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED,
      ADD COLUMN capture_id uuid UNIQUE REFERENCES captures ON DELETE SET NULL;
    CREATE TEMP TABLE split_scans ON COMMIT DROP AS
      SELECT *, row_number() OVER (PARTITION BY scene_id ORDER BY started_at,id) AS n,
        gen_random_uuid() AS split_id FROM scene_scans;
    UPDATE scenes s SET scan_id=CASE WHEN NOT a.anonymous THEN a.id END,
      stopped_at=a.stopped_at, quality=a.quality, build_job_id=a.build_job_id, capture_id=a.capture_id
      FROM split_scans a WHERE s.id=a.scene_id AND a.n=1;
    INSERT INTO scenes (id,name,created_at,version,phone_owned,keep_improving,
                        scan_id,stopped_at,quality,build_job_id,capture_id)
      SELECT a.split_id,s.name,a.started_at,0,s.phone_owned,s.keep_improving,
        CASE WHEN NOT a.anonymous THEN a.id END,a.stopped_at,a.quality,a.build_job_id,a.capture_id
      FROM split_scans a JOIN scenes s ON s.id=a.scene_id WHERE a.n>1;
    UPDATE scene_sensors p SET scene_id=a.split_id FROM split_scans a
      WHERE a.n>1 AND p.id=a.sensor_id AND NOT EXISTS
        (SELECT FROM scene_events e WHERE e.sensor_id=p.id);
    DROP TABLE split_scans;
    SET CONSTRAINTS ALL IMMEDIATE;
    DROP TABLE scene_scans;
    ALTER TABLE scenes DROP COLUMN centre;
    """)
