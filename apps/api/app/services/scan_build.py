"""The scene lock serializes phone/web Build and archive completion.

What a finished upload buys depends on the quality the phone chose after Stop:

- High or Max: `photo-reconstruct`, the GPU training run (`build_job_id`), as before.
- Fast: `photo-fullres`, a CPU-only pass over the same archive that replaces the live
  640x360 Photo layer with full-resolution keyframes and finer depth tiles
  (tools/pipeline/fullres_photo.py, published by app/worker/photo.py). It never starts
  training, whatever Keep improving says; it is not the scan's `build_job_id`.

- Auto (quality omitted, the phone after 2026-12-25): `photo-mesh`, the textured mesh
  build (tools/pipeline/recipes/photo-mesh.yaml, published by app/worker/mesh_publish.py).
  It is the scan's `build_job_id`. Make it better queues more photo-mesh runs
  (app/services/scan_improve.py).

Each fires from whichever comes last: the upload completing or the quality choice.
An explicit upgrade can follow Fast. While the photo pass owns the capture,
upgrade_quality records the request and upgrade_job_id stays empty.
"""

import json
import logging
from typing import Any, Literal, NamedTuple
from uuid import UUID, uuid4, uuid5

from fastapi import BackgroundTasks
from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.models import Capture, Job, JobStep
from app.models.account import Account
from app.models.base import utcnow
from app.models.enums import RunStatus, UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.job import JobCreate
from app.schemas.scene import ElementRead
from app.services import (
    audit,
    capture_bundles,
    jobs,
    live_build,
    phone_access,
    recipes,
    worker_wake,
)
from app.services.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
)
from app.services.place_transfer import MESH_CLASS, MESH_LAYER
from app.services.scene_history import publisher, visible_elements

logger = logging.getLogger(__name__)

FULLRES_RECIPE = "photo-fullres"
MESH_RECIPE = "photo-mesh"
#: A walked scan streams a photo about every 1 to 3 s (52 s: 17, 87 s: 28, 104 s: 80). Two
#: whose depth reached the live builder late kept one each in 43 and 86 s.
PHOTO_EVERY_S = 8.0
#: In a build's mesh step: why its final model was held back and the one shown stayed.
KEPT_FIRST = "keptFirst"


def authorize(head: Scene, *, phone: bool) -> None:
    if phone and not head.phone_owned:
        raise UnauthorizedError("Not a phone scan")


def archive_ready(db: Session, capture_id: UUID, background: BackgroundTasks) -> None:
    head = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id).with_for_update())
    if head is not None:
        dispatch(db, head, background)


def dispatch(db: Session, head: SceneScan, background: BackgroundTasks) -> None:
    if head.quality == "fast":
        dispatch_fullres(db, head, background)
        return
    if head.quality == "auto":
        dispatch_mesh(db, head, background)
        return
    if not head.capture_id or head.quality not in ("high", "max") or head.build_job_id:
        return
    cid = head.capture_id
    capture = capture_bundles.locked_capture(db, cid)
    place = db.get(Scene, head.scene_id)
    phone_access.check_scan_run(db, place, cid)
    if not any(file.status == UploadStatus.COMPLETE for file in capture.files):
        return
    capture_bundles.completed_capture(db, cid)
    payload = JobCreate(recipe="photo-reconstruct", params=recipes.scan_params(head.quality))
    if db.scalar(select(Job.id).where(Job.capture_id == cid, Job.recipe == payload.recipe)):
        raise ConflictError("Capture already has a reconstruction")
    # The FK is deferred so create_job commits the choice, link and job together.
    head.build_job_id = uuid5(cid, payload.recipe)
    jobs.create_job(db, cid, payload, job_id=head.build_job_id)
    worker_wake.schedule(background)


def pending(db: Session, scan: SceneScan) -> Literal["high", "max"] | None:
    if not scan.upgrade_job_id:
        return scan.upgrade_quality
    job = db.get(Job, scan.upgrade_job_id)
    if job and job.status not in (RunStatus.ERROR, RunStatus.CANCELLED):
        return scan.upgrade_quality
    return None


def pending_many(db: Session, scans: list[SceneScan]) -> dict[UUID, Literal["high", "max"] | None]:
    """`pending` for many visits, with one read of their upgrade jobs."""
    jobs_of = {scan.upgrade_job_id for scan in scans if scan.upgrade_job_id}
    live = (
        set(
            db.scalars(
                select(Job.id).where(
                    Job.id.in_(jobs_of), Job.status.not_in((RunStatus.ERROR, RunStatus.CANCELLED))
                )
            )
        )
        if jobs_of
        else set()
    )
    return {
        scan.id: scan.upgrade_quality
        if not scan.upgrade_job_id or scan.upgrade_job_id in live
        else None
        for scan in scans
    }


