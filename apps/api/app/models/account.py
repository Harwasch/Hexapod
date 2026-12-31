"""Customer accounts and what hangs off them: owners, place keys, support access, receipts.

Every place (`scenes`), upload (`captures`) and site has an `owner_id`. Rows made before
customer sign-in belong to the founder account (FOUNDER_ACCOUNT_ID), which today's
operator token, phone key and paired browsers all act as.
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
    SmallInteger,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, UUIDPrimaryKeyMixin, utcnow

#: Owner of every row that existed before customer sign-in (migration 0057).
FOUNDER_ACCOUNT_ID = uuid.UUID("00000000-0000-0000-0000-00000000f001")

#: Holds visitors' scans until they sign up or the scan expires (services/guest_scans.py).
#: Nobody signs in as it: a guest place opens only with its own place key (migration 0068).
GUEST_ACCOUNT_ID = uuid.UUID("00000000-0000-0000-0000-00000000f002")


class Account(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "accounts"
    __table_args__ = tuple(
        Index(
            f"billing_customer_{mode}",
            text(f"((billing_state -> '{mode}'::text) ->> 'customer'::text)"),
            unique=True,
        )
        for mode in ("test", "live")
    )
    name: Mapped[str] = mapped_column(String(100), server_default="Personal")
    kind: Mapped[str] = mapped_column(String(16), server_default="personal")
    settings: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    suspended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sweep_requested: Mapped[bool] = mapped_column(server_default="false")
    owner_required: Mapped[bool] = mapped_column(server_default="false")
    suspension_reason: Mapped[str | None] = mapped_column(Text)
    billing_state: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default="{}")
    plan: Mapped[str] = mapped_column(String(64), server_default="default")

    #: sha256(issuer NUL subject), as app.services.identity.principal_id. Null for the
    #: founder until a principal is linked to it (FOUNDER_PRINCIPAL_ID).
    principal_id: Mapped[str | None] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(320))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: When the customer said they are at least `age_minimum` (CUSTOMER_MIN_AGE then).
    #: Until then the account reaches only /me (api/gate.py).
    age_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    age_minimum: Mapped[int | None] = mapped_column(SmallInteger)


class UsageEvent(Base):
    """One costly thing a customer started (a build, a scan), for the daily caps."""

    __tablename__ = "usage_events"
    person_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL")
    )
    __table_args__ = (
        Index("usage_events_owner", "owner_id", "kind", "at"),
        Index("usage_person", "person_id", "kind", "at"),
    )

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE")
    )
    kind: Mapped[str] = mapped_column(String(16))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)


class PlaceKey(UUIDPrimaryKeyMixin, Base):
    """A bearer key for one place and a few scopes (Simulator tools, a build machine).

    Only a SHA-256 of the key is stored; the key itself is shown once when issued.
    """

    __tablename__ = "place_keys"
    service_issued: Mapped[bool] = mapped_column(server_default="false")
    issued_by: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("people.id", ondelete="SET NULL")
    )

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    scene_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scenes.id", ondelete="CASCADE"), index=True
    )
    key_hash: Mapped[str] = mapped_column(String(64), unique=True)
    label: Mapped[str] = mapped_column(String(80))
    scopes: Mapped[list[str]] = mapped_column(ARRAY(String(32)))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SupportGrant(UUIDPrimaryKeyMixin, Base):
    """An owner's yes for us to open one of their places, until it expires or is withdrawn."""

    __tablename__ = "support_grants"
    __table_args__ = (Index("support_grants_live", "scene_id", "expires_at"),)

    owner_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE")
    )
    scene_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("scenes.id", ondelete="CASCADE")
    )
    reason: Mapped[str] = mapped_column(String(200))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccessLog(Base):
    """Each time we (not the owner) opened a customer's place, under a support grant."""

    __tablename__ = "access_log"
    __table_args__ = (Index("access_log_owner", "owner_id", "at"),)

    id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    scene_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    grant_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    credential: Mapped[str] = mapped_column(String(16))
    method: Mapped[str] = mapped_column(String(8))
    path: Mapped[str] = mapped_column(Text)


