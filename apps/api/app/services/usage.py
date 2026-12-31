"""Brakes on what a stranger can cost, now that sign-up is open.

Counted in Postgres, not in memory, so every API machine sees one total and a restart
forgets nothing. Only customers are counted: the founder and the machines are not.

* New accounts: a token bucket per network (ratelimit.NEW_ACCOUNTS) and a daily total
  across the service (CUSTOMER_NEW_ACCOUNTS_PER_DAY), checked before the account row is made.
* Builds and "Make it better" runs start GPU work: CUSTOMER_DAILY_BUILDS per rolling 24 h.
* Scans store video and start the automatic build: CUSTOMER_DAILY_SCANS per rolling 24 h.
* Places: CUSTOMER_MAX_PLACES live at once.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from datetime import timedelta
from typing import Literal

from sqlalchemy import BigInteger, func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import BundleSegment, Capture, CaptureFile
from app.models.account import Account, InviteDelivery, Membership, Person, UsageEvent
from app.models.base import utcnow
from app.models.enums import UploadStatus
from app.models.scan_request import ScanRequest
from app.models.scene import Scene, SceneScan
from app.services import tenant_totals as totals
from app.services.entitlements import daily_signups, limits, plan_for, read_only, state, status_at
from app.services.errors import ForbiddenError, InvalidInputError
from app.services.ratelimit import RateLimited
from app.storage import ObjectStorage

Kind = Literal["build", "scan"]
DAY = timedelta(hours=24)


def limit_of(settings: Settings, kind: Kind, plan: str = "default") -> int:
    cap = limits(settings, plan)
    return cap.daily_builds if kind == "build" else cap.daily_scans


def _retry_after(db: Session, owner_id: uuid.UUID, kind: Kind) -> float:
    oldest = db.scalar(
        select(func.min(UsageEvent.at)).where(
            UsageEvent.owner_id == owner_id, UsageEvent.kind == kind, UsageEvent.at > utcnow() - DAY
        )
    )
    return max(60.0, ((oldest + DAY) - utcnow()).total_seconds()) if oldest else 60.0


def personal_plan(db: Session, person_id: uuid.UUID, settings: Settings) -> str:
    home = db.scalar(
        select(Account)
        .join(Person, Person.principal_id == Account.principal_id)
        .where(Person.id == person_id)
    )
    return plan_for(settings, home) if home else "default"


def personal_cap(
    db: Session, settings: Settings, who: uuid.UUID, field: Literal["build", "owner"]
) -> int:
    # Map plans to budgets in the application. Only the effective number crosses scope.
    def cap(plan: str) -> int:
        tier = limits(settings, plan)
        return tier.daily_builds if field == "build" else tier.owned_teams

    choices = {
        plan: cap(plan) for plan in set(settings.organization_plans) | set(settings.billing_plans)
    }
    value = totals.number(db, "personal", who=who, bucket=json.dumps(choices))
    return int(value) if value is not None else cap("default")


def spend(
    db: Session,
    settings: Settings,
    owner_id: uuid.UUID,
    kind: Kind,
    *,
    new_place: bool = False,
    person_id: uuid.UUID | None = None,
) -> None:
    """Count one `kind` for this customer, or raise RateLimited past the daily cap.

    The row is added to the request's session, so a request that fails rolls it back."""
    plan = "default"
    if settings.organizations:
        account = db.get_one(Account, owner_id, with_for_update=True, populate_existing=True)
        plan = plan_for(settings, account)
        if settings.billing != "off" and read_only(settings, account):
            raise ForbiddenError("Organization is read only.")
        if status_at(state(settings, account), utcnow()) == "Cancelled":
            check_free_capacity(db, account.id, settings)
        if kind == "build" and person_id:
            db.get_one(Person, person_id, with_for_update=True)
            total = (
                totals.total(db, "build", who=person_id)
                if totals.scoped(db)
                else db.scalar(
                    select(func.count()).where(
                        UsageEvent.person_id == person_id,
                        UsageEvent.kind == kind,
                        UsageEvent.at > utcnow() - DAY,
                    )
                )
            )
            personal = (
                personal_cap(db, settings, person_id, "build")
                if totals.scoped(db)
                else limit_of(settings, kind, personal_plan(db, person_id, settings))
            )
            if settings.billing != "off":
                personal = max(personal, limit_of(settings, kind, plan))
            if (total or 0) >= personal:
                raise RateLimited(86400)
    used = db.scalar(
        select(func.count()).where(
            UsageEvent.owner_id == owner_id, UsageEvent.kind == kind, UsageEvent.at > utcnow() - DAY
        )
    )
    if (used or 0) >= limit_of(settings, kind, plan):
        raise RateLimited(_retry_after(db, owner_id, kind))
    if new_place:
        admit_new_place(db, settings, owner_id, locked_plan=plan)
    db.add(UsageEvent(owner_id=owner_id, kind=kind, person_id=person_id))
    db.flush()


