"""Retain scene IDs, rooms, baselines and clocks. Separate the recording lifetime.

A rolling deploy keeps older machines writing the pre-0043 visit columns on
`scenes` after this backfill. New code never writes them, so a write there is
an older machine: `scenes_legacy_sync` mirrors it into `scene_scans` as it
happens. `hex_reconcile_legacy_scans()` re-applies every identifiable legacy
visit idempotently (fills only what is missing) and may be re-run at any time:
`python -m app.scripts.reconcile_legacy_scans`.

The downgrade cannot express a shared room, a registration or a place centre.
It refuses when any exist unless HEX_ALLOW_LOSSY_DOWNGRADE=1.
"""

import os

import sqlalchemy as sa

from alembic import op

revision = "0043_places"
down_revision = "0042_t5"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Older Fly machines still map the nullable scan columns during rollout.
    # Keep them in place until a later release (ADR 0024).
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
    """)
    op.execute(SYNC)


# One legacy scene row onto its visit. `changed` flags say which legacy fields
# to copy; `fill` copies only into empty visit fields (the idempotent repair).
# Returns 1 when it created the visit row. Never raises into an old writer.
SYNC = """
CREATE FUNCTION hex_legacy_apply(
  s scenes, ch_stop boolean, ch_quality boolean, ch_job boolean, ch_capture boolean,
  fill boolean, may_insert boolean
) RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  target uuid;
  made integer := 0;
BEGIN
  IF s.scan_id IS NOT NULL THEN
    SELECT id INTO target FROM scene_scans WHERE id = s.scan_id;
  END IF;
  IF target IS NULL AND s.capture_id IS NOT NULL THEN
    SELECT id INTO target FROM scene_scans WHERE capture_id = s.capture_id;
  END IF;
  IF target IS NULL AND s.scan_id IS NULL THEN
    SELECT id INTO target FROM scene_scans
      WHERE scene_id = s.id AND anonymous ORDER BY started_at, id LIMIT 1;
  END IF;
  IF target IS NULL THEN
    IF NOT may_insert THEN
      RETURN 0;
    END IF;
    target := coalesce(s.scan_id, gen_random_uuid());
    INSERT INTO scene_scans (id, scene_id, started_at, anonymous)
      VALUES (target, s.id, s.created_at, s.scan_id IS NULL)
      ON CONFLICT (id) DO NOTHING;
    made := 1;
  END IF;
  UPDATE scene_scans v SET
    stopped_at = CASE WHEN ch_stop AND (NOT fill OR v.stopped_at IS NULL)
      THEN s.stopped_at ELSE v.stopped_at END,
    quality = CASE WHEN ch_quality AND (NOT fill OR v.quality IS NULL)
      THEN s.quality ELSE v.quality END,
    build_job_id = CASE WHEN ch_job AND (NOT fill OR v.build_job_id IS NULL)
      THEN s.build_job_id ELSE v.build_job_id END
  WHERE v.id = target;
  -- A legacy phone sensor may predate a repaired visit. Never take a
  -- sensor assigned to a different visit, or attach one across a move.
  UPDATE scene_scans v SET sensor_id = (
    SELECT p.id FROM scene_sensors p
    WHERE p.scene_id = s.id AND p.kind = 'phone' AND NOT p.retired
      AND NOT EXISTS (SELECT FROM scene_scans o WHERE o.sensor_id = p.id)
    ORDER BY p.registered_at,p.id LIMIT 1
  ) WHERE v.id = target AND v.scene_id = s.id AND v.sensor_id IS NULL;
  IF ch_capture THEN
    -- The archive may already belong to another visit. Keep that link.
    UPDATE scene_scans v SET capture_id = s.capture_id
      WHERE v.id = target AND (NOT fill OR v.capture_id IS NULL)
        AND NOT EXISTS (SELECT FROM scene_scans o WHERE o.capture_id = s.capture_id);
  END IF;
  RETURN made;
EXCEPTION WHEN OTHERS THEN
  RAISE WARNING 'legacy scene % not mirrored (%)', s.id, SQLSTATE;
  RETURN 0;
END $$;

CREATE FUNCTION hex_sync_legacy_scan() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE
  ch_stop boolean := NEW.stopped_at IS NOT NULL;
  ch_quality boolean := NEW.quality IS NOT NULL;
  ch_job boolean := NEW.build_job_id IS NOT NULL;
  ch_capture boolean := NEW.capture_id IS NOT NULL;
  ch_scan boolean := NEW.scan_id IS NOT NULL;
BEGIN
  IF TG_OP = 'UPDATE' THEN
    -- Only what this statement changed to a value. ON DELETE SET NULL is not a write.
    ch_stop := ch_stop AND NEW.stopped_at IS DISTINCT FROM OLD.stopped_at;
    ch_quality := ch_quality AND NEW.quality IS DISTINCT FROM OLD.quality;
    ch_job := ch_job AND NEW.build_job_id IS DISTINCT FROM OLD.build_job_id;
    ch_capture := ch_capture AND NEW.capture_id IS DISTINCT FROM OLD.capture_id;
    ch_scan := ch_scan AND NEW.scan_id IS DISTINCT FROM OLD.scan_id;
  END IF;
  IF ch_stop OR ch_quality OR ch_job OR ch_capture OR ch_scan THEN
    PERFORM hex_legacy_apply(NEW, ch_stop, ch_quality, ch_job, ch_capture, false, true);
  END IF;
  RETURN NULL;
END $$;

