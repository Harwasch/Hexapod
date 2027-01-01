"""Delivery is injectable. Development prints neither credentials nor addresses."""

import hmac
import logging
import secrets
from base64 import urlsafe_b64encode
from datetime import UTC, timedelta
from typing import Protocol
from uuid import UUID, uuid4

from fastapi import Request
from sqlalchemy import literal_column, select, update
from sqlalchemy.orm import Session
from sqlalchemy.orm.attributes import flag_modified

from app.config import Settings
from app.models.account import Account, Membership, OrganizationInvite, Person, PlaceShare
from app.models.base import utcnow
from app.services import audit, place_keys, usage
from app.services.errors import ConflictError


class OwnershipSender(Protocol):
    def ownership(self, email: str, team_id: UUID) -> None: ...


class Sender(OwnershipSender, Protocol):
    def send(self, email: str, secret: str) -> None: ...
    def share(self, email: str, scene_id: UUID) -> None: ...


class ConsoleSender:
    def share(self, email: str, scene_id: UUID) -> None:
        logging.getLogger(__name__).info("Place share prepared (development)")

    def ownership(self, email: str, team_id: UUID) -> None:
        logging.getLogger(__name__).info("Organization handover prepared (development)")

    def send(self, email: str, secret: str) -> None:
        logging.getLogger(__name__).info("Organization invite prepared (development)")


class DeliveryRefusedError(ConflictError):
    """No message was handed off."""

    def __init__(self, message: str = "Mail unavailable.") -> None:
        super().__init__(message, code="delivery_refused")


class AddressRefusedError(DeliveryRefusedError):
    """The relay permanently rejected this specific recipient."""


class SMTP:
    """A mail service over verified TLS. Delivery failures never include message contents."""

    def __init__(self, settings: Settings) -> None:
        if not settings.invite_smtp_host or not settings.invite_from:
            raise DeliveryRefusedError()
        self.host, self.port = settings.invite_smtp_host, settings.invite_smtp_port
        self.origin, self.site = settings.invite_from, settings.public_web_base
        self.user, self.password = settings.invite_smtp_user, settings.invite_smtp_password

    def send(self, email: str, secret: str) -> None:
        self.deliver(email, "Teloverse invitation", f"{self.site.rstrip('/')}/#invite={secret}")

    def ownership(self, email: str, team_id: UUID) -> None:
        self.deliver(
            email,
            "Teloverse team ownership",
            f"You are now an Owner of the team. {self.site.rstrip('/')}/#team={team_id}",
        )

    def share(self, email: str, scene_id: UUID) -> None:
        self.deliver(
            email,
            "Shared place",
            f"Open in Teloverse: {self.site.rstrip('/')}/scene.html#{scene_id}",
        )

    def deliver(self, email: str, subject: str, body: str) -> None:
        import smtplib
        import ssl
        from email.message import EmailMessage

        if not self.site.startswith("https://"):
            raise DeliveryRefusedError()
        sending = False
        try:
            msg = EmailMessage()
            msg["From"] = self.origin
            msg["To"] = email
            msg["Subject"] = subject
            msg.set_content(body)
            with smtplib.SMTP_SSL(
                self.host, self.port, context=ssl.create_default_context(), timeout=10
            ) as relay:
                if self.user or self.password:
                    if not self.user or not self.password:
                        raise DeliveryRefusedError()
                    relay.login(self.user, self.password.get_secret_value())
                sending = True
                relay.send_message(msg)
        except smtplib.SMTPRecipientsRefused as error:
            code, _ = error.recipients.get(email, (0, b""))
            if 500 <= code < 600:
                raise AddressRefusedError("Invite delivery unavailable.") from None
            raise DeliveryRefusedError() from None
        except (
            smtplib.SMTPSenderRefused,
            smtplib.SMTPDataError,
            smtplib.SMTPHeloError,
            ValueError,
        ):
            raise DeliveryRefusedError() from None
        except OSError:
            if not sending:
                raise DeliveryRefusedError() from None
            raise ConflictError("Delivery unconfirmed.", code="delivery_unknown") from None


def configured(settings: Settings) -> Sender:
    if settings.invite_smtp_host and settings.invite_from:
        return SMTP(settings)
    if settings.is_production:
        raise DeliveryRefusedError()
    return ConsoleSender()


def delivery(request: Request) -> Sender:
    sender: Sender | None = getattr(request.app.state, "invite_sender", None)
    return sender if sender is not None else configured(request.app.state.settings)


