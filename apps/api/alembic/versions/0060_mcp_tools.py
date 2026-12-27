"""Append-only agent steps, for the customer MCP tools and the Simulator's step list.

Existing runner steps move out of the agent record into `agent_steps`. The keys these
tools authenticate are 0058's `place_keys`.
"""

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0060_mcp_tools"
down_revision = "0058_place_keys_grants_receipts"
branch_labels = None
depends_on = None


def upgrade() -> None:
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
