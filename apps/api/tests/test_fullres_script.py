"""The on-demand full-resolution pass for one place (scripts/fullres_photo.py)."""

from uuid import uuid4, uuid5

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Capture, CaptureFile, Job
from app.models.base import utcnow
from app.models.enums import CaptureKind, RunStatus, UploadStatus
from app.models.scene import Scene, SceneScan, Sensor
from app.scripts import fullres_photo as script
from app.services.errors import NotFoundError


def office(db: Session) -> tuple[Scene, SceneScan]:
    head = Scene(id=uuid4(), name="Office", phone_owned=True)
    phone = Sensor(id=uuid4(), scene_id=head.id, name="iPhone", kind="phone", simulated=False)
    capture = Capture(
        slug=f"hex-{uuid4()}",
        name="Office",
        kind=CaptureKind.VIDEO,
        metadata_={"bundleFormat": "hex-capture-v1"},
        files=[
            CaptureFile(
                filename="capture.hexcap",
                content_type="application/x-hex-capture",
                bytes=715,
                storage_key=f"captures/{uuid4()}/capture.hexcap",
                status=UploadStatus.COMPLETE,
            )
        ],
    )
    db.add_all([head, capture])
    db.flush()
    db.add(phone)
    db.flush()
    scan = SceneScan(
        id=uuid4(),
        scene_id=head.id,
        sensor_id=phone.id,
        capture_id=capture.id,
        quality="fast",
        stopped_at=utcnow(),
    )
    db.add(scan)
    db.commit()
    return head, scan


def test_dry_run_writes_nothing_and_apply_queues_one_cpu_job(db: Session) -> None:
    head, scan = office(db)
    (found,) = script.scans(db, head.id, None)
    assert scan.capture_id is not None
    expected = uuid5(scan.capture_id, "photo-fullres")
    assert script.queue(db, found, apply=False) == (expected, "would queue")
    assert db.scalar(select(Job)) is None
    assert script.queue(db, found, apply=True) == (expected, "not-started")
    assert script.queue(db, found, apply=True) == (expected, "not-started")
    (job,) = db.scalars(select(Job)).all()
    assert job.recipe == "photo-fullres" and job.params == {}
    job.status = RunStatus.ERROR
    db.commit()
    assert script.queue(db, found, apply=False) == (expected, "would retry")
    assert script.queue(db, found, apply=True)[1] == "not-started"


def test_unknown_scan_is_reported(db: Session) -> None:
    head, _ = office(db)
    with pytest.raises(NotFoundError):
        script.scans(db, head.id, uuid4())


@pytest.mark.parametrize("reason", ["high", "running", "deleted"])
def test_ineligible_scans_never_queue(db: Session, reason: str) -> None:
    from fastapi import BackgroundTasks

    from app.services import scan_build

    head, scan = office(db)
    if reason == "high":
        scan.quality = "high"
    elif reason == "running":
        scan.stopped_at = None
    else:
        scan.deleted_at = utcnow()
    db.commit()
    scan_build.dispatch_fullres(db, scan, BackgroundTasks())
    assert not db.scalar(select(Job))
    with pytest.raises(NotFoundError):
        script.scans(db, head.id, scan.id)