CREATE TRIGGER scenes_legacy_sync
  AFTER INSERT OR UPDATE OF scan_id, stopped_at, quality, build_job_id, capture_id ON scenes
  FOR EACH ROW EXECUTE FUNCTION hex_sync_legacy_scan();

-- On an old writer the sensor insert follows the scene insert.
CREATE FUNCTION hex_legacy_sensor() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  -- Wait for new writers to assign their sensor to their own visit first.
  UPDATE scene_scans v SET sensor_id = NEW.id FROM scenes s
    WHERE s.id = NEW.scene_id AND v.id = s.scan_id
      AND v.scene_id = s.id AND v.sensor_id IS NULL
      AND EXISTS (SELECT FROM scene_sensors p WHERE p.id=NEW.id AND p.scene_id=s.id)
      AND NOT EXISTS (SELECT FROM scene_scans o WHERE o.sensor_id=NEW.id);
  RETURN NULL;
END $$;
CREATE CONSTRAINT TRIGGER legacy_sensor_sync AFTER INSERT ON scene_sensors
  DEFERRABLE INITIALLY DEFERRED
  FOR EACH ROW WHEN (NEW.kind = 'phone' AND NOT NEW.retired)
  EXECUTE FUNCTION hex_legacy_sensor();

-- A purged visit is intentional. Retire its old writer fields too, or
-- reconciliation could recreate it without the original deletion timestamp.
CREATE FUNCTION hex_forget_legacy_scan() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
  UPDATE scenes SET scan_id=NULL, stopped_at=NULL, quality=NULL, build_job_id=NULL,
                    capture_id=NULL
    WHERE scan_id=OLD.id OR (scan_id IS NULL AND capture_id=OLD.capture_id);
  RETURN NULL;
END $$;
CREATE TRIGGER legacy_scan_purged AFTER DELETE ON scene_scans
  FOR EACH ROW EXECUTE FUNCTION hex_forget_legacy_scan();

-- Idempotent repair. Creates rows only for visits with a known id, so a visit
-- new code moved out of an anonymous room is never recreated as a ghost.
CREATE FUNCTION hex_reconcile_legacy_scans() RETURNS integer LANGUAGE plpgsql AS $$
DECLARE
  s scenes;
  made integer := 0;
BEGIN
  FOR s IN SELECT * FROM scenes WHERE scan_id IS NOT NULL OR capture_id IS NOT NULL
      OR stopped_at IS NOT NULL OR quality IS NOT NULL OR build_job_id IS NOT NULL LOOP
    made := made + hex_legacy_apply(s, s.stopped_at IS NOT NULL, s.quality IS NOT NULL,
      s.build_job_id IS NOT NULL, s.capture_id IS NOT NULL, true, s.scan_id IS NOT NULL);
  END LOOP;
  RETURN made;
END $$;
"""

DROP_SYNC = """
DROP TRIGGER IF EXISTS legacy_scan_purged ON scene_scans;
DROP FUNCTION IF EXISTS hex_forget_legacy_scan();
DROP TRIGGER IF EXISTS legacy_sensor_sync ON scene_sensors;
DROP FUNCTION IF EXISTS hex_legacy_sensor();
DROP TRIGGER IF EXISTS scenes_legacy_sync ON scenes;
DROP FUNCTION IF EXISTS hex_reconcile_legacy_scans();
DROP FUNCTION IF EXISTS hex_sync_legacy_scan();
DROP FUNCTION IF EXISTS hex_legacy_apply(scenes, boolean, boolean, boolean, boolean, boolean, boolean);
"""

# What the pre-0043 schema has no column for.
LOSSY = {
    "a place with more than one visit": (
        "SELECT EXISTS (SELECT FROM scene_scans GROUP BY scene_id HAVING count(*) > 1)"
    ),
    "a registered or moved visit": (
        "SELECT EXISTS (SELECT FROM scene_scans WHERE pose <> '[0,0,0,0,0,0,1]'::jsonb"
        " OR result <> 'new' OR method <> 'origin' OR seed IS NOT NULL"
        " OR residuals <> '{}'::jsonb)"
    ),
    "a place centre": "SELECT EXISTS (SELECT FROM scenes WHERE centre IS NOT NULL)",
}


def refuse_lossy() -> None:
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") == "1":
        return
    bind = op.get_bind()
    lost = [what for what, query in LOSSY.items() if bind.execute(sa.text(query)).scalar()]
    if lost:
        raise RuntimeError(
            "0043 downgrade would discard " + ", ".join(lost) + ". Restore from a backup, "
            "or set HEX_ALLOW_LOSSY_DOWNGRADE=1 to accept the loss."
        )


def downgrade() -> None:
    refuse_lossy()
    op.execute(DROP_SYNC)
    # The old schema cannot express a shared room. Keep the history on its
    # original UUID and give additional archives their own old-style scenes.
    op.execute("""
    CREATE TEMP TABLE split_scans ON COMMIT DROP AS
      SELECT *, row_number() OVER (PARTITION BY scene_id ORDER BY started_at,id) AS n,
        gen_random_uuid() AS split_id FROM scene_scans;
    -- Release legacy unique IDs before restoring a moved scan to its new scene.
    -- Leave old-machine inserts that have no corresponding scan intact.
    UPDATE scenes SET scan_id=NULL, stopped_at=NULL, quality=NULL, build_job_id=NULL, capture_id=NULL
      WHERE scan_id IN (SELECT id FROM split_scans)
         OR capture_id IN (SELECT capture_id FROM split_scans);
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
