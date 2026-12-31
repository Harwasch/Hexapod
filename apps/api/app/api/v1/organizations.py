"""Organization operations under the selected X-Organization."""

import csv
import io
import json
import secrets
from collections.abc import Iterator
from dataclasses import replace
from datetime import timedelta
from uuid import UUID

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime
from sqlalchemy import Select, delete, literal_column, or_, select
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep
from app.api.gate import LINK_PREFIX, RANK, lock_member
from app.api.v1.account import SignedIn, own_place, require_fresh_sign_in, require_recent_login
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceKey,
    PlaceShare,
    ShareSession,
)
from app.models.base import utcnow
from app.models.scene import Scene
from app.models.signin import SigninPolicy
from app.schemas import organizations as schema
from app.services import (
    account_deletion,
    audit,
    billing,
    invite_mail,
    place_keys,
    place_retention,
    signin,
    usage,
)
from app.services import organizations as teams
from app.services.entitlements import limits, plan_for, read_only
from app.services.errors import ConflictError, ForbiddenError, InvalidInputError, NotFoundError
from app.services.ratelimit import client_key, limits_of

INVITE_LIFE = invite_mail.INVITE_LIFE

router = APIRouter(tags=["organizations"])


def describe(org: Account, role: str, settings: SettingsDep) -> schema.OrganizationRead:
    return schema.OrganizationRead.model_validate(
        dict(
            id=org.id,
            name=org.name,
            kind=org.kind,
            role=role,
            links_allowed=org.settings.get("linksAllowed", True),
            max_link_days=org.settings.get("maxLinkDays", 90),
            purge_after=org.deleted_at + place_retention.RETENTION if org.deleted_at else None,
            suspended=org.suspended_at is not None,
            read_only=read_only(settings, org),
            plan=plan_for(settings, org),
        )
    )


@router.get("/people/me")
def profile(caller: SignedIn, db: DbSession, settings: SettingsDep) -> schema.MyProfile:
    person = db.get_one(Person, caller.person_id)
    org = db.get_one(Account, caller.owner_id)
    return schema.MyProfile(
        missing_policy=caller.missing_policy,
        **schema.PersonRead.model_validate(person).model_dump(),
        home_organization_id=person.legacy_account_id or FOUNDER_ACCOUNT_ID,
        organization=describe(org, caller.role, settings),
    )


@router.patch("/people/me")
def edit_profile(caller: SignedIn, value: schema.NameInput, db: DbSession) -> schema.PersonRead:
    org = lock_member(db, caller)
    person = db.get_one(Person, caller.person_id)
    person.name = value.name
    audit.record(db, org.id, "person.updated", person.id)
    db.commit()
    return schema.PersonRead.model_validate(person)


@router.get("/organizations")
def organizations(
    caller: SignedIn, db: DbSession, settings: SettingsDep
) -> list[schema.OrganizationRead]:
    rows = db.execute(
        select(Account, Membership.role)
        .join(Membership)
        .where(
            Membership.person_id == caller.person_id,
            or_(
                Account.deleted_at.is_(None),
                (Membership.role == "owner") & (Account.kind == "team"),
            ),
        )
        .order_by(Membership.joined_at)
    )
    return [describe(org, role, settings) for org, role in rows]


@router.post("/organizations")
def create_team(
    caller: SignedIn,
    value: schema.NameInput,
    db: DbSession,
    settings: SettingsDep,
    request: Request,
) -> schema.OrganizationRead:
    require_recent_login(caller, db, request)
    person = db.get_one(Person, caller.person_id, with_for_update=True)
    if person.deleted_at:
        raise ForbiddenError("Account unavailable.")
    limits_of(request).new_teams.take(client_key(request, settings))
    usage.admit_team(db, settings, person.id)
    org = Account(kind="team", name=value.name)
    db.add(org)
    db.flush()
    teams.add_owner(db, org, person)
    audit.record(db, org.id, "organization.created", org.id)
    db.commit()
    return describe(org, "owner", settings)


