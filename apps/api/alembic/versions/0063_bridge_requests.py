"""A bridge can wait for an operator before it knows its place."""

from alembic import op

revision = "0063_bridge_requests"
down_revision = "0062_reports"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        ALTER TABLE place_pairings
            ADD COLUMN request_hash varchar(64) UNIQUE,
            ADD COLUMN requester_hash varchar(64),
            ADD COLUMN computer varchar(64),
            ADD COLUMN word varchar(24),
            ALTER COLUMN scene_id DROP NOT NULL,
            ADD CONSTRAINT pairing_request CHECK (
                (request_hash IS NULL AND scene_id IS NOT NULL) OR
                (request_hash IS NOT NULL AND kind='bridge'
                    AND requester_hash IS NOT NULL AND computer IS NOT NULL AND word IS NOT NULL));
    """)


def downgrade() -> None:
    # Cancel transient browser requests. Issued bridge credentials are independent.
    op.execute("""
        LOCK TABLE place_pairings IN ACCESS EXCLUSIVE MODE;
        DELETE FROM place_pairings WHERE request_hash IS NOT NULL;
        ALTER TABLE place_pairings DROP CONSTRAINT pairing_request,
            ALTER COLUMN scene_id SET NOT NULL,
            DROP COLUMN request_hash, DROP COLUMN requester_hash,
            DROP COLUMN computer, DROP COLUMN word;
    """)
