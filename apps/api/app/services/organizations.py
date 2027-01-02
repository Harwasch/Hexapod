"""Resolve a signed principal without treating an organization id as a credential."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from sqlalchemy import Select, and_, delete, false, func, literal, or_, select, text, update
from sqlalchemy.orm import Session, aliased

from app.config import Settings
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    GUEST_ACCOUNT_ID,
    Account,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    PlaceShare,
)
from app.models.base import utcnow
from app.models.signin import SigninLink, SigninSession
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
    person.legacy_account_id = home.id
    add_owner(db, home, person)
    audit.record(db, home.id, "organization.created", home.id)


def drift(person: Person, legacy: Account | None, configured: bool) -> bool:
    config_change = not person.deleted_at and (
        (configured and not person.founder_checked) or (not configured and person.founder_granted)
    )
    if legacy is None:
        return person.legacy_account_id is not None or config_change or not person.founder_granted
    return (
        person.legacy_account_id != legacy.id
        or (legacy.deleted_at is not None and person.deleted_at is None)
        or (legacy.age_confirmed_at is not None and person.age_confirmed_at is None)
        or config_change
    )


def reconcile(
    db: Session,
    settings: Settings,
    principal: str,
    email: str | None,
    admit: Callable[[], None] | None,
) -> None:
    # Serialize the slow path only. Re-read after waiting for another first login.
    db.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:principal,0))"),
        {"principal": principal},
    )
    from app.models.privacy import ExpiredPrincipal

    if db.get(ExpiredPrincipal, principal):
        raise UnauthorizedError("Sign in again.")
    person = db.scalar(
        select(Person)
        .where(Person.principal_id == principal)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    home = db.scalar(
        select(Account)
        .where(Account.principal_id == principal)
        .execution_options(populate_existing=True)
    )
    configured = customer_auth.is_founder(settings, principal, email)
    if person and person.legacy_account_id and (not home or home.id != person.legacy_account_id):
        previous_home = db.get(
            Account, person.legacy_account_id, with_for_update=True, populate_existing=True
        )
        if previous_home and previous_home.deleted_at and not previous_home.principal_id:
            # A release that predates people already completed this erase.
            from app.services import full_delete

            binding = db.info.pop("bind_only", None)
            try:
                full_delete.erase_identity(
                    db, person, {person.email.lower()} if person.email else set()
                )
            finally:
                if binding is not None:
                    db.info["bind_only"] = binding
            audit.record(db, previous_home.id, "person.purged", person.id)
            db.flush()
            if not home:
                return
            person = None
    if not person:
        if home is None and not configured:
            if admit is None:
                return
            admit()
            home = Account(principal_id=principal, email=email)
            db.add(home)
            db.flush()
        person = Person(
            principal_id=principal,
            email=email or (home.email if home else None),
            created_at=home.created_at if home else utcnow(),
        )
        db.add(person)
        db.flush()
        audit.record(
            db,
            home.id if home else FOUNDER_ACCOUNT_ID,
            "person.created",
            person.id,
            person=person.id,
        )
    if home:
        if home.age_confirmed_at and not person.age_confirmed_at:
            person.age_confirmed_at = home.age_confirmed_at
            person.age_minimum = home.age_minimum
            audit.record(db, home.id, "person.age", person.id, person=person.id)
        if home.deleted_at and not person.deleted_at:
            from app.services import account_deletion

            account_deletion.retire_memberships(db, person, home.id)
            person.deleted_at = home.deleted_at
            audit.record(db, home.id, "person.deleted", person.id, person=person.id)
    # The legacy binding tracks identity changes, independently of role changes.
    # Repeating a sync must never restore a deliberately removed membership.
    if person.legacy_account_id and (not home or home.id != person.legacy_account_id):
        detach_legacy(db, person, replace=home is None)
    if home and person.legacy_account_id != home.id:
        # Whichever principal signs in first, move the legacy binding atomically.
        for previous in db.scalars(
            select(Person)
            .where(Person.legacy_account_id == home.id, Person.id != person.id)
            .with_for_update()
        ):
            existing = db.scalar(
                select(Account.id).where(Account.principal_id == previous.principal_id)
            )
            detach_legacy(db, previous, replace=existing is None)
        person.legacy_account_id = home.id
        ensure_owner(db, home, person)
        if home.id == FOUNDER_ACCOUNT_ID:
            person.founder_checked = True
            person.founder_granted = False
    if email and not configured and person.founder_granted:
        stale = db.get(Membership, (FOUNDER_ACCOUNT_ID, person.id))
        if stale:
            revoke_issued(db, FOUNDER_ACCOUNT_ID, person.id)
            remove_grants(db, FOUNDER_ACCOUNT_ID, person)
            db.delete(stale)
            audit.record(db, FOUNDER_ACCOUNT_ID, "membership.removed", person.id)
        person.founder_granted = False
        person.founder_checked = False
    if configured and not person.founder_checked and not person.deleted_at:
        if not db.get(Membership, (FOUNDER_ACCOUNT_ID, person.id)):
            ensure_owner(db, db.get_one(Account, FOUNDER_ACCOUNT_ID), person)
            person.founder_granted = True
        person.founder_checked = True
    db.flush()
    if (
        not person.legacy_account_id
        and not person.deleted_at
        and not db.get(Membership, (FOUNDER_ACCOUNT_ID, person.id))
    ):
        person.founder_granted = False
        new_home(db, person)
    db.flush()


def detach_legacy(db: Session, person: Person, *, replace: bool) -> None:
    if person.legacy_account_id:
        stale = db.get(Membership, (person.legacy_account_id, person.id))
        if stale:
            revoke_issued(db, stale.account_id, person.id)
            remove_grants(db, stale.account_id, person)
            db.delete(stale)
            audit.record(db, stale.account_id, "membership.removed", person.id)
        person.legacy_account_id = None
        if replace and not person.deleted_at:
            new_home(db, person)


def ensure_owner(db: Session, org: Account, person: Person) -> None:
    row = db.get(Membership, (org.id, person.id))
    if row is None:
        add_owner(db, org, person)
    elif row.role != "owner":
        row.role = "owner"
        person.last_account_id = org.id
        audit.record(db, org.id, "membership.role", person.id, role="owner")


@dataclass
class SyncReport:
    unbound: int = 0


def sync(
    db: Session,
    settings: Settings,
    *,
    write: bool,
    activation: bool = False,
    report: SyncReport | None = None,
) -> int:
    """Identify legacy changes, including principals displaced by an old writer."""
    pending = []
    for person, home in db.execute(
        select(Person, Account).join(
            Account, Account.principal_id == Person.principal_id, full=True
        )
    ):
        principal = home.principal_id if home else person.principal_id
        if not principal:
            continue
        email = (
            home.email
            if home and (not person or home.id != person.legacy_account_id)
            else person.email
        )
        configured = (
            person.founder_checked
            if activation and person
            else customer_auth.is_founder(settings, principal, email)
        )
        if not person or drift(person, home, configured):
            pending.append((principal, email))
    if write:
        # The previous release still authenticates these keys directly.
        db.info["bind_only"] = not settings.organizations
        try:
            for principal, email in sorted(pending):
                reconcile(db, settings, principal, email, None)
        finally:
            db.info.pop("bind_only")
    if activation:
        return len(pending)
    # Unknown issuers cannot authenticate. Only bind a key to an active
    # principal, or to the sole founder Owner when no principal is linked.
    keys = list(
        db.scalars(
            select(PlaceKey).where(
                PlaceKey.issued_by.is_(None),
                PlaceKey.service_issued.is_(False),
                PlaceKey.owner_id != GUEST_ACCOUNT_ID,
                PlaceKey.revoked_at.is_(None),
                PlaceKey.expires_at > utcnow(),
            )
        )
    )
    for key in keys:
        org = db.get_one(Account, key.owner_id, with_for_update=True)
        candidates = (
            select(Person.id)
            .join(Membership)
            .where(
                Membership.account_id == org.id,
                Membership.role == "owner",
                Person.deleted_at.is_(None),
            )
        )
        if org.principal_id:
            candidates = candidates.where(Person.principal_id == org.principal_id)
        elif org.id != FOUNDER_ACCOUNT_ID:
            candidates = candidates.where(false())
        owners = list(db.scalars(candidates.limit(2)))
        if report and len(owners) != 1 and not settings.organizations:
            report.unbound += 1
        if write:
            if len(owners) == 1:
                key.issued_by = owners[0]
                audit.record(db, org.id, "key.changed", key.id)
            elif settings.organizations:
                key.revoked_at = utcnow()
                audit.record(db, org.id, "key.revoked", key.id)
    return len(pending) + len(keys)


def check_sync(db: Session, settings: Settings) -> None:
    if sync(db, settings, write=False, activation=True):
        raise RuntimeError("Run sync_organizations --apply before enabling ORGANIZATIONS.")


def resolve(
    db: Session,
    settings: Settings,
    claims: dict[str, object],
    selected: str | None,
    admit: Callable[[], None],
    *,
    personal: bool = False,
    object_owner: UUID | None = None,
    allow_deleted: bool = False,
) -> tuple[Person, Account, str, str | None, str, str | None]:
    principal = principal_id(str(claims["iss"]), str(claims["sub"]))
    raw = claims.get("email")
    email = (
        raw.strip().lower()
        if isinstance(raw, str) and 0 < len(raw) <= 320 and claims.get("emailVerified") is True
        else None
    )
    configured = customer_auth.is_founder(settings, principal, email)
    try:
        requested = UUID(selected) if selected is not None else None
    except ValueError:
        raise NotFoundError("organization", "") from None
    legacy = aliased(Account)
    join = Membership.person_id == Person.id
    if requested:
        join = join & (Membership.account_id == requested)
    else:
        home_id = func.coalesce(Person.legacy_account_id, FOUNDER_ACCOUNT_ID)
        target = Membership.account_id == home_id
        if object_owner:
            target |= Membership.account_id == object_owner
        join &= target
    active = Account.id == Membership.account_id
    if not allow_deleted:
        active = active & Account.deleted_at.is_(None)
    # Anchor on the verified principal so a missing person can be distinguished
    # from a missing session. Resolve aliases, session, role and policy together.
    from app.models.privacy import AccountErasure, ExpiredPrincipal

    # Read the two rollback barriers in the same snapshot as membership.
    retired = (
        select(ExpiredPrincipal.principal_id)
        .where(ExpiredPrincipal.principal_id == principal)
        .exists()
    )
    pending = select(AccountErasure.person_id).where(AccountErasure.person_id == Person.id).exists()
    query: Select[tuple[Any, ...]] = select(
        Person, legacy, Account, Membership.role, retired, pending
    )
    hosted = "sid" in claims
    if settings.auth_self_hosted:
        missing = func.signin_requirement(
            Account.id,
            Membership.role,
            SigninSession.method if hosted else literal("legacy"),
            email,
        )
        subject = select(literal(principal).label("principal")).subquery()
        moved = aliased(SigninLink)
        method = SigninSession.method if hosted else literal("legacy")
        query = (
            query.select_from(subject)
            .outerjoin(SigninLink, SigninLink.principal_id == subject.c.principal)
            .outerjoin(
                Person,
                or_(
                    Person.id == SigninLink.person_id,
                    and_(
                        SigninLink.person_id.is_(None), Person.principal_id == subject.c.principal
                    ),
                ),
            )
            .outerjoin(moved, and_(moved.person_id == Person.id, moved.hosted))
            .outerjoin(
                SigninSession,
                and_(
                    SigninSession.sid == claims.get("sid"),
                    SigninSession.subject == claims["sub"],
                    SigninSession.expires_at > func.statement_timestamp(),
                ),
            )
            .add_columns(
                SigninLink,
                method,
                moved.principal_id,
                missing,
            )
        )
    else:
        query = query.select_from(Person).where(Person.principal_id == principal)
    query = (
        query.outerjoin_from(Person, legacy, legacy.principal_id == Person.principal_id)
        .outerjoin_from(Person, Membership, join)
        .outerjoin_from(Membership, Account, active)
        .order_by(
            Account.id.is_(None),
            (Account.id == object_owner).desc(),
        )
        .limit(1)
        .execution_options(populate_existing=True)
    )
    for attempt in range(2):
        if settings.auth_self_hosted and settings.billing != "off":
            db.scalar(select(func.set_config("teloverse.billing", settings.billing, True)))
        row = db.execute(query).first()
        if row and (row[4] or row[5]):
            raise UnauthorizedError("Sign in again.")
        person, home, org, role = row[:4] if row else (None, None, None, None)
        requirement = None
        link, login = None, ""
        if settings.auth_self_hosted:
            if not row or not row[7]:
                raise UnauthorizedError("Sign in again.")
            link, login, moved_key, requirement = row[6:]
            if not hosted and not person:
                raise ForbiddenError("Join on the web.", code="join_on_web")
            if link and (
                link.revoked or link.subject != claims["sub"] or link.hosted != hosted or not person
            ):
                raise UnauthorizedError("Sign in again.")
            if person and not hosted and moved_key and email != person.email:
                email = None
            if person:
                principal = person.principal_id
                configured = customer_auth.is_founder(settings, principal, email)
            if org and requirement and not personal:
                raise ForbiddenError("Use your organization's sign-in method.", code=requirement)

        if person and not email and person.founder_granted:
            configured = True
        if (
            person
            and not drift(person, home, configured)
            and not (requested is None and org is None and not person.deleted_at)
        ):
            break
        if attempt:
            if person is None:
                raise UnauthorizedError("This account was deleted.")
            if drift(person, home, configured):
                raise UnauthorizedError("Identity unavailable.")
            break
        reconcile(db, settings, principal, email, admit)
        db.commit()
    assert person
    if person.deleted_at:
        raise UnauthorizedError("This account was deleted.")
    if org is None or role is None:
        raise NotFoundError("organization", "")
    bind = settings.auth_self_hosted and link is None
    if bind:
        signin.bind(db, principal, person.id, claims)
    if requested and not allow_deleted and not requirement and person.last_account_id != org.id:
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
    if bind or db.dirty or db.new:
        db.commit()
    return person, org, role, email, login, requirement


def locked(
    db: Session,
    org_id: UUID,
    *,
    allow_suspended: bool = False,
    for_update: bool = True,
    allow_deleted: bool = False,
) -> Account:
    org = db.get(Account, org_id, with_for_update=for_update, populate_existing=True)
    if not org or (org.deleted_at and not allow_deleted):
        raise NotFoundError("organization", "")
    if org.suspended_at and not allow_suspended:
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


def revoke_issued(db: Session, org: UUID, person: UUID) -> None:
    if not db.info.get("bind_only"):
        for key in db.scalars(
            update(PlaceKey)
            .where(
                PlaceKey.owner_id == org,
                PlaceKey.issued_by == person,
                PlaceKey.revoked_at.is_(None),
            )
            .values(revoked_at=utcnow())
            .returning(PlaceKey.id)
        ):
            audit.record(db, org, "key.revoked", key)
    for key in db.scalars(
        delete(OrganizationInvite)
        .where(OrganizationInvite.account_id == org, OrganizationInvite.invited_by == person)
        .returning(OrganizationInvite.id)
    ):
        audit.record(db, org, "invite.revoked", key)


def remove_grants(db: Session, account_id: UUID, person: Person) -> None:
    # Pending invitations and direct shares cannot silently undo removal.
    if person.email:
        for key in db.scalars(
            delete(OrganizationInvite)
            .where(
                OrganizationInvite.account_id == account_id,
                OrganizationInvite.email == person.email.lower(),
            )
            .returning(OrganizationInvite.id)
        ):
            audit.record(db, account_id, "invite.revoked", key)
    for key in db.scalars(
        delete(PlaceShare)
        .where(
            PlaceShare.account_id == account_id,
            (PlaceShare.person_id == person.id)
            | (PlaceShare.email == (person.email or "").lower()),
        )
        .returning(PlaceShare.id)
    ):
        audit.record(db, account_id, "share.revoked", key)
