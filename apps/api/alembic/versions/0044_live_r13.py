"""Legacy visit mirroring, device identity, soft deletion, direct joins.

0043 is frozen as deployed (commit 4fcaafce8, 2026-12-20): databases already
stamped 0043 never run it again, so everything added after that release lives
here. A rolling deploy keeps older machines writing the pre-0043 visit columns
on `scenes`. New code never writes them, so a write there is an older machine:
`scenes_legacy_sync` mirrors it into `scene_scans` as it happens.
`hex_reconcile_legacy_scans()` re-applies every identifiable legacy visit
idempotently (fills only what is missing). The upgrade runs it once to pick up
old-writer visits made while 0043 ran without the trigger, and it may be re-run
at any time: `python -m app.scripts.reconcile_legacy_scans`.

The downgrade would drop installation bindings and deletion times, which
also makes trash visible again. It refuses while any exist unless
HEX_ALLOW_LOSSY_DOWNGRADE=1. Going on below 0043 cannot express a shared room,
a registration or a place centre, and the frozen 0043 downgrade has no guard of
its own, so this downgrade also refuses those unless it stops at 0043.
"""

import os

import sqlalchemy as sa

from alembic import context, op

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
    op.execute(SYNC)
    # Old writers ran without the trigger between the 0043 release and now.
    # Repair after the DDL and settle deferred checks: a pending FK check on
    # scene_scans would block any later ALTER in this transaction.
    op.execute("SELECT hex_reconcile_legacy_scans(); SET CONSTRAINTS ALL IMMEDIATE;")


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
LOSSY_0043 = {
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


def stops_at_0043() -> bool:
    try:
        return context.get_revision_argument() == "0043_places"
    except Exception:  # Called directly, outside an Alembic command: assume it goes on.
        return False


def refuse_lossy() -> None:
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") == "1":
        return
    bind = op.get_bind()
    # Take the DDL locks before checking. A phone could otherwise commit a
    # deletion or binding after the SELECT and lose it when the columns drop.
    bind.execute(
        sa.text(
            "LOCK TABLE scenes, scene_scans, scene_sensors, capture_devices IN ACCESS EXCLUSIVE MODE"
        )
    )
    lost = [what for what, query in LOSSY.items() if bind.execute(sa.text(query)).scalar()]
    if lost:
        raise RuntimeError(
            "0044 downgrade would discard " + ", ".join(lost) + " (deleted items would "
            "reappear). Restore from a backup, or set HEX_ALLOW_LOSSY_DOWNGRADE=1."
        )
    if stops_at_0043():
        return
    lost = [what for what, query in LOSSY_0043.items() if bind.execute(sa.text(query)).scalar()]
    if lost:
        raise RuntimeError(
            "0043 downgrade would discard " + ", ".join(lost) + ". Restore from a backup, "
            "downgrade only to 0043_places, or set HEX_ALLOW_LOSSY_DOWNGRADE=1 to accept the loss."
        )


def downgrade() -> None:
    refuse_lossy()
    op.execute("""
    DROP TABLE capture_devices;
    ALTER TABLE scene_sensors DROP COLUMN device_hash;
    DROP INDEX ix_scene_scans_device_hash;
    ALTER TABLE scene_scans DROP COLUMN joined, DROP COLUMN device_hash, DROP COLUMN deleted_at;
    ALTER TABLE scenes DROP COLUMN deleted_at;
    """)
    op.execute(DROP_SYNC)
