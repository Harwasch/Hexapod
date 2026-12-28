"""Models of a scan while it is still being recorded."""

from __future__ import annotations

import threading
import time
import uuid
from datetime import timedelta
from pathlib import Path
from uuid import UUID

import pytest
from fastapi import BackgroundTasks
from sqlalchemy import select, update
from sqlalchemy.orm import Session, sessionmaker

from app.config import Settings
from app.models import BundleSegment, Capture, CaptureFile, Job
from app.models.base import utcnow
from app.models.enums import CaptureKind, RunStatus, UploadStatus
from app.models.scene import Scene, SceneScan
from app.schemas.capture import CaptureCreate
from app.services import full_delete, live_build, phone_access, scan_build
from app.services.captures import list_captures
from app.storage import S3Storage
from app.worker import mesh_publish
from app.worker.loop import cpu_only_recipes
from app.worker.runner import JobSupervisor
from tests.test_scan_mesh import levels, mesh_place, meshes
from tests.test_worker import config
from tests.test_worker_stops import claimed

ON = Settings(live_mesh_daily=10)


@pytest.fixture(autouse=True)
def _photos(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("HEX_PHONE_PHOTOS", "1")


def recording(db: Session) -> tuple[Scene, SceneScan]:
    head, scan, capture = mesh_place(db)
    scan.capture_id = scan.stopped_at = None
    head.version = 7
    db.flush()
    db.delete(capture)
    db.commit()
    return head, scan


def segment(db: Session, scan: SceneScan, names: list[str]) -> UUID:
    row = BundleSegment(
        id=uuid.uuid4(),
        bundle_id=scan.id,
        device_hash=scan.device_hash,
        storage_key=f"captures/bundles/{scan.id}/live/{uuid.uuid4()}.hexseg",
        bytes=10,
        members=[{"path": name, "bytes": 1} for name in names],
        status=UploadStatus.COMPLETE,
    )
    db.add(row)
    db.commit()
    return row.id


def photos(db: Session, scan: SceneScan, start: int, stop: int) -> UUID:
    for n in range(start, stop):
        last = segment(db, scan, [f"photo_{n:08d}.jpg", f"photo_{n:08d}.json"])
    return last


def test_rounds_come_at_doubling_photo_counts_and_one_at_a_time(db: Session) -> None:
    _, scan = recording(db)
    assert live_build.consider(db, ON, scan.id, photos(db, scan, 0, 29)) is None
    last = photos(db, scan, 29, 30)
    assert live_build.consider(db, Settings(), scan.id, last) is None
    first = live_build.consider(db, ON, scan.id, last)
    assert first is not None and first.recipe == "live-mesh"
    # The same photo again, and a due round while the first one still runs.
    assert live_build.consider(db, ON, scan.id, last) is None
    last = photos(db, scan, 30, 125)
    assert live_build.consider(db, ON, scan.id, last) is None
    first.status = RunStatus.COMPLETE
    db.commit()
    second = live_build.consider(db, ON, scan.id, last)
    assert second is not None and second.capture_id == first.capture_id
    assert live_build.through(db, second.capture_id, second.id) == 7
    second.status = RunStatus.ERROR
    db.commit()
    assert live_build.consider(db, ON, scan.id, photos(db, scan, 125, 130)) is None


def test_no_round_after_stop_or_over_the_days_limit(db: Session) -> None:
    _, scan = recording(db)
    last = photos(db, scan, 0, 30)
    db.add(
        Job(
            id=uuid.uuid4(),
            capture_id=mesh_place(db)[2].id,
            recipe="live-mesh",
            recipe_version="1",
            status=RunStatus.COMPLETE,
        )
    )
    db.commit()
    assert live_build.consider(db, Settings(live_mesh_daily=1), scan.id, last) is None
    scan.stopped_at = utcnow()
    db.commit()
    assert live_build.consider(db, ON, scan.id, last) is None


def test_a_round_reads_photos_and_depth_but_not_the_movie(db: Session) -> None:
    _, scan = recording(db)
    last = photos(db, scan, 0, 30)
    depth = segment(db, scan, ["depth_00000001.f32z", "depth_00000001.u8z"])
    movie = segment(db, scan, ["rgb.mov.part_00000000"])
    job = live_build.consider(db, ON, scan.id, last)
    assert job is not None
    read = {key: photo for key, _, photo in live_build.members(db, job.capture)}
    assert len(read) == 31 and read[depth] is False and read[last] is True and movie not in read


def test_each_model_gives_way_to_a_better_one(
    db: Session, sessions: sessionmaker[Session], tmp_path: Path
) -> None:
    head, scan = recording(db)
    first = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert first is not None
    assert mesh_publish.publish_quick(
        db, first.capture_id, first.id, levels(tmp_path / "a", [0, 1])
    )
    first.status = RunStatus.COMPLETE
    db.commit()
    shown = meshes(db, head)
    assert all(e.evidence_refs[-1] == "through:7" for e in shown.values()) and len(shown) == 2
    second = live_build.consider(db, ON, scan.id, photos(db, scan, 30, 60))
    assert second is not None
    assert mesh_publish.publish_quick(db, second.capture_id, second.id, levels(tmp_path / "b", [0]))
    db.commit()
    assert [str(second.id) in e.evidence_refs for e in meshes(db, head).values()] == [True]
    # After Stop: the quick build of the whole scan replaces the round, never the reverse.
    capture = mesh_place(db)[2]
    db.execute(update(SceneScan).where(SceneScan.capture_id == capture.id).values(capture_id=None))
    scan.capture_id = capture.id
    whole = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="photo-mesh", recipe_version="1")
    db.add(whole)
    db.commit()
    assert mesh_publish.publish_quick(db, capture.id, whole.id, levels(tmp_path / "c", [0]))
    late = mesh_publish.publish_quick(db, second.capture_id, second.id, levels(tmp_path / "d", [0]))
    assert late is None
    (final,) = meshes(db, head).values()
    assert final.evidence_refs == [str(scan.sensor_id), str(scan.id), str(whole.id)]


