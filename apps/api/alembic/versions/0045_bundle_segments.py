"""Archive members uploaded while a scan is still recording."""

import os

import sqlalchemy as sa

from alembic import op

revision = "0045_bundle_segments"
down_revision = "0044_live_r13"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive. Keyed by bundle (scan) id: the capture row is created only after Stop.
    op.execute("""
    CREATE TABLE bundle_segments (
      id uuid PRIMARY KEY,
      bundle_id uuid NOT NULL,
      device_hash varchar(64),
      storage_key varchar(1024) NOT NULL UNIQUE,
      bytes bigint NOT NULL,
      members jsonb NOT NULL,
      promised boolean NOT NULL DEFAULT false,
      status upload_status NOT NULL,
      upload_id varchar(1024),
      created_at timestamptz NOT NULL DEFAULT now(),
      updated_at timestamptz NOT NULL DEFAULT now());
    CREATE INDEX unused_bundle_segments ON bundle_segments(updated_at) WHERE NOT promised;
    CREATE INDEX ix_bundle_segments_bundle_id ON bundle_segments(bundle_id);
    """)


def downgrade() -> None:
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM bundle_segments)")
    ):
        raise RuntimeError("0045 downgrade would discard live segment references")
    op.execute("DROP TABLE bundle_segments;")
