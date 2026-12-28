"""Runs of the modeling agent for customers, what each costs us, and paid build credits.

docs/agent-customers.md. Money is integer micro-dollars. One credit is one build we run;
runs on a person's own Claude or ChatGPT plan never take one.
"""

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import JSONB

from alembic import op

revision = "0065_agent_runs"
down_revision = "0064_sensor_presence"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Each route sends the photos somewhere different, so a yes names its route and text.
    op.add_column("agent_consents", sa.Column("route", sa.String(16)))
    op.add_column("agent_consents", sa.Column("text_version", sa.Integer()))
    op.create_check_constraint(
        "ck_agent_consents_route",
        "agent_consents",
        "(route IS NULL) = (text_version IS NULL)"
        " AND (route IS NULL OR (enabled AND route IN ('ours', 'claude', 'computer')))",
    )
    op.create_table(
        "agent_credits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("reference", sa.String(128), nullable=False),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("source", "reference", name="uq_agent_credits_reference"),
        sa.CheckConstraint("source IN ('plan','purchase','grant')", name="agent_credit_source"),
        sa.CheckConstraint(
            "state IN ('available','held','spent','revoked')", name="agent_credit_state"
        ),
    )
    op.create_index("agent_credits_owner", "agent_credits", ["owner_id", "state"])
    op.create_table(
        "agent_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "scene_id", sa.Uuid(), sa.ForeignKey("scenes.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column(
            "owner_id", sa.Uuid(), sa.ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
        ),
        sa.Column("route", sa.String(16), nullable=False),
        sa.Column("status", sa.String(16), nullable=False),
        sa.Column("reason", sa.String(32)),
        sa.Column("cap_microusd", sa.BigInteger(), nullable=False),
        sa.Column("key_id", sa.Uuid(), sa.ForeignKey("place_keys.id", ondelete="SET NULL")),
        sa.Column("credit_id", sa.Uuid(), sa.ForeignKey("agent_credits.id", ondelete="SET NULL")),
        sa.Column(
            "consent_seq",
            sa.BigInteger(),
            sa.ForeignKey("agent_consents.seq", ondelete="SET NULL"),
        ),
        sa.Column("sandbox_id", sa.String(128)),
        sa.Column("save_key", sa.String(512)),
        sa.Column("first_version", sa.Integer()),
        sa.Column("last_version", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("heartbeat_at", sa.DateTime(timezone=True)),
        sa.Column("ended_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("route IN ('ours','claude','computer')", name="agent_run_route"),
        sa.CheckConstraint(
            "status IN ('queued','starting','running','paused','done','failed','cancelled')",
            name="agent_run_status",
        ),
        sa.CheckConstraint("cap_microusd >= 0", name="agent_run_cap"),
        sa.CheckConstraint("credit_id IS NULL OR route = 'ours'", name="agent_run_credit_route"),
    )
    op.create_index("agent_runs_scene", "agent_runs", ["scene_id", "created_at"])
    op.create_index("agent_runs_owner", "agent_runs", ["owner_id", "created_at"])
    live = sa.text("status IN ('queued','starting','running')")
    op.create_index(
        "uq_agent_runs_live", "agent_runs", ["scene_id"], unique=True, postgresql_where=live
    )
    op.create_index(
        "uq_agent_runs_credit",
        "agent_runs",
        ["credit_id"],
        unique=True,
        postgresql_where=sa.text(
            "credit_id IS NOT NULL AND status IN ('queued','starting','running','paused')"
        ),
    )
    op.create_table(
        "agent_charges",
        sa.Column("id", sa.Uuid(), primary_key=True),
        # The day's spend outlives a deleted place or account, so these ids are cleared, not
        # cascaded. The row holds no content.
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("agent_runs.id", ondelete="SET NULL")),
        sa.Column("scene_id", sa.Uuid(), sa.ForeignKey("scenes.id", ondelete="SET NULL")),
        sa.Column("at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("kind", sa.String(16), nullable=False),
        sa.Column("provider", sa.String(32), nullable=False),
        sa.Column("model", sa.String(64)),
        sa.Column("units", JSONB(), nullable=False),
        sa.Column("reserved_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_microusd", sa.BigInteger()),
        sa.Column("state", sa.String(16), nullable=False),
        sa.Column("settled_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint("kind IN ('model','machine','judge')", name="agent_charge_kind"),
        sa.CheckConstraint("state IN ('reserved','settled','unknown')", name="agent_charge_state"),
        sa.CheckConstraint(
            "reserved_microusd >= 0 AND (actual_microusd IS NULL OR actual_microusd >= 0)",
            name="agent_charge_amounts",
        ),
        sa.CheckConstraint(
            "(state = 'settled') = (actual_microusd IS NOT NULL)", name="agent_charge_settled"
        ),
    )
    op.create_index("agent_charges_run", "agent_charges", ["run_id"])
    op.create_index("agent_charges_at", "agent_charges", ["at"])


def downgrade() -> None:
    op.drop_table("agent_charges")
    op.drop_table("agent_runs")
    op.drop_table("agent_credits")
    op.drop_constraint("ck_agent_consents_route", "agent_consents")
    op.drop_column("agent_consents", "text_version")
    op.drop_column("agent_consents", "route")
