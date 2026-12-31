"""Checks shared by the API gate, lifecycle handlers and the same-origin sign-in service."""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.errors import ConflictError, ForbiddenError, UnauthorizedError


def fresh(
    db: Session, sid: str | None, action: str, *, team: bool = False, legacy_time: int | None = None
) -> None:
    # A null sid is the original Neon path. Only core's two team operations
    # already require verified auth_time there. Never substitute it for login_at.
    if sid is None and not team:
        return
    if not db.scalar(
        text("SELECT signin_fresh(:action,:sid,:stamp)"),
        {"action": action, "sid": sid, "stamp": legacy_time if sid is None else None},
    ):
        if team:
            raise ForbiddenError("Sign in again.")
        raise UnauthorizedError("Sign in again.", code="fresh_sign_in")


def allowed(db: Session, org: UUID, role: str, login: str, email: str | None) -> None:
    if not db.scalar(
        text("SELECT signin_allowed(:org,:role,:login,:email)"),
        dict(org=org, role=role, login=login, email=email),
    ):
        raise ForbiddenError("Use your organization's sign-in method.")


def alias(db: Session, principal: str, claims: dict[str, object]) -> UUID | None:
    row = db.execute(
        text("""SELECT person_id,revoked,subject,hosted FROM signin_links
                      WHERE principal_id=:principal"""),
        {"principal": principal},
    ).first()
    if not row:
        return None
    if row.revoked or row.subject != claims["sub"] or row.hosted != ("sid" in claims):
        raise UnauthorizedError("Sign in again.")
    return UUID(str(row.person_id))


def bind(db: Session, principal: str, person: UUID, claims: dict[str, object]) -> None:
    db.execute(
        text("""INSERT INTO signin_links(principal_id,person_id,subject,hosted)
        VALUES(:principal,:person,:subject,:hosted) ON CONFLICT DO NOTHING"""),
        dict(principal=principal, person=person, subject=claims["sub"], hosted="sid" in claims),
    )
    if alias(db, principal, claims) != person:
        raise UnauthorizedError("Identity conflict.")


def check_recovery(db: Session, org: UUID, person: UUID) -> None:
    # The caller holds the org lock, also taken when switching the policy on.
    if db.scalar(
        text("""SELECT true FROM signin_policy WHERE account_id=:org
      AND (require_company OR require_two) AND NOT EXISTS (
        SELECT FROM signin_recovery r JOIN signin_links l ON l.subject=r.subject
        WHERE l.hosted AND NOT l.revoked AND l.person_id=:person)"""),
        dict(org=org, person=person),
    ):
        raise ConflictError("Register a passkey first.")
