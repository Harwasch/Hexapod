"""The live-preview GPU's daily budget (cost cap, 2026-12).

The only live GPU work is the buildup worker's optional L4 refinement on Modal
(infra/modal/live_preview.py, `python -m buildup --gpu`). Modal bills the container's
wall time, so the worker meters that (its calls plus the warm idle after each, up to the
function's scaledown window) and charges it here; before every call it asks whether
today's budget has room. One row per UTC day, so the budget is shared by every scene and
survives worker and machine restarts.

Overshoot is bounded by one call: a call is allowed while the day's total is under the
budget, and its cost is charged after it returns. `LIVE_GPU_DAILY_SECONDS` = 0 turns the
GPU off. Capped or off, the worker keeps its CPU preview and says so (`state`).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from typing import Literal

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.config import Settings

GpuState = Literal["gpu", "capped", "off"]

_CHARGE = text("""
INSERT INTO live_gpu_days (day, seconds, calls)
VALUES (COALESCE(CAST(:day AS date), CAST(now() AT TIME ZONE 'utc' AS date)), :seconds, :calls)
ON CONFLICT (day) DO UPDATE SET
  seconds = live_gpu_days.seconds + excluded.seconds,
  calls = live_gpu_days.calls + excluded.calls,
  updated_at = now()
RETURNING day, seconds
""")


@dataclass(frozen=True)
class GpuBudget:
    day: date
    used_seconds: float
    budget_seconds: float

    @property
    def state(self) -> GpuState:
        if self.budget_seconds <= 0:
            return "off"
        return "gpu" if self.used_seconds < self.budget_seconds else "capped"


def charge(
    db: Session, settings: Settings, seconds: float, calls: int = 0, *, day: date | None = None
) -> GpuBudget:
    """Add `seconds` of GPU time to today's total and say whether another call may start."""
    row = db.execute(_CHARGE, {"day": day, "seconds": seconds, "calls": calls}).one()
    db.commit()
    return GpuBudget(row.day, float(row.seconds), settings.live_gpu_daily_seconds)
