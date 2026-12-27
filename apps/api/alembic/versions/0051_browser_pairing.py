"""Keep durable device-place grants separate from disposable pairing codes."""

import os

import sqlalchemy as sa

from alembic import op

revision = "0051_browser_pairing"
down_revision = "0050_agent_enabled"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
        CREATE TABLE phone_places (
            device_hash varchar(64) NOT NULL,
            scene_id uuid REFERENCES scenes(id) ON DELETE CASCADE,
            paired boolean NOT NULL,
            PRIMARY KEY(device_hash, scene_id)
        );
        INSERT INTO phone_places
            SELECT DISTINCT device_hash, scene_id, true FROM place_pairings
            WHERE kind='phone' AND redeemed_at IS NOT NULL AND device_hash IS NOT NULL;
        CREATE TABLE browser_sessions (
            id uuid PRIMARY KEY,
            code_hash varchar(64) UNIQUE,
            poll_hash varchar(64) UNIQUE,
            device_hash varchar(64),
            token_hash varchar(64) UNIQUE,
            label varchar(64) NOT NULL,
            expires_at timestamptz NOT NULL,
            issued_at timestamptz
        );
        CREATE INDEX ix_browser_sessions_expires_at ON browser_sessions(expires_at);
    """)


def downgrade() -> None:
    op.execute("LOCK TABLE browser_sessions, phone_places IN ACCESS EXCLUSIVE MODE")
    if os.environ.get("HEX_ALLOW_LOSSY_DOWNGRADE") != "1" and op.get_bind().scalar(
        sa.text("SELECT EXISTS (SELECT FROM browser_sessions WHERE token_hash IS NOT NULL)")
    ):
        raise RuntimeError("0051 downgrade would revoke browser credentials")
    op.drop_table("browser_sessions")
    op.drop_table("phone_places")