def upgrade(
    db: Session, scan: SceneScan, quality: Literal["high", "max"], background: BackgroundTasks
) -> None:
    """The caller holds the scan lock. Never replace the served result on submission."""
    if current := pending(db, scan):
        if current != quality:
            raise ConflictError("Rebuild in progress")
        return
    cid = _upgrade_archive(db, scan)
    photo = db.scalar(select(Job.status).where(Job.capture_id == cid, Job.recipe == FULLRES_RECIPE))
    scan.upgrade_quality = quality
    scan.upgrade_job_id = None
    if photo in jobs.ACTIVE_STATUSES:
        # The unique index counts queued jobs too. Persist the request under
        # the scan lock even if the worker stops before its next claim.
        db.commit()
    elif photo is None and scan.sensor_id:
        # Multipart completion commits before archive_ready takes the scan
        # lock. If we won that race, queue Fast with the request atomically.
        _queue_fullres(db, cid)
    else:
        _queue_upgrade(db, scan, cid, quality)
    worker_wake.schedule(background)


def _upgrade_archive(db: Session, scan: SceneScan) -> UUID:
    cid = scan.capture_id
    if not cid:
        raise ConflictError("Archive unavailable")
    capture_bundles.completed_capture(db, cid)
    place = db.get(Scene, scan.scene_id)
    phone_access.check_scan_run(db, place, cid)
    if place and place.phone_owned:
        phone_access.check_bound(db, cid, scan.device_hash)
    return cid


def _queue_upgrade(
    db: Session, scan: SceneScan, cid: UUID, quality: Literal["high", "max"]
) -> None:
    payload = JobCreate(recipe="photo-reconstruct", params=recipes.scan_params(quality))
    scan.upgrade_job_id = uuid4()
    # The deferred FK, queued run and requested tier commit together. The database
    # promotes the result only in the worker transaction that completes this job.
    jobs.create_job(db, cid, payload, job_id=scan.upgrade_job_id)


def waiting_upgrades() -> Select[tuple[SceneScan]]:
    """Explicit requests whose capture is free, including after a failed photo pass."""
    active = select(Job.id).where(
        Job.capture_id == SceneScan.capture_id, Job.status.in_(jobs.ACTIVE_STATUSES)
    )
    return (
        select(SceneScan)
        .join(Scene)
        .where(
            SceneScan.upgrade_quality.in_(("high", "max")),
            SceneScan.upgrade_job_id.is_(None),
            SceneScan.quality == "fast",
            SceneScan.capture_id.is_not(None),
            SceneScan.deleted_at.is_(None),
            Scene.deleted_at.is_(None),
            ~active.exists(),
        )
    )


def dispatch_waiting_upgrade(db: Session) -> None:
    """Queue one waiting rebuild under the same scan lock as an immediate upgrade."""
    scan = db.scalar(
        waiting_upgrades()
        .order_by(SceneScan.started_at, SceneScan.id)
        .limit(1)
        .with_for_update(skip_locked=True)
    )
    if not scan or not scan.upgrade_quality:
        return
    try:
        cid = _upgrade_archive(db, scan)
        try:
            _queue_upgrade(db, scan, cid, scan.upgrade_quality)
        except ConflictError:
            # A concurrent run won the capture. Keep the request for a later poll.
            db.rollback()
    except (ConflictError, InvalidInputError, NotFoundError, UnauthorizedError) as exc:
        # A moved or rebound archive may no longer be eligible. Let the user
        # retry instead of repeatedly attempting a paid run on every poll.
        logger.warning("Scan upgrade refused for %s (%s)", scan.id, exc)
        scan.upgrade_quality = None
        scan.upgrade_job_id = None
        db.commit()


def _queue_fullres(db: Session, cid: UUID, params: dict[str, Any] | None = None) -> None:
    jobs.create_job(
        db,
        cid,
        JobCreate(recipe=FULLRES_RECIPE, params=params or {}),
        job_id=uuid5(cid, FULLRES_RECIPE),
    )


