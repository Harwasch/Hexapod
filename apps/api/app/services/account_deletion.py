"""A customer deleting their account (App Store rule 5.1.1(v)).

Everything goes at once from the customer's view: places are soft-deleted, keys and
support grants stop working, and the account can't sign in. The restore window then
runs as for any deleted place, and place_retention.purge + full_delete remove the rows
and files and write the receipts.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta

from sqlalchemy import delete, func, select, text, update
from sqlalchemy.orm import Session, aliased

from app.config import Settings
from app.models import Capture, Site
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    SupportGrant,
)
from app.models.base import utcnow
from app.models.privacy import AccountErasure, Notice
from app.models.scene import Scene
from app.schemas import organizations as schema
from app.services import audit, billing, invite_mail, organizations, place_retention, usage
from app.services.errors import ConflictError, ForbiddenError, GoneError, NotFoundError


def authorize_team_deletion(db: Session, account_id: uuid.UUID) -> None:
    """One account decision may include several teams in this transaction."""
    db.execute(
        text("""
        SELECT set_config('teloverse.owner_deletions',
            concat_ws(',', nullif(current_setting('teloverse.owner_deletions', true), ''),
                      CAST(:id AS text)), true)
    """),
        {"id": account_id},
    )


def protected(db: Session, account: Account) -> bool:
    """Check under the account lock before scheduling or carrying out an erasure."""
    if account.kind == "team" and account.deleted_at:
        if account.settings.get("ownerDeletion"):
            return False
        # A scheduled single-Owner team can predate the explicit deletion marker.
        roles = list(
            db.scalars(select(Membership.role).where(Membership.account_id == account.id).limit(2))
        )
        if roles == ["owner"]:
            return False
    live = (
        select(Membership.person_id)
        .join(Person)
        .where(Membership.account_id == account.id, Person.deleted_at.is_(None))
    )
    if account.kind == "personal":
        live = live.where(Person.principal_id.is_distinct_from(account.principal_id))
    return db.scalar(live.limit(1)) is not None


def request(
    db: Session, account_id: uuid.UUID, now: datetime | None = None, *, explicit_team: bool = False
) -> datetime:
    """Mark the account and its places deleted. Returns when the purge may run."""
    if account_id == FOUNDER_ACCOUNT_ID:
        raise ForbiddenError("The founder account can't be deleted.")
    now = now or utcnow()
    account = db.get(Account, account_id, with_for_update=True)
    if account is None:
        raise ForbiddenError("No such account.")
    if explicit_team and account.kind == "team":
        authorize_team_deletion(db, account_id)
        account.settings = {**account.settings, "ownerDeletion": True}
    elif protected(db, account):
        raise ConflictError("Choose a new Owner or delete the team.", code="shared_organization")
    policy = db.info.get("rights_settings")
    if account.kind == "team" and policy and policy.rights:
        account.sweep_requested = True
    account.deleted_at = account.deleted_at or now
    billing.queue_renewal(db, account)
    for place in db.scalars(
        select(Scene)
        .where(Scene.owner_id == account_id, Scene.deleted_at.is_(None))
        .order_by(Scene.id)
        .with_for_update()
    ):
        place_retention.delete_place(db, place, now)
    if explicit_team and account.kind == "team":
        place_retention.hold_team(db, account_id, hold=True)
    audit.record(db, account_id, "account.deleted", account_id)
    if audit.enabled(db):
        for invite in db.scalars(
            delete(OrganizationInvite)
            .where(OrganizationInvite.account_id == account_id)
            .returning(OrganizationInvite.id)
        ):
            audit.record(db, account_id, "invite.revoked", invite)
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


def settle_team(
    db: Session, org: Account, *, involuntary: bool = False, now: datetime | None = None
) -> None:
    """Caller holds the organization lock. An empty team has nobody to recover it."""
    if org.kind != "team" or org.deleted_at or org.id == FOUNDER_ACCOUNT_ID:
        return
    db.flush()
    roles = set(
        db.scalars(
            select(Membership.role)
            .join(Person)
            .where(Membership.account_id == org.id, Person.deleted_at.is_(None))
        )
    )
    if not roles:
        org.owner_required = False
        request(db, org.id, now)
    elif involuntary and "owner" not in roles and not org.owner_required:
        org.owner_required = True
        audit.record(db, org.id, "organization.owner_required", org.id)


def schedule_empty_teams(db: Session, now: datetime) -> None:
    live = (
        select(Membership.person_id)
        .join(Person)
        .where(Membership.account_id == Account.id, Person.deleted_at.is_(None))
    )
    for org in db.scalars(
        select(Account)
        .where(Account.kind == "team", Account.deleted_at.is_(None), ~live.exists())
        .order_by(Account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    ):
        # A concurrent acceptance could have committed while the lock was pending.
        settle_team(db, org, now=now)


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


def replacement_home(db: Session, person: Person, org: Account) -> Account:
    """A converted shared home keeps its own places and its principal's suspension."""
    organizations.new_home(db, person)
    home = db.get_one(Account, person.legacy_account_id)
    home.suspended_at, home.suspension_reason = org.suspended_at, org.suspension_reason
    return home