def admit_new_place(
    db: Session, settings: Settings, owner_id: uuid.UUID, *, locked_plan: str | None = None
) -> None:
    """How many places one customer keeps at once, checked before another is made."""
    if settings.organizations and totals.scoped(db) and db.info["tenant_scope"][1]:
        choices = {
            tier: limits(settings, tier).places
            for tier in set(settings.organization_plans) | set(settings.billing_plans)
        }
        value = totals.number(db, "place_limit", bucket=json.dumps(choices))
        maximum = int(value) if value is not None else limits(settings).places
    else:
        plan = locked_plan or "default"
        if settings.organizations and locked_plan is None:
            account = db.get_one(
                Account,
                owner_id,
                with_for_update=settings.billing != "off",
                populate_existing=settings.billing != "off",
            )
            plan = plan_for(settings, account)
        maximum = limits(settings, plan).places
    # Count in a new statement after the lock, so a competing commit is visible.
    places = (
        totals.total(db, "places", who=owner_id)
        if totals.scoped(db)
        else db.scalar(
            select(func.count()).where(Scene.owner_id == owner_id, Scene.deleted_at.is_(None))
        )
    )
    if (places or 0) >= maximum:
        raise RateLimited(24 * 3600)


def admit_new_account(db: Session, settings: Settings) -> None:
    """The service-wide daily total, checked before a new account's row is made."""
    stmt = select(func.count()).where(Account.created_at > utcnow() - DAY)
    if settings.organizations:
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('new-accounts',0))"))
        stmt = stmt.where(Account.kind == "personal")
    made = (
        totals.total(db, "signups", bucket="personal" if settings.organizations else None)
        if totals.scoped(db)
        else db.scalar(stmt)
    )
    if (made or 0) >= daily_signups(settings):
        raise RateLimited(3600)


def admit_owner(db: Session, settings: Settings, person: uuid.UUID) -> None:
    db.get_one(Person, person, with_for_update=True)
    plan = "default" if totals.scoped(db) else personal_plan(db, person, settings)
    count = (
        totals.total(db, "owned", who=person)
        if totals.scoped(db)
        else db.scalar(
            select(func.count())
            .select_from(Membership)
            .join(Account)
            .where(
                Membership.person_id == person,
                Membership.role == "owner",
                Account.principal_id.is_distinct_from(
                    select(Person.principal_id).where(Person.id == person).scalar_subquery()
                ),
            )
        )
    )
    if totals.scoped(db):
        if (count or 0) >= personal_cap(db, settings, person, "owner"):
            raise RateLimited(86400)
    elif (count or 0) >= limits(settings, plan).owned_teams:
        raise RateLimited(86400)


