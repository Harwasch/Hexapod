"""Queue the full-resolution Photo pass (recipe photo-fullres) for one place's scans.

For a scan whose upload finished before the pass existed (the Office scan). Run on the
deployed API machine as user api with its own DATABASE_URL. Dry run unless --apply.
CPU only: it never queues training. The worker on Fly runs it and publishes the layer as
new revisions; the live photos stay until then and remain in the history.

    python -m app.scripts.fullres_photo --scene <place id> [--scan <scan id>] [--apply]
"""

from __future__ import annotations

import argparse
import sys
import uuid

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.enums import RunStatus
from app.models.scene import SceneScan
from app.schemas.job import JobCreate
from app.services import capture_bundles, jobs, worker_wake
from app.services.errors import ConflictError, NotFoundError
from app.services.scan_build import FULLRES_RECIPE


def scans(db: Session, scene_id: uuid.UUID, scan_id: uuid.UUID | None) -> list[SceneScan]:
    stmt = select(SceneScan).where(
        SceneScan.scene_id == scene_id,
        SceneScan.deleted_at.is_(None),
        SceneScan.quality == "fast",
        SceneScan.stopped_at.is_not(None),
        SceneScan.capture_id.is_not(None),
        SceneScan.sensor_id.is_not(None),
    )
    if scan_id is not None:
        stmt = stmt.where(SceneScan.id == scan_id)
    found = list(db.scalars(stmt.order_by(SceneScan.started_at)))
    if not found:
        raise NotFoundError("stopped Fast scan with an uploaded capture", scan_id or scene_id)
    return found


def queue(db: Session, scan: SceneScan, *, apply: bool = False) -> tuple[uuid.UUID, str]:
    """The pass's job id and its state, or "would queue". A failed run is retried in place."""
    assert scan.capture_id is not None
    cid = scan.capture_id
    capture_bundles.completed_capture(db, cid)
    job_id = uuid.uuid5(cid, FULLRES_RECIPE)
    existing = db.get(Job, job_id)
    if existing is not None and existing.status not in (RunStatus.ERROR, RunStatus.CANCELLED):
        return job_id, existing.status.value
    running = db.scalar(
        select(Job.id).where(Job.capture_id == cid, Job.status.in_(jobs.ACTIVE_STATUSES))
    )
    if running is not None:
        raise ConflictError(f"capture {cid} already has job {running} queued or running")
    if not apply:
        return job_id, "would queue" if existing is None else "would retry"
    job = jobs.create_on_demand(db, cid, JobCreate(recipe=FULLRES_RECIPE), retry_failed=True)
    return job.id, job.status.value


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=uuid.UUID, required=True)
    parser.add_argument("--scan", type=uuid.UUID)
    parser.add_argument("--apply", action="store_true", help="queue and wake the worker")
    args = parser.parse_args(argv)
    from app.db import get_session_factory

    woke = False
    with get_session_factory()() as db:
        for scan in scans(db, args.scene, args.scan):
            job_id, status = queue(db, scan, apply=args.apply)
            sys.stdout.write(f"scan {scan.id} capture {scan.capture_id}: job {job_id} ({status})\n")
            woke |= args.apply and status in {s.value for s in jobs.ACTIVE_STATUSES}
    if woke:
        worker_wake.after_enqueue()
    if not args.apply:
        sys.stdout.write("dry run; nothing written and no worker wake requested\n")
    sys.stdout.write("FULLRES-PHOTO-OK\n")


if __name__ == "__main__":
    main()