class DeletionReceipt(UUIDPrimaryKeyMixin, Base):
    """Proof that a place's or account's data is gone: what was removed, and when backups age out.

    Kept after the place itself is purged, so it names ids only, never content.
    """

    __tablename__ = "deletion_receipts"

    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    subject: Mapped[str] = mapped_column(String(16))  # "place" | "account"
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    requested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    #: Rows and objects removed, by kind, plus objects still found afterwards (must be 0).
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB, default=dict)
    # Internal retry work, cleared as soon as storage confirms erasure.
    pending_storage: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB(none_as_null=True), deferred=True
    )
    #: When the last database backup holding this data expires.
    backups_clear_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class RetentionPass(Base):
    """The one row that says when the retention purge last finished, and what it removed."""

    __tablename__ = "retention_passes"
    __table_args__ = (CheckConstraint("id = 1", name="ck_retention_passes_one_row"),)

    id: Mapped[int] = mapped_column(SmallInteger, primary_key=True, autoincrement=False)
    finished_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    counts: Mapped[dict[str, Any]] = mapped_column(JSONB)


class Person(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "people"
    # Last reconciled legacy binding. It must survive deletion of that account.
    legacy_account_id: Mapped[uuid.UUID | None]
    founder_granted: Mapped[bool] = mapped_column(server_default="false")
    founder_checked: Mapped[bool] = mapped_column(server_default="false")
    principal_id: Mapped[str] = mapped_column(String(64), unique=True)
    email: Mapped[str | None] = mapped_column(String(320))
    name: Mapped[str] = mapped_column(String(100), server_default="")
    photo_key: Mapped[str | None] = mapped_column(Text)
    age_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    age_minimum: Mapped[int | None] = mapped_column(SmallInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_account_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("accounts.id", ondelete="SET NULL")
    )


class Membership(Base):
    __tablename__ = "memberships"
    account_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String(16))
    joined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    ownership_notice_id: Mapped[uuid.UUID | None]


class OrganizationInvite(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "organization_invites"
    invited_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    __table_args__ = (UniqueConstraint("account_id", "email"),)
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    email: Mapped[str] = mapped_column(String(320))
    role: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class PlaceShare(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "place_shares"
    __table_args__ = (UniqueConstraint("scene_id", "email"),)
    scene_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("scenes.id", ondelete="CASCADE"))
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    email: Mapped[str | None] = mapped_column(String(320))
    person_id: Mapped[uuid.UUID | None] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    role: Mapped[str] = mapped_column(String(16))
    token_hash: Mapped[str | None] = mapped_column(String(64), unique=True)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("audit_account_id", "account_id", "id"),
        Index(
            "billing_receipt",
            "target_id",
            unique=True,
            postgresql_where=text("action='billing.webhook'"),
        ),
    )
    id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    account_id: Mapped[uuid.UUID]
    actor_kind: Mapped[str] = mapped_column(String(16))
    actor_id: Mapped[uuid.UUID | None]
    action: Mapped[str] = mapped_column(String(64))
    target_id: Mapped[uuid.UUID | None]
    ip: Mapped[str | None] = mapped_column(String(64))
    user_agent: Mapped[str | None] = mapped_column(String(160))
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow)
    detail: Mapped[dict[str, str]] = mapped_column(JSONB, default=dict)


class ShareSession(Base):
    __tablename__ = "share_sessions"
    session_hash: Mapped[str] = mapped_column(String(64), primary_key=True)
    share_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("place_shares.id", ondelete="CASCADE"), index=True
    )


class InviteDelivery(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "invite_deliveries"
    account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("accounts.id", ondelete="CASCADE"))
    sender_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("people.id", ondelete="CASCADE"))
    address_hash: Mapped[str] = mapped_column(String(64))
    sent_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=utcnow, index=True)


class Staff(Base):
    __tablename__ = "staff"
    __table_args__ = (CheckConstraint("role IN ('support','operator','admin')"),)
    person_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("people.id", ondelete="CASCADE"), primary_key=True
    )
    role: Mapped[str] = mapped_column(String(16))
