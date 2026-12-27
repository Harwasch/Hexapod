"""New places start with the modeling agent off, and every switch records consent.

Legal requirement B1: the agent stays off until the person says yes. Existing places
keep their current switch; only the column default changes, which also covers older
machines and raw writers that insert places without naming the column.
"""

import sqlalchemy as sa

from alembic import op

revision = "0061_agent_consent"
down_revision = "0060_mcp_tools"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.alter_column("scenes", "agent_enabled", server_default=sa.false())
    op.create_table(
        "agent_consents",
        sa.Column("seq", sa.BigInteger(), sa.Identity(), primary_key=True),
        sa.Column(
            "scene_id", sa.Uuid(), sa.ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("actor_kind", sa.String(32), nullable=False),
        sa.Column("actor_id", sa.Uuid()),
        sa.Column("source", sa.String(16), nullable=False),
    )
    op.create_index("agent_consents_scene", "agent_consents", ["scene_id", "seq"])


def downgrade() -> None:
    op.drop_index("agent_consents_scene", table_name="agent_consents")
    op.drop_table("agent_consents")
    op.alter_column("scenes", "agent_enabled", server_default=sa.true())
