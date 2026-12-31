"""One step bar for a scan (contracts §2): what is happening now, in words.

`Uploading 42% -> Aligning photos -> Building mesh -> Texturing -> Ready`, read from what
the server can see:

- no archive yet (still recording, or the phone has not registered the bundle):
  `preparing`;
- the bundle upload: only bytes the phone reports acknowledged or a completed object.
  Signed URLs are issued ahead of PUTs, including on retries.
- the build job's steps: normalize and pose are `aligning`; the OpenMVS stage is
  `meshing` while it densifies, meshes and refines (its `modelPhase` "mesh", fraction =
  finished commands / commands) and `texturing` from TextureMesh on (phases "texture",
  "materials", "export"); other stages of the older recipes (training, the Fast photo
  pass, packaging) count as `meshing`; a complete job is `ready`.

A failed job names the step it failed in, with "Alignment failed", "Mesh failed" or
"Texturing failed". Beside the step, a running build says which of its own stages runs
(aligning, first model, final model), how far that is, the time it has left
(`build_estimate`) and whether anybody is working on it. `improve` is the scan's Make it better job in the same shape.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any
from uuid import uuid5

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Capture, Job
from app.models.base import utcnow
from app.models.enums import RunStatus, UploadStatus
from app.models.job import JobStep
from app.models.scene import SceneScan
from app.schemas import scene as s
from app.services import browser_scan
from app.services.build_estimate import Forecast, Reading, forecast
from app.services.scan_build import MESH_RECIPE

FAILED_WORDS: dict[str, str] = {
    "uploading": "Upload failed",
    "aligning": "Alignment failed",
    "meshing": "Mesh failed",
    "texturing": "Texturing failed",
}
#: What a model refused for its bent room says: another build would come out the same
#: (`surface-fit`, tools/pipeline/mesh_lods.py).
SCAN_AGAIN = "Scan again"
ALIGNING_STAGES = {"normalize", "pose", "georeference", "align", "mask"}
MESH_IMPLS = {"textured_mesh", "textured_mesh_lods", "quick_mesh_lods"}
TEXTURE_PHASES = {"texture", "materials", "export"}
QUICK_IMPL = "quick_mesh_lods"
#: A lease this long over is a worker that is gone, not a late heartbeat.
LOST_AFTER = timedelta(seconds=30)
#: 100% is for a stage that ended.
NOT_DONE = 0.99


def _latest(*times: datetime | None) -> datetime:
    known = [t for t in times if t is not None]
    return max(known) if known else utcnow()


def _unfinished(steps: list[JobStep]) -> JobStep | None:
    """The stage to show. The first model is made beside the others: while the photos are
    still aligned that is what is said, and without it the final one goes on."""
    final = any(step.impl in MESH_IMPLS - {QUICK_IMPL} for step in steps)
    for step in steps:
        if step.status == RunStatus.COMPLETE:
            continue
        if step.impl == QUICK_IMPL and final and step.status != RunStatus.IN_PROGRESS:
            continue
        return step
    return None


def _fraction(done: Any, total: Any) -> float | None:
    if isinstance(done, int | float) and isinstance(total, int | float) and total > 0:
        return float(min(max(done / total, 0.0), 1.0))
    return None


def _step_of(step: JobStep) -> tuple[s.ProgressStep, float | None]:
    metrics = step.metrics or {}
    progress = metrics.get("progress") or {}
    if step.stage_id in ALIGNING_STAGES:
        return "aligning", None if step.status != RunStatus.COMPLETE else 1.0
    if step.impl == QUICK_IMPL:
        # Its phases would run the bar to texturing and back to meshing.
        return "meshing", None
    if step.impl in MESH_IMPLS:
        phase = metrics.get("modelPhase")
        if phase in TEXTURE_PHASES:
            done = progress.get("done", 0) if phase != "texture" else -1
            total = progress.get("total", 1) if phase != "texture" else 0
            # TextureMesh, then each export command: texture is step 0 of total + 1.
            return "texturing", _fraction(done + 1, total + 1)
        if phase == "mesh":
            return "meshing", _fraction(progress.get("done"), progress.get("total"))
        return "meshing", None
    return "meshing", _fraction(progress.get("done"), progress.get("total"))


def _stages(job: Job, steps: list[JobStep]) -> list[s.BuildStage]:
    quick = (job.params or {}).get("quick")
    off = isinstance(quick, dict) and quick.get("enabled") is False
    coming = job.recipe == MESH_RECIPE and all(step.stage_id in ALIGNING_STAGES for step in steps)
    first = coming or any(step.impl == QUICK_IMPL for step in steps)
    return ["aligning", "first", "final"] if first and not off else ["aligning", "final"]


def _pace(job: Job, now: datetime, reading: Reading) -> str:
    if job.status == RunStatus.NOT_STARTED:
        return "waiting"
    if job.lease_expires_at is None or now - job.lease_expires_at > LOST_AFTER:
        return "restarting"
    return "slow" if reading.slow else "running"


def _running(
    db: Session, job: Job, steps: list[JobStep], current: JobStep | None, base: s.StepProgress
) -> s.StepProgress:
    """`base` with the build's own stage, its fraction, its time left and its pace."""
    now = utcnow()
    stages = _stages(job, steps)
    plan: Forecast = forecast(db, job, steps)
    # Nobody has been working on it since the lease ended: the clock stops there.
    seen = min(now, job.lease_expires_at) if job.lease_expires_at else now
    waiting = current is None or current.status == RunStatus.NOT_STARTED
    reading = Reading(None, None) if waiting else plan.reading(current, seen)  # type: ignore[arg-type]
    pace = _pace(job, now, reading)
    fraction, left = reading.fraction, reading.remaining_s
    stage: s.BuildStage
    if current is None and steps:
        stage, fraction, left = "final", NOT_DONE, None  # publishing
    elif current is None or current.stage_id in ALIGNING_STAGES:
        stage = "aligning"
        part = plan.share("normalize", "pose")
        if current is None or current.stage_id == "normalize":
            after = plan.seconds("pose")
            fraction = 0.0 if waiting else None if fraction is None else fraction * part
            left = None if left is None or after is None else left + after
        elif current.stage_id == "pose" and fraction is not None:
            fraction = part + fraction * (1 - part)
    elif current.impl == QUICK_IMPL:
        stage = "first" if "first" in stages else "final"
        if stage == "final":
            fraction, left = 0.0, None  # off: it ends at once
    else:
        stage = "final"
    if fraction is None and stage == "final":
        fraction = base.fraction if base.step == "meshing" else None
    if fraction is not None:
        fraction = round(min(NOT_DONE, max(0.0, fraction)), 3)
    old = base.fraction
    if fraction is not None and stage == "aligning":
        old = fraction
    elif fraction is not None and "first" in stages and base.step == "meshing":
        # An older phone has one mesh bar for both models: it must not run twice.
        part = plan.share("quick", "mesh")
        old = fraction * part if stage == "first" else part + fraction * (1 - part)
    return base.model_copy(
        update={
            "fraction": old,
            "stages": stages,
            "stage": stage,
            "stage_fraction": fraction,
            "remaining_s": None if left is None or pace != "running" else round(left),
            "pace": pace,
        }
    )


