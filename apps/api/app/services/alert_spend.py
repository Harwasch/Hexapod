"""One daily limit on what all alert checks together may cost (ALERTS_DAILY_CAP_CENTS).

Every check first sets aside more than it can cost, in one statement, so checks running at
once cannot pass the limit together. When the answer comes, what it really cost replaces
that. A check that failed keeps what was set aside: it may have been billed all the same.
Kept apart from the places' own counts, which go when a place is deleted; the money does not
come back.
"""

from datetime import UTC, date, datetime, time, timedelta

from sqlalchemy import update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.scene import AlertSpend
from app.services import tenant_totals as totals

#: Millionths of a dollar. Eight large stills and the longest answer cost about 6,000.
RESERVE = 10_000
#: Dollars per million tokens, in and out: Anthropic's list prices, December 2026.
PRICES = {"claude-haiku-5-5": (0.10, 0.50)}
#: A model nobody priced here is counted as the dearest, never as free.
DEAREST = (10.0, 50.0)


def cap(settings: Settings) -> int:
    return settings.alerts_daily_cap_cents * 10_000


def cost(model: str, tokens_in: int, tokens_out: int) -> int:
    into, out = PRICES.get(model, DEAREST)
    return round(tokens_in * into + tokens_out * out)


def left(db: Session, settings: Settings, now: datetime) -> bool:
    """Whether one more check fits in today's limit."""
    if totals.scoped(db):
        return totals.total(db, "alerts", now=now) + RESERVE <= cap(settings)
    row = db.get(AlertSpend, now.date(), populate_existing=True)
    return (row.micros if row else 0) + RESERVE <= cap(settings)


def reserve(db: Session, settings: Settings, now: datetime) -> bool:
    if cap(settings) < RESERVE:
        return False
    stmt = insert(AlertSpend).values(day=now.date(), micros=RESERVE)
    row = db.scalar(
        stmt.on_conflict_do_update(
            index_elements=["day"],
            set_={"micros": AlertSpend.micros + RESERVE},
            where=AlertSpend.micros + RESERVE <= cap(settings),
        ).returning(AlertSpend.micros)
    )
    return row is not None


def settle(db: Session, day: date, micros: int) -> None:
    db.execute(
        update(AlertSpend)
        .where(AlertSpend.day == day)
        .values(micros=AlertSpend.micros - RESERVE + micros)
    )


def renews(now: datetime) -> datetime:
    """When the day's limits start again: midnight UTC."""
    return datetime.combine(now.astimezone(UTC).date() + timedelta(days=1), time(), UTC)
