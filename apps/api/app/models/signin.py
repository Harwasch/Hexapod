"""Application side of the sign-in boundary. Credentials live in a separate schema."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    LargeBinary,
    String,
    Text,
    false,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class SigninLink(Base):
    __tablename__ = "signin_links"
    __table_args__ = (
        Index("signin_one_user", "subject", unique=True, postgresql_where=text("hosted")),
        Index("signin_one_person", "person_id", unique=True, postgresql_where=text("hosted")),
        Index("signin_person", "person_id"),
    )
    principal_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    person_id: Mapped[UUID]
    subject: Mapped[str] = mapped_column(Text)
    hosted: Mapped[bool]
    revoked: Mapped[bool] = mapped_column(server_default=false())


class SigninSession(Base):
    __tablename__ = "signin_sessions"
    __table_args__ = (Index("signin_subject", "subject"),)
    sid: Mapped[str] = mapped_column(Text, primary_key=True)
    subject: Mapped[str] = mapped_column(Text)
    login_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    method: Mapped[str] = mapped_column(Text)


class SigninRecovery(Base):
    __tablename__ = "signin_recovery"
    subject: Mapped[str] = mapped_column(Text, primary_key=True)


class SpentSignin(Base):
    """A used proof of a recent sign-in, kept only until the proof expires."""

    __tablename__ = "spent_signins"
    __table_args__ = (Index("spent_signins_expiry", "expires_at"),)
    digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class SigninPolicy(Base):
    __tablename__ = "signin_policy"
    __table_args__ = (
        CheckConstraint(
            "NOT require_company OR (provider IS NOT NULL AND verified_domain IS NOT NULL)"
        ),
    )
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    require_two: Mapped[bool] = mapped_column(server_default=false())
    require_company: Mapped[bool] = mapped_column(server_default=false())
    verified_domain: Mapped[str | None] = mapped_column(Text)
    provider: Mapped[str | None] = mapped_column(Text, unique=True)
    directory: Mapped[str | None] = mapped_column(Text, unique=True)
    entitled_plan: Mapped[str | None] = mapped_column(Text)


class SigninRemoved(Base):
    __tablename__ = "signin_removed"
    account_id: Mapped[UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[UUID] = mapped_column(primary_key=True)
    removed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=text("now()")
    )
