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

import uuid
from datetime import timedelta
from typing import Literal

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.account import Account, UsageEvent
from app.models.base import utcnow
from app.models.scene import Scene
from app.services.entitlements import daily_signups, limits
from app.services.ratelimit import RateLimited

Kind = Literal["build", "scan"]
DAY = timedelta(hours=24)


def limit_of(settings: Settings, kind: Kind) -> int:
    return limits(settings).daily_builds if kind == "build" else limits(settings).daily_scans


def _retry_after(db: Session, owner_id: uuid.UUID, kind: Kind) -> float:
    oldest = db.scalar(
        select(func.min(UsageEvent.at)).where(
            UsageEvent.owner_id == owner_id, UsageEvent.kind == kind, UsageEvent.at > utcnow() - DAY
        )
    )
    return max(60.0, ((oldest + DAY) - utcnow()).total_seconds()) if oldest else 60.0


def spend(
    db: Session, settings: Settings, owner_id: uuid.UUID, kind: Kind, *, new_place: bool = False
) -> None:
    """Count one `kind` for this customer, or raise RateLimited past the daily cap.

    The row is added to the request's session, so a request that fails rolls it back."""
    used = db.scalar(
        select(func.count()).where(
            UsageEvent.owner_id == owner_id, UsageEvent.kind == kind, UsageEvent.at > utcnow() - DAY
        )
    )
    if (used or 0) >= limit_of(settings, kind):
        raise RateLimited(_retry_after(db, owner_id, kind))
    if new_place:
        admit_new_place(db, settings, owner_id)
    db.add(UsageEvent(owner_id=owner_id, kind=kind))
    db.flush()


def admit_new_place(db: Session, settings: Settings, owner_id: uuid.UUID) -> None:
    """How many places one customer keeps at once, checked before another is made."""
    places = db.scalar(
        select(func.count()).where(Scene.owner_id == owner_id, Scene.deleted_at.is_(None))
    )
    if (places or 0) >= limits(settings).places:
        raise RateLimited(24 * 3600)


def admit_new_account(db: Session, settings: Settings) -> None:
    """The service-wide daily total, checked before a new account's row is made."""
    made = db.scalar(select(func.count()).where(Account.created_at > utcnow() - DAY))
    if (made or 0) >= daily_signups(settings):
        raise RateLimited(3600)