def remove_involuntary(db: Session, org_id: uuid.UUID, person_id: uuid.UUID) -> None:
    """SCIM, staff and final erasure have no authority to choose a successor."""
    org = db.get_one(Account, org_id, with_for_update=True, populate_existing=True)
    row = db.get(Membership, (org_id, person_id), populate_existing=True)
    if not row:
        return
    organizations.revoke_issued(db, org_id, person_id)
    db.delete(row)
    audit.record(db, org_id, "membership.removed", person_id)
    person = db.get_one(Person, person_id, with_for_update=True)
    organizations.remove_grants(db, org_id, person)
    if not org.deleted_at and person.legacy_account_id == org.id:
        org.principal_id = org.email = None
        org.kind = "team"
        audit.record(db, org.id, "organization.converted", org.id)
        db.flush()
        if not person.deleted_at:
            replacement_home(db, person, org)
    settle_team(db, org, involuntary=True)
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
    org = organizations.locked(db, org_id, allow_suspended=True)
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


def lock_exit(
    db: Session, person_id: uuid.UUID, value: schema.DeletePerson | None = None
) -> tuple[Person, dict[uuid.UUID, Account], dict[uuid.UUID, Membership]]:
    """Lock every organization, including pending restorations, before locking people."""
    account_ids = select(Membership.account_id).where(Membership.person_id == person_id)
    orgs = {
        org.id: org
        for org in db.scalars(
            select(Account)
            .where(Account.id.in_(account_ids))
            .order_by(Account.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    people = {person_id}
    if value:
        choices = {item.person_id for item in value.teams if isinstance(item, schema.HandOver)}
        if choices:
            people.update(
                db.scalars(
                    select(Membership.person_id).where(
                        Membership.account_id.in_(orgs), Membership.person_id.in_(choices)
                    )
                )
            )
    locked = {
        p.id: p
        for p in db.scalars(
            select(Person)
            .where(Person.id.in_(people))
            .order_by(Person.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    }
    person = locked.get(person_id)
    if not person:
        raise NotFoundError("person", "")
    # Creation and invite acceptance take the person lock. Never proceed on
    # an older membership set or acquire a new organization out of order.
    members = {
        m.account_id: m
        for m in db.scalars(
            select(Membership)
            .where(Membership.person_id == person_id)
            .order_by(Membership.account_id)
            .execution_options(populate_existing=True)
        )
    }
    if orgs.keys() != members.keys():
        raise ConflictError("Memberships changed. Try again.")
    return person, orgs, members


def plan_exit(
    db: Session,
    settings: Settings,
    home_id: uuid.UUID,
    person_id: uuid.UUID,
    value: schema.DeletePerson,
    *,
    personal_only: bool = False,
) -> schema.DecisionsRequired | tuple[Account, list[uuid.UUID]]:
    person, orgs, members = lock_exit(db, person_id, value)
    home = orgs.get(home_id)
    if not home or home.deleted_at or members[home_id].role != "owner":
        raise NotFoundError("membership", "")
    if person.deleted_at or home.kind != "personal" or home.principal_id != person.principal_id:
        raise ConflictError("Choose your personal organization.")
    decisions = []
    exits = []
    for org in orgs.values():
        if org.deleted_at:
            continue
        row = members[org.id]
        others = other_members(db, org, person_id)
        if personal_only and others:
            raise ForbiddenError(
                "Open your account on the web to sign in again.", code="delete_on_web"
            )
        if org.id == home.id and not others:
            continue
        exits.append((org, row))
        if settings.rights and org.id == FOUNDER_ACCOUNT_ID and row.role == "owner":
            raise ConflictError("Transfer founder access first.")
        if row.role != "owner" or any(m.role == "owner" for m in others):
            continue
        if org.id == FOUNDER_ACCOUNT_ID:
            raise ConflictError("Transfer founder access first.")
        if others and not org.suspended_at:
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
            home = replacement_home(db, person, org)
            audit.record(db, org.id, "organization.converted", org.id)
        choice = choices.get(org.id)
        if isinstance(choice, schema.CloseTeam):
            request(db, org.id, explicit_team=True)
        elif isinstance(choice, schema.HandOver):
            if choice.person_id == person.id:
                raise ConflictError("Choose another team member.")
            recipient = promote(db, settings, org, choice.person_id)
            if not recipient.email:
                raise ConflictError("Choose a member with a verified email.")
            notice = uuid.uuid4()
            db.get_one(Membership, (org.id, recipient.id)).ownership_notice_id = notice
            mail.append(notice)
            audit.record(db, org.id, "organization.transferred", recipient.id)
        if row.role == "owner":
            row.role = "viewer"
            audit.record(db, org.id, "membership.role", person.id, role="viewer")
        organizations.revoke_issued(db, org.id, person.id)
    person.deleted_at = utcnow()
    audit.record(db, home.id, "person.deleted", person.id)
    for org, _ in exits:
        settle_team(db, org, involuntary=bool(org.suspended_at))
    return home, mail


def cancel_person(db: Session, person_id: uuid.UUID) -> None:
    """Data-rights cancellation restores the personal home only. Transfers stand."""
    person, orgs, members = lock_exit(db, person_id)
    if not person.legacy_account_id or person.legacy_account_id not in orgs:
        raise ConflictError("Personal account unavailable.")
    home = orgs[person.legacy_account_id]
    now = utcnow()
    place_retention.restorable(person.deleted_at, now)
    if home.kind != "personal" or home.principal_id != person.principal_id:
        raise ConflictError("Choose your personal organization.")
    place_retention.restorable(home.deleted_at, now)
    for scene in db.scalars(
        select(Scene)
        .where(Scene.owner_id == home.id, Scene.deleted_at == home.deleted_at)
        .order_by(Scene.id)
        .with_for_update()
    ):
        place_retention.restore_place(db, scene, now)
    for account_id, member in members.items():
        if account_id != home.id and member.role == "owner":
            member.role = "viewer"
            audit.record(db, account_id, "membership.role", person.id, role="viewer")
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


def legacy_request(db: Session, account_id: uuid.UUID) -> datetime:
    """Use the membership ledger when the personal sign-in has a person binding."""
    person_id = db.scalar(
        select(Person.id)
        .join(Account, Account.principal_id == Person.principal_id)
        .where(Account.id == account_id)
    )
    if person_id is None:
        return request(db, account_id)
    person, orgs, _ = lock_exit(db, person_id)
    home = orgs.get(account_id)
    if (
        not home
        or home.kind != "personal"
        or home.deleted_at
        or person.deleted_at
        or person.legacy_account_id != home.id
        or home.principal_id != person.principal_id
    ):
        raise ConflictError("Personal account unavailable.")
    home = depart(db, person, home)
    return request(db, home.id, person.deleted_at)


def depart(db: Session, person: Person, home: Account) -> Account:
    retire_memberships(db, person, home.id)
    if other_members(db, home, person.id):
        remove_involuntary(db, home.id, person.id)
        home = db.get_one(Account, person.legacy_account_id)
    person.deleted_at = utcnow()
    return home


def request_involuntary(
    db: Session,
    settings: Settings,
    person_id: uuid.UUID,
    *,
    staff: uuid.UUID,
    reason: str,
    subject: str | None = None,
) -> datetime:
    """Staff service entry point after staff authentication. The caller commits."""
    if not settings.organizations:
        raise ForbiddenError("Organizations unavailable.")
    if reason not in {"scim", "suspension", "customer_request"}:
        raise ConflictError("Choose a staff deletion reason.")
    person, orgs, _ = lock_exit(db, person_id)
    home = orgs.get(person.legacy_account_id) if person.legacy_account_id else None
    if (
        not home
        or home.id == FOUNDER_ACCOUNT_ID
        or home.deleted_at
        or home.principal_id != person.principal_id
        or person.deleted_at
    ):
        raise ConflictError("Personal account unavailable.")
    db.info["audit"] = {"actor_kind": "staff", "actor_id": staff}
    if settings.rights:
        from app.services import customer_auth, identity

        if settings.auth_self_hosted and subject is None:
            from app.models.signin import SigninLink

            subject = db.scalar(
                select(SigninLink.subject)
                .where(SigninLink.person_id == person.id, SigninLink.hosted, ~SigninLink.revoked)
                .with_for_update()
            )
            if not subject:
                raise ConflictError("Verified sign-in subject required.")
        else:
            issuer = settings.customer_auth_issuer or customer_auth.origin(settings)
            if not subject or identity.principal_id(issuer, subject) != person.principal_id:
                raise ConflictError("Verified sign-in subject required.")
    home = depart(db, person, home)
    audit.record(db, home.id, "person.deleted", person.id, recovery=(staff, reason))
    if settings.rights and subject:
        return register(db, home.id, person.id, subject, person.email)
    return request(db, home.id, person.deleted_at)


def personal(db: Session, person: Person) -> Account | None:
    """The preview describes only the personal home. plan_exit checks team decisions."""
    query = (
        select(Account, Membership.role)
        .join(Membership)
        .where(Membership.person_id == person.id, Account.deleted_at.is_(None))
        .order_by(Account.id)
    )
    rows = db.execute(query).all()
    home = None
    for org, role in rows:
        if role != "owner":
            continue
        if org.id == FOUNDER_ACCOUNT_ID:
            return None
        if org.principal_id == person.principal_id and org.kind == "personal":
            if db.scalar(
                select(Membership.person_id).where(
                    Membership.account_id == org.id, Membership.person_id != person.id
                )
            ):
                return None
            home = org
    return home


def impact(db: Session, person: Person) -> dict[str, object] | None:
    org = personal(db, person)
    if not org:
        return None
    items = [
        "Profile, consent and sign-in records",
        "Sessions and linked logins",
        "Team memberships",
        "Deletion receipts and de-identified activity stay",
        "Reports and scan requests",
        "Downloads, keys and support access",
    ]
    for model, label in ((Scene, "places"), (Capture, "uploads"), (Site, "sites")):
        count = db.scalar(select(func.count()).where(model.owner_id == org.id))
        if count == 1:
            label = label.removesuffix("s")
        items.append(f"{count} personal {label}")
    return {"items": items, "eraseAt": utcnow() + place_retention.RETENTION}


def register(
    db: Session, home_id: uuid.UUID, person_id: uuid.UUID, subject: str, email: str | None
) -> datetime:
    """Both routes use the exact instant recorded by the locked departure transaction."""
    now = db.get_one(Person, person_id).deleted_at
    if not now:
        raise ConflictError("Account unavailable.")
    when = request(db, home_id, now)
    db.add(
        AccountErasure(
            account_id=home_id, person_id=person_id, subject=subject, email=email, requested_at=now
        )
    )
    if email:
        db.add(Notice(email=email, event="requested", at=now))
    return when


def cancel(db: Session, person_id: uuid.UUID) -> None:
    ticket = db.scalar(
        select(AccountErasure).where(AccountErasure.person_id == person_id).with_for_update()
    )
    if not ticket:
        raise ConflictError("No pending deletion.")
    person, orgs, _ = lock_exit(db, person_id)
    org = orgs.get(ticket.account_id)
    now = utcnow()
    if (
        now >= ticket.requested_at + place_retention.RETENTION
        or not org
        or person.legacy_account_id != ticket.account_id
        or org.deleted_at != ticket.requested_at
        or person.deleted_at != ticket.requested_at
    ):
        raise GoneError("Cancellation period ended.")
    cancel_person(db, person_id)
    if ticket.email:
        db.add(Notice(email=ticket.email, event="cancelled"))
    db.delete(ticket)
    audit.record(db, org.id, "account.restored", person.id)


def deliver(
    db: Session,
    settings: Settings,
    send: Callable[[str, str], None] | None = None,
    *,
    draining: bool = False,
) -> bool:
    """One committed notice per transaction. A relay outage leaves it queued."""
    if not settings.rights and not draining:
        return False
    # Several relays may drain the queue, in order for any one recipient.
    prior = aliased(Notice)
    waiting = select(prior.id).where(prior.email == Notice.email, prior.id < Notice.id).exists()
    row = db.scalar(
        select(Notice)
        .where(~waiting, Notice.next_try.is_(None) | (Notice.next_try <= utcnow()))
        .order_by(Notice.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not row:
        return False
    deadline = (row.at + place_retention.RETENTION).isoformat()
    message = {
        "requested": f"Account deletion requested. Sign in to cancel before {deadline}.",
        "cancelled": "Account deletion cancelled.",
        "done": "Account deletion done.",
    }[row.event]
    try:
        if send:
            send(row.email, message)
        elif settings.invite_smtp_host and settings.invite_from:
            relay = invite_mail.SMTP(
                settings.invite_smtp_host,
                settings.invite_smtp_port,
                settings.invite_from,
                settings.public_web_base,
            )
            relay.deliver(row.email, "Teloverse account deletion", message)
        else:
            raise ConflictError("Configure the mail relay.")
        db.delete(row)
    except invite_mail.AddressRefusedError:
        row.attempts += 1
        if row.attempts >= 8:
            logging.getLogger("twin.retention").error(
                "Deletion notice %s set aside after eight refusals", row.id
            )
            db.delete(row)
        else:
            row.next_try = utcnow() + timedelta(minutes=5 * 2 ** (row.attempts - 1))
    except Exception:
        # A configuration error or a temporary relay outage says nothing
        # about the recipient. Keep the head of this recipient's queue.
        row.next_try = utcnow() + timedelta(minutes=5)
    db.commit()
    return True
