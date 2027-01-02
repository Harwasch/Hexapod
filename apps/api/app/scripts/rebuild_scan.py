"""Build a finished scan's model again with the recipe as it is now.

    python -m app.scripts.rebuild_scan --scan <uuid>           # dry run: says what it would queue
    python -m app.scripts.rebuild_scan --scan <uuid> --apply   # queues the paid build

The new model is a new version in the scan's place. The one shown stays until then, and for
good when the new one covers much less of the room (`mesh_publish.lost_too_much`). One scan's
build runs at a time; run again, this queues another.

It takes and prints scan ids, never upload ids: the workflow log is public.
"""

from __future__ import annotations

import argparse
import sys
import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.scene import Scene, SceneScan
from app.schemas.job import JobCreate
from app.services import capture_bundles, jobs, worker_wake
from app.services.errors import ConflictError, InvalidInputError, NotFoundError
from app.services.scan_build import MESH_RECIPE

#: The last line of a run that finished, for a caller over SSH.
DONE = "REBUILD-SCAN-OK"
#: The place already shows the scan's model: no first look to rush out.
PARAMS: dict[str, Any] = {"quick": {"enabled": False}}


def rebuild(db: Session, scan_id: uuid.UUID, *, apply: bool = False) -> Job | None:
    """The queued build, or None on a dry run. ConflictError, with no upload id, when refused."""
    scan = db.get(SceneScan, scan_id, with_for_update=True)
    place = db.get(Scene, scan.scene_id) if scan else None
    if scan is None or place is None or scan.deleted_at or place.deleted_at:
        raise ConflictError("no such scan")
    if scan.stopped_at is None or scan.capture_id is None or scan.sensor_id is None:
        raise ConflictError("not a finished scan")
    try:
        capture_bundles.completed_capture(db, scan.capture_id)
        busy = select(Job.id).where(
            Job.capture_id == scan.capture_id, Job.status.in_(jobs.ACTIVE_STATUSES)
        )
        if db.scalar(busy):
            raise ConflictError("a build is queued or running")
        if not apply:
            return None
        return jobs.create_job(db, scan.capture_id, JobCreate(recipe=MESH_RECIPE, params=PARAMS))
    except (ConflictError, InvalidInputError, NotFoundError) as error:
        # Their messages name the upload.
        text = str(error).replace(str(scan.capture_id), "its upload")
        raise ConflictError(text) from None


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(prog="python -m app.scripts.rebuild_scan")
    parser.add_argument("--scan", action="append", type=uuid.UUID, required=True)
    parser.add_argument("--apply", action="store_true", help="queue the build and wake the worker")
    args = parser.parse_args(argv)
    from app.db import get_session_factory

    for scan_id in dict.fromkeys(args.scan):
        with get_session_factory()() as db:
            try:
                job = rebuild(db, scan_id, apply=args.apply)
            except ConflictError as error:
                raise SystemExit(f"{scan_id}: {error}") from None
        if job is None:
            sys.stdout.write(f"{scan_id}: would queue a build; nothing written\n")
            continue
        sys.stdout.write(f"{scan_id}: build {job.id} queued\n")
        worker_wake.after_enqueue()
    sys.stdout.write(DONE + "\n")


if __name__ == "__main__":
    main()
