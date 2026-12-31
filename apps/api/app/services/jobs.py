"""Pipeline runs over a capture.

This service queues work and reads it back. It never executes a stage: a job is
inserted `not-started` and A7's worker claims it with a committed lease (see the
comment on app.models.job.Job).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy import Select, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, selectinload

from app.models import Capture, Job, JobStep
from app.models.enums import RunStatus, UploadStatus
from app.models.job import ACTIVE_JOB_INDEX
from app.schemas.job import JobCreate, JobRead, JobStepLog
from app.services import recipes as recipe_service
from app.services.captures import get_capture
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.storage import ObjectStorage

#: A run that has not finished. A capture may be run many times -- comparing two runs
#: is the point of the console -- but not twice at once.
ACTIVE_STATUSES = (RunStatus.NOT_STARTED, RunStatus.IN_PROGRESS)


def require_source(db: Session, capture_id: uuid.UUID) -> None:
    if db.scalar(
        select(Capture.recording_expired_at).where(Capture.id == capture_id).with_for_update()
    ):
        raise ConflictError("Recording expired.", code="recording_expired")


def create_on_demand(
    db: Session, capture_id: uuid.UUID, payload: JobCreate, *, retry_failed: bool = False
) -> Job:
    """One initial cloud run per capture/recipe, including lost responses and old IDs.

    Serialize on the capture before looking up the recipe. Existing random job IDs
    survive unchanged; newly requested runs use a deterministic UUID.
    """
    get_capture(db, capture_id)
    require_source(db, capture_id)
    existing = db.scalar(
        select(Job)
        .where(Job.capture_id == capture_id, Job.recipe == payload.recipe)
        .order_by(Job.created_at.desc())
    )
    if existing is not None:
        if retry_failed and existing.status in (RunStatus.ERROR, RunStatus.CANCELLED):
            recipe_service.check_overrides(payload.recipe, payload.params)
            existing.params = payload.params
            if existing.steps:
                return retry_job(db, existing.id, from_stage=existing.steps[0].stage_id)
            # A user may stop a queued job before a worker has written any steps.
            existing.status = RunStatus.NOT_STARTED
            existing.error = None
            existing.finished_at = None
            existing.duration_s = None
            existing.claimed_by = None
            existing.claimed_at = None
            existing.lease_expires_at = None
            _commit_active(db, capture_id)
            db.refresh(existing)
        return existing
    return create_job(db, capture_id, payload, job_id=uuid.uuid5(capture_id, payload.recipe))


def create_job(
    db: Session, capture_id: uuid.UUID, payload: JobCreate, *, job_id: uuid.UUID | None = None
) -> Job:
    """Queue a run. Nothing is executed here, and no step rows are written: the recipe
    decides the steps, and the worker that resolves the recipe writes them."""
    capture = get_capture(db, capture_id)
    require_source(db, capture_id)
    # A2 left a literal map here and said A6 would replace it with a read of the registry.
    # This is that read: the version stamped on a run is the recipe file's own, and the
    # override check is `Recipe.with_params` rather than a second copy of its rules -- so
    # a run whose parameters name a stage the recipe does not have is refused while the
    # console's form is still open, in the pipeline's own words.
    version = recipe_service.version_of(payload.recipe)
    if version is None:
        known = ", ".join(recipe_service.known_names())
        raise InvalidInputError(f"unknown recipe '{payload.recipe}'; known recipes are {known}")
    recipe_service.check_overrides(payload.recipe, payload.params)
    if not any(file.status is UploadStatus.COMPLETE for file in capture.files):
        raise ConflictError(
            f"capture {capture.id} has no uploaded files; finish an upload before processing"
        )
    # The friendly check, which can name the run in the way. It is not the guarantee: two
    # requests in flight both pass it, and the partial unique index behind `_commit_active`
    # is what refuses the second.
    running = db.scalar(
        select(Job.id).where(Job.capture_id == capture.id, Job.status.in_(ACTIVE_STATUSES))
    )
    if running is not None:
        raise ConflictError(f"capture {capture.id} already has job {running} queued or running")
    job = Job(
        id=job_id or uuid.uuid4(),
        capture_id=capture.id,
        recipe=payload.recipe,
        recipe_version=version,
        params=payload.params,
        status=RunStatus.NOT_STARTED,
        provider=payload.provider,
        tier=payload.tier,
    )
    db.add(job)
    _commit_active(db, capture.id)
    db.refresh(job)
    return job


def _commit_active(db: Session, capture_id: uuid.UUID) -> None:
    """Commit a change that leaves a job of this capture queued, or answer 409.

    `uq_jobs_one_active_per_capture` (migration 0008) allows one queued-or-running job per
    capture. Losing the race to it -- the second of a double-click -- is the same conflict
    the SELECT before it reports, so it gets the same answer rather than a 500.
    """
    try:
        db.commit()
    except IntegrityError as error:
        db.rollback()
        if ACTIVE_JOB_INDEX not in str(error.orig):
            raise
        raise ConflictError(f"capture {capture_id} already has a job queued or running") from error


def _newest_first() -> Select[tuple[Job]]:
    # The steps and their artifacts are what a caller reads a job for, so they are
    # loaded in two more queries rather than one per row.
    return (
        select(Job)
        .options(selectinload(Job.steps).selectinload(JobStep.artifacts))
        .order_by(Job.created_at.desc(), Job.id.desc())
    )


def list_jobs(
    db: Session,
    *,
    capture_id: uuid.UUID | None = None,
    status: RunStatus | None = None,
    limit: int = 50,
    offset: int = 0,
    owners: Sequence[uuid.UUID],
) -> list[Job]:
    owned = select(Capture.id).where(Capture.owner_id.in_(owners))
    stmt = _newest_first().where(Job.capture_id.in_(owned)).limit(limit).offset(offset)
    if capture_id is not None:
        stmt = stmt.where(Job.capture_id == capture_id)
    if status is not None:
        stmt = stmt.where(Job.status == status)
    return list(db.scalars(stmt).all())


def jobs_for_capture(db: Session, capture_id: uuid.UUID) -> list[Job]:
    """Every run over one capture — unpaged, because a capture's own history is short
    and the console compares runs against each other."""
    return list(db.scalars(_newest_first().where(Job.capture_id == capture_id)).all())


def get_job(db: Session, job_id: uuid.UUID) -> Job:
    job = db.get(Job, job_id)
    if job is None:
        raise NotFoundError("job", job_id)
    return job


def cancel_job(db: Session, job_id: uuid.UUID) -> Job:
    """Mark a run cancelled. A worker holding it sees the status and stops; nothing is
    killed from here, because the process doing the work is not this one."""
    job = get_job(db, job_id)
    if job.status not in ACTIVE_STATUSES:
        raise ConflictError(f"job {job.id} is {job.status.value} and cannot be cancelled")
    mark_cancelled(job, datetime.now(tz=UTC))
    db.commit()
    db.refresh(job)
    return job


def mark_cancelled(job: Job, now: datetime) -> None:
    """`cancel_job` for a caller that commits itself."""
    job.status = RunStatus.CANCELLED
    job.finished_at = now
    if job.claimed_at is not None:
        # How long it actually ran, not how long it sat in the queue.
        job.duration_s = (now - job.claimed_at).total_seconds()
    for step in job.steps:
        if step.status in ACTIVE_STATUSES:
            step.status = RunStatus.CANCELLED
            step.finished_at = now


def retry_job(db: Session, job_id: uuid.UUID, from_stage: str | None = None) -> Job:
    """Re-queue a finished run, resuming at one of its stages.

    This is the *human* retry, and it is deliberately not the same thing as the worker's
    automatic one. The worker retries a stage that failed or was interrupted, up to
    `worker_max_attempts`, and then dead-letters the job so a poison capture cannot be
    picked up forever. Asking for it again here is a new decision by a person, so the
    attempt budget of the stages being re-run is reset with it — otherwise "Retry" on a
    dead-lettered job would fail instantly and say nothing new.

    Every step before `from_stage` keeps its `complete` row and its artifacts; the worker
    skips those stages and resumes from this one, using the intermediate artifacts still
    in the run's workdir.
    """
    job = get_job(db, job_id)
    require_source(db, job.capture_id)
    if job.status in ACTIVE_STATUSES:
        raise ConflictError(f"job {job.id} is {job.status.value}; cancel it before retrying")
    if not job.steps:
        raise ConflictError(f"job {job.id} has no steps to retry from; queue a new run instead")
    target = _retry_target(job, from_stage)
    for step in job.steps:
        if step.ordinal < target.ordinal:
            continue
        step.status = RunStatus.NOT_STARTED
        step.started_at = None
        step.finished_at = None
        step.preempted_at = None
        # Back to zero, not to `attempt`: the worker adds one when it starts the stage,
        # so this run begins at attempt 1 with the full budget again.
        step.attempt = 0
    job.status = RunStatus.NOT_STARTED
    job.error = None
    job.finished_at = None
    job.duration_s = None
    # Nobody holds it: the claim loop wants an unstarted row with no lease on it.
    job.claimed_by = None
    job.claimed_at = None
    job.lease_expires_at = None
    # Re-queueing an old run while a newer one of the same capture is still going would
    # make two active at once, which the index refuses: a 409, as for a second Process.
    _commit_active(db, job.capture_id)
    db.refresh(job)
    return job


def _retry_target(job: Job, from_stage: str | None) -> JobStep:
    ordered = sorted(job.steps, key=lambda step: step.ordinal)
    if from_stage is None:
        failed = [s for s in ordered if s.status in (RunStatus.ERROR, RunStatus.CANCELLED)]
        incomplete = [s for s in ordered if s.status is not RunStatus.COMPLETE]
        return (failed or incomplete or ordered)[0]
    for step in ordered:
        if step.stage_id == from_stage:
            return step
    known = ", ".join(step.stage_id for step in ordered)
    raise InvalidInputError(f"job {job.id} has no stage '{from_stage}'; its stages are {known}")


#: How much of a step log one read returns: the end, which is where a run says why it
#: stopped. A training stage logs for hours, and the whole object used to be read into
#: memory -- and then into one JSON string -- on every open of the console's log drawer.
STEP_LOG_TAIL_BYTES = 256 * 1024


def read_step_log(
    db: Session, storage: ObjectStorage, job_id: uuid.UUID, step_id: uuid.UUID
) -> JobStepLog:
    """Fetch the end of one step's log out of object storage.

    Logs are not in the database on purpose — a run's logs are unbounded — so this reads
    the object `job_steps.log_key` names: its last `STEP_LOG_TAIL_BYTES`, in one ranged
    read, never the whole object. A longer log starts at its first whole line within
    that and is headed by a line saying how much is not shown, so a cut is never
    mistaken for the start of the run. A step that has not written one yet is a 404, not
    an empty string, because "no log" and "an empty log" are different answers.
    """
    step = db.get(JobStep, step_id)
    if step is None or step.job_id != job_id:
        raise NotFoundError("job step", step_id)
    if not step.log_key:
        raise NotFoundError("log for job step", step_id)
    data, size = storage.get_object_tail(step.log_key, STEP_LOG_TAIL_BYTES)
    if size > len(data):
        # Cut mid-line, and perhaps mid-character: start at the first whole line.
        newline = data.find(b"\n")
        if 0 <= newline < len(data) - 1:
            data = data[newline + 1 :]
        text = (
            f"[earlier output not shown: the last {len(data):,} of {size:,} bytes follow]\n"
            + data.decode("utf-8", errors="replace")
        )
    else:
        text = data.decode("utf-8", errors="replace")
    return JobStepLog(step_id=step.id, stage_id=step.stage_id, log_key=step.log_key, text=text)


def job_to_read(job: Job) -> JobRead:
    return JobRead.model_validate(job)
