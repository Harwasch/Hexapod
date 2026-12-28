"""Every switch of a place's modeling agent, on and off: the owner's consent record.

Legal requirement B1: the agent stays off until the person says yes. A row is kept for
each yes and each withdrawal, never updated, so the record shows who said what and when.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, CheckConstraint, DateTime, ForeignKey, Identity, Index, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, utcnow


class AgentConsent(Base):
    __tablename__ = "agent_consents"
    __table_args__ = (
        Index("agent_consents_scene", "scene_id", "seq"),
        CheckConstraint(
            "(route IS NULL) = (text_version IS NULL)"
            " AND (route IS NULL OR (enabled AND route IN ('ours', 'claude', 'computer')))",
            name="ck_agent_consents_route",
        ),
    )
    seq: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    scene_id: Mapped[UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    enabled: Mapped[bool] = mapped_column()
    # "customer" (a signed-in owner), "owner_token" (our write token, our places), or
    # "open" (a deployment without one: development only, production refuses to start so).
    # actor_id is the account; null only for rows from before accounts and "open".
    actor_kind: Mapped[str] = mapped_column(String(32))
    actor_id: Mapped[UUID | None] = mapped_column()
    # Where the person said it: "simulator", "web" or "api".
    source: Mapped[str] = mapped_column(String(16))
    # A customer run needs a yes to its own route, in the wording shown (its version).
    route: Mapped[str | None] = mapped_column(String(16))
    text_version: Mapped[int | None] = mapped_column()
