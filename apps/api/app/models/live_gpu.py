from __future__ import annotations

from datetime import date, datetime
from uuid import UUID

from sqlalchemy import CheckConstraint, Date, DateTime, Integer, func, text
from sqlalchemy.dialects.postgresql import DOUBLE_PRECISION, JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import Base


class LiveGpuDay(Base):
    """The live-preview GPU's seconds for one UTC day (app/services/live_gpu.py)."""

    __tablename__ = "live_gpu_days"
    __table_args__ = (CheckConstraint("seconds >= 0", name="live_gpu_days_seconds_check"),)

    day: Mapped[date] = mapped_column(Date, primary_key=True)
    seconds: Mapped[float] = mapped_column(
        DOUBLE_PRECISION, nullable=False, server_default=text("0")
    )
    calls: Mapped[int] = mapped_column(Integer, nullable=False, server_default=text("0"))
    #: Calls running now: id to when it stops counting.
    reservations: Mapped[dict[str, str]] = mapped_column(
        JSONB, nullable=False, server_default=text("'{}'::jsonb")
    )
    # The single background entry in reservations, if still active.
    reservation: Mapped[UUID | None]
    # Unused since 0069.
    reserved_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
