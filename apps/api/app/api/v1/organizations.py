"""Organization operations under the selected X-Organization."""

import csv
import io
import json
from collections.abc import Iterator
from uuid import UUID

from fastapi import APIRouter, Response
from fastapi.responses import StreamingResponse
from pydantic import AwareDatetime
from sqlalchemy import Select, delete, select
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep
from app.api.gate import lock_member
from app.api.v1.account import SignedIn
from app.models.account import (
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    PlaceShare,
)
from app.schemas import organizations as schema
from app.services import audit, usage
from app.services import organizations as teams
from app.services.entitlements import limits
from app.services.errors import ConflictError, ForbiddenError, NotFoundError

router = APIRouter(tags=["organizations"])


def describe(org: Account, role: str) -> schema.OrganizationRead:
    return schema.OrganizationRead.model_validate(
        dict(
            id=org.id,
            name=org.name,
            kind=org.kind,
            role=role,
            links_allowed=org.settings.get("linksAllowed", True),
            suspended=org.suspended_at is not None,
            plan=org.plan,
        )
    )


@router.get("/people/me")
def profile(caller: SignedIn, db: DbSession) -> schema.MyProfile:
    person = db.get_one(Person, caller.person_id)
    org = db.get_one(Account, caller.owner_id)
    return schema.MyProfile(
        **schema.PersonRead.model_validate(person).model_dump(),
        organization=describe(org, caller.role),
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
def organizations(caller: SignedIn, db: DbSession) -> list[schema.OrganizationRead]:
    rows = db.execute(
        select(Account, Membership.role)
        .join(Membership)
        .where(Membership.person_id == caller.person_id, Account.deleted_at.is_(None))
        .order_by(Membership.joined_at)
    )
    return [describe(org, role) for org, role in rows]


@router.post("/organizations")
def create_team(
    caller: SignedIn, value: schema.NameInput, db: DbSession, settings: SettingsDep
) -> schema.OrganizationRead:
    person = db.get_one(Person, caller.person_id, with_for_update=True)
    if person.deleted_at:
        raise ForbiddenError("Account unavailable.")
    usage.admit_new_account(db, settings)
    org = Account(kind="team", name=value.name)
    db.add(org)
    db.flush()
    teams.add_owner(db, org, person)
    audit.record(db, org.id, "organization.created", org.id)
    db.commit()
    return describe(org, "owner")


@router.patch("/organization")
def edit_organization(
    caller: SignedIn, value: schema.OrganizationUpdate, db: DbSession
) -> schema.OrganizationRead:
    org = lock_member(db, caller)
    if value.name is not None:
        org.name = value.name
    if value.links_allowed is not None:
        org.settings = {**org.settings, "linksAllowed": value.links_allowed}
        if not value.links_allowed:
            for key in db.scalars(
                delete(PlaceShare)
                .where(PlaceShare.account_id == org.id, PlaceShare.email.is_(None))
                .returning(PlaceShare.id)
            ):
                audit.record(db, org.id, "share.revoked", key)
    audit.record(db, org.id, "organization.updated", org.id)
    db.commit()
    return describe(org, caller.role)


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
        .where(Membership.account_id == caller.owner_id)
        .order_by(Membership.joined_at)
    )
    return [member_read(person, row) for person, row in rows]


def check_role(caller: SignedIn, role: str) -> None:
    if role == "owner" and caller.role != "owner":
        raise ForbiddenError("Only an Owner can do that.")


def change(
    db: Session, caller: SignedIn, person_id: UUID, role: str | None
) -> schema.OrganizationMember:
    org = lock_member(db, caller)
    row = db.get(Membership, (org.id, person_id))
    if not row:
        raise NotFoundError("member", person_id)
    check_role(caller, row.role)
    if role:
        check_role(caller, role)
    if (
        row.role == "owner"
        and role != "owner"
        and not db.scalar(
            select(Membership.person_id).where(
                Membership.account_id == org.id,
                Membership.person_id != person_id,
                Membership.role == "owner",
            )
        )
    ):
        raise ConflictError("Keep at least one Owner.")
    person = db.get_one(Person, person_id)
    if role:
        row.role = role
        audit.record(db, org.id, "membership.role", person_id, role=role)
    else:
        db.delete(row)
        audit.record(db, org.id, "membership.removed", person_id)
        # Pending invitations and direct shares cannot silently undo removal.
        if person.email:
            for key in db.scalars(
                delete(OrganizationInvite)
                .where(
                    OrganizationInvite.account_id == org.id,
                    OrganizationInvite.email == person.email.lower(),
                )
                .returning(OrganizationInvite.id)
            ):
                audit.record(db, org.id, "invite.revoked", key)
        for key in db.scalars(
            delete(PlaceShare)
            .where(
                PlaceShare.account_id == org.id,
                (PlaceShare.person_id == person_id)
                | (PlaceShare.email == (person.email or "").lower()),
            )
            .returning(PlaceShare.id)
        ):
            audit.record(db, org.id, "share.revoked", key)
    result = member_read(person, row)
    db.commit()
    return result