@router.post("/organization/transfer", dependencies=[Depends(require_recent_login)])
def transfer(
    caller: SignedIn, value: schema.Transfer, db: DbSession, settings: SettingsDep
) -> schema.OrganizationRead:
    org = lock_member(db, caller)
    if org.kind != "team" or value.person_id == caller.person_id:
        raise ConflictError("Choose another team member.")
    assert caller.person_id
    recipient = db.get(Membership, (org.id, value.person_id))
    if not recipient or db.get_one(Person, value.person_id, with_for_update=True).deleted_at:
        raise NotFoundError("member", value.person_id)
    if caller.signin_session is not None:
        signin.check_recovery(db, org.id, value.person_id)
    if recipient.role != "owner":
        usage.admit_owner(db, settings, value.person_id)
        recipient.role = "owner"
        audit.record(db, org.id, "membership.role", value.person_id, role="owner")
    db.get_one(Membership, (org.id, caller.person_id)).role = "admin"
    teams.revoke_issued(db, org.id, caller.person_id)
    audit.record(db, org.id, "membership.role", caller.person_id, role="admin")
    audit.record(db, org.id, "organization.transferred", value.person_id)
    db.commit()
    return describe(org, "admin", settings)


@router.delete("/organization", status_code=202, dependencies=[Depends(require_recent_login)])
def delete_organization(caller: SignedIn, db: DbSession) -> schema.OrganizationDeletion:
    org = lock_member(db, caller)
    if org.kind != "team":
        raise ConflictError("Use account deletion.")
    deadline = account_deletion.request(db, org.id, explicit_team=True)
    db.commit()
    billing.after_deletion(db)
    return schema.OrganizationDeletion(purge_after=deadline)


@router.post("/organization/cancel-deletion")
def cancel_deletion(
    caller: SignedIn, db: DbSession, settings: SettingsDep
) -> schema.OrganizationRead:
    org = db.get_one(Account, caller.owner_id, with_for_update=True)
    member = db.scalar(
        select(Membership)
        .join(Person)
        .where(
            Membership.account_id == org.id,
            Membership.person_id == caller.person_id,
            Person.deleted_at.is_(None),
        )
        .with_for_update(of=Person)
    )
    if org.kind != "team" or not member or member.role != "owner" or org.suspended_at:
        raise NotFoundError("organization", "")
    now = utcnow()
    place_retention.restorable(org.deleted_at, now)
    if org.settings.get("ownerDeletion"):
        place_retention.hold_team(db, org.id, hold=False)
    for place in db.scalars(
        select(Scene)
        .where(Scene.owner_id == org.id, Scene.deleted_at == org.deleted_at)
        .order_by(Scene.id)
        .with_for_update()
    ):
        place_retention.restore_place(db, place, now)
    org.deleted_at = None
    org.sweep_requested = False
    org.settings = {k: v for k, v in org.settings.items() if k != "ownerDeletion"}
    billing.queue_renewal(db, org)
    audit.record(db, org.id, "organization.restored", org.id)
    db.commit()
    billing.after_deletion(db)
    return describe(org, "owner", settings)


@router.patch("/organization")
def edit_organization(
    caller: SignedIn, value: schema.OrganizationUpdate, db: DbSession, settings: SettingsDep
) -> schema.OrganizationRead:
    org = lock_member(db, caller)
    if value.name is not None:
        org.name = value.name
    if value.max_link_days is not None:
        org.settings = {**org.settings, "maxLinkDays": value.max_link_days}
        for share in db.scalars(
            select(PlaceShare).where(
                PlaceShare.account_id == org.id,
                PlaceShare.expires_at > utcnow() + timedelta(days=value.max_link_days),
            )
        ):
            share.expires_at = utcnow() + timedelta(days=value.max_link_days)
            audit.record(db, org.id, "link.shortened", share.id)
    if value.links_allowed is not None:
        org.settings = {**org.settings, "linksAllowed": value.links_allowed}
        if not value.links_allowed:
            for issued in db.scalars(
                select(PlaceKey).where(
                    PlaceKey.owner_id == org.id,
                    PlaceKey.revoked_at.is_(None),
                    PlaceKey.scopes.contains(["place:view"]),
                )
            ):
                issued.revoked_at = utcnow()
                audit.record(db, org.id, "key.revoked", issued.id)
            for key in db.scalars(
                delete(PlaceShare)
                .where(PlaceShare.account_id == org.id, PlaceShare.email.is_(None))
                .returning(PlaceShare.id)
            ):
                audit.record(db, org.id, "share.revoked", key)
    audit.record(db, org.id, "organization.updated", org.id)
    db.commit()
    return describe(org, caller.role, settings)