def admit_team(db: Session, settings: Settings, person: uuid.UUID) -> None:
    admit_owner(db, settings, person)
    db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended('new-teams',0))"))
    total = (
        totals.total(db, "signups", bucket="team")
        if totals.scoped(db)
        else db.scalar(
            select(func.count()).where(Account.kind == "team", Account.created_at > utcnow() - DAY)
        )
    )
    if (total or 0) >= settings.new_teams_per_day:
        raise RateLimited(86400)


def reserve_delivery(
    db: Session, settings: Settings, org: uuid.UUID, sender: uuid.UUID, address_hash: str
) -> None:
    # The caller holds the organization lock. Serialize the two cross-tenant limits too.
    for key in (str(sender), address_hash):
        db.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key,1))"), {"key": key})
    if totals.scoped(db):
        counts = db.execute(
            select(
                func.count().filter(InviteDelivery.account_id == org),
                func.public.teloverse_total("sender", func.statement_timestamp(), sender, None),
                func.public.teloverse_total(
                    "address", func.statement_timestamp(), None, address_hash
                ),
            ).where(InviteDelivery.sent_at > utcnow() - DAY)
        ).one()
    else:
        counts = db.execute(
            select(
                func.count().filter(InviteDelivery.account_id == org),
                func.count().filter(InviteDelivery.sender_id == sender),
                func.count().filter(InviteDelivery.address_hash == address_hash),
            ).where(InviteDelivery.sent_at > utcnow() - DAY)
        ).one()
    if (
        counts[0] >= settings.invite_organization_per_day
        or counts[1] >= settings.invite_sender_per_day
        or counts[2] >= settings.invite_address_per_day
    ):
        raise RateLimited(86400)
    db.add(InviteDelivery(account_id=org, sender_id=sender, address_hash=address_hash))


def admit_seat(db: Session, settings: Settings, org: Account) -> None:
    """Invite acceptance holds the target organization lock, even for an outside caller."""
    if settings.billing == "off":
        return
    if read_only(settings, org):
        raise ForbiddenError("Organization is read only.")
    cap = limits(settings, plan_for(settings, org)).seats
    if (
        cap is not None
        and (db.scalar(select(func.count()).where(Membership.account_id == org.id)) or 0) >= cap
    ):
        raise RateLimited(86400)


def stored_bytes(
    db: Session,
    owner: uuid.UUID,
    *,
    file_id: uuid.UUID | None = None,
    video_id: uuid.UUID | None = None,
) -> int:
    """Billable originals include active multipart reservations, excluding aborted uploads."""
    from app.services.captures import STALE_UPLOAD
    from app.services.request_videos import LINK_LIFE

    now = utcnow()
    files = (
        select(func.coalesce(func.sum(CaptureFile.bytes), 0))
        .join(Capture)
        .where(
            Capture.owner_id == owner,
            CaptureFile.status != UploadStatus.ABORTED,
            (CaptureFile.status == UploadStatus.COMPLETE)
            | (CaptureFile.updated_at >= now - STALE_UPLOAD),
        )
    )
    segments = (
        select(func.coalesce(func.sum(BundleSegment.bytes), 0))
        .join(SceneScan, SceneScan.id == BundleSegment.bundle_id)
        .join(Scene, Scene.id == SceneScan.scene_id)
        .where(Scene.owner_id == owner, BundleSegment.status != UploadStatus.ABORTED)
    )
    videos = select(func.coalesce(func.sum(ScanRequest.video_bytes), 0)).where(
        ScanRequest.owner_id == owner,
        ScanRequest.video_received_at.is_not(None)
        | (
            ScanRequest.video_upload_id.is_not(None)
            & (ScanRequest.updated_at >= now - STALE_UPLOAD)
            & (ScanRequest.created_at >= now - LINK_LIFE)
        ),
    )
    # A restart replaces one row. Its old reservation might already have expired.
    if file_id is not None:
        files = files.where(CaptureFile.id != file_id)
    if video_id is not None:
        videos = videos.where(ScanRequest.id != video_id)
    return int(
        db.scalar(
            select(files.scalar_subquery() + segments.scalar_subquery() + videos.scalar_subquery())
        )
        or 0
    )