@router.patch("/memberships/{person_id}")
def change_role(
    caller: SignedIn, person_id: UUID, value: schema.RoleChange, db: DbSession
) -> schema.OrganizationMember:
    return change(db, caller, person_id, value.role)


@router.delete("/memberships/{person_id}", status_code=204)
def remove_member(caller: SignedIn, person_id: UUID, db: DbSession) -> None:
    change(db, caller, person_id, None)


@router.post("/organization/leave", status_code=204)
def leave(caller: SignedIn, db: DbSession) -> None:
    assert caller.person_id
    change(db, caller, caller.person_id, None)


@router.get("/invites")
def invites(caller: SignedIn) -> list[schema.OrganizationInviteRead]:
    raise NotFoundError("organization", "")


@router.post("/invites")
def invite(caller: SignedIn, value: schema.InvitationInput) -> schema.OrganizationInviteRead:
    raise NotFoundError("organization", "")


@router.post("/invites/{invite_id}/resend")
def resend(caller: SignedIn, invite_id: UUID) -> schema.OrganizationInviteRead:
    raise NotFoundError("organization", "")


@router.delete("/invites/{invite_id}", status_code=204)
def revoke_invite(caller: SignedIn, invite_id: UUID) -> None:
    raise NotFoundError("organization", "")


@router.post("/invites/accept")
def accept_invite(caller: SignedIn, value: schema.RedeemToken) -> schema.OrganizationRead:
    raise NotFoundError("organization", "")


@router.get("/places/{scene_id}/shares")
def shares(caller: SignedIn, scene_id: UUID) -> list[schema.PlaceShareRead]:
    raise NotFoundError("organization", "")


@router.post("/places/{scene_id}/shares")
def share_place(
    caller: SignedIn, scene_id: UUID, value: schema.ShareByEmail
) -> schema.PlaceShareRead:
    raise NotFoundError("organization", "")


@router.post("/places/{scene_id}/links")
def create_link(
    caller: SignedIn, scene_id: UUID, value: schema.LinkInput
) -> schema.IssuedShareLink:
    raise NotFoundError("organization", "")


@router.delete("/places/{scene_id}/shares/{share_id}", status_code=204)
def revoke_share(caller: SignedIn, scene_id: UUID, share_id: UUID) -> None:
    raise NotFoundError("organization", "")


@router.post("/shares/open")
def open_link(value: schema.RedeemToken) -> schema.SharedSession:
    raise NotFoundError("organization", "")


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


@router.get("/activity")
def activity(
    caller: SignedIn,
    db: DbSession,
    action: str | None = None,
    actor_id: UUID | None = None,
    target_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
    before: int | None = None,
) -> list[schema.ActivityRead]:
    stmt = events(caller, action, actor_id, target_id, since, until)
    if before is not None:
        stmt = stmt.where(AuditEvent.id < before)
    return [schema.ActivityRead.model_validate(row) for row in db.scalars(stmt.limit(100))]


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
) -> Response:
    stmt = events(caller, action, actor_id, target_id, since, until)
    assert caller.owner_id
    audit.record(db, caller.owner_id, "activity.exported", caller.owner_id)
    db.commit()

    def lines() -> Iterator[str]:
        buf = io.StringIO()
        writer = csv.writer(buf)
        writer.writerow(schema.ActivityRead.model_fields.keys())
        yield buf.getvalue()
        for row in db.scalars(stmt.execution_options(yield_per=256)):
            buf.seek(0)
            buf.truncate()
            data = schema.ActivityRead.model_validate(row).model_dump(mode="json")
            data["detail"] = json.dumps(data["detail"])
            writer.writerow(
                "'" + cell
                if isinstance(cell, str) and cell.lstrip().startswith(("=", "+", "-", "@"))
                else cell
                for cell in data.values()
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
    return limits(settings, db.get_one(Account, caller.owner_id).plan)