def member_read(person: Person, row: Membership) -> schema.OrganizationMember:
    return schema.OrganizationMember.model_validate(
        {
            **schema.PersonRead.model_validate(person).model_dump(),
            "role": row.role,
            "joined_at": row.joined_at,
        }
    )


@router.get("/memberships")
def members(caller: SignedIn, db: DbSession) -> list[schema.OrganizationMember]:
    rows = db.execute(
        select(Person, Membership)
        .join(Membership)
        .where(Membership.account_id == caller.owner_id, Person.deleted_at.is_(None))
        .order_by(Membership.joined_at)
    )
    return [member_read(person, row) for person, row in rows]


def check_role(caller: SignedIn, role: str) -> None:
    if role == "owner" and caller.role != "owner":
        raise ForbiddenError("Only an Owner can do that.")


def change(
    db: Session, caller: SignedIn, person_id: UUID, role: str | None, settings: SettingsDep
) -> schema.OrganizationMember:
    org = lock_member(db, caller, leaving=role is None and person_id == caller.person_id)
    row = db.get(Membership, (org.id, person_id))
    if not row:
        raise NotFoundError("member", person_id)
    check_role(caller, row.role)
    if role == "owner" or row.role == "owner":
        if caller.signin_session is None:
            require_fresh_sign_in(caller, db)
        else:
            signin.fresh(db, caller.signin_session, "transfer", legacy_time=caller.auth_time)
    person = db.get_one(Person, person_id, with_for_update=True)
    if person.deleted_at:
        raise NotFoundError("member", person_id)
    if org.suspended_at and org.principal_id == person.principal_id:
        raise ForbiddenError("Organization suspended.")
    if role:
        check_role(caller, role)
    if (
        row.role == "owner"
        and role != "owner"
        and not db.scalar(
            select(Membership.person_id)
            .join(Person)
            .where(
                Person.deleted_at.is_(None),
                Membership.account_id == org.id,
                Membership.person_id != person_id,
                Membership.role == "owner",
            )
        )
        and not (
            org.suspended_at
            and not role
            and person_id == caller.person_id
            and org.id != FOUNDER_ACCOUNT_ID
        )
    ):
        raise ConflictError("Keep at least one Owner.")
    if caller.signin_session is not None and role == "owner":
        signin.check_recovery(db, org.id, person.id)
    if role == "owner" and row.role != "owner":
        usage.admit_owner(db, settings, person_id)
    if not role or RANK[role] < RANK[row.role]:
        teams.revoke_issued(db, org.id, person_id)
    # Disconnect the legacy sign-in mapping too, including during a rollback.
    if role != "owner" and org.principal_id == person.principal_id:
        org.principal_id = org.email = None
        org.kind = "team"
        audit.record(db, org.id, "organization.converted", org.id)
        db.flush()
        teams.new_home(db, person)
    if role:
        row.role = role
        audit.record(db, org.id, "membership.role", person_id, role=role)
    else:
        db.delete(row)
        if org.id == FOUNDER_ACCOUNT_ID:
            person.founder_granted = False
            if person.legacy_account_id is None:
                teams.new_home(db, person)
        if person.last_account_id == org.id:
            person.last_account_id = person.legacy_account_id or FOUNDER_ACCOUNT_ID
        audit.record(db, org.id, "membership.removed", person_id)
        teams.remove_grants(db, org.id, person)
        account_deletion.settle_team(db, org, involuntary=bool(org.suspended_at))
    result = member_read(person, row)
    db.commit()
    billing.after_deletion(db)
    return result


