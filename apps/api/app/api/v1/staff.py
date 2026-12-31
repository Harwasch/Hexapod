"""Reasoned staff operations. Every response is private and transaction-bound."""

import contextlib
import secrets
from base64 import b64encode
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Request
from sqlalchemy import func, or_, select, text
from sqlalchemy.orm import Session

from app.api.deps import DbSession, SettingsDep
from app.api.gate import caller_of
from app.api.v1 import places, scenes
from app.models import Capture, Job
from app.models.account import (
    FOUNDER_ACCOUNT_ID,
    GUEST_ACCOUNT_ID,
    AccessLog,
    Account,
    AuditEvent,
    Membership,
    OrganizationInvite,
    Person,
    Staff,
    SupportGrant,
    UsageEvent,
)
from app.models.base import utcnow
from app.models.report import Report
from app.models.scan_request import ScanRequest
from app.models.scene import Scene
from app.schemas import staff as schema
from app.schemas.organizations import OrganizationInviteRead
from app.schemas.report import ReportRead
from app.services import (
    account_deletion,
    adjustments,
    audit,
    entitlements,
    invite_mail,
    organizations,
    place_keys,
    signin,
    staff,
    staff_billing,
    usage,
)
from app.services.errors import ConflictError, ForbiddenError, NotFoundError


@dataclass(frozen=True)
class Operation:
    db: Session
    person: UUID
    role: str
    action: str

    def finish(
        self,
        value: schema.StaffReason,
        org: UUID = FOUNDER_ACCOUNT_ID,
        target: UUID | None = None,
        *,
        search: tuple[str, int, int] | None = None,
    ) -> None:
        name = "support.visit" if self.action == "visit" else "staff." + self.action
        audit.record(
            self.db, org, name, target, recovery=(self.person, value.reason), search=search
        )
        self.db.commit()


def operation(request: Request, db: DbSession) -> Operation:
    caller = caller_of(request)
    person = caller.person_id
    if not person:
        raise ForbiddenError("Sign in.")
    action = request.scope["route"].path_format.rsplit("/", 1)[-1]
    if action in {"role", "retire"}:
        staff.serialize(db)
    else:
        db.execute(text("SELECT pg_advisory_xact_lock_shared(hashtextextended('staff', 1))"))
    staff.check_session(db, person, caller.signin_session, caller.signin_method)
    role = staff.authorize(db, person, action)
    db.info["audit"]["actor_kind"] = "staff"
    return Operation(db, person, role, action)


Op = Annotated[Operation, Depends(operation)]
router = APIRouter(prefix="/staff", tags=["staff"], dependencies=[Depends(operation)])


@router.post("/session")
def session(op: Op, value: schema.StaffReason) -> schema.StaffSession:
    op.finish(value)
    return schema.StaffSession(
        person_id=op.person, role=op.role, actions=sorted(staff.ACTIONS[op.role])
    )


@router.post("/role")
def role(op: Op, value: schema.StaffRoleChange) -> None:
    staff.change_role(op.db, op.person, value.person_id, value.role)
    op.finish(value, target=value.person_id)


_search_key = secrets.token_hex(32)


@router.post("/find")
def find(op: Op, value: schema.StaffSearch, settings: SettingsDep) -> list[schema.StaffSummary]:
    import hmac

    query = value.query
    matched = (
        select(Membership.account_id)
        .join(Person)
        .where(
            or_(
                func.lower(Person.email) == query.lower(),
                Person.name.icontains(query, autoescape=True),
            )
        )
    )
    filters = [Account.name.icontains(query, autoescape=True), Account.id.in_(matched)]
    with contextlib.suppress(ValueError):
        filters.append(Account.id == UUID(query))
    rows = op.db.scalars(
        select(Account)
        .where(Account.id.not_in([FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID]), or_(*filters))
        .order_by(Account.name, Account.id)
        .offset(value.offset)
        .limit(50)
    )
    result = [schema.StaffSummary.model_validate(row) for row in rows]
    digest = hmac.digest(
        (settings.api_write_token or _search_key).encode(), query.casefold().encode(), "sha256"
    ).hex()
    op.finish(value, search=(digest, len(result), value.offset))
    return result


def organization(op: Op, value: schema.StaffOrganization) -> Account:
    if value.organization_id in (FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID):
        raise NotFoundError("organization", "")
    if op.action == "customer":
        org = op.db.get(Account, value.organization_id)
        if not org:
            raise NotFoundError("organization", "")
        return org
    return organizations.locked(
        op.db,
        value.organization_id,
        allow_suspended=op.action in {"restore", "suspend", "refund", "credit", "retire", "assign"},
    )


