"""Share place codes and keep one revocable Windows credential per place."""

import os

import sqlalchemy as sa

from alembic import op

revision = "0049_tapo_bridge"
down_revision = "0048_live_gpu_budget"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE place_pairings ADD COLUMN kind varchar(6) NOT NULL DEFAULT 'phone'
            CONSTRAINT place_pairings_kind CHECK (kind IN ('phone', 'bridge'));
        CREATE TABLE tapo_bridges (
            scene_id uuid PRIMARY KEY REFERENCES scenes(id) ON DELETE CASCADE,
            token_hash varchar(64) NOT NULL UNIQUE
        );
        ALTER TABLE scene_sensors ADD COLUMN bridge_slot integer;
        CREATE UNIQUE INDEX tapo_active_slot ON scene_sensors (scene_id, bridge_slot)
            WHERE NOT retired AND bridge_slot IS NOT NULL;
    """)


def downgrade() -> None:
    # Exclude issuers and exchanges through the guard and removal of kind.
    op.execute("LOCK TABLE place_pairings, tapo_bridges, scene_sensors IN ACCESS EXCLUSIVE MODE")
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("""
            SELECT EXISTS (SELECT FROM tapo_bridges) OR EXISTS (
                SELECT FROM place_pairings
                WHERE kind = 'bridge' AND redeemed_at IS NULL AND expires_at > now())
        """)
    ):
        raise RuntimeError("0049 downgrade would revoke live bridge credentials or codes")
    # Never leave a bridge code redeemable as a phone code, or unmanaged slots active.
    op.execute("""
        DELETE FROM place_pairings WHERE kind = 'bridge';
        ALTER TABLE place_pairings DROP COLUMN kind;
        UPDATE scene_sensors SET retired = true, retired_at = now()
            WHERE bridge_slot IS NOT NULL AND NOT retired;
        ALTER TABLE scene_sensors DROP COLUMN bridge_slot;
        DROP TABLE tapo_bridges;
    """)