@router.patch("/memberships/{person_id}")
def change_role(
    caller: SignedIn,
    person_id: UUID,
    value: schema.RoleChange,
    db: DbSession,
    settings: SettingsDep,
) -> schema.OrganizationMember:
    return change(db, caller, person_id, value.role, settings)


@router.delete("/memberships/{person_id}", status_code=204)
def remove_member(caller: SignedIn, person_id: UUID, db: DbSession, settings: SettingsDep) -> None:
    change(db, caller, person_id, None, settings)


@router.post("/organization/leave", status_code=204)
def leave(caller: SignedIn, db: DbSession, settings: SettingsDep) -> None:
    assert caller.person_id
    change(db, caller, caller.person_id, None, settings)


@router.get("/invites")
def invites(caller: SignedIn, db: DbSession) -> list[schema.OrganizationInviteRead]:
    return [
        schema.OrganizationInviteRead.model_validate(row)
        for row in db.scalars(
            select(OrganizationInvite).where(OrganizationInvite.account_id == caller.owner_id)
        )
    ]


@router.post("/invites")
def invite(
    caller: SignedIn, value: schema.InvitationInput, db: DbSession, request: Request
) -> schema.OrganizationInviteRead:
    org = lock_member(db, caller)
    check_role(caller, value.role)
    if value.role == "owner":
        signin.fresh(db, caller.signin_session, "transfer", legacy_time=caller.auth_time)
    row = db.scalar(
        select(OrganizationInvite).where(
            OrganizationInvite.account_id == org.id, OrganizationInvite.email == value.email
        )
    )
    if not row:
        row = OrganizationInvite(account_id=org.id, email=value.email)
        db.add(row)
    else:
        check_role(caller, row.role)
    assert caller.person_id
    invite_mail.send_invitation(request, db, row, value.role, caller.person_id)
    return schema.OrganizationInviteRead.model_validate(row)


def pending(db: Session, caller: SignedIn, invite_id: UUID) -> OrganizationInvite:
    org = lock_member(db, caller)
    row = db.get(OrganizationInvite, invite_id)
    if not row or row.account_id != org.id:
        raise NotFoundError("invitation", invite_id)
    check_role(caller, row.role)
    return row


@router.post("/invites/{invite_id}/resend")
def resend(
    caller: SignedIn, invite_id: UUID, db: DbSession, request: Request
) -> schema.OrganizationInviteRead:
    row = pending(db, caller, invite_id)
    if row.role == "owner":
        signin.fresh(db, caller.signin_session, "transfer", legacy_time=caller.auth_time)
    assert caller.person_id
    invite_mail.send_invitation(request, db, row, row.role, caller.person_id)
    return schema.OrganizationInviteRead.model_validate(row)


@router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(caller: SignedIn, invite_id: UUID, db: DbSession) -> None:
    row = pending(db, caller, invite_id)
    audit.record(db, row.account_id, "invite.revoked", row.id)
    db.delete(row)
    db.commit()


@router.post("/invites/accept")
def accept_invite(
    caller: SignedIn, value: schema.RedeemToken, db: DbSession, settings: SettingsDep
) -> schema.OrganizationRead:
    match = OrganizationInvite.token_hash == place_keys.digest(value.token.get_secret_value())
    org_id = db.scalar(select(OrganizationInvite.account_id).where(match))
    if not org_id or not caller.email:
        raise NotFoundError("invitation", "")
    org = teams.locked(db, org_id)
    row = db.scalar(
        select(OrganizationInvite).where(
            match,
            OrganizationInvite.account_id == org_id,
            OrganizationInvite.email == caller.email,
            OrganizationInvite.expires_at > utcnow(),
        )
    )
    if not row:
        raise NotFoundError("invitation", "")
    inviter = db.scalar(
        select(Membership.role)
        .join(Person)
        .where(
            Membership.account_id == org.id,
            Membership.person_id == row.invited_by,
            Person.deleted_at.is_(None),
        )
    )
    if inviter not in ("admin", "owner") or (row.role == "owner" and inviter != "owner"):
        raise NotFoundError("invitation", "")
    person = db.get_one(Person, caller.person_id, with_for_update=True)
    if caller.signin_session is not None:
        if row.role == "owner":
            signin.fresh(db, caller.signin_session, "transfer", legacy_time=caller.auth_time)
            signin.check_recovery(db, org.id, person.id)
        signin.welcome_back(db, org.id, person.id, row.expires_at - INVITE_LIFE)
    if person.deleted_at or person.email != caller.email:
        raise NotFoundError("invitation", "")
    if db.get(Membership, (org.id, person.id)):
        raise ConflictError("Already a member.")
    if row.role == "owner":
        usage.admit_owner(db, settings, person.id)
    usage.admit_seat(db, settings, org)
    db.add(Membership(account_id=org.id, person_id=person.id, role=row.role))
    person.last_account_id = org.id
    db.delete(row)
    audit.record(db, org.id, "invite.accepted", row.id)
    audit.record(db, org.id, "membership.joined", person.id, role=row.role)
    db.commit()
    return describe(org, row.role, settings)


