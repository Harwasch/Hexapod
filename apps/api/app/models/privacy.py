from datetime import datetime
from uuid import UUID

from sqlalchemy import BigInteger, DateTime, ForeignKey, Identity, Index, String, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.dialects.postgresql import UUID as PGUUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow


class Consent(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "consents"
    __table_args__ = tuple(
        Index(
            f"current_{who}_consent",
            f"{who}_id",
            "document",
            unique=True,
            postgresql_where=text("withdrawn_at IS NULL"),
        )
        for who in ("person", "guest")
    )
    person_id: Mapped[UUID | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    guest_id: Mapped[UUID | None] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    guest_capture_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("captures.id", ondelete="CASCADE")
    )
    document: Mapped[str] = mapped_column(String(64))
    version: Mapped[str] = mapped_column(String(64))
    surface: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    withdrawn_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AgentPermission(Base):
    __tablename__ = "agent_permissions"
    scene_id: Mapped[UUID] = mapped_column(
        ForeignKey("scenes.id", ondelete="CASCADE"), primary_key=True
    )
    purpose: Mapped[str] = mapped_column(String(16), primary_key=True)
    consent_id: Mapped[UUID] = mapped_column(ForeignKey("consents.id", ondelete="CASCADE"))


class DataExport(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "data_exports"
    person_id: Mapped[UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), unique=True
    )
    # A founder link can remove the home before private files have been swept.
    account_id: Mapped[UUID]
    state: Mapped[str] = mapped_column(String(16), default="Preparing")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    parts: Mapped[list[UUID]] = mapped_column(ARRAY(PGUUID), default=list)

    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunPermission(Base):
    __tablename__ = "run_permissions"
    run_id: Mapped[UUID] = mapped_column(
        ForeignKey("agent_runs.id", ondelete="CASCADE"), primary_key=True
    )
    consent_id: Mapped[UUID] = mapped_column(ForeignKey("consents.id", ondelete="CASCADE"))


class AccountErasure(Base):
    __tablename__ = "account_erasures"
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), unique=True
    )
    first_failure: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    subject: Mapped[str] = mapped_column(String(512))
    email: Mapped[str | None] = mapped_column(String(320))
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_try: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Notice(Base):
    __tablename__ = "deletion_notices"
    id: Mapped[int] = mapped_column(BigInteger, Identity(always=True), primary_key=True)
    email: Mapped[str] = mapped_column(String(320))
    event: Mapped[str] = mapped_column(String(16))
    attempts: Mapped[int] = mapped_column(default=0, server_default="0")
    next_try: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class ExpiredPrincipal(Base):
    __tablename__ = "expired_principals"
    principal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    until_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