def dispatch_fullres(db: Session, head: SceneScan, background: BackgroundTasks) -> None:
    """Queue the Fast CPU pass once the archive is complete. Best effort, never fatal.

    A Fast Build must answer the phone even when the pass cannot be queued (an archive
    still missing live segments, another run of the capture in flight): the live
    result simply stays. The job id is deterministic, so this queues at most once.
    """
    if (
        not head.capture_id
        or head.quality != "fast"
        or not head.sensor_id
        or head.stopped_at is None
        or head.deleted_at is not None
    ):
        return
    cid = head.capture_id
    try:
        capture = capture_bundles.locked_capture(db, cid)
        if not any(file.status == UploadStatus.COMPLETE for file in capture.files):
            return
        # Another run of this capture in flight (or this one done): leave it. Checked
        # before create_job, whose index race would roll back the caller's transaction.
        if db.scalar(
            select(Job.id).where(
                Job.capture_id == cid,
                (Job.recipe == FULLRES_RECIPE) | Job.status.in_(jobs.ACTIVE_STATUSES),
            )
        ):
            return
        capture_bundles.completed_capture(db, cid)
        _queue_fullres(db, cid)
    except (ConflictError, InvalidInputError, NotFoundError) as exc:
        logger.warning("Full-resolution photo not queued for %s (%s)", cid, exc)
        return
    worker_wake.schedule(background)


def lacks_photos(db: Session, scan: SceneScan) -> bool:
    """Whether most of a scan's photos never reached its place while it was recorded."""
    if scan.stopped_at is None or scan.sensor_id is None:
        return False
    now = utcnow()
    prefix = f"kf:{scan.sensor_id}:"
    timed = sum(
        row.id.startswith(prefix) and not row.id.startswith(prefix + "start")
        for row in visible_elements(
            db, scan.scene_id, now, now, layer="photo", class_name="keyframe"
        )
    )
    return timed < (scan.stopped_at - scan.started_at).total_seconds() / PHOTO_EVERY_S


class Surface(NamedTuple):
    job_id: UUID
    first: bool


def surface_of(job: Job) -> Surface:
    # The mesh step can finish before publication. Only job completion commits
    # the final levels, and keptFirst deliberately leaves the quick ones up.
    final = job.status == RunStatus.COMPLETE and any(
        step.stage_id == "mesh" and KEPT_FIRST not in step.metrics for step in job.steps
    )
    return Surface(job.id, not final)


def shown_build(
    db: Session, capture_id: UUID, elements: list[ElementRead] | None = None
) -> Surface | None:
    scan = live_build.scan_of(db, capture_id)
    if scan is None or scan.sensor_id is None:
        return None
    if elements is None:
        now = utcnow()
        elements = visible_elements(
            db,
            scan.scene_id,
            now,
            now,
            include_unregistered=True,
            layer=MESH_LAYER,
            class_name=MESH_CLASS,
        )
    for element in elements:
        if (
            element.layer == MESH_LAYER
            and element.class_name == MESH_CLASS
            and publisher(element.id) == str(scan.sensor_id)
            and ":focus:" not in element.id
            and len(element.evidence_refs) >= 3
        ):
            try:
                job = db.get(Job, UUID(element.evidence_refs[2]))
            except ValueError:
                return None
            if job and job.capture_id == capture_id:
                return surface_of(job)
    return None


def path_corrected(db: Session, capture_id: UUID) -> bool:
    """Use the visible surface's path. With nothing shown, retain the latest build's answer."""
    shown = shown_build(db, capture_id)
    steps = db.scalars(
        select(JobStep)
        .join(Job, Job.id == JobStep.job_id)
        .where(Job.capture_id == capture_id if shown is None else Job.id == shown.job_id)
        .order_by(Job.created_at.desc(), Job.id, JobStep.ordinal)
    ).all()
    said = [step for step in steps if "truePath" in step.metrics]
    if not said:
        return False
    build = [step for step in said if step.job_id == said[0].job_id]
    if shown is None and build[0].stage_id == "normalize":
        shown = surface_of(build[0].job)
    first = shown is not None and shown.first
    if first and build[0].stage_id != "normalize":
        return False
    try:
        return json.loads(build[0 if first else -1].metrics["truePath"])["corrected"] is True
    except (KeyError, TypeError, ValueError):
        return False


def active_scan_owner(
    db: Session, scan: SceneScan, capture_id: UUID, *, lock: bool = False
) -> UUID | None:
    """Recheck the place and its capture at the time of a repair or publication."""
    stmt = (
        select(Scene.owner_id)
        .join(Account, Account.id == Scene.owner_id)
        .join(SceneScan, SceneScan.scene_id == Scene.id)
        .join(Capture, Capture.id == capture_id)
        .where(
            SceneScan.id == scan.id,
            Scene.id == scan.scene_id,
            SceneScan.deleted_at.is_(None),
            Scene.deleted_at.is_(None),
            Account.deleted_at.is_(None),
            Account.suspended_at.is_(None),
            Capture.owner_id == Scene.owner_id,
            SceneScan.capture_id == scan.capture_id,
            SceneScan.sensor_id == scan.sensor_id,
        )
    )
    if lock:
        stmt = stmt.with_for_update(of=(Account, Scene, SceneScan, Capture))
    return db.scalar(stmt)


