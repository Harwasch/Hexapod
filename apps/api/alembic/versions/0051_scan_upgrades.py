"""Stage a paid rebuild separately from the current Fast result."""

import os

import sqlalchemy as sa

from alembic import op

revision = "0051_scan_upgrades"
down_revision = "0050_browser_pairing"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE scene_scans
          ADD COLUMN upgrade_quality varchar,
          ADD COLUMN upgrade_job_id uuid REFERENCES jobs(id)
            ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
        CREATE UNIQUE INDEX ix_scene_scans_upgrade_job_id ON scene_scans(upgrade_job_id);
        CREATE FUNCTION complete_scan_upgrade() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          UPDATE scene_scans SET quality = upgrade_quality, build_job_id = NEW.id,
              upgrade_quality = NULL, upgrade_job_id = NULL
            WHERE upgrade_job_id = NEW.id AND capture_id = NEW.capture_id
              AND quality = 'fast' AND upgrade_quality IN ('high', 'max');
          RETURN NEW;
        END;
        $$;
        CREATE TRIGGER complete_scan_upgrade AFTER UPDATE OF status ON jobs
            FOR EACH ROW WHEN (NEW.status = 'complete' AND OLD.status <> 'complete')
            EXECUTE FUNCTION complete_scan_upgrade();
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE scene_scans IN ACCESS EXCLUSIVE MODE")
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM scene_scans WHERE upgrade_job_id IS NOT NULL)")
    ):
        raise RuntimeError("0051 downgrade would detach a pending rebuild")
    op.execute(
        "DROP TRIGGER IF EXISTS complete_scan_upgrade ON jobs; DROP FUNCTION IF EXISTS complete_scan_upgrade()"
    )
    op.execute("ALTER TABLE scene_scans DROP COLUMN upgrade_job_id, DROP COLUMN upgrade_quality")
