"""The automatic mesh build, its upload progress and one Make it better job per scan.

`quality = 'auto'` is the build a phone asks for without a choice (photo-mesh, owner
decision 2026-12-25). Older machines during a rolling deploy never write it and read it
only through `SceneScan.quality`, which they type as fast/high/max: they still serve
those scans, they just cannot describe them until they are replaced.

`upload_fraction` is the phone's own count of its bundle upload (the server sees only
part-window requests); `improve_job_id` / `improve_option` the running Make it better;
`phone_session` the AR session facts the phone sends at scan start (place-scenes uses them).
"""

import os

import sqlalchemy as sa

from alembic import op

revision = "0053_auto_mesh"
down_revision = "0052_scan_upgrades"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE scene_scans DROP CONSTRAINT scene_scans_quality_check;
        ALTER TABLE scene_scans ADD CONSTRAINT scene_scans_quality_check
          CHECK (quality IN ('fast', 'high', 'max', 'auto'));
        ALTER TABLE scene_scans
          ADD COLUMN upload_fraction double precision
            CHECK (upload_fraction >= 0 AND upload_fraction <= 1),
          ADD COLUMN upload_reported_at timestamptz,
          ADD COLUMN phone_session jsonb,
          ADD COLUMN improve_option varchar
            CHECK (improve_option IN ('detail', 'texture', 'area')),
          ADD COLUMN improve_job_id uuid REFERENCES jobs(id)
            ON DELETE SET NULL DEFERRABLE INITIALLY DEFERRED;
        CREATE UNIQUE INDEX ix_scene_scans_improve_job_id ON scene_scans(improve_job_id);
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE scene_scans IN ACCESS EXCLUSIVE MODE")
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM scene_scans WHERE quality = 'auto')")
    ):
        raise RuntimeError("0053 downgrade would drop automatic mesh builds")
    op.execute("""
        UPDATE scene_scans SET quality = NULL WHERE quality = 'auto';
        ALTER TABLE scene_scans
          DROP COLUMN improve_job_id, DROP COLUMN improve_option,
          DROP COLUMN upload_reported_at, DROP COLUMN upload_fraction,
          DROP COLUMN phone_session;
        ALTER TABLE scene_scans DROP CONSTRAINT scene_scans_quality_check;
        ALTER TABLE scene_scans ADD CONSTRAINT scene_scans_quality_check
          CHECK (quality IN ('fast', 'high', 'max'));
    """)
