"""The live-preview GPU's daily budget (cost cap, 2026-12).

Reserve one call before dispatch. The day upsert takes a PostgreSQL row lock held
through commit, so two workers cannot both spend the last seconds. A lost reply
or worker crash leaves the full debit in place. Only a matching completion can
replace it with the measured estimate, once, on the same UTC day.

Several people scan at once, so up to MAX_CALLS calls run side by side, each debited in full
up front. The day's budget still holds: it counts every call that is running.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta
from typing import Literal
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings
from app.models.live_gpu import LiveGpuDay

GpuState = Literal["gpu", "capped", "off", "busy"]
# 120 s function timeout, 30 s scaledown, 30 s allowance for startup and RPC.
# Provider billing can still differ from this estimate.
CALL_SECONDS = 180
#: Calls at once, over every place. infra/modal/live_vision.py runs as many containers.
MAX_CALLS = 4


def reserve(
    row: LiveGpuDay, now: datetime, cap: float, key: UUID, *, background: bool = False
) -> GpuState:
    if cap <= 0:
        return "off"
    # A dead worker's call stops counting once its time is over.
    running = {
        k: until
        for k, until in (row.reservations or {}).items()
        if datetime.fromisoformat(until) > now
    }
    # Speculative starts yield even to a single scan and leave the last
    # reservation available for real work. Both checks run under the day lock.
    # At most one speculative reservation. Keep the UUID -> ISO map readable
    # by previous APIs, using the spare single-call column to identify it.
    foreground = sum(key != str(row.reservation) for key in running)
    if foreground >= MAX_CALLS or (background and running):
        return "busy"
    until = now + timedelta(seconds=CALL_SECONDS)
    if (
        now.date() != row.day
        or until.date() != row.day
        or row.seconds + (2 if background else 1) * CALL_SECONDS > cap
    ):
        return "capped"
    if background or str(row.reservation) not in running:
        row.reservation = key if background else None
    row.reservations = running | {str(key): until.isoformat()}
    row.seconds += CALL_SECONDS
    row.calls += 1
    return "gpu"


def settle(row: LiveGpuDay, key: UUID, seconds: float) -> None:
    if str(key) in (row.reservations or {}):
        if row.reservation == key:
            row.reservation = None
        row.seconds = max(0.0, row.seconds - CALL_SECONDS) + seconds
        # A new dict: SQLAlchemy does not see a change inside one.
        row.reservations = {k: v for k, v in row.reservations.items() if k != str(key)}


_CHARGE = text("""
INSERT INTO live_gpu_days (day, seconds, calls)
VALUES (COALESCE(CAST(:day AS date), CAST(now() AT TIME ZONE 'utc' AS date)), :seconds, :calls)
ON CONFLICT (day) DO UPDATE SET
  seconds = live_gpu_days.seconds + excluded.seconds,
  calls = live_gpu_days.calls + excluded.calls,
  updated_at = now()
RETURNING day, seconds, clock_timestamp() AS checked_at
""")


@dataclass(frozen=True)
class GpuBudget:
    day: date
    used_seconds: float
    budget_seconds: float
    admission: GpuState | None = None

    @property
    def state(self) -> GpuState:
        if self.admission is not None:
            return self.admission
        if self.budget_seconds <= 0:
            return "off"
        return "gpu" if self.used_seconds < self.budget_seconds else "capped"


def charge(
    db: Session,
    settings: Settings,
    seconds: float,
    calls: int = 0,
    *,
    day: date | None = None,
    background: bool = False,
    reserve_id: UUID | None = None,
    settle_id: UUID | None = None,
) -> GpuBudget:
    """The two-phase worker path and the original usage report share the same row lock."""
    cap = settings.live_gpu_daily_seconds
    booking = reserve_id is not None or settle_id is not None
    result = db.execute(
        _CHARGE,
        {"day": day, "seconds": 0 if booking else seconds, "calls": 0 if booking else calls},
    ).one()
    used = float(result.seconds)
    admission = None
    if booking:
        row = db.get_one(LiveGpuDay, result.day, populate_existing=True)
        if reserve_id is not None:
            admission = reserve(
                row, result.checked_at.astimezone(UTC), cap, reserve_id, background=background
            )
        elif settle_id is not None:
            settle(row, settle_id, seconds)
        used = row.seconds
    db.commit()
    return GpuBudget(result.day, used, cap, admission)
