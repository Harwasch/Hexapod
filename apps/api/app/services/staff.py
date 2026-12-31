"""Staff authority belongs to a person and is independent of customer roles."""

from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Person, Staff
from app.models.signin import SigninLink, SigninSession
from app.services import audit
from app.services.errors import ConflictError, ForbiddenError, NotFoundError

_SUPPORT = {"session", "find", "customer", "visit", "reports", "requests", "resend"}
_OPERATOR = _SUPPORT | {"suspend", "restore"}
ACTIONS = {
    "support": _SUPPORT,
    "operator": _OPERATOR,
    "admin": _OPERATOR | {"credit", "refund", "role", "directory", "assign", "retire"},
}


def allowed(role: str, action: str) -> bool:
    return action in ACTIONS.get(role, set())


def serialize(db: Session) -> None:
    # Order first-admin creation, role edits and personal deletion before
    # checking authority. Two admins cannot remove each other concurrently.
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('staff', 1))"))


def authorize(db: Session, person: UUID, action: str) -> str:
    role = db.scalar(select(Staff.role).where(Staff.person_id == person))
    if not role or not allowed(role, action):
        raise ForbiddenError("Staff access required.")
    return role


def check_session(db: Session, person: UUID, sid: str | None, method: str) -> None:
    # A role edit can wait on another administrator. The session that
    # brought us through the gate must still belong to this person.
    current = db.scalar(
        select(SigninSession.sid)
        .join(SigninLink, SigninLink.subject == SigninSession.subject)
        .join(Person, Person.id == SigninLink.person_id)
        .where(
            SigninLink.hosted,
            ~SigninLink.revoked,
            Person.id == person,
            Person.deleted_at.is_(None),
            SigninSession.sid == sid,
            SigninSession.method == method,
            SigninSession.expires_at > func.statement_timestamp(),
        )
    )
    if not current:
        raise ForbiddenError("Sign in again.")


def require_customer(db: Session, person: UUID) -> None:
    serialize(db)
    if db.get(Staff, person):
        raise ConflictError("Remove the staff role first.")


def active_person(db: Session, who: UUID) -> None:
    person = db.get(Person, who, with_for_update=True)
    if not person or person.deleted_at:
        raise NotFoundError("person", who)


def bootstrap(db: Session, settings: Settings, who: UUID) -> None:
    if not (settings.staff_login and settings.organizations and settings.auth_self_hosted):
        raise ConflictError("Staff sign-in disabled.")
    serialize(db)
    if db.scalar(select(Staff.person_id).limit(1)):
        raise ConflictError("Staff already configured.")
    active_person(db, who)
    db.add(Staff(person_id=who, role="admin"))
    db.info["audit"] = {}
    audit.record(db, FOUNDER_ACCOUNT_ID, "staff.bootstrap", who, recovery=(who, "bootstrap"))


def change_role(db: Session, actor: UUID, target: UUID, role: str | None) -> None:
    if target == actor:
        raise ConflictError("Choose another person.")
    active_person(db, target)
    row = db.get(Staff, target)
    if row and row.role == "admin" and role != "admin":
        others = db.scalar(
            select(func.count())
            .select_from(Staff)
            .join(Person)
            .where(Staff.role == "admin", Staff.person_id != target, Person.deleted_at.is_(None))
        )
        if not others:
            raise ConflictError("Keep an administrator.")
    if role:
        db.merge(Staff(person_id=target, role=role))
    elif row:
        db.delete(row)
    else:
        raise NotFoundError("staff", target)
