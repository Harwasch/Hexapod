"""Delivery is injectable. Development prints neither credentials nor addresses."""

import logging
from typing import Protocol
from uuid import UUID

from fastapi import Request
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, Membership, Person
from app.services.errors import ConflictError


class OwnershipSender(Protocol):
    def ownership(self, email: str, team_id: UUID) -> None: ...


class Sender(OwnershipSender, Protocol):
    def send(self, email: str, secret: str) -> None: ...


class ConsoleSender:
    def ownership(self, email: str, team_id: UUID) -> None:
        logging.getLogger(__name__).info("Organization handover prepared (development)")

    def send(self, email: str, secret: str) -> None:
        logging.getLogger(__name__).info("Organization invite prepared (development)")


class AddressRefusedError(ConflictError):
    """The relay permanently rejected this specific recipient."""


class SMTP:
    """Local relay over verified TLS. Delivery failures never include message contents."""

    def __init__(self, host: str, port: int, origin: str, site: str) -> None:
        self.host, self.port, self.origin, self.site = host, port, origin, site

    def send(self, email: str, secret: str) -> None:
        self.deliver(email, "Teloverse invitation", f"{self.site.rstrip('/')}/#invite={secret}")

    def ownership(self, email: str, team_id: UUID) -> None:
        self.deliver(
            email,
            "Teloverse team ownership",
            f"You are now an Owner of the team. {self.site.rstrip('/')}/#team={team_id}",
        )

    def deliver(self, email: str, subject: str, body: str) -> None:
        import smtplib
        import ssl
        from email.message import EmailMessage

        from app.services.errors import ConflictError

        if not self.site.startswith("https://"):
            raise ConflictError("Invite delivery unavailable.")
        msg = EmailMessage()
        msg["From"] = self.origin
        msg["To"] = email
        msg["Subject"] = subject
        msg.set_content(body)
        try:
            with smtplib.SMTP_SSL(
                self.host, self.port, context=ssl.create_default_context(), timeout=10
            ) as relay:
                relay.send_message(msg)
        except smtplib.SMTPRecipientsRefused as error:
            code, _ = error.recipients.get(email, (0, b""))
            if 500 <= code < 600:
                raise AddressRefusedError("Invite delivery unavailable.") from None
            raise ConflictError("Invite delivery unavailable.") from None
        except OSError:
            raise ConflictError("Invite delivery unavailable.") from None


def configured(settings: Settings) -> Sender:
    if settings.invite_smtp_host and settings.invite_from:
        return SMTP(
            settings.invite_smtp_host,
            settings.invite_smtp_port,
            settings.invite_from,
            settings.public_web_base,
        )
    if settings.is_production:
        raise ConflictError("Invite delivery unavailable.")
    return ConsoleSender()


def delivery(request: Request) -> Sender:
    sender: Sender | None = getattr(request.app.state, "invite_sender", None)
    return sender if sender is not None else configured(request.app.state.settings)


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
