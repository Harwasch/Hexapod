"""Delivery is injectable. Development prints neither credentials nor addresses."""

import logging
from typing import Protocol
from uuid import UUID

from fastapi import Request

from app.services.errors import ConflictError


class Sender(Protocol):
    def ownership(self, email: str, team_id: UUID) -> None: ...
    def send(self, email: str, secret: str) -> None: ...


class ConsoleSender:
    def ownership(self, email: str, team_id: UUID) -> None:
        logging.getLogger(__name__).info("Organization handover prepared (development)")

    def send(self, email: str, secret: str) -> None:
        logging.getLogger(__name__).info("Organization invite prepared (development)")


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
        except OSError:
            raise ConflictError("Invite delivery unavailable.") from None


def delivery(request: Request) -> Sender:
    settings = request.app.state.settings
    sender: Sender | None = getattr(request.app.state, "invite_sender", None)
    if sender is None and settings.invite_smtp_host and settings.invite_from:
        sender = SMTP(
            settings.invite_smtp_host,
            settings.invite_smtp_port,
            settings.invite_from,
            settings.public_web_base,
        )
    if sender is None:
        if request.app.state.settings.is_production:
            raise ConflictError("Invite delivery unavailable.")
        sender = ConsoleSender()
    return sender
