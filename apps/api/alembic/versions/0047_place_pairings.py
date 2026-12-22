"""Pairing codes: a laptop shows one, a phone redeems it to join that place."""

import os

import sqlalchemy as sa

from alembic import op

revision = "0047_place_pairings"
down_revision = "0045_bundle_segments"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Additive. Only a hash of each code is kept; rows expire after minutes.
    op.execute("""
    CREATE TABLE place_pairings (
      id uuid PRIMARY KEY,
      scene_id uuid NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
      code_hash varchar(64) NOT NULL UNIQUE,
      created_at timestamptz NOT NULL DEFAULT now(),
      expires_at timestamptz NOT NULL,
      redeemed_at timestamptz,
      device_hash varchar(64));
    CREATE INDEX ix_place_pairings_scene_id ON place_pairings(scene_id);
    """)


def downgrade() -> None:
    # Keep a concurrent issuer from committing between the guard and DROP.
    op.execute("LOCK TABLE place_pairings IN ACCESS EXCLUSIVE MODE")
    # 0049 must handle bridge rows before dropping kind. This guard protects the whole table.
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM place_pairings WHERE expires_at > now())")
    ):
        raise RuntimeError("0047 downgrade would drop live pairing codes")
    op.execute("DROP TABLE place_pairings;")
