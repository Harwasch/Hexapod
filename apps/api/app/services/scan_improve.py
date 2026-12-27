"""Higher quality (contracts §3) uses the existing mesh when its cache is available.

The options, their stage overrides and their price model live in the pipeline
(`tools/pipeline/mesh_estimate.py`: providers.py list prices x stated stage seconds), so
the price shown is computed from the same parameters the run gets. Each estimate is a
range, scaled by the scan's own length.

A request is refused when the run's high estimate is over the per-job dollar ceiling
(`WORKER_JOB_COST_CAP_USD`, the one the worker also enforces while it runs), when the
archive is not complete, or while another run of the capture is queued or running (one
job per capture, `uq_jobs_one_active_per_capture`). A focus centre arrives in the place
frame and goes to the pipeline in the capture (ARKit) frame, through the scan's pose.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
from uuid import uuid4

import numpy as np
from fastapi import BackgroundTasks
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import Settings
from app.models import Capture, Job
from app.models.scene import Scene, SceneScan
from app.schemas import scene as s
from app.schemas.job import JobCreate
from app.services import capture_bundles, jobs, phone_access, worker_wake
from app.services.errors import ConflictError, InvalidInputError
from app.services.relocalize import apply, matrix
from app.services.scan_build import MESH_RECIPE
from app.storage import ObjectStorage

if TYPE_CHECKING:  # pragma: no cover
    from types import ModuleType


def _estimator() -> ModuleType:
    try:
        from app.worker.pipeline_bridge import mesh_estimate
    except ModuleNotFoundError as error:
        raise ConflictError("Estimates unavailable") from error
    return mesh_estimate


def scan_seconds(scan: SceneScan) -> float:
    if scan.stopped_at is None:
        return 0.0
    return max(0.0, (scan.stopped_at - scan.started_at).total_seconds())


def _frames(
    db: Session, storage: ObjectStorage, scan: SceneScan, settings: Settings, *options: str
) -> dict[str, int]:
    if not scan.mesh_cache or not scan.capture_id:
        return {}
    from app.services import mesh_reuse
    from app.worker.pipeline_bridge import load_recipe

    capture = db.get(Capture, scan.capture_id)
    if not capture:
        return {}
    source = mesh_reuse.source(db, storage, capture, load_recipe(MESH_RECIPE))
    verified: set[str] = set()
    available = {}
    for option in options:
        entry = mesh_reuse.lookup(
            storage, scan, source, settings.mesh_cache_ttl_days, option, verified=verified
        )
        if entry:
            available[option] = int(entry["frames"])
    return available


def options(
    scan: SceneScan, db: Session, storage: ObjectStorage, settings: Settings
) -> s.ImproveOptions:
    estimator = _estimator()
    seconds = scan_seconds(scan)
    frames = _frames(db, storage, scan, settings, *(option.id for option in estimator.OPTIONS))
    found = []
    for option in estimator.OPTIONS:
        guess = estimator.estimate(option.id, seconds, cached_frames=frames.get(option.id))
        found.append(
            s.ImproveOption(
                id=option.id,
                label=option.label,
                usd=guess.usd,
                minutes=int(guess.minutes),
                needs_focus=option.needs_focus,
            )
        )
    return s.ImproveOptions(options=found)


def capture_focus(scan: SceneScan, focus: s.Focus) -> dict[str, Any]:
    """The focus sphere in the scan's capture frame, which is the pipeline's.

    A scene-frame centre goes through the inverse of the scan's place pose; a "scan"
    centre is already in the scan's ARKit frame, the capture frame.
    """
    centre = np.asarray(focus.center, dtype=float)
    if focus.frame == "scene":
        centre = apply(np.linalg.inv(matrix(list(scan.pose))), centre[None])[0]
    return {"center": [round(float(v), 6) for v in centre], "radiusM": float(focus.radius_m)}


def improve(
    db: Session,
    scan: SceneScan,
    value: s.ImproveRequest,
    settings: Settings,
    background: BackgroundTasks,
    storage: ObjectStorage,
) -> s.ImproveAccepted:
    """The caller holds the scan lock."""
    estimator = _estimator()
    option = estimator.BY_ID[value.option]
    if option.needs_focus and value.focus is None:
        raise InvalidInputError(f"{option.label} needs a focus")
    if not option.needs_focus and value.focus is not None:
        raise InvalidInputError(f"{option.label} takes no focus")
    if scan.stopped_at is None:
        raise ConflictError("Scan still recording")
    cid = scan.capture_id
    if not cid or not scan.sensor_id:
        raise ConflictError("Archive unavailable")
    guess = estimator.estimate(
        option.id,
        scan_seconds(scan),
        cached_frames=_frames(db, storage, scan, settings, option.id).get(option.id),
    )
    cap = settings.worker_job_cost_cap_usd
    if cap and guess.usd[1] > cap:
        raise ConflictError(f"Over the ${cap:g} per-job cost cap")
    capture_bundles.completed_capture(db, cid)
    place = db.get(Scene, scan.scene_id)
    if place and place.phone_owned:
        phone_access.check_run(db, phone_access.controlled_capture(db, cid, scan.device_hash))
    if db.scalar(select(Job.id).where(Job.capture_id == cid, Job.status.in_(jobs.ACTIVE_STATUSES))):
        raise ConflictError("Build in progress")
    focus = capture_focus(scan, value.focus) if value.focus is not None else None
    payload = JobCreate(recipe=MESH_RECIPE, params=estimator.params(option.id, focus))
    job_id = uuid4()
    # The deferred FK, the queued run and the option commit together.
    scan.improve_job_id = job_id
    scan.improve_option = option.id
    jobs.create_job(db, cid, payload, job_id=job_id)
    worker_wake.schedule(background)
    return s.ImproveAccepted(job_id=job_id, option=option.id, usd=guess.usd)
