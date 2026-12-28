"""Customer runs of the modeling agent, their cost to us, and paid build credits.

docs/agent-customers.md. Every route ends in `propose_model`; these rows never hold
model content, logins or keys, only ids, states and money.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow

#: A run in one of these is the place's only live run (uq_agent_runs_live).
LIVE_STATUSES = ("queued", "starting", "running")


class AgentCredit(UUIDPrimaryKeyMixin, Base):
    """One build we run for a customer, whichever way it was paid for."""

    __tablename__ = "agent_credits"
    __table_args__ = (
        # A payment provider that reports the same purchase twice adds one credit.
        UniqueConstraint("source", "reference", name="uq_agent_credits_reference"),
        CheckConstraint("source IN ('plan','purchase','grant')", name="agent_credit_source"),
        CheckConstraint(
            "state IN ('available','held','spent','revoked')", name="agent_credit_state"
        ),
        Index("agent_credits_owner", "owner_id", "state"),
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    source: Mapped[str] = mapped_column(String(16))
    reference: Mapped[str] = mapped_column(String(128))
    state: Mapped[str] = mapped_column(String(16), default="available")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentRun(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "agent_runs"
    __table_args__ = (
        CheckConstraint("route IN ('ours','claude','computer')", name="agent_run_route"),
        CheckConstraint(
            "status IN ('queued','starting','running','paused','done','failed','cancelled')",
            name="agent_run_status",
        ),
        CheckConstraint("cap_microusd >= 0", name="agent_run_cap"),
        # Someone's own AI plan is never something we charge for.
        CheckConstraint("credit_id IS NULL OR route = 'ours'", name="agent_run_credit_route"),
        Index("agent_runs_scene", "scene_id", "created_at"),
        Index("agent_runs_owner", "owner_id", "created_at"),
        Index(
            "uq_agent_runs_live",
            "scene_id",
            unique=True,
            postgresql_where=text("status IN ('queued','starting','running')"),
        ),
        Index(
            "uq_agent_runs_credit",
            "credit_id",
            unique=True,
            postgresql_where=text(
                "credit_id IS NOT NULL AND status IN ('queued','starting','running','paused')"
            ),
        ),
    )

    scene_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    route: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="queued")
    #: Why it stopped or waits: a RunReason (schemas/agent_run.py).
    reason: Mapped[str | None] = mapped_column(String(32))
    cap_microusd: Mapped[int] = mapped_column(BigInteger)
    key_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("place_keys.id", ondelete="SET NULL")
    )
    credit_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_credits.id", ondelete="SET NULL")
    )
    #: The yes this run started under.
    consent_seq: Mapped[int | None] = mapped_column(
        BigInteger, ForeignKey("agent_consents.seq", ondelete="SET NULL")
    )
    sandbox_id: Mapped[str | None] = mapped_column(String(128))
    #: The saved work folder. Never a login: see the design's route `claude`.
    save_key: Mapped[str | None] = mapped_column(String(512))
    first_version: Mapped[int | None] = mapped_column(Integer)
    last_version: Mapped[int | None] = mapped_column(Integer)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentCharge(UUIDPrimaryKeyMixin, Base):
    """One paid call or stretch of machine time, reserved at its worst case before it starts."""

    __tablename__ = "agent_charges"
    __table_args__ = (
        CheckConstraint("kind IN ('model','machine','judge')", name="agent_charge_kind"),
        CheckConstraint("state IN ('reserved','settled','unknown')", name="agent_charge_state"),
        CheckConstraint(
            "reserved_microusd >= 0 AND (actual_microusd IS NULL OR actual_microusd >= 0)",
            name="agent_charge_amounts",
        ),
        CheckConstraint(
            "(state = 'settled') = (actual_microusd IS NOT NULL)", name="agent_charge_settled"
        ),
        Index("agent_charges_run", "run_id"),
        Index("agent_charges_at", "at"),
    )

    # Kept when the place goes, so deleting one can't reset the day's total.
    run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="SET NULL")
    )
    scene_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("scenes.id", ondelete="SET NULL"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    kind: Mapped[str] = mapped_column(String(16))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str | None] = mapped_column(String(64))
    units: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    reserved_microusd: Mapped[int] = mapped_column(BigInteger)
    actual_microusd: Mapped[int | None] = mapped_column(BigInteger)
    #: `unknown`: the call's outcome was lost, so the whole reservation counts.
    state: Mapped[str] = mapped_column(String(16), default="reserved")
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
