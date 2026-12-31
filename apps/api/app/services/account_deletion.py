"""A customer deleting their account (App Store rule 5.1.1(v)).

Everything goes at once from the customer's view: places are soft-deleted, keys and
support grants stop working, and the account can't sign in. The restore window then
runs as for any deleted place, and place_retention.purge + full_delete remove the rows
and files and write the receipts.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    Membership,
    Person,
    PlaceKey,
    SupportGrant,
)
from app.models.base import utcnow
from app.models.scene import Scene
from app.schemas import organizations as schema
from app.services import audit, billing, organizations, place_retention, usage
from app.services.errors import ConflictError, ForbiddenError, NotFoundError


def request(db: Session, account_id: uuid.UUID, now: datetime | None = None) -> datetime:
    """Mark the account and its places deleted. Returns when the purge may run."""
    if account_id == FOUNDER_ACCOUNT_ID:
        raise ForbiddenError("The founder account can't be deleted.")
    now = now or utcnow()
    account = db.get(Account, account_id, with_for_update=True)
    if account is None:
        raise ForbiddenError("No such account.")
    account.deleted_at = account.deleted_at or now
    billing.queue_renewal(db, account)
    for place in db.scalars(
        select(Scene)
        .where(Scene.owner_id == account_id, Scene.deleted_at.is_(None))
        .with_for_update()
    ):
        place_retention.delete_place(db, place, now)
    audit.record(db, account_id, "account.deleted", account_id)
    for model, action in ((PlaceKey, "key.revoked"), (SupportGrant, "support.revoked")):
        stmt = (
            update(model)
            .where(model.owner_id == account_id, model.revoked_at.is_(None))
            .values(revoked_at=now)
        )
        if audit.enabled(db):
            for key in db.scalars(stmt.returning(model.id)):
                audit.record(db, account_id, action, key)
        else:
            db.execute(stmt)
    return now + place_retention.RETENTION


def mark_for_staff(db: Session, org: Account) -> None:
    org.owner_required = True
    audit.record(db, org.id, "organization.owner_required", org.id)


def other_members(db: Session, org: Account, person_id: uuid.UUID) -> list[schema.Successor]:
    rows = db.execute(
        select(Person, Membership.role)
        .join(Membership)
        .where(Membership.account_id == org.id, Person.id != person_id, Person.deleted_at.is_(None))
        .order_by((Membership.role == "admin").desc(), Membership.joined_at, Person.id)
    )
    return [
        schema.Successor(person_id=p.id, name=p.name, email=p.email, role=role) for p, role in rows
    ]


def remove_involuntary(db: Session, org_id: uuid.UUID, person_id: uuid.UUID) -> None:
    """SCIM, staff and final erasure have no authority to choose a successor."""
    org = db.get_one(Account, org_id, with_for_update=True, populate_existing=True)
    row = db.get(Membership, (org_id, person_id), populate_existing=True)
    if not row:
        return
    if (
        not org.deleted_at
        and row.role == "owner"
        and not any(member.role == "owner" for member in other_members(db, org, person_id))
    ):
        mark_for_staff(db, org)
    organizations.revoke_issued(db, org_id, person_id)
    db.delete(row)
    audit.record(db, org_id, "membership.removed", person_id)
    person = db.get_one(Person, person_id, with_for_update=True)
    organizations.remove_grants(db, org_id, person)
    if not org.deleted_at and person.legacy_account_id == org.id:
        org.principal_id = org.email = None
        org.kind = "team"
        db.flush()
        if not person.deleted_at:
            organizations.new_home(db, person)
    if org.id == FOUNDER_ACCOUNT_ID:
        person.founder_granted = False
        if not person.legacy_account_id and not person.deleted_at:
            organizations.new_home(db, person)


def promote(db: Session, settings: Settings, org: Account, person_id: uuid.UUID) -> Person:
    row = db.get(Membership, (org.id, person_id))
    if not row:
        raise NotFoundError("member", person_id)
    person = db.get_one(Person, person_id, with_for_update=True, populate_existing=True)
    if person.deleted_at:
        raise NotFoundError("member", person_id)
    usage.admit_owner(db, settings, person_id)
    row.role = "owner"
    audit.record(db, org.id, "membership.role", person_id, role="owner")
    return person


def assign_owner(
    db: Session,
    settings: Settings,
    org_id: uuid.UUID,
    person_id: uuid.UUID,
    staff: uuid.UUID,
    reason: str,
) -> None:
    """Called only by the staff service after authenticating the staff actor."""
    org = organizations.locked(db, org_id)
    if (
        not settings.organizations
        or reason not in {"recovery", "scim", "suspension"}
        or not org.owner_required
    ):
        raise ConflictError("Choose a recovery reason for a team awaiting an Owner.")
    db.info["audit"] = {"actor_kind": "staff", "actor_id": staff}
    promote(db, settings, org, person_id)
    org.owner_required = False
    audit.record(db, org_id, "organization.recovered", person_id, recovery=(staff, reason))


def plan_exit(
    db: Session, settings: Settings, home: Account, person_id: uuid.UUID, value: schema.DeletePerson
) -> schema.DecisionsRequired | tuple[Account, list[tuple[str, uuid.UUID]]]:
    """Lock organizations before people, as for member changes and invitations."""
    rows = list(
        db.execute(
            select(Account, Membership)
            .join(Membership)
            .where(Membership.person_id == person_id, Account.deleted_at.is_(None))
            .order_by(Account.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    person = db.get_one(Person, person_id, with_for_update=True, populate_existing=True)
    if person.deleted_at or home.kind != "personal" or home.principal_id != person.principal_id:
        raise ConflictError("Choose your personal organization.")
    decisions = []
    alone = []
    exits = []
    for org, row in rows:
        others = other_members(db, org, person_id)
        if org.id == home.id and not others:
            continue
        exits.append((org, row))
        if row.role != "owner" or any(m.role == "owner" for m in others) or org.suspended_at:
            continue
        if org.id == FOUNDER_ACCOUNT_ID:
            raise ConflictError("Transfer founder access first.")
        if not others:
            alone.append(org)
        else:
            decisions.append(
                schema.TeamDecision(organization_id=org.id, name=org.name, members=others)
            )
    choices = {item.organization_id: item for item in value.teams}
    if len(choices) != len(value.teams) or set(choices) != {d.organization_id for d in decisions}:
        return schema.DecisionsRequired(teams=decisions)

    mail = []
    for org, row in exits:
        if org.id == home.id:
            org.principal_id = org.email = None
            org.kind = "team"
            db.flush()
            organizations.new_home(db, person)
            home = db.get_one(Account, person.legacy_account_id)
            audit.record(db, org.id, "organization.converted", org.id)
        if org.suspended_at:
            remove_involuntary(db, org.id, person.id)
            continue
        choice = choices.get(org.id)
        if org in alone or isinstance(choice, schema.CloseTeam):
            request(db, org.id)
        elif isinstance(choice, schema.HandOver):
            if choice.person_id == person.id:
                raise ConflictError("Choose another team member.")
            recipient = promote(db, settings, org, choice.person_id)
            if not recipient.email:
                raise ConflictError("Choose a member with a verified email.")
            mail.append((recipient.email, org.id))
            audit.record(db, org.id, "organization.transferred", recipient.id)
        if not org.deleted_at and row.role != "viewer":
            row.role = "viewer"
            audit.record(db, org.id, "membership.role", person.id, role="viewer")
        organizations.revoke_issued(db, org.id, person.id)
    person.deleted_at = utcnow()
    audit.record(db, home.id, "person.deleted", person.id)
    return home, mail


def cancel_person(db: Session, person_id: uuid.UUID) -> None:
    """Data-rights cancellation restores the personal home only. Transfers stand."""
    person = db.get_one(Person, person_id, with_for_update=True)
    home = db.get_one(Account, person.legacy_account_id, with_for_update=True)
    now = utcnow()
    place_retention.restorable(person.deleted_at, now)
    if home.kind != "personal" or home.principal_id != person.principal_id:
        raise ConflictError("Choose your personal organization.")
    place_retention.restorable(home.deleted_at, now)
    for scene in db.scalars(
        select(Scene)
        .where(Scene.owner_id == home.id, Scene.deleted_at == home.deleted_at)
        .with_for_update()
    ):
        place_retention.restore_place(db, scene, now)
    home.deleted_at = person.deleted_at = None
    billing.queue_renewal(db, home)
    audit.record(db, home.id, "person.restored", person.id, person=person.id)


def retire_memberships(db: Session, person: Person, home_id: uuid.UUID) -> None:
    """Resolve an involuntary deletion, including one scheduled by a legacy writer."""
    for org_id in db.scalars(
        select(Membership.account_id)
        .where(Membership.person_id == person.id, Membership.account_id != home_id)
        .order_by(Membership.account_id)
    ):
        remove_involuntary(db, org_id, person.id)


def request_involuntary(
    db: Session, settings: Settings, person_id: uuid.UUID, *, staff: uuid.UUID
) -> datetime:
    """Staff service entry point after staff authentication. The caller commits."""
    if not settings.organizations:
        raise ForbiddenError("Organizations unavailable.")
    home = db.scalar(
        select(Account)
        .join(Person, Person.legacy_account_id == Account.id)
        .where(Person.id == person_id, Person.principal_id == Account.principal_id)
        .with_for_update()
    )
    if not home or home.id == FOUNDER_ACCOUNT_ID or home.deleted_at:
        raise ConflictError("Personal account unavailable.")
    person = db.get_one(Person, person_id, populate_existing=True)
    db.info["audit"] = {"actor_kind": "staff", "actor_id": staff}
    retire_memberships(db, person, home.id)
    if other_members(db, home, person.id):
        remove_involuntary(db, home.id, person.id)
        home = db.get_one(Account, person.legacy_account_id)
    person.deleted_at = utcnow()
    audit.record(db, home.id, "person.deleted", person.id)
    return request(db, home.id, person.deleted_at)