def job_progress(db: Session, job: Job) -> s.StepProgress:
    steps = list(
        db.scalars(select(JobStep).where(JobStep.job_id == job.id).order_by(JobStep.ordinal))
    )
    updated = _latest(job.updated_at, *(step.updated_at for step in steps))
    if job.status == RunStatus.COMPLETE:
        return s.StepProgress(step="ready", fraction=1.0, updated_at=updated)
    if job.status in (RunStatus.ERROR, RunStatus.CANCELLED):
        # The step it stopped in: an error, a cancel, or the one running when it ended.
        failing = _unfinished([step for step in steps if step.impl != QUICK_IMPL])
        failing = failing or _unfinished(steps)
        if failing is None:
            # Every stage finished: publishing the result was refused.
            failing = steps[-1] if steps else None
        where: s.FailedStep = _step_of(failing)[0] if failing else "aligning"  # type: ignore[assignment]
        return s.StepProgress(
            step="failed",
            failed_step=where,
            error=SCAN_AGAIN
            if "quality gate surface-fit" in (job.error or "")
            else FAILED_WORDS[where],
            updated_at=updated,
        )
    current = _unfinished(steps)
    return _running(db, job, steps, current, _step_progress(steps, current, updated))


def _step_progress(
    steps: list[JobStep], current: JobStep | None, updated: datetime
) -> s.StepProgress:
    if not steps:
        # Queued: the worker writes the step rows when it starts the run.
        return s.StepProgress(step="aligning", fraction=0.0, updated_at=updated)
    if current is None:
        # Stages done, publishing: the last moment of texturing.
        return s.StepProgress(step="texturing", fraction=1.0, updated_at=updated)
    if current.status == RunStatus.NOT_STARTED and current is steps[0]:
        return s.StepProgress(step="aligning", fraction=0.0, updated_at=updated)
    step, fraction = _step_of(current)
    return s.StepProgress(step=step, fraction=fraction, updated_at=updated)


