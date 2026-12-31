"""Delivery is injectable. Development prints neither credentials nor addresses."""

import logging
from typing import Protocol


class Sender(Protocol):
    def send(self, email: str, secret: str) -> None: ...


class ConsoleSender:
    def send(self, email: str, secret: str) -> None:
        logging.getLogger(__name__).info("Organization invite prepared (development)")


class SMTP:
    """Local relay over verified TLS. Delivery failures never include message contents."""

    def __init__(self, host: str, port: int, origin: str, site: str) -> None:
        self.host, self.port, self.origin, self.site = host, port, origin, site

    def send(self, email: str, secret: str) -> None:
        from app.services.errors import ConflictError

        if not self.site.startswith("https://"):
            raise ConflictError("Invite delivery unavailable.")
        self.message(email, "Teloverse invitation", f"{self.site.rstrip('/')}/#invite={secret}")

    def message(self, email: str, subject: str, body: str) -> None:
        import smtplib
        import ssl
        from email.message import EmailMessage

        from app.services.errors import ConflictError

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
