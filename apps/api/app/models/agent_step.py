"""One row per modeling step: the runner's lease steps and every MCP tool call.

Append-only, so a tool call never rewrites the place's whole agent record and two API
machines never race on it. `GET /scenes/{id}/agent` reads the newest 50 in one query.
"""

from datetime import datetime
from typing import Any
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Index, String
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow


class AgentStep(Base):
    __tablename__ = "agent_steps"
    __table_args__ = (Index("agent_steps_scene", "scene_id", "seq"),)
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), default=utcnow)
    action: Mapped[str] = mapped_column(String(32))
    tool: Mapped[str | None] = mapped_column(String(64))
    note: Mapped[str | None] = mapped_column(String(160))
    cost_cents: Mapped[int] = mapped_column(default=0)
    # The place key that made an MCP call; null for the runner and the owner.
    key_id: Mapped[UUID | None] = mapped_column()
    # The runner's own step fields (lease, reason, reserveCents, scheduleSeconds).
    data: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
