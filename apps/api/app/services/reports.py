"""Reports sent from the web app's /report page: stored as sent, read with the write token."""

from __future__ import annotations

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.models.report import Report
from app.schemas.report import ReportCreate

#: The advisory lock the daily cap's count-then-insert is taken under (any fixed bigint).
DAILY_CAP_LOCK = 0x5CA4_0002


class DailyCapReached(Exception):  # noqa: N818 - a condition, answered 503, not an error
    """The day's reports are all in: the page says to try later."""


def create_report(db: Session, payload: ReportCreate, *, daily_cap: int) -> None:
    """Stores a report, or quietly drops one whose honeypot was filled in."""
    if payload.website.strip():
        return
    # Count and insert under one transaction-scoped lock, so requests at once cannot all see
    # the last free place.
    db.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": DAILY_CAP_LOCK})
    since = func.now() - text("interval '1 day'")
    today = db.scalar(select(func.count()).select_from(Report).where(Report.created_at > since))
    if (today or 0) >= daily_cap:
        db.rollback()
        raise DailyCapReached
    db.add(Report(place=payload.place, reason=payload.reason, email=payload.email))
    db.commit()


def list_reports(db: Session, limit: int) -> list[Report]:
    return list(
        db.scalars(select(Report).order_by(Report.created_at.desc(), Report.id).limit(limit))
    )
