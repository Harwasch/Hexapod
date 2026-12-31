"""Resolve a signed principal without treating an organization id as a credential."""

from collections.abc import Callable
from uuid import UUID

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import FOUNDER_ACCOUNT_ID, Account, Membership, Person
from app.models.base import utcnow
from app.services import audit, customer_auth, signin
from app.services.errors import ConflictError, ForbiddenError, NotFoundError, UnauthorizedError
from app.services.identity import principal_id


def add_owner(db: Session, account: Account, person: Person) -> None:
    db.add(Membership(account_id=account.id, person_id=person.id, role="owner"))
    person.last_account_id = account.id
    audit.record(db, account.id, "membership.joined", person.id, role="owner", person=person.id)


def new_home(db: Session, person: Person) -> None:
    """A departing principal keeps their identity, never the old organization's rows."""
    home = Account(
        principal_id=person.principal_id,
        email=person.email,
        age_confirmed_at=person.age_confirmed_at,
        age_minimum=person.age_minimum,
    )
    db.add(home)
    db.flush()
    add_owner(db, home, person)
    audit.record(db, home.id, "organization.created", home.id)


def resolve(
    db: Session,
    settings: Settings,
    claims: dict[str, object],
    selected: str | None,
    admit: Callable[[], None],
) -> tuple[Person, Account, str, str | None]:
    principal = principal_id(str(claims["iss"]), str(claims["sub"]))
    raw = claims.get("email")
    email = (
        raw.strip().lower()
        if isinstance(raw, str) and 0 < len(raw) <= 320 and claims.get("emailVerified") is True
        else None
    )
    configured = customer_auth.is_founder(settings, principal, email)
    linked = signin.alias(db, principal, claims) if settings.auth_self_hosted else None
    query = select(Person).where(
        Person.id == linked if linked else Person.principal_id == principal
    )
    person = db.scalar(query)
    if person is None:
        if linked:
            raise UnauthorizedError("Sign in again.")
        # Concurrent first requests share the same signup transaction boundary.
        db.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:principal,0))"),
            {"principal": principal},
        )
        person = db.scalar(query)
    if person is None:
        home = db.scalar(select(Account).where(Account.principal_id == principal))
        if home is None and configured:
            home = db.get_one(Account, FOUNDER_ACCOUNT_ID)
        if home is None:
            admit()
            home = Account(principal_id=principal, email=email)
            db.add(home)
            db.flush()
        person = Person(
            principal_id=principal,
            email=email or (home.email if home.principal_id == principal else None),
            created_at=home.created_at,
            deleted_at=home.deleted_at,
            age_confirmed_at=home.age_confirmed_at,
            age_minimum=home.age_minimum,
        )
        db.add(person)
        db.flush()
        audit.record(db, home.id, "person.created", person.id, person=person.id)
        add_owner(db, home, person)
        db.flush()
    if person.deleted_at:
        raise UnauthorizedError("This account was deleted.")
    if (
        settings.auth_self_hosted
        and "sid" not in claims
        and email != person.email
        and db.scalar(
            text("SELECT true FROM signin_links WHERE hosted AND person_id=:id"), {"id": person.id}
        )
    ):
        # During coexistence only the hosted account can confirm a new address.
        email = None
    membership = (
        select(Account, Membership.role)
        .join(Membership)
        .where(Membership.person_id == person.id, Account.deleted_at.is_(None))
    )
    if selected is not None:
        try:
            requested = UUID(selected)
        except ValueError:
            raise NotFoundError("organization", "") from None
        result = db.execute(membership.where(Account.id == requested)).first()
    else:
        result = db.execute(
            membership.order_by(
                (Account.id == person.last_account_id).desc(), Membership.joined_at, Account.id
            )
        ).first()
    if result is None:
        raise NotFoundError("organization", "")
    org, role = result
    if settings.auth_self_hosted:
        if not linked:
            signin.bind(db, principal, person.id, claims)
        signin.allowed(db, org.id, role, signin.method(db, claims), email)
    if person.last_account_id != org.id:
        person.last_account_id = org.id
    if email and person.email != email:
        person.email = email
        audit.record(db, org.id, "person.email", person.id, person=person.id)
    if (
        org.id == FOUNDER_ACCOUNT_ID
        and person.age_confirmed_at is None
        and (configured or org.principal_id == principal)
    ):
        person.age_confirmed_at = utcnow()
        audit.record(db, org.id, "person.age", person.id, person=person.id)
    db.commit()
    return person, org, role, email


def locked(db: Session, org_id: UUID) -> Account:
    org = db.get(Account, org_id, with_for_update=True, populate_existing=True)
    if not org or org.deleted_at:
        raise NotFoundError("organization", "")
    if org.suspended_at:
        raise ForbiddenError("Organization suspended.")
    return org


def sole_personal(db: Session, org: Account, person: Person) -> None:
    if (
        org.kind != "personal"
        or org.principal_id != person.principal_id
        or db.scalar(
            select(Membership.person_id).where(
                Membership.account_id == org.id, Membership.person_id != person.id
            )
        )
    ):
        raise ConflictError("Manage team membership first.")