def build_job(db: Session, scan: SceneScan) -> Job | None:
    if scan.build_job_id:
        return db.get(Job, scan.build_job_id)
    if scan.quality == "fast" and scan.capture_id:
        return db.get(Job, uuid5(scan.capture_id, "photo-fullres"))
    return None


def upload_progress(db: Session, scan: SceneScan) -> s.StepProgress:
    capture = db.get(Capture, scan.capture_id) if scan.capture_id else None
    files = list(capture.files) if capture is not None else []
    reported = scan.upload_fraction
    speed = scan.upload_bytes_per_second
    if scan.upload_reported_at and utcnow() - scan.upload_reported_at > timedelta(minutes=1):
        speed = None
    if not files:
        if reported is not None:
            return s.StepProgress(
                step="uploading",
                fraction=reported,
                confirmed_bytes=scan.upload_confirmed_bytes,
                bytes_per_second=speed,
                updated_at=_latest(scan.upload_reported_at),
            )
        return s.StepProgress(
            step="preparing", updated_at=_latest(scan.stopped_at, scan.started_at)
        )
    browser = (capture.metadata_ or {}).get("origin") == browser_scan.ORIGIN if capture else False
    # A browser's poses are a small file beside its recording.
    file = max(files, key=lambda f: f.bytes or 0) if browser else files[0]
    updated = _latest(file.updated_at, scan.upload_reported_at)
    if file.status == UploadStatus.COMPLETE:
        if scan.quality is None or browser:
            # Uploaded; the phone has not asked for a build (build 57 waits for a choice). A
            # visitor's waits for them to sign up.
            return s.StepProgress(step="uploading", fraction=1.0, updated_at=updated)
        return s.StepProgress(step="aligning", fraction=0.0, updated_at=updated)
    silent = browser and utcnow() - updated > browser_scan.SILENT
    if silent or file.status in (UploadStatus.ABORTED, UploadStatus.ERROR):
        return s.StepProgress(
            step="failed",
            failed_step="uploading",
            error=FAILED_WORDS["uploading"],
            updated_at=updated,
        )
    confirmed = scan.upload_confirmed_bytes
    fraction = _fraction(confirmed, file.bytes)
    return s.StepProgress(
        step="uploading",
        fraction=fraction if fraction is not None else reported or 0.0,
        confirmed_bytes=confirmed,
        total_bytes=file.bytes,
        bytes_per_second=speed,
        updated_at=updated,
    )


def progress(db: Session, scan: SceneScan) -> s.ScanProgress:
    if scan.stopped_at is None:
        base = s.StepProgress(step="preparing", updated_at=_latest(scan.started_at))
    else:
        job = build_job(db, scan)
        base = job_progress(db, job) if job is not None else upload_progress(db, scan)
    improve = None
    if scan.improve_job_id and (job := db.get(Job, scan.improve_job_id)) is not None:
        improve = job_progress(db, job)
    return s.ScanProgress(**base.model_dump(), improve=improve)
