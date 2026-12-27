from __future__ import annotations

from sqlalchemy import Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base, TimestampMixin, UUIDPrimaryKeyMixin


class Report(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    """A problem with a place, reported by anyone from the web app's /report page.

    `place` is what the person sent (a place id from the page's link, or their own words). It
    is not a foreign key: a report outlives the place it is about, and the open route must not
    say whether a place exists.
    """

    __tablename__ = "reports"
    # Read newest first, and counted by the day for the daily cap.
    __table_args__ = (Index("ix_reports_created_at", "created_at"),)

    place: Mapped[str] = mapped_column(String(200), nullable=False, default="")
    reason: Mapped[str] = mapped_column(Text, nullable=False)
    email: Mapped[str | None] = mapped_column(String(254), nullable=True)