@router.get("/places/{scene_id}/shares")
def shares(caller: SignedIn, scene_id: UUID, db: DbSession) -> list[schema.PlaceShareRead]:
    own_place(db, caller, scene_id)
    return [
        schema.PlaceShareRead.model_validate(row)
        for row in db.scalars(
            select(PlaceShare).where(
                PlaceShare.scene_id == scene_id, PlaceShare.account_id == caller.owner_id
            )
        )
    ]


@router.post("/places/{scene_id}/shares")
def share_place(
    caller: SignedIn, scene_id: UUID, value: schema.ShareByEmail, db: DbSession, request: Request
) -> schema.PlaceShareDelivery:
    org = lock_member(db, caller)
    own_place(db, caller, scene_id)
    row = db.scalar(
        select(PlaceShare).where(
            PlaceShare.scene_id == scene_id,
            PlaceShare.account_id == org.id,
            PlaceShare.email == value.email,
        )
    )
    settings = request.app.state.settings
    sender = getattr(request.app.state, "invite_sender", None)
    if sender is None and settings.invite_smtp_host and settings.invite_from:
        sender = invite_mail.delivery(request)
    notify = getattr(sender, "share", None)
    if notify:
        assert caller.person_id
        usage.reserve_delivery(
            db, settings, org.id, caller.person_id, place_keys.digest(value.email)
        )
    previous = row.role if row else None
    if not row:
        row = PlaceShare(scene_id=scene_id, account_id=org.id, email=value.email)
        db.add(row)
    row.role = value.role
    if not row.id:
        db.flush()
    audit.record(db, org.id, "share.granted", row.id, role=row.role)
    if not notify:
        db.commit()
        return schema.PlaceShareDelivery.model_validate(row)
    version = invite_mail.commit_grant(db, row)
    result = schema.PlaceShareDelivery.model_validate(row)
    try:
        notify(value.email, scene_id)
        result.delivery = "sent"
    except invite_mail.DeliveryRefusedError:
        current = db.scalar(
            select(PlaceShare)
            .where(PlaceShare.id == row.id, literal_column("xmin::text") == version)
            .with_for_update()
        )
        if current:
            if previous:
                current.role = previous
                audit.record(db, org.id, "share.granted", row.id, role=previous)
            else:
                db.delete(current)
                audit.record(db, org.id, "share.revoked", row.id)
        db.commit()
        raise
    except (ConflictError, OSError):
        result.delivery = "unknown"
    return result


@router.post("/places/{scene_id}/links")
def create_link(
    caller: SignedIn, scene_id: UUID, value: schema.LinkInput, db: DbSession, response: Response
) -> schema.IssuedShareLink:
    org = lock_member(db, caller)
    own_place(db, caller, scene_id)
    if not org.settings.get("linksAllowed", True):
        raise ForbiddenError("Links disabled.")
    if value.days > org.settings.get("maxLinkDays", 90):
        raise InvalidInputError("Choose a shorter duration.")
    secret = secrets.token_urlsafe(32)
    row = PlaceShare(
        scene_id=scene_id,
        account_id=org.id,
        role="viewer",
        expires_at=utcnow() + timedelta(days=value.days),
        token_hash=place_keys.digest(secret),
    )
    db.add(row)
    db.flush()
    audit.record(db, org.id, "link.created", row.id)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    return schema.IssuedShareLink(
        **schema.PlaceShareRead.model_validate(row).model_dump(), token=secret
    )


