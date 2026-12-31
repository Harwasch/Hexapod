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
from datetime import timedelta
from typing import Literal

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, InviteDelivery, Membership, Person, UsageEvent
from app.models.base import utcnow
from app.models.scene import Scene
from app.services import tenant_totals as totals
from app.services.entitlements import daily_signups, limits
from app.services.ratelimit import RateLimited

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


def personal_plan(db: Session, person_id: uuid.UUID) -> str:
    return (
        db.scalar(
            select(Account.plan)
            .join(Person, Person.principal_id == Account.principal_id)
            .where(Person.id == person_id)
        )
        or "default"
    )


def personal_cap(
    db: Session, settings: Settings, who: uuid.UUID, field: Literal["build", "owner"]
) -> int:
    # Map plans to budgets in the application. Only the effective number crosses scope.
    def cap(plan: str) -> int:
        tier = limits(settings, plan)
        return tier.daily_builds if field == "build" else tier.owned_teams

    choices = {plan: cap(plan) for plan in settings.organization_plans}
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
        plan = account.plan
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
            maximum = (
                personal_cap(db, settings, person_id, "build")
                if totals.scoped(db)
                else limit_of(settings, kind, personal_plan(db, person_id))
            )
            if (total or 0) >= maximum:
                raise RateLimited(86400)
    used = db.scalar(
        select(func.count()).where(
            UsageEvent.owner_id == owner_id, UsageEvent.kind == kind, UsageEvent.at > utcnow() - DAY
        )
    )
    if (used or 0) >= limit_of(settings, kind, plan):
        raise RateLimited(_retry_after(db, owner_id, kind))
    if new_place:
        admit_new_place(db, settings, owner_id)
    db.add(UsageEvent(owner_id=owner_id, kind=kind, person_id=person_id))
    db.flush()


def admit_new_place(db: Session, settings: Settings, owner_id: uuid.UUID) -> None:
    """How many places one customer keeps at once, checked before another is made."""
    places = (
        totals.total(db, "places", who=owner_id)
        if totals.scoped(db)
        else db.scalar(
            select(func.count()).where(Scene.owner_id == owner_id, Scene.deleted_at.is_(None))
        )
    )
    if settings.organizations and totals.scoped(db) and db.info["tenant_scope"][1]:
        choices = {tier: limits(settings, tier).places for tier in settings.organization_plans}
        value = totals.number(db, "place_limit", bucket=json.dumps(choices))
        maximum = int(value) if value is not None else limits(settings).places
    else:
        plan = db.get_one(Account, owner_id).plan if settings.organizations else "default"
        maximum = limits(settings, plan).places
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
    plan = "default" if totals.scoped(db) else personal_plan(db, person)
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