def billing_settings(db: Session) -> Settings | None:
    """Only a request with an active billing configuration opts into storage metering."""
    value = db.info.get("billing")
    if isinstance(value, Settings) and value.billing != "off":
        return value
    return None


def check_writable(db: Session, owner: uuid.UUID) -> int | None:
    settings = billing_settings(db)
    if settings is None:
        return None
    org = db.get_one(Account, owner, with_for_update=True, populate_existing=True)
    if org.deleted_at or read_only(settings, org):
        raise ForbiddenError("Organization is read only.")
    return limits(settings, plan_for(settings, org)).storage_bytes


def admit_storage(
    db: Session,
    owner: uuid.UUID,
    size: int | None,
    *,
    file_id: uuid.UUID | None = None,
    video_id: uuid.UUID | None = None,
) -> bool:
    """Lock before counting. The reservation and upload row are the same row."""
    cap = check_writable(db, owner)
    if cap is None:
        return False
    if size is None:
        raise InvalidInputError("File size required.")
    if stored_bytes(db, owner, file_id=file_id, video_id=video_id) + size > cap:
        raise RateLimited(86400)
    return True


def check_free_capacity(db: Session, owner: uuid.UUID, settings: Settings) -> None:
    """Once a paid term ends, preserve existing resources while the owner reduces usage."""
    cap = limits(settings)
    if cap.storage_bytes is not None and stored_bytes(db, owner) > cap.storage_bytes:
        raise RateLimited(86400)
    if (
        cap.seats is not None
        and (db.scalar(select(func.count()).where(Membership.account_id == owner)) or 0) > cap.seats
    ):
        raise RateLimited(86400)
    if (
        db.scalar(select(func.count()).where(Scene.owner_id == owner, Scene.deleted_at.is_(None)))
        or 0
    ) > cap.places:
        raise RateLimited(86400)


def measure_generated(db: Session, settings: Settings, stores: Sequence[ObjectStorage]) -> None:
    """Staff-only inventory of stored outputs. Never read by plan or admission code."""
    if settings.billing == "off":
        return
    from app.models import Job
    from app.models.scene import ScenePreview

    scenes = {str(scene): owner for scene, owner in db.execute(select(Scene.id, Scene.owner_id))}
    runs = {
        str(job): owner for job, owner in db.execute(select(Job.id, Capture.owner_id).join(Capture))
    }
    totals = dict(
        db.execute(
            select(Scene.owner_id, func.sum(func.octet_length(ScenePreview.content)))
            .join(ScenePreview, ScenePreview.scene_id == Scene.id)
            .where(ScenePreview.object_key.is_(None))
            .group_by(Scene.owner_id)
        )
        .tuples()
        .all()
    )

    for store in {s.bucket: s for s in stores}.values():
        for prefix, owners in (("places/", scenes), ("scenes/", scenes), ("runs/", runs)):
            token = None
            while True:
                page = store.list_objects(prefix, continuation_token=token)
                for item in page.objects:
                    owner = owners.get(item.key.removeprefix(prefix).partition("/")[0])
                    if owner:
                        totals[owner] = totals.get(owner, 0) + item.size
                token = page.next_continuation_token
                if token is None:
                    break

    # Patch just this key so a concurrent webhook or renewal change is preserved.
    previous = Account.billing_state["generated_bytes"].astext.cast(BigInteger)
    changes = [
        {"size": int(totals.get(org, 0)), "org": org}
        for org, old in db.execute(
            select(Account.id, previous).where(Account.deleted_at.is_(None)).order_by(Account.id)
        )
        if old != totals.get(org, 0)
    ]
    if changes:
        db.execute(
            text("""
            UPDATE accounts
            SET billing_state=jsonb_set(billing_state, '{generated_bytes}', to_jsonb(CAST(:size AS bigint)))
            WHERE id=:org AND deleted_at IS NULL
        """),
            changes,
        )