@router.delete("/places/{scene_id}/shares/{share_id}", status_code=204)
def revoke_share(caller: SignedIn, scene_id: UUID, share_id: UUID, db: DbSession) -> None:
    org = lock_member(db, caller)
    own_place(db, caller, scene_id)
    row = db.get(PlaceShare, share_id)
    if not row or row.scene_id != scene_id or row.account_id != org.id:
        raise NotFoundError("share", share_id)
    db.delete(row)
    audit.record(db, org.id, "share.revoked", share_id)
    db.commit()


@router.post("/shares/open")
def open_link(value: schema.RedeemToken, db: DbSession, response: Response) -> schema.SharedSession:
    match = PlaceShare.token_hash == place_keys.digest(value.token.get_secret_value())
    owner = db.scalar(select(PlaceShare.account_id).where(match))
    if not owner:
        raise NotFoundError("link", "")
    org = db.get(Account, owner, with_for_update=True)
    if not org or org.deleted_at or org.suspended_at:
        raise NotFoundError("link", "")
    row = db.scalar(
        select(PlaceShare)
        .join(Scene)
        .where(
            match,
            PlaceShare.account_id == org.id,
            Scene.owner_id == org.id,
            Scene.deleted_at.is_(None),
            PlaceShare.expires_at > utcnow(),
        )
        .with_for_update()
    )
    if not row or not org.settings.get("linksAllowed", True):
        raise NotFoundError("link", "")
    session = LINK_PREFIX + secrets.token_urlsafe(32)
    db.add(ShareSession(share_id=row.id, session_hash=place_keys.digest(session)))
    # The organization lock serializes simultaneous opens. Use only the
    # permitted audit fields, without an extra cookie or visitor identifier.
    visitor = db.info["audit"]
    today = utcnow().replace(hour=0, minute=0, second=0, microsecond=0)
    seen = db.scalar(
        select(AuditEvent.id)
        .where(
            AuditEvent.account_id == org.id,
            AuditEvent.action == "link.opened",
            AuditEvent.target_id == row.id,
            AuditEvent.at >= today,
            AuditEvent.actor_id == visitor["actor_id"],
            AuditEvent.ip == visitor["ip"],
            AuditEvent.user_agent == visitor["user_agent"],
        )
        .limit(1)
    )
    if not seen:
        audit.record(db, org.id, "link.opened", row.id)
    db.commit()
    response.headers["Cache-Control"] = "no-store"
    assert row.expires_at
    return schema.SharedSession(scene_id=row.scene_id, bearer=session, expires_at=row.expires_at)


def events(
    caller: SignedIn,
    action: str | None,
    actor_id: UUID | None,
    target_id: UUID | None,
    since: AwareDatetime | None,
    until: AwareDatetime | None,
) -> Select[tuple[AuditEvent]]:
    stmt = select(AuditEvent).where(AuditEvent.account_id == caller.owner_id)
    if action is not None:
        stmt = stmt.where(AuditEvent.action == action)
    if actor_id is not None:
        stmt = stmt.where(AuditEvent.actor_id == actor_id)
    if target_id is not None:
        stmt = stmt.where(AuditEvent.target_id == target_id)
    if since is not None:
        stmt = stmt.where(AuditEvent.at >= since)
    if until is not None:
        stmt = stmt.where(AuditEvent.at < until)
    return stmt.order_by(AuditEvent.id.desc())


