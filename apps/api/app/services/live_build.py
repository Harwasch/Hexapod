"""Models of a scan while it is still being recorded (tools/pipeline/recipes/live-mesh.yaml).

Every doubling of the sharp photos received starts one more quick build of all that has
arrived, so a longer scan costs a few rounds and never one per minute. A round shows in the
place until the next one, and all of them give way to the build after Stop. A last round of
every photo runs beside that build, so its quick model does not delay the full one.

A round runs on a capture of its own (`live-<scan>`): the scan's real capture only exists
once its archive is registered, may hold one active job, and must never wait for a round.
"""

from __future__ import annotations

import logging
from datetime import timedelta
from uuid import UUID, uuid5

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import BundleSegment, Capture, Job
from app.models.base import utcnow
from app.models.enums import CaptureKind, CaptureStatus, RunStatus
from app.models.scene import Scene, SceneScan
from app.services import bundle_segments, jobs, recipes
from app.services import tenant_totals as totals

logger = logging.getLogger(__name__)

RECIPE = "live-mesh"
#: Capture metadata: the scan this capture's rounds belong to.
SCAN = "liveScan"
#: Capture metadata: by job id, the place's version its photos were read at.
ROUNDS = "liveRounds"
#: Photos received before each round. The phone sends about two a second at best.
PHOTOS = (30, 60, 120, 240)
VIDEO_PIECE = "rgb.mov.part_"


def is_live(capture: Capture | None) -> bool:
    return capture is not None and capture.slug == slug_of((capture.metadata_ or {}).get(SCAN))


def slug_of(scan_id: UUID | str | None) -> str:
    return f"live-{scan_id}"


def capture_of(db: Session, scan_id: UUID) -> Capture | None:
    capture = db.scalar(select(Capture).where(Capture.slug == slug_of(scan_id)))
    return capture if is_live(capture) else None


def scan_of(db: Session, capture_id: UUID) -> SceneScan | None:
    """The scan a capture belongs to: its own archive's, or the one its rounds are of."""
    capture = db.get(Capture, capture_id)
    if capture is not None and is_live(capture):
        return db.get(SceneScan, UUID(capture.metadata_[SCAN]))
    return db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))


def through(db: Session, capture_id: UUID, job_id: UUID) -> int | None:
    """What a round has seen: live data newer than this version of the place is not in it."""
    capture = db.get(Capture, capture_id)
    known = (capture.metadata_ or {}).get(ROUNDS, {}).get(str(job_id)) if capture else None
    return int(known) if known is not None else None


def members(db: Session, capture: Capture) -> list[tuple[UUID, str, bool]]:
    """(segment, key, is a photo) of all a round reads: photos and depth, never the movie."""
    scan = db.get(SceneScan, UUID(capture.metadata_[SCAN]))
    if scan is None or scan.deleted_at is not None:
        return []
    return [
        (segment.id, segment.storage_key, bundle_segments.is_photo(segment))
        for segment in bundle_segments.complete(db, scan.id, scan.device_hash)
        if not any(m["path"].startswith(VIDEO_PIECE) for m in segment.members)
    ]


def consider(db: Session, settings: Settings, scan_id: UUID, segment_id: UUID) -> Job | None:
    """After a photo arrived: queue the next round when it is due. Commits."""
    if not settings.live_mesh_daily or not bundle_segments.photos_enabled():
        return None
    arrived = db.get(BundleSegment, segment_id)
    if arrived is None or not bundle_segments.is_photo(arrived):
        return None
    scan = db.get(SceneScan, scan_id)
    if scan is None or scan.sensor_id is None or scan.deleted_at or scan.stopped_at:
        return None
    photos = sum(
        bundle_segments.is_photo(s) for s in bundle_segments.complete(db, scan_id, scan.device_hash)
    )
    if photos < PHOTOS[0]:
        return None
    due = sum(photos >= least for least in PHOTOS)
    job_id = uuid5(scan_id, f"{RECIPE}:{due}")
    if db.get(Job, job_id) is not None:
        return None
    # Two photos may complete at once: the scan's lock makes one of them queue the round.
    scan = db.get(SceneScan, scan_id, with_for_update=True, populate_existing=True)
    place = db.get(Scene, scan.scene_id) if scan else None
    capture = capture_of(db, scan_id)
    active = capture is not None and db.scalar(
        select(Job.id).where(Job.capture_id == capture.id, Job.status.in_(jobs.ACTIVE_STATUSES))
    )
    if (
        scan is None
        or place is None
        or scan.stopped_at
        or active
        or db.get(Job, job_id) is not None
        or _today(db) >= settings.live_mesh_daily
    ):
        db.rollback()
        return None
    job = _queue(db, scan, place, capture, job_id)
    db.commit()
    logger.info("Live build %s of scan %s queued at %d photos", due, scan_id, photos)
    return job


def _queue(db: Session, scan: SceneScan, place: Scene, capture: Capture | None, key: UUID) -> Job:
    if capture is None:
        capture = Capture(
            slug=slug_of(scan.id),
            name=f"{place.name} (live)",
            kind=CaptureKind.VIDEO,
            status=CaptureStatus.NOT_STARTED,
            owner_id=place.owner_id,
            metadata_={SCAN: str(scan.id)},
        )
        db.add(capture)
        db.flush()
    known = capture.metadata_.get(ROUNDS, {})
    capture.metadata_ = {**capture.metadata_, ROUNDS: {**known, str(key): place.version}}
    job = Job(
        id=key,
        capture_id=capture.id,
        recipe=RECIPE,
        recipe_version=recipes.version_of(RECIPE) or "1",
        status=RunStatus.NOT_STARTED,
    )
    db.add(job)
    return job


def _photos(db: Session, scan: SceneScan) -> int:
    segments = bundle_segments.complete(db, scan.id, scan.device_hash)
    return sum(bundle_segments.is_photo(segment) for segment in segments)


def _today(db: Session) -> int:
    if totals.scoped(db):
        return totals.total(db, "live")
    since = utcnow() - timedelta(hours=24)
    query = select(func.count(Job.id)).where(Job.recipe == RECIPE, Job.created_at >= since)
    return db.scalar(query) or 0


def after_stop(db: Session, settings: Settings, scan: SceneScan) -> bool:
    """The whole scan is about to be built. True when a last round, of every photo, runs
    beside that build, which then need not make a quick model of its own first. The caller
    holds the scan and commits.

    A round nobody has started gives way to it; one already running keeps its place, and
    the build makes the quick model itself, as it does for a scan that sent no photos.
    """
    capture = capture_of(db, scan.id)
    running = False
    if capture is not None:
        for job in db.scalars(
            select(Job)
            .where(Job.capture_id == capture.id, Job.status.in_(jobs.ACTIVE_STATUSES))
            .with_for_update()
        ):
            if job.status is RunStatus.NOT_STARTED:
                job.status = RunStatus.CANCELLED
                job.finished_at = utcnow()
            else:
                running = True
        db.flush()
    place = db.get(Scene, scan.scene_id)
    job_id = uuid5(scan.id, f"{RECIPE}:stop")
    if (
        running
        or place is None
        or not settings.live_mesh_daily
        or not bundle_segments.photos_enabled()
        or db.get(Job, job_id) is not None
        or _today(db) >= settings.live_mesh_daily
        or _photos(db, scan) < PHOTOS[0]
    ):
        return False
    _queue(db, scan, place, capture, job_id)
    return True
