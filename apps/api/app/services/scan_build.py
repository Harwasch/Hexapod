"""The scene lock serializes phone/web Build and archive completion."""

from typing import Literal
from uuid import UUID, uuid4, uuid5

from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.enums import RunStatus, UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.job import JobCreate
from app.services import capture_bundles, jobs, phone_access, recipes, worker_wake
from app.services.errors import ConflictError, UnauthorizedError


def authorize(head: Scene, *, phone: bool) -> None:
    if phone and not head.phone_owned:
        raise UnauthorizedError("Not a phone scan")


def archive_ready(db: Session, capture_id: UUID, background: BackgroundTasks) -> None:
    head = db.scalar(select(SceneScan).where(SceneScan.capture_id == capture_id).with_for_update())
    if head is not None and head.quality in ("high", "max"):
        dispatch(db, head, background)


def dispatch(db: Session, head: SceneScan, background: BackgroundTasks) -> None:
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


def pending(db: Session, scan: SceneScan) -> Literal["high", "max"] | None:
    if scan.upgrade_job_id:
        job = db.get(Job, scan.upgrade_job_id)
        if job and job.status not in (RunStatus.ERROR, RunStatus.CANCELLED):
            return scan.upgrade_quality
    return None


def upgrade(
    db: Session, scan: SceneScan, quality: Literal["high", "max"], background: BackgroundTasks
) -> None:
    """The caller holds the scan lock. Never replace the served result on submission."""
    if current := pending(db, scan):
        if current != quality:
            raise ConflictError("Rebuild in progress")
        return
    cid = scan.capture_id
    if not cid:
        raise ConflictError("Archive unavailable")
    capture_bundles.completed_capture(db, cid)
    place = db.get(Scene, scan.scene_id)
    if place and place.phone_owned:
        phone_access.check_run(db, phone_access.controlled_capture(db, cid, scan.device_hash))
    payload = JobCreate(recipe="photo-reconstruct", params=recipes.scan_params(quality))
    scan.upgrade_quality = quality
    scan.upgrade_job_id = uuid4()
    # The deferred FK, queued run and requested tier commit together. The database
    # promotes the result only in the worker transaction that completes this job.
    jobs.create_job(db, cid, payload, job_id=scan.upgrade_job_id)
    worker_wake.schedule(background)
