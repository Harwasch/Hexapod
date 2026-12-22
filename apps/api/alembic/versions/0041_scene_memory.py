"""Preserve scene revisions and calibration evidence independently of uploads."""

from alembic import op

revision = "0041"
down_revision = "0040"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE scenes (
      id uuid PRIMARY KEY, name varchar(160) NOT NULL, created_at timestamptz NOT NULL,
      capture_id uuid UNIQUE REFERENCES captures ON DELETE SET NULL, scan_id uuid UNIQUE,
      version integer NOT NULL);
    CREATE TABLE scene_sensors (
      id uuid PRIMARY KEY, scene_id uuid NOT NULL REFERENCES scenes ON DELETE CASCADE,
      name varchar NOT NULL, kind varchar NOT NULL, simulated boolean NOT NULL,
      retired boolean NOT NULL, calibration_version integer NOT NULL);
    CREATE INDEX ix_scene_sensors_scene_id ON scene_sensors(scene_id);
    CREATE TABLE sensor_calibrations (
      sensor_id uuid REFERENCES scene_sensors ON DELETE CASCADE, version integer,
      created_at timestamptz NOT NULL, data jsonb NOT NULL, PRIMARY KEY(sensor_id, version));
    CREATE TABLE scene_versions (
      scene_id uuid REFERENCES scenes ON DELETE CASCADE, version integer,
      created_at timestamptz NOT NULL, op varchar NOT NULL, element_id varchar,
      PRIMARY KEY(scene_id, version));
    CREATE TABLE scene_elements (
      scene_id uuid REFERENCES scenes ON DELETE CASCADE, id varchar, version integer,
      created_at timestamptz NOT NULL, superseded_at timestamptz, data jsonb NOT NULL,
      PRIMARY KEY(scene_id, id, version));
    CREATE TABLE scene_events (
      id uuid PRIMARY KEY, scene_id uuid NOT NULL REFERENCES scenes ON DELETE CASCADE,
      time timestamptz NOT NULL, kind varchar NOT NULL, sensor_id uuid REFERENCES scene_sensors,
      element_refs jsonb NOT NULL, payload jsonb NOT NULL, version integer NOT NULL);
    CREATE INDEX ix_scene_events_scene_id ON scene_events(scene_id);
    """)


def downgrade() -> None:
    op.execute(
        "DROP TABLE scene_events, scene_elements, scene_versions, sensor_calibrations, scene_sensors, scenes"
    )
