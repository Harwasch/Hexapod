"""Customer MCP tools: a stub `place_keys` table and append-only agent steps.

Numbered 0060 to stay clear of the branch that ships the real place keys as 0058; it is
renumbered at merge. `place_keys` is created only when it is missing, with the same
columns as the real table, so whichever migration runs first owns it and the other
leaves it alone. Existing runner steps move out of the agent record into `agent_steps`.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0060_mcp_tools"
down_revision = "0059_preview_objects"
branch_labels = None
depends_on = None


def upgrade() -> None:
    if not sa.inspect(op.get_bind()).has_table("place_keys"):
        op.create_table(
            "place_keys",
            sa.Column("id", sa.Uuid(), primary_key=True),
            sa.Column("owner_id", sa.Uuid(), nullable=False),
            sa.Column(
                "scene_id",
                sa.Uuid(),
                sa.ForeignKey("scenes.id", ondelete="CASCADE"),
                nullable=False,
            ),
            sa.Column("key_hash", sa.String(64), nullable=False, unique=True),
            sa.Column("scopes", postgresql.ARRAY(sa.String()), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("expires_at", sa.DateTime(timezone=True)),
            sa.Column("revoked_at", sa.DateTime(timezone=True)),
            sa.Column("last_used_at", sa.DateTime(timezone=True)),
        )
        op.create_index("place_keys_scene", "place_keys", ["scene_id"])
    op.create_table(
        "agent_steps",
        sa.Column("seq", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "scene_id", sa.Uuid(), sa.ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("at", sa.DateTime(timezone=True)),
        sa.Column("action", sa.String(32), nullable=False),
        sa.Column("tool", sa.String(64)),
        sa.Column("note", sa.String(160)),
        sa.Column("cost_cents", sa.Integer(), nullable=False),
        sa.Column("key_id", sa.Uuid()),
        sa.Column("data", postgresql.JSONB(), nullable=False),
    )
    op.create_index("agent_steps_scene", "agent_steps", ["scene_id", "seq"])
    # The record kept its last 32 steps, oldest first and without timestamps.
    op.execute(
        """
        INSERT INTO agent_steps (scene_id, at, action, cost_cents, data)
        SELECT q.scene_id, NULL, step.value->>'action', 0, step.value - 'action'
        FROM scene_library q,
             jsonb_array_elements(COALESCE(q.data->'steps', '[]'::jsonb))
                 WITH ORDINALITY AS step(value, n)
        WHERE q.kind = 'agent' AND q.key = 'queue' AND q.version = 1
        ORDER BY q.scene_id, step.n
        """
    )
    op.execute(
        "UPDATE scene_library SET data = data - 'steps' "
        "WHERE kind = 'agent' AND key = 'queue' AND version = 1"
    )


def downgrade() -> None:
    op.execute(
        """
        UPDATE scene_library q SET data = q.data || jsonb_build_object('steps', COALESCE((
            SELECT jsonb_agg(s.data || jsonb_build_object('action', s.action) ORDER BY s.seq)
            FROM (
                SELECT * FROM agent_steps
                WHERE scene_id = q.scene_id AND tool IS NULL
                ORDER BY seq DESC LIMIT 32
            ) s
        ), '[]'::jsonb))
        WHERE q.kind = 'agent' AND q.key = 'queue' AND q.version = 1
        """
    )
    op.drop_index("agent_steps_scene", table_name="agent_steps")
    op.drop_table("agent_steps")
    # The stub's table only: the real migration's downgrade owns it once that has run.
    op.drop_index("place_keys_scene", table_name="place_keys")
    op.drop_table("place_keys")