def activity_rows(
    db: DbSession, caller: SignedIn, stmt: Select[tuple[AuditEvent]], labels: bool
) -> Iterator[schema.ActivityRead]:
    for batch in db.scalars(stmt.execution_options(yield_per=256)).partitions():
        rows = [schema.ActivityRead.model_validate(row) for row in batch]
        for item in rows:
            if item.actor_kind == "staff":
                item.ip = item.user_agent = None
        if not labels:
            yield from rows
            continue
        # Resolve only live, visible records. No names or addresses in the audit trail.
        lock_member(db, replace(caller, allow_suspended=True), for_update=False)
        ids = {key for r in rows for key in (r.actor_id, r.target_id) if key}
        members = {
            p.id: p.name or p.email
            for p in db.scalars(
                select(Person)
                .join(Membership)
                .where(
                    Membership.account_id == caller.owner_id,
                    Person.id.in_(ids),
                    Person.deleted_at.is_(None),
                )
            )
        }
        invites = {
            i.id: i.email
            for i in db.scalars(
                select(OrganizationInvite).where(
                    OrganizationInvite.account_id == caller.owner_id, OrganizationInvite.id.in_(ids)
                )
            )
        }
        shares = {
            s.id: s.email or "View link"
            for s in db.scalars(
                select(PlaceShare).where(
                    PlaceShare.account_id == caller.owner_id, PlaceShare.id.in_(ids)
                )
            )
        }
        for row in rows:
            if row.actor_kind == "person" and row.actor_id:
                row.actor_name = members.get(row.actor_id) or "Former member"
            if key := row.target_id:
                if row.action.startswith("invite."):
                    row.target_name = invites.get(key) or (
                        row.actor_name if row.action == "invite.accepted" else "Invitation"
                    )
                elif row.action.startswith(("share.", "link.")):
                    row.target_name = shares.get(key, "Place share")
                elif (
                    row.action.startswith(("membership.", "person."))
                    or row.action == "organization.transferred"
                ):
                    row.target_name = members.get(key) or "Former member"
            yield row


@router.get("/activity", response_model_exclude_unset=True)
def activity(
    caller: SignedIn,
    db: DbSession,
    action: str | None = None,
    actor_id: UUID | None = None,
    target_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    before: int | None = None,
    labels: bool = False,
) -> list[schema.ActivityRead]:
    stmt = events(caller, action, actor_id, target_id, since, until)
    if before is not None:
        stmt = stmt.where(AuditEvent.id < before)
    return list(activity_rows(db, caller, stmt.limit(100), labels))


@router.get(
    "/activity.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def activity_csv(
    caller: SignedIn,
    db: DbSession,
    action: str | None = None,
    actor_id: UUID | None = None,
    target_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    labels: bool = False,
) -> Response:
    stmt = events(caller, action, actor_id, target_id, since, until)
    assert caller.owner_id
    audit.record(db, caller.owner_id, "activity.exported", caller.owner_id)
    db.commit()

    def lines() -> Iterator[str]:
        buf = io.StringIO()
        writer = csv.writer(buf)
        columns = [
            key
            for key in schema.ActivityRead.model_fields
            if labels or key not in {"actor_name", "target_name"}
        ]
        writer.writerow(columns)
        yield buf.getvalue()
        for row in activity_rows(db, caller, stmt, labels):
            buf.seek(0)
            buf.truncate()
            data = row.model_dump(mode="json")
            data["detail"] = json.dumps(data["detail"])
            writer.writerow(
                "'" + cell
                if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@"))
                else cell
                for cell in (data[key] for key in columns)
            )
            yield buf.getvalue()

    return StreamingResponse(
        lines(),
        media_type="text/csv",
        headers={
            "Content-Disposition": 'attachment; filename="activity.csv"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/entitlements")
def entitlements(caller: SignedIn, db: DbSession, settings: SettingsDep) -> schema.Entitlements:
    if not (settings.auth_self_hosted and settings.sso):
        return limits(settings, plan_for(settings, db.get_one(Account, caller.owner_id)))
    configured = (
        select(SigninPolicy.entitled_plan)
        .where(
            SigninPolicy.account_id == Account.id,
            SigninPolicy.provider.is_not(None),
            SigninPolicy.verified_domain.is_not(None),
        )
        .scalar_subquery()
    )
    org, enabled = db.execute(
        select(Account, configured).where(Account.id == caller.owner_id)
    ).one()
    return limits(
        settings, plan_for(settings, org), company_configured=enabled == plan_for(settings, org)
    )
