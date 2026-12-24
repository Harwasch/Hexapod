"""The scene lock serializes phone/web Build and archive completion.

What a finished upload buys depends on the quality the phone chose after Stop:

- High or Max: `photo-reconstruct`, the GPU training run (`build_job_id`), as before.
- Fast: `photo-fullres`, a CPU-only pass over the same archive that replaces the live
  640x360 Photo layer with full-resolution keyframes and finer depth tiles
  (tools/pipeline/fullres_photo.py, published by app/worker/photo.py). It never starts
  training, whatever Keep improving says; it is not the scan's `build_job_id`.

Either fires from whichever comes last: the upload completing or the quality choice.
"""

import logging
from uuid import UUID, uuid5

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.enums import UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.job import JobCreate
from app.services import capture_bundles, jobs, phone_access, recipes, worker_wake
from app.services.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    UnauthorizedError,
)

logger = logging.getLogger(__name__)

FULLRES_RECIPE = "photo-fullres"


def authorize(head: Scene, *, phone: bool) -> None:
    if phone and not head.phone_owned:
        raise UnauthorizedError("Not a phone scan")


def archive_ready(db: Session, capture_id: UUID, background: BackgroundTasks) -> None:
    head = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id).with_for_update())
    if head is not None and head.quality in ("high", "max"):
        dispatch(db, head, background)
    elif head is not None and head.quality == "fast":
        dispatch_fullres(db, head, background)


def dispatch(db: Session, head: SceneScan, background: BackgroundTasks) -> None:
    if head.quality == "fast":
        dispatch_fullres(db, head, background)
        return
    if not head.capture_id or head.quality not in ("high", "max") or head.build_job_id:
        return
    cid = head.capture_id
    capture = capture_bundles.locked_capture(db, cid)
    place = db.get(Scene, head.scene_id)
    if place and place.phone_owned:
        phone_access.check_run(db, phone_access.capture(db, cid))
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
        jobs.create_job(
            db, cid, JobCreate(recipe=FULLRES_RECIPE), job_id=uuid5(cid, FULLRES_RECIPE)
        )
    except (ConflictError, InvalidInputError, NotFoundError) as exc:
        logger.warning("Full-resolution photo not queued for %s (%s)", cid, exc)
        return
    worker_wake.schedule(background)