INVITE_LIFE = timedelta(days=7)
_LOCAL_KEY = secrets.token_bytes(32)


def _secret(settings: Settings, row: OrganizationInvite) -> str:
    """Reproduce the same link for the same grant without storing the bearer."""
    key = settings.api_write_token.encode() if settings.api_write_token else _LOCAL_KEY
    expiry = row.expires_at.astimezone(UTC).isoformat()
    message = f"teloverse/invite/v1/{row.id}/{row.role}/{expiry}".encode()
    return urlsafe_b64encode(hmac.digest(key, message, "sha256")).decode().rstrip("=")


def commit_grant(db: Session, row: OrganizationInvite | PlaceShare) -> str:
    # A repeat send also owns a distinct row version. A refusal may undo only this version.
    if row not in db.new:
        flag_modified(row, "role")
    db.flush()
    version: str = db.execute(
        select(literal_column("xmin::text")).where(type(row).id == row.id)
    ).scalar_one()
    db.commit()
    return version


def send_invitation(
    request: Request,
    db: Session,
    row: OrganizationInvite,
    role: str,
    actor: UUID,
    *,
    staff: bool = False,
) -> None:
    settings = request.app.state.settings
    with db.no_autoflush:
        usage.reserve_delivery(db, settings, row.account_id, actor, place_keys.digest(row.email))
    previous = None
    if row.id:
        previous = (row.role, row.invited_by, row.token_hash, row.expires_at)
    else:
        row.id = uuid4()
    if not previous or row.role != role or row.expires_at <= utcnow():
        row.expires_at = utcnow() + INVITE_LIFE
    row.role = role
    if not staff:
        row.invited_by = actor
    secret = _secret(settings, row)
    row.token_hash = place_keys.digest(secret)
    org, target, email = row.account_id, row.id, row.email
    version = commit_grant(db, row)
    try:
        sender = delivery(request)
        if isinstance(sender, ConsoleSender):
            raise DeliveryRefusedError()
        sender.send(email, secret)
    except DeliveryRefusedError:
        current = db.scalar(
            select(OrganizationInvite)
            .where(OrganizationInvite.id == target, literal_column("xmin::text") == version)
            .with_for_update()
        )
        if current:
            if previous:
                current.role, current.invited_by, current.token_hash, current.expires_at = previous
            else:
                db.delete(current)
        db.commit()
        raise
    except (ConflictError, OSError):
        unknown: ConflictError | None = ConflictError(
            "Delivery unconfirmed.", code="delivery_unknown"
        )
    else:
        unknown = None
    if not staff:
        # It may have arrived, so the log has it either way.
        audit.record(db, org, "invite.sent", target, role=role)
        db.commit()
    if unknown:
        raise unknown


def notify_owners(db: Session, settings: Settings, request: Request, notices: list[UUID]) -> None:
    """Handover already committed. Even a failed acknowledgement leaves a retry."""
    try:
        retry_ownership(db, settings, delivery(request), notices)
    except Exception:
        db.rollback()
        logging.getLogger(__name__).warning("Ownership notice pending")


def retry_ownership(
    db: Session, settings: Settings, sender: OwnershipSender, notices: list[UUID] | None = None
) -> int:
    """Use a dedicated session after commit. Only retain a marker, never an address."""
    if not settings.organizations or isinstance(sender, ConsoleSender):
        return 0
    stmt = (
        select(Membership.ownership_notice_id, Membership.account_id, Person.id, Person.email)
        .join(Person, Person.id == Membership.person_id)
        .join(Account, Account.id == Membership.account_id)
        .where(
            Membership.ownership_notice_id.is_not(None),
            Membership.role == "owner",
            Account.deleted_at.is_(None),
            Person.deleted_at.is_(None),
            Person.email.is_not(None),
        )
        .order_by(Membership.account_id, Membership.person_id)
    )
    if notices is not None:
        stmt = stmt.where(Membership.ownership_notice_id.in_(notices))
    pending = db.execute(stmt).all()
    db.commit()
    sent = 0
    for notice, team_id, recipient, email in pending:
        if not email:
            continue
        try:
            sender.ownership(email, team_id)
        except Exception:
            logging.getLogger(__name__).warning("Ownership notice pending")
            continue
        db.execute(
            update(Membership)
            .where(
                Membership.account_id == team_id,
                Membership.person_id == recipient,
                Membership.ownership_notice_id == notice,
            )
            .values(ownership_notice_id=None)
        )
        db.commit()
        sent += 1
    return sent