def path_pending(db: Session, scan: SceneScan) -> bool:
    """Whether a scan's photos still stand on the phone's own path while its automatic build
    has yet to judge it, or has put it right and the photos have not followed."""
    if scan.capture_id is None or scan.quality != "auto":
        return False
    found = db.execute(select(Job.recipe, Job.status).where(Job.capture_id == scan.capture_id))
    states = {(recipe, status) for recipe, status in found}
    if (FULLRES_RECIPE, RunStatus.COMPLETE) in states:
        return False
    if path_corrected(db, scan.capture_id):
        return True
    builds = {status for recipe, status in states if recipe == MESH_RECIPE}
    return not builds or bool(builds & set(jobs.ACTIVE_STATUSES))


def needs_photos(db: Session, scan: SceneScan) -> bool:
    if audit.enabled(db) and (
        not scan.capture_id or not active_scan_owner(db, scan, scan.capture_id)
    ):
        return False
    return scan.capture_id is not None and (
        lacks_photos(db, scan) or path_corrected(db, scan.capture_id)
    )


def fill_photos(db: Session, capture_id: UUID) -> bool:
    """After an automatic build: queue the CPU photo pass for a scan that lacks photos, or
    whose path the build put right.

    Its place's line-up reads them, and runs again once they are there. Best effort, at
    most once: the job id is deterministic, and a run in flight is left alone.
    """
    from app.services import browser_scan

    scan = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id))
    if (
        scan is None
        or scan.quality != "auto"
        or scan.deleted_at is not None
        or not needs_photos(db, scan)
        or db.scalar(
            select(Job.id).where(
                Job.capture_id == capture_id,
                (Job.recipe == FULLRES_RECIPE) | Job.status.in_(jobs.ACTIVE_STATUSES),
            )
        )
    ):
        return False
    try:
        capture = capture_bundles.completed_capture(db, capture_id)
        meta = capture.metadata_ or {}
        # The pass reads the phone's video and LiDAR: a photo scan has no video, a browser's
        # recording no depth.
        browser = meta.get("origin") == browser_scan.ORIGIN
        if browser or meta.get("bundleFormat") != capture_bundles.FORMAT:
            return False
        # On the path the finished model stands on, whichever that is.
        corrected = path_corrected(db, capture_id)
        if audit.enabled(db):
            owner = active_scan_owner(db, scan, capture_id, lock=True)
            if not owner:
                return False
            audit.record(db, owner, "scan.photos.queued", scan.id)
        _queue_fullres(db, capture_id, {"photo": {"true_path": corrected}})
    except (ConflictError, InvalidInputError, NotFoundError) as exc:
        db.rollback()
        logger.warning("Missing photos not queued for %s (%s)", capture_id, exc)
        return False
    return True


def dispatch_mesh(db: Session, head: SceneScan, background: BackgroundTasks) -> None:
    """Queue the automatic textured mesh once the archive is complete. Never fatal.

    Called from the Build request and from archive completion; whichever is last queues.
    A conflict (another run of the capture in flight, an archive still missing live
    segments) leaves the scan as it is: the live result stays and the progress endpoint
    says the build has not started. The job id is deterministic, so this queues once.
    """
    if (
        not head.capture_id
        or head.quality != "auto"
        or head.build_job_id
        or head.stopped_at is None
        or head.deleted_at is not None
    ):
        return
    cid = head.capture_id
    try:
        capture = capture_bundles.locked_capture(db, cid)
        if not any(file.status == UploadStatus.COMPLETE for file in capture.files):
            return
        place = db.get(Scene, head.scene_id)
        phone_access.check_scan_run(db, place, cid)
        if db.scalar(
            select(Job.id).where(
                Job.capture_id == cid,
                (Job.recipe == MESH_RECIPE) | Job.status.in_(jobs.ACTIVE_STATUSES),
            )
        ):
            return
        capture_bundles.completed_capture(db, cid)
        beside = live_build.after_stop(db, get_settings(), head)
        head.build_job_id = uuid5(cid, MESH_RECIPE)
        # The FK is deferred so create_job commits the link and the job together.
        params = {"quick": {"enabled": False}} if beside else {}
        jobs.create_job(
            db, cid, JobCreate(recipe=MESH_RECIPE, params=params), job_id=head.build_job_id
        )
    except (ConflictError, InvalidInputError, NotFoundError, UnauthorizedError) as exc:
        logger.warning("Automatic mesh not queued for %s (%s)", cid, exc)
        head.build_job_id = None
        return
    worker_wake.schedule(background)