def test_the_worker_shows_a_round_of_a_scan_without_an_archive(
    db: Session, sessions: sessionmaker[Session], storage: S3Storage, tmp_path: Path
) -> None:
    head, scan = recording(db)
    job = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert job is not None
    for _, key, _ in live_build.members(db, job.capture):
        storage.put_object(key, b"segment", "application/octet-stream")
    job.recipe = "t-quick"
    db.commit()
    claimed(sessions, job)
    JobSupervisor(sessions, storage, config(tmp_path)).run(job.id)
    db.expire_all()
    assert len(meshes(db, head)) == 2


def test_the_last_round_runs_beside_the_whole_build(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, scan, capture = mesh_place(db)
    capture.metadata_ = {"bundleFormat": "hex-capture-v1", "origin": phone_access.ORIGIN}
    capture.files.append(
        CaptureFile(
            filename="capture.hexcap",
            content_type="application/x-hex-capture",
            storage_key=f"captures/{capture.id}/capture.hexcap",
            bytes=5,
            status=UploadStatus.COMPLETE,
        )
    )
    scan.stopped_at = None
    db.commit()
    waiting = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert waiting is not None
    scan.stopped_at = utcnow()
    db.commit()
    monkeypatch.setattr(scan_build, "get_settings", lambda: ON)
    scan_build.dispatch_mesh(db, scan, BackgroundTasks())
    db.commit()
    whole = db.get(Job, scan.build_job_id)
    assert whole is not None and whole.params == {"quick": {"enabled": False}}
    assert waiting.status is RunStatus.CANCELLED
    last = db.scalars(select(Job).where(Job.recipe == "live-mesh", Job.id != waiting.id)).one()
    assert last.status is RunStatus.NOT_STARTED and last.capture_id == waiting.capture_id


def test_the_whole_build_makes_its_own_quick_model_otherwise(db: Session) -> None:
    _, scan = recording(db)
    assert live_build.after_stop(db, ON, scan) is False
    job = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert job is not None
    job.status = RunStatus.IN_PROGRESS
    db.commit()
    assert live_build.after_stop(db, ON, scan) is False
    assert job.status is RunStatus.IN_PROGRESS
    job.status = RunStatus.COMPLETE
    assert live_build.after_stop(db, Settings(), scan) is False


def test_rounds_are_hidden_from_uploads_and_deleted_with_the_scan(
    db: Session, storage: S3Storage
) -> None:
    head, scan = recording(db)
    job = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert job is not None
    assert list_captures(db, owners=[head.owner_id]) == []
    key = f"runs/{job.id}/stages/normalize/frames/a.jpg"
    storage.put_object(key, b"photo", "image/jpeg")
    receipt = full_delete.purge_scan_upload(db, scan, [storage], head.owner_id)
    db.commit()
    assert receipt is not None and receipt.counts["objectsRemaining"] == 0
    assert storage.head_object(key) is None
    assert db.scalar(select(Capture)) is None


def test_a_rounds_files_go_after_two_days(db: Session, storage: S3Storage) -> None:
    _, scan = recording(db)
    job = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert job is not None
    key = f"runs/{job.id}/a"
    storage.put_object(key, b"x", "text/plain")
    assert full_delete.purge_rounds(db, [storage]) == 0
    assert full_delete.purge_rounds(db, [storage], utcnow() + timedelta(days=3)) == 1
    assert storage.head_object(key) is None and db.get(SceneScan, scan.id) is not None


def test_a_round_does_not_wait_behind_a_long_build() -> None:
    recipes = cpu_only_recipes()
    assert "live-mesh" in recipes and "photo-mesh" not in recipes


@pytest.mark.parametrize("field", ["liveScan", "liveRounds"])
def test_only_the_server_makes_live_captures(field: str) -> None:
    with pytest.raises(ValueError, match="made by the server"):
        CaptureCreate(name="a", kind=CaptureKind.VIDEO, metadata={field: str(uuid.uuid4())})
    with pytest.raises(ValueError, match="made by the server"):
        CaptureCreate(name="a", kind=CaptureKind.VIDEO, slug=f"live-{uuid.uuid4()}")
    assert CaptureCreate(name="a", kind=CaptureKind.VIDEO, slug="live-oak").slug == "live-oak"


def test_a_capture_that_only_says_it_is_live_is_not(db: Session) -> None:
    _, scan = recording(db)
    photos(db, scan, 0, 3)
    capture = Capture(
        slug="hex-other", name="other", kind=CaptureKind.VIDEO, metadata_={"liveScan": str(scan.id)}
    )
    db.add(capture)
    db.commit()
    assert not live_build.is_live(capture)
    assert live_build.scan_of(db, capture.id) is None


def test_a_round_that_ends_with_the_whole_build_does_not_replace_it(
    db: Session, sessions: sessionmaker[Session], tmp_path: Path
) -> None:
    """The whole build holds the place while it publishes; the round must look after that."""
    head, scan = recording(db)
    round_ = live_build.consider(db, ON, scan.id, photos(db, scan, 0, 30))
    assert round_ is not None
    capture = mesh_place(db)[2]
    db.execute(update(SceneScan).where(SceneScan.capture_id == capture.id).values(capture_id=None))
    scan.capture_id = capture.id
    whole = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="photo-mesh", recipe_version="1")
    db.add(whole)
    db.commit()
    asked = (round_.capture_id, round_.id, levels(tmp_path / "round", [0]))
    mesh_publish.publish(db, capture.id, whole.id, levels(tmp_path / "whole", [0]))
    shown: list[object] = []

    def late() -> None:
        with sessions() as other:
            shown.append(mesh_publish.publish_quick(other, *asked))
            other.commit()

    thread = threading.Thread(target=late)
    thread.start()
    time.sleep(1)
    assert not shown, "it waits for the place"
    db.commit()
    thread.join(timeout=30)
    assert shown == [None]
    (final,) = meshes(db, head).values()
    assert str(whole.id) in final.evidence_refs