def people(rows: Iterable[tuple[Person, str]]) -> list[schema.StaffPerson]:
    return [
        schema.StaffPerson(id=p.id, name=p.name, email=p.email, deleted_at=p.deleted_at, role=role)
        for p, role in rows
    ]


@router.post("/directory")
def directory(op: Op, value: schema.StaffReason) -> list[schema.StaffPerson]:
    rows = op.db.execute(select(Person, Staff.role).join(Staff).order_by(Person.name, Person.id))
    result = people(rows.tuples())
    op.finish(value)
    return result


@router.post("/customer")
def customer(op: Op, value: schema.StaffOrganization, request: Request) -> schema.StaffCustomer:
    org = organization(op, value)
    db = op.db
    members = db.execute(
        select(Person, Membership.role)
        .join(Membership)
        .where(Membership.account_id == org.id)
        .order_by(Membership.joined_at)
    )
    invites = db.scalars(select(OrganizationInvite).where(OrganizationInvite.account_id == org.id))
    jobs = db.scalars(
        select(Job)
        .join(Capture)
        .where(Capture.owner_id == org.id)
        .order_by(Job.created_at.desc())
        .limit(50)
    )
    counts = dict(
        db.execute(
            select(UsageEvent.kind, func.count())
            .where(UsageEvent.owner_id == org.id, UsageEvent.at > utcnow() - usage.DAY)
            .group_by(UsageEvent.kind)
        )
        .tuples()
        .all()
    )
    billing = staff_billing.adapter(request)
    result = schema.StaffCustomer(
        **schema.StaffSummary.model_validate(org).model_dump(),
        plan=staff_billing.plan(request, org),
        people=people(members.tuples()),
        places=list(
            db.scalars(
                select(Scene.id)
                .where(Scene.owner_id == org.id, Scene.deleted_at.is_(None))
                .order_by(Scene.created_at.desc())
            )
        ),
        invites=[OrganizationInviteRead.model_validate(row) for row in invites],
        builds=[schema.StaffBuild.model_validate(job) for job in jobs],
        daily_builds=counts.get("build", 0),
        daily_scans=counts.get("scan", 0),
        storage_bytes=staff_billing.stored_bytes(db, org.id),
        generated_bytes=staff_billing.generated_bytes(request, org),
        adjustments=billing is not None and op.role == "admin",
        adjustment_uncertain=op.role == "admin" and bool(org.billing_state.get("adjustment")),
        payments=billing.choices(org)
        if op.role == "admin" and isinstance(billing, adjustments.Adjustments)
        else [],
    )
    op.finish(value, org.id, org.id)
    return result


@router.post("/visit")
def visit(op: Op, value: schema.StaffVisit) -> schema.StaffPlace:
    org = organization(op, value)
    db = op.db
    scene = db.scalar(
        select(Scene)
        .where(Scene.id == value.place_id, Scene.owner_id == org.id, Scene.deleted_at.is_(None))
        .with_for_update(read=True)
    )
    grant = db.scalar(
        select(SupportGrant.id)
        .where(
            SupportGrant.owner_id == org.id,
            SupportGrant.scene_id == value.place_id,
            SupportGrant.revoked_at.is_(None),
            SupportGrant.expires_at > func.statement_timestamp(),
        )
        .with_for_update(read=True)
    )
    if not scene or not grant:
        raise NotFoundError("place", "")
    detail = scenes.describe(db, scene)
    image = None
    if detail.thumbnail_version is not None:
        cover = places.cover(scene.id, detail.thumbnail_version, db)
        image = b64encode(cover.body).decode("ascii")
    result = schema.StaffPlace(scene=detail, thumbnail=image)
    db.add(
        AccessLog(
            owner_id=org.id,
            scene_id=scene.id,
            grant_id=grant,
            credential="staff",
            method="POST",
            path="/api/v1/staff/visit",
        )
    )
    op.finish(value, org.id, scene.id)
    return result


@router.post("/suspend")
@router.post("/restore")
def suspension(op: Op, value: schema.StaffOrganization) -> None:
    org = organization(op, value)
    suspend = op.action == "suspend"
    if bool(org.suspended_at) == suspend:
        raise ConflictError("State changed.")
    org.suspended_at = utcnow() if suspend else None
    org.suspension_reason = value.reason if suspend else None
    op.finish(value, org.id, org.id)


