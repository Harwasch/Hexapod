"""How far a build's running stage is and how long it has left, from how past builds went.

A stage's forecast is the median of the newest finished builds of the same shape (recipe,
stages, options), scaled by the photos (or, before they are counted, the archive's bytes).
Those builds also say how long each tool of the stage took (`metrics.phases`,
`app.worker.tool_progress`), so the fraction advances with the tools' own counters where
there are any, and with the clock only inside a tool that prints none -- where it stops
short of that tool's end until the tool really ends. Without a comparable build there is
no forecast, and none is made up.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from statistics import median
from typing import Any
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import CaptureFile, Job
from app.models.enums import RunStatus
from app.models.job import JobStep

#: Finished builds a forecast is made from: few, so a faster recipe shows soon.
BUILDS = 3
#: Finished builds looked through for ones of the same shape.
LOOKED_AT = 30
#: How far a tool, or a stage, that prints no counter may be shown before it ends.
CLOCK_LIMIT = 0.95
#: Below this a counter's own speed says little about the rest.
STEADY = 0.1


@dataclass(frozen=True)
class Past:
    seconds: float
    photos: int | None
    bytes: int | None
    phases: tuple[tuple[str, float], ...]


@dataclass(frozen=True)
class Reading:
    fraction: float | None
    remaining_s: float | None
    slow: bool = False


@dataclass(frozen=True)
class Forecast:
    past: dict[str, list[Past]]
    photos: int | None
    bytes: int | None

    def _scale(self, stage: str, build: Past) -> float:
        # Frames are cut from the whole video; everything after works on the kept photos.
        ratio = None
        if stage != "normalize" and self.photos and build.photos:
            ratio = self.photos / build.photos
        elif self.bytes and build.bytes:
            ratio = self.bytes / build.bytes
        if not ratio:
            return 1.0
        ratio = min(5.0, max(0.2, ratio))
        # The camera solve grows with the photos. The rest has a part that does not: on
        # two real scans (177 and 108 photos, 645 and 333 MB) frames took 157 and 164 s,
        # the first model 438 and 351 s.
        return ratio if stage == "pose" else 0.5 + 0.5 * ratio

    def seconds(self, stage: str) -> float | None:
        rows = self.past.get(stage)
        return median(p.seconds * self._scale(stage, p) for p in rows) if rows else None

    def share(self, first: str, second: str) -> float:
        """`first`'s part of the time of both. Fixed for a whole build, so a bar over both
        never steps back when the photo count arrives."""
        a, b = self.past.get(first), self.past.get(second)
        if not a or not b:
            return 0.5
        one, two = median(p.seconds for p in a), median(p.seconds for p in b)
        return one / (one + two) if one + two > 0 else 0.5

    def reading(self, step: JobStep, now: datetime) -> Reading:
        whole = self.seconds(step.stage_id)
        if whole is None or whole <= 0 or step.started_at is None:
            return Reading(None, None)
        elapsed = max(0.0, (now - step.started_at).total_seconds())
        slow = elapsed > 2 * whole + 60
        found = self._by_tool(step, now, whole)
        if found is None:
            left = whole - elapsed
            found = (min(CLOCK_LIMIT, elapsed / whole), left if left > 0 else None)
        fraction, remaining = found
        return Reading(fraction, None if slow else remaining, slow)

    def _by_tool(
        self, step: JobStep, now: datetime, whole: float
    ) -> tuple[float, float | None] | None:
        running = (step.metrics or {}).get("phases") or {}
        name, since = running.get("name"), running.get("since")
        rows = self.past.get(step.stage_id) or []
        build = next((p for p in rows if p.phases), None)  # the newest that was timed
        if build is None or not isinstance(since, int | float):
            return None
        names = [phase for phase, _ in build.phases]
        if name not in names:
            return None
        at = names.index(name)
        timed = sum(seconds for _, seconds in build.phases)
        if timed <= 0:
            return None
        planned = [seconds * whole / max(timed, build.seconds) for _, seconds in build.phases]
        before, this = sum(planned[:at]), planned[at]
        after = max(0.0, whole - before - this)  # the later tools, and storing the result
        spent = max(0.0, now.timestamp() - since)
        counted = running.get("fraction")
        if isinstance(counted, int | float):
            part = float(counted)
            left = spent * (1 - part) / part if part >= STEADY else max(0.0, this - spent)
        else:
            # No log line for long is no news: the clock over the whole stage says more.
            if at == 0 and spent > 2 * this + 30:
                return None
            part = min(CLOCK_LIMIT, spent / this) if this > 0 else CLOCK_LIMIT
            if spent > 1.5 * this + 15:
                return (before + this * part) / whole, None
            left = max(0.0, this - spent)
        return (before + this * part) / whole, left + after


def _shape(job: Job) -> tuple[Any, ...]:
    """What makes two builds comparable: which stages have which options, not where the
    focus is."""
    return tuple(
        (stage, tuple(sorted((k, str(v)) for k, v in options.items() if k != "focus")))
        for stage, options in sorted((job.params or {}).items())
        if isinstance(options, dict)
    )


def _photos(steps: Sequence[JobStep]) -> int | None:
    for step in steps:
        count = (step.metrics or {}).get("frames")
        if isinstance(count, int) and count > 0:
            return count
    return None


def _bytes(db: Session, captures: set[UUID]) -> dict[UUID, int]:
    rows = db.execute(
        select(CaptureFile.capture_id, func.sum(CaptureFile.bytes))
        .where(CaptureFile.capture_id.in_(captures))
        .group_by(CaptureFile.capture_id)
    )
    return {capture: int(size) for capture, size in rows if size}


def _past(steps: Sequence[JobStep], size: int | None) -> dict[str, Past]:
    photos = _photos(steps)
    found = {}
    for step in steps:
        metrics = step.metrics or {}
        if not step.started_at or not step.finished_at or "startedFrom" in metrics:
            continue
        phases = (metrics.get("phases") or {}).get("spent") or []
        found[step.stage_id] = Past(
            seconds=(step.finished_at - step.started_at).total_seconds(),
            photos=photos,
            bytes=size,
            phases=tuple((str(name), float(seconds)) for name, seconds in phases),
        )
    return found


def forecast(db: Session, job: Job, steps: Sequence[JobStep]) -> Forecast:
    """Read-only. Only builds that ended before this one was queued count, so the forecast
    does not change under a running build."""
    earlier = db.scalars(
        select(Job)
        .where(
            Job.recipe == job.recipe,
            Job.recipe_version == job.recipe_version,
            Job.status == RunStatus.COMPLETE,
            Job.finished_at.is_not(None),
            Job.finished_at < job.created_at,
        )
        .order_by(Job.finished_at.desc())
        .limit(LOOKED_AT)
    ).all()
    shape = _shape(job)
    alike = [row for row in earlier if _shape(row) == shape]
    by_job: dict[UUID, list[JobStep]] = {}
    for step in db.scalars(
        select(JobStep)
        .where(JobStep.job_id.in_([row.id for row in alike]))
        .order_by(JobStep.ordinal)
    ):
        by_job.setdefault(step.job_id, []).append(step)
    sizes = _bytes(db, {job.capture_id, *(row.capture_id for row in alike)})
    past: dict[str, list[Past]] = {}
    stages: set[str] | None = None
    for used, row in enumerate(alike):
        ran = by_job.get(row.id, [])
        names = {step.stage_id for step in ran}
        # The recipe gained or lost a stage since: the older builds divide the work differently.
        if not names or names != (stages := stages or names) or used == BUILDS:
            break
        for stage, build in _past(ran, sizes.get(row.capture_id)).items():
            past.setdefault(stage, []).append(build)
    return Forecast(past=past, photos=_photos(steps), bytes=sizes.get(job.capture_id))
