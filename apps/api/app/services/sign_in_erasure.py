"""The sign-in store participates in the same transaction as the final receipt."""

from collections.abc import Callable
from typing import Protocol
from uuid import UUID

import httpx
from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings


class Eraser(Protocol):
    def erase(self, db: Session, subject: str) -> int: ...


class AppleUnavailableError(RuntimeError):
    """Retry this ticket independently of unrelated erasures."""


class Neon:
    email: str | None = None
    expired = False
    unavailable = False

    def __init__(self, revoke: Callable[[str, str], None]) -> None:
        self.revoke = revoke

    def erase(self, db: Session, subject: str) -> int:
        self.unavailable = False
        params = {"id": subject}
        db.execute(text('SELECT id FROM neon_auth."user" WHERE id=:id FOR UPDATE'), params).all()
        for refresh, access in db.execute(
            text("""SELECT "refreshToken","accessToken"
             FROM neon_auth.account WHERE "userId"=:id AND "providerId"='apple' FOR UPDATE"""),
            params,
        ):
            if self.expired or not (refresh or access):
                self.unavailable = True
                continue
            try:
                self.revoke(refresh or access, "refresh_token" if refresh else "access_token")
            except Exception:
                raise AppleUnavailableError() from None
        count = 0
        if self.email and db.scalar(
            text("SELECT to_regclass('neon_auth.verification') IS NOT NULL")
        ):
            # Managed releases differ. Match whole identifiers, including Better Auth purposes.
            count += sum(
                1
                for _ in db.execute(
                    text("""
                DELETE FROM neon_auth.verification AS v
                WHERE lower(to_jsonb(v)->>'identifier') = ANY(:identifiers)
                   OR lower(to_jsonb(v)->>'email') = :address
                RETURNING 1
            """),
                    {
                        "address": self.email.lower(),
                        "identifiers": [
                            prefix + self.email.lower()
                            for prefix in (
                                "",
                                "sign-in-otp-",
                                "email-verification-otp-",
                                "forget-password-otp-",
                                "change-email-otp-",
                            )
                        ],
                    },
                )
            )
        for statement in (
            'DELETE FROM neon_auth.session WHERE "userId"=:id RETURNING 1',
            'DELETE FROM neon_auth.account WHERE "userId"=:id RETURNING 1',
            'DELETE FROM neon_auth."user" WHERE id=:id RETURNING 1',
        ):
            count += sum(1 for _ in db.execute(text(statement), params))
        return count


def configured(settings: Settings) -> Eraser:
    if settings.auth_self_hosted:
        raise RuntimeError("Configure the sign-in service eraser first.")

    def revoke(value: str, hint: str) -> None:
        if not settings.apple_client_id or not settings.apple_client_secret:
            raise RuntimeError("Apple revocation unavailable.")
        response = httpx.post(
            "https://appleid.apple.com/auth/revoke",
            data={
                "client_id": settings.apple_client_id,
                "client_secret": settings.apple_client_secret.get_secret_value(),
                "token": value,
                "token_type_hint": hint,
            },
            timeout=10,
            follow_redirects=False,
        )
        if response.status_code != 200:
            raise RuntimeError("Apple revocation incomplete.")

    return Neon(revoke)


class Hosted:
    def __init__(self, person: UUID, legacy: Neon | None, previous: str | None) -> None:
        self.person = person
        self.legacy = legacy
        self.previous = previous

    def erase(self, db: Session, subject: str) -> int:
        removed = 0
        if self.legacy and self.previous:
            removed = self.legacy.erase(db, self.previous)
        # The definer function checks the person's identity and the seven-day hold.
        return removed + int(
            db.execute(
                text("SELECT auth.erase_user(:person)"), {"person": self.person}
            ).scalar_one()
        )


def for_person(db: Session, settings: Settings, person: UUID) -> Eraser:
    from sqlalchemy import select

    from app.models.signin import SigninLink

    hosted = db.scalar(
        select(SigninLink.hosted).where(SigninLink.person_id == person, SigninLink.hosted)
    )
    if not hosted:
        if settings.auth_self_hosted:
            # A ticket may predate the move. Never guess an old directory user
            # from an email or from a subject in the new issuer's namespace.
            from app.models.account import Person
            from app.models.privacy import AccountErasure
            from app.services import customer_auth, identity

            ticket = db.scalar(select(AccountErasure).where(AccountErasure.person_id == person))
            issuers = {entry.issuer for entry in settings.auth_issuers if not entry.hosted}
            if settings.customer_auth_issuer or settings.customer_auth_base_url:
                issuers.add(settings.customer_auth_issuer or customer_auth.origin(settings))
            key = db.get_one(Person, person).principal_id
            if not ticket or not any(
                identity.principal_id(issuer, ticket.subject) == key for issuer in issuers
            ):
                raise RuntimeError("No verified sign-in binding for this deletion.")
            settings = settings.model_copy(update={"auth_self_hosted": False})
        return configured(settings)
    previous = db.scalar(
        select(SigninLink.subject).where(SigninLink.person_id == person, ~SigninLink.hosted)
    )
    legacy = None
    if previous and db.scalar(text("""SELECT to_regclass('neon_auth."user"') IS NOT NULL""")):
        eraser = configured(settings.model_copy(update={"auth_self_hosted": False}))
        assert isinstance(eraser, Neon)
        legacy = eraser
    return Hosted(person, legacy, previous)