@router.post("/resend")
def resend(op: Op, value: schema.StaffInvite, request: Request, settings: SettingsDep) -> None:
    org = organization(op, value)
    db = op.db
    row = db.get(OrganizationInvite, value.invite_id)
    if not row or row.account_id != org.id:
        raise NotFoundError("invitation", "")
    # Keep the original inviter as the source of customer authority.
    role = db.scalar(
        select(Membership.role)
        .join(Person)
        .where(
            Membership.account_id == org.id,
            Membership.person_id == row.invited_by,
            Person.deleted_at.is_(None),
        )
    )
    if role not in ("owner", "admin") or (row.role == "owner" and role != "owner"):
        raise NotFoundError("invitation", "")
    if row.role == "owner":
        signin.fresh(db, caller_of(request).signin_session, "transfer", team=True)
    sender = invite_mail.delivery(request)
    usage.reserve_delivery(db, settings, org.id, op.person, place_keys.digest(row.email))
    secret = secrets.token_urlsafe(32)
    row.token_hash = place_keys.digest(secret)
    row.expires_at = utcnow() + timedelta(days=7)
    db.flush()
    sender.send(row.email, secret)
    op.finish(value, org.id, row.id)


@router.post("/assign")
@router.post("/retire")
def recover(op: Op, value: schema.StaffMember, request: Request, settings: SettingsDep) -> None:
    who = value.person_id
    if who == op.person:
        raise ConflictError("Choose another person.")
    if op.action == "retire":
        # Follow the same organization-before-person lock order as self-deletion.
        account_deletion.lock_exit(op.db, who)
    org = organization(op, value)
    if not op.db.get(Membership, (org.id, who)):
        raise NotFoundError("member", "")
    context = op.db.info["audit"]
    if op.action == "assign":
        signin.fresh(op.db, caller_of(request).signin_session, "transfer", team=True)
        signin.check_recovery(op.db, org.id, who)
        account_deletion.assign_owner(op.db, settings, org.id, who, op.person, value.reason)
    else:
        signin.fresh(op.db, caller_of(request).signin_session, "delete", team=True)
        staff.require_customer(op.db, who)
        if op.db.get_one(Person, who).legacy_account_id != org.id:
            raise NotFoundError("personal organization", "")
        account_deletion.request_involuntary(
            op.db, settings, who, staff=op.person, reason=value.reason
        )
        op.db.execute(text("SELECT auth.end_sessions(:person)"), {"person": who})
    op.db.info["audit"] = context
    op.finish(value, org.id, who)


@router.post("/credit")
@router.post("/refund")
def adjust(op: Op, value: schema.StaffAdjustment, request: Request) -> None:
    billing = staff_billing.adapter(request)
    if not billing:
        raise ConflictError("Billing unavailable.")
    if isinstance(billing, adjustments.Adjustments):
        entitlements.serialize(op.db, value.organization_id)
        org = organizations.locked(
            op.db, value.organization_id, allow_suspended=True, for_update=False
        )
        if org.id in (FOUNDER_ACCOUNT_ID, GUEST_ACCOUNT_ID):
            raise NotFoundError("organization", "")
    else:
        org = organization(op, value)
    if op.db.scalar(
        select(AuditEvent.id)
        .where(
            AuditEvent.account_id == org.id,
            AuditEvent.action == "staff." + op.action,
            AuditEvent.target_id == value.reference,
        )
        .limit(1)
    ):
        raise ConflictError("Adjustment already requested.")
    billing.adjust(op.db, org, op.action, value.amount, value.reference, op.person)
    op.finish(value, org.id, value.reference)
    if isinstance(billing, adjustments.Adjustments):
        adjustments.retry(op.db, billing.settings, billing.client, value.organization_id)


@router.post("/reports")
def reports(op: Op, value: schema.StaffPage) -> list[ReportRead]:
    rows = op.db.scalars(
        select(Report).order_by(Report.created_at.desc(), Report.id).offset(value.offset).limit(50)
    )
    result = [ReportRead.model_validate(row) for row in rows]
    op.finish(value)
    return result


@router.post("/requests")
def requests(op: Op, value: schema.StaffPage) -> list[schema.StaffRequest]:
    rows = op.db.scalars(
        select(ScanRequest)
        .order_by(ScanRequest.created_at.desc(), ScanRequest.id)
        .offset(value.offset)
        .limit(50)
    )
    result = [schema.StaffRequest.model_validate(row) for row in rows]
    op.finish(value)
    return result
