"""Queue the full-resolution Photo pass (recipe photo-fullres) for one place's scans.

For a scan whose upload finished before the pass existed (the Office scan). Run on the
deployed API machine as user api with its own DATABASE_URL. Dry run unless --apply.
CPU only: it never queues training. The worker on Fly runs it and publishes the layer as
new revisions; the live photos stay until then and remain in the history.

    python -m app.scripts.fullres_photo --scene <place id> [--scan <scan id>] [--apply]
    python -m app.scripts.fullres_photo --scene <place id> --scan <scan id> --undo [--apply]

Undo appends the original live revisions and tombstones the capture layer in one
transaction. The completed job stays complete, so a repeated Build cannot undo the undo.
"""

from __future__ import annotations

import argparse
import base64
import sys
import uuid
from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Job
from app.models.base import utcnow
from app.models.enums import RunStatus
from app.models.scene import Revision, ScenePreview, SceneScan
from app.schemas import scene as s
from app.schemas.job import JobCreate
from app.services import audit, capture_bundles, jobs, worker_wake
from app.services.errors import ConflictError, NotFoundError
from app.services.scan_build import FULLRES_RECIPE, active_scan_owner
from app.services.scene_history import publisher, visible_elements


def scans(db: Session, scene_id: uuid.UUID, scan_id: uuid.UUID | None) -> list[SceneScan]:
    stmt = select(SceneScan).where(
        SceneScan.scene_id == scene_id,
        SceneScan.deleted_at.is_(None),
        SceneScan.quality.in_(("fast", "auto")),
        SceneScan.stopped_at.is_not(None),
        SceneScan.capture_id.is_not(None),
        SceneScan.sensor_id.is_not(None),
    )
    if scan_id is not None:
        stmt = stmt.where(SceneScan.id == scan_id)
    found = list(db.scalars(stmt.order_by(SceneScan.started_at)))
    if audit.enabled(db):
        found = [
            scan
            for scan in found
            if scan.capture_id and active_scan_owner(db, scan, scan.capture_id)
        ]
    if not found:
        raise NotFoundError("stopped scan with an uploaded capture", scan_id or scene_id)
    return found


def check_target(db: Session, scan: SceneScan, action: str | None = None) -> None:
    if not audit.enabled(db):
        return
    owner = scan.capture_id and active_scan_owner(
        db, scan, scan.capture_id, lock=action is not None
    )
    if not owner:
        raise NotFoundError("scan", scan.id)
    if action is not None:
        db.info["audit"] = {"actor_kind": "staff"}
        audit.record(db, owner, action, scan.id)


def queue(db: Session, scan: SceneScan, *, apply: bool = False) -> tuple[uuid.UUID, str]:
    """The pass's job id and its state, or "would queue". A failed run is retried in place."""
    assert scan.capture_id is not None
    check_target(db, scan)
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
    check_target(db, scan, "scan.photos.queued")
    job = jobs.create_on_demand(db, cid, JobCreate(recipe=FULLRES_RECIPE), retry_failed=True)
    return job.id, job.status.value


def undo(db: Session, scan: SceneScan, *, apply: bool = False) -> int:
    """Reverse one unmodified swap by appending revisions, never erasing history."""
    from app.api.v1.scenes import append, scene

    check_target(db, scan)
    head = scene(db, scan.scene_id, lock=True)
    db.refresh(scan, with_for_update=True)
    if scan.scene_id != head.id or scan.deleted_at or not scan.sensor_id:
        raise ConflictError("Scan moved or deleted")
    sid = str(scan.sensor_id)
    now = utcnow()
    full = {
        e.id: e
        for e in visible_elements(db, head.id, now, now, include_unregistered=True)
        if e.layer == "photo" and publisher(e.id) == sid and e.source == "capture"
    }
    stamps = {e.created_at for e in full.values()}
    if len(stamps) != 1 or not any(
        e.class_name == "keyframe" and e.evidence_refs == [sid, str(scan.id)] for e in full.values()
    ):
        raise ConflictError("No intact capture layer to undo")
    # The publish wrote every upsert and tombstone at one belief AND effective
    # instant. A place transfer preserves effective time but changes belief time.
    (at,) = stamps
    group = list(
        db.scalars(select(Revision).where(Revision.scene_id == head.id, Revision.created_at == at))
    )
    if (
        {r.version for r in group if r.op == "upsert"} != {e.version for e in full.values()}
        or any(r.effective_at != at or publisher(r.element_id or "") != sid for r in group)
        or db.scalar(
            select(Revision.version)
            .where(
                Revision.scene_id == head.id,
                Revision.element_id.in_([r.element_id for r in group]),
                Revision.version > max(r.version for r in group),
            )
            .limit(1)
        )
    ):
        raise ConflictError("Evidence changed since publication")
    removed = {r.element_id for r in group if r.op == "remove"}
    previous = {
        e.id: e
        for e in visible_elements(
            db, head.id, at, at - timedelta(microseconds=1), include_unregistered=True
        )
        if e.id in removed and e.layer == "photo" and e.source != "capture"
    }
    if previous.keys() != removed:
        raise ConflictError("Original photos unavailable")
    with db.begin_nested():
        for item in previous.values():
            preview = db.get(ScenePreview, (head.id, item.version))
            if preview is None:
                raise ConflictError("Missing live preview")
            if apply:
                element = s.ElementCreate.model_validate(
                    item.model_dump(exclude={"version", "created_at", "superseded_at"})
                )
                append(
                    db,
                    head,
                    s.RevisionCreate(
                        op="upsert",
                        element=element,
                        expected_version=0,
                        preview_base64=base64.b64encode(preview.content).decode(),
                    ),
                    now,
                )
        if apply:
            for item in full.values():
                append(
                    db,
                    head,
                    s.RevisionCreate(
                        op="remove",
                        id=item.id,
                        expected_version=item.version,
                    ),
                    now,
                )
    if apply:
        check_target(db, scan, "scan.photos.restored")
        db.commit()
    return len(previous)


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--scene", type=uuid.UUID, required=True)
    parser.add_argument("--scan", type=uuid.UUID)
    parser.add_argument("--apply", action="store_true", help="commit the requested changes")
    parser.add_argument("--undo", action="store_true", help="restore a scan's live previews")
    args = parser.parse_args(argv)
    if args.undo and not args.scan:
        parser.error("--undo requires --scan")
    from app.db import get_session_factory

    woke = False
    with get_session_factory()() as db:
        for scan in scans(db, args.scene, args.scan):
            if args.undo:
                count = undo(db, scan, apply=args.apply)
                action = "restored" if args.apply else "would restore"
                sys.stdout.write(f"scan {scan.id}: {action} {count} live elements\n")
                continue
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
