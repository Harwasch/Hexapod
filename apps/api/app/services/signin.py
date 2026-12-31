"""Checks shared by the API gate, lifecycle handlers and the same-origin sign-in service."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.services.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError


def fresh(
    db: Session, sid: str | None, action: str, *, team: bool = False, legacy_time: int | None = None
) -> None:
    # None is the original path, empty string the old issuer during overlap.
    # A hosted clock always comes from the session.
    if sid is None and not team:
        return
    if not db.scalar(
        text("SELECT signin_fresh(:action,:sid,:stamp)"),
        {"action": action, "sid": sid or None, "stamp": legacy_time if not sid else None},
    ):
        if sid == "" and action == "delete" and not team:
            raise UnauthorizedError(
                "Open your account on the web to delete it.", code="delete_on_web"
            )
        if team:
            raise ForbiddenError("Sign in again.")
        raise UnauthorizedError("Sign in again.", code="fresh_sign_in")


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


def welcome_back(db: Session, org: UUID, person: UUID, invited: datetime) -> None:
    """A directory removal holds until the organization invites the person again."""
    args = {"org": org, "person": person, "invited": invited}
    if db.scalar(
        text("""SELECT true FROM signin_removed
            WHERE account_id=:org AND person_id=:person AND removed_at>=:invited"""),
        args,
    ):
        raise NotFoundError("invitation", "")
    db.execute(text("DELETE FROM signin_removed WHERE account_id=:org AND person_id=:person"), args)


def kept(db: Session, principal: str | None) -> bool:
    """Whether the sign-in tables, switched on or not, hold this person's login.

    A schema of that name may belong to something else, so ask only what the app may use."""
    return bool(
        principal
        and db.scalar(text("SELECT has_schema_privilege(to_regnamespace('auth'),'USAGE')"))
        and db.scalar(
            text("""SELECT has_table_privilege(to_regclass('public.signin_links'),'SELECT') AND
                has_function_privilege(to_regprocedure('auth.erase_user(uuid)'),'EXECUTE')""")
        )
        and db.scalar(
            text("""SELECT EXISTS(SELECT FROM signin_links l JOIN people p ON p.id=l.person_id
                WHERE p.principal_id=:principal AND l.hosted)"""),
            {"principal": principal},
        )
    )
