"""What a permanent deletion takes with it, in storage, in the place and on the worker."""

from __future__ import annotations

import uuid
from datetime import timedelta
from pathlib import Path

import pytest
from botocore.exceptions import ClientError
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.models import BundleSegment, Capture, CaptureFile, Job, JobStep
from app.models.account import DeletionReceipt
from app.models.base import utcnow
from app.models.enums import RunStatus, UploadStatus
from app.models.scene import Scene, ScenePreview, SceneScan
from app.models.scene_library import LibraryEntry
from app.services import blob_store, place_retention, retention_schedule, worker_wake
from app.storage import S3Storage
from app.worker import mesh_publish
from app.worker.disk import DiskGuard
from app.worker.loop import Worker
from app.worker.steps import REMOTE_CALLS
from tests.test_live_build import recording, segment
from tests.test_scan_mesh import levels, mesh_place, meshes
from tests.test_worker import config
from tests.test_worker_stops import workdir_with_scratch

OLD = place_retention.RETENTION + timedelta(days=1)


def purge(db: Session, storage: S3Storage) -> dict[str, int]:
    counts = place_retention.purge(db, write=True, stores=[storage])
    db.commit()
    db.expire_all()
    return counts


def put(storage: S3Storage, *keys: str) -> None:
    for key in keys:
        storage.put_object(key, b"x", "application/octet-stream")


def left(storage: S3Storage) -> list[str]:
    return sorted(o.key for o in storage.list_objects("").objects)


def test_a_purged_scan_takes_its_finished_model_out_of_the_kept_place(
    db: Session, storage: S3Storage, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(get_settings(), "preview_offload", True)
    monkeypatch.setattr(blob_store, "OFFLOAD_MIN_BYTES", 1)
    monkeypatch.setattr(blob_store, "get_storage", lambda: storage)
    head, scan, capture = mesh_place(db)
    for n, lods in enumerate(([0, 1], [0])):  # a rebuild leaves older versions behind
        mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / str(n), lods))
    focus = {"center": [0, 0, 0], "radius": 1}
    mesh_publish.publish(db, capture.id, uuid.uuid4(), levels(tmp_path / "f", [0], focus))
    db.commit()
    versions = list(db.scalars(select(ScenePreview.version)))
    assert len(versions) == 4 and len(left(storage)) == 4 and len(meshes(db, head)) == 2
    put(storage, *(f"scenes/{head.id}/mcp/mesh/{v}.glb" for v in versions))
    scan.deleted_at = utcnow() - OLD
    db.commit()
    assert meshes(db, head) == {}

    purge(db, storage)

    assert db.get(Scene, head.id) is not None and db.scalar(select(SceneScan)) is None
    assert meshes(db, head) == {}
    assert db.scalar(select(ScenePreview)) is None and left(storage) == []


@pytest.mark.parametrize("whole", [False, True])
def test_live_uploads_go_even_when_the_archive_never_came(
    db: Session, storage: S3Storage, whole: bool
) -> None:
    head, scan = recording(db)
    row = db.get(BundleSegment, segment(db, scan, ["depth_00000001.f32z"]))
    assert row is not None
    row.promised = True
    half = db.get(BundleSegment, segment(db, scan, ["depth_00000002.f32z"]))
    assert half is not None
    half.status = UploadStatus.IN_PROGRESS
    half.upload_id = storage.create_multipart(half.storage_key, "application/x")
    started = (half.storage_key, half.upload_id)
    put(storage, row.storage_key, f"captures/bundles/{scan.id}/live/stray.hexseg")
    scan.deleted_at = scan.stopped_at = utcnow() - OLD
    if whole:
        head.deleted_at = scan.deleted_at
    subject = head.id if whole else scan.id
    db.commit()

    purge(db, storage)

    assert left(storage) == [] and db.scalar(select(BundleSegment)) is None
    with pytest.raises(ClientError, match="NoSuchUpload"):
        storage.has_parts(*started)
    receipt = db.scalar(select(DeletionReceipt).where(DeletionReceipt.subject_id == subject))
    assert receipt is not None and receipt.counts["objects"] == 2


def test_an_upload_not_yet_linked_to_its_scan_goes_too(db: Session, storage: S3Storage) -> None:
    _, scan = recording(db)
    capture = Capture(slug=f"hex-{scan.id}", name="Office", kind="video")
    key = f"captures/{uuid.uuid4()}/capture.hexcap"
    capture.files.append(
        CaptureFile(
            filename="capture.hexcap",
            storage_key=key,
            status=UploadStatus.IN_PROGRESS,
            upload_id=storage.create_multipart(key, "application/x"),
        )
    )
    db.add(capture)
    scan.deleted_at = scan.stopped_at = utcnow() - OLD
    db.commit()
    purge(db, storage)
    assert db.scalar(select(Capture)) is None


@pytest.mark.parametrize("whole", [False, True])
def test_a_running_build_is_stopped_before_its_files_are_swept(
    db: Session, storage: S3Storage, whole: bool
) -> None:
    head, scan, capture = mesh_place(db)
    job = Job(
        capture_id=capture.id,
        recipe="photo-mesh",
        recipe_version="1",
        status=RunStatus.IN_PROGRESS,
        claimed_at=utcnow(),
        claimed_by="worker-a",
        lease_expires_at=utcnow() + timedelta(minutes=1),
    )
    db.add(job)
    db.flush()
    step = JobStep(
        job_id=job.id,
        stage_id="mesh",
        ordinal=0,
        impl="x",
        status=RunStatus.IN_PROGRESS,
        metrics={REMOTE_CALLS: {"gpu": {"id": "call"}}},
    )
    db.add(step)
    scan.deleted_at = utcnow() - OLD
    if whole:
        head.deleted_at = scan.deleted_at
    db.commit()
    job_id, scan_id = job.id, scan.id
    put(storage, f"runs/{job_id}/mesh/a.glb")

    assert purge(db, storage)["waiting"] == 1
    assert db.get(SceneScan, scan_id) is not None and len(left(storage)) == 1
    job = db.get_one(Job, job_id)
    assert job.status is RunStatus.CANCELLED

    # The worker let go, but the remote call is still to be cancelled.
    job.lease_expires_at = None
    job.finished_at = utcnow() - timedelta(hours=2)
    db.commit()
    assert purge(db, storage)["waiting"] == 1

    db.get_one(JobStep, step.id).metrics = {}
    db.commit()
    assert "waiting" not in purge(db, storage)
    assert db.get(SceneScan, scan_id) is None and db.get(Job, job_id) is None
    assert left(storage) == []


def test_a_build_that_never_started_does_not_delay_the_purge(
    db: Session, storage: S3Storage
) -> None:
    _, scan, capture = mesh_place(db)
    db.add(Job(capture_id=capture.id, recipe="photo-mesh", recipe_version="1"))
    scan.deleted_at = utcnow() - OLD
    db.commit()
    assert "waiting" not in purge(db, storage)
    assert db.scalar(select(Job)) is None


def test_the_agents_copies_go_with_a_place(db: Session, storage: S3Storage) -> None:
    head, scan, _ = mesh_place(db)
    head.deleted_at = scan.deleted_at = utcnow() - OLD
    db.commit()
    put(
        storage,
        f"scenes/{head.id}/mcp/frames/3/image.jpg",
        f"scenes/{head.id}/agent/judge/a/0-photo.jpg",
        f"scenes/{uuid.uuid4()}/mcp/frames/3/image.jpg",
    )
    purge(db, storage)
    assert len(left(storage)) == 1


def test_the_agents_copies_of_a_scan_go_with_it_and_others_stay(
    db: Session, storage: S3Storage
) -> None:
    head, scan, _ = mesh_place(db)
    root = f"scenes/{head.id}"
    ours, theirs = f"kf:{scan.sensor_id}:1", f"kf:{uuid.uuid4()}:1"

    def judged(run: str, *refs: str) -> dict[str, object]:
        rows = [
            {
                "ref": ref,
                "photo": f"{root}/agent/judge/{run}/{i}-photo.jpg",
                "render": f"{root}/agent/judge/{run}/{i}-render.jpg",
            }
            for i, ref in enumerate(refs)
        ]
        overlay = f"{root}/mcp/feedback/{run}/0.png"
        put(storage, overlay, *(row[k] for row in rows for k in ("photo", "render")))
        return {"at": "", "renders": rows, "overlays": [overlay], "regions": []}

    for run, refs in (("mixed", (ours, theirs)), ("other", (theirs,))):
        db.add(
            LibraryEntry(
                scene_id=head.id,
                kind="agent",
                key=f"judge/{run}",
                version=1,
                data=judged(run, *refs),
            )
        )
    scan.deleted_at = utcnow() - OLD
    db.commit()
    purge(db, storage)
    kept = db.get_one(LibraryEntry, (head.id, "agent", "judge/mixed", 1)).data
    assert [row["ref"] for row in kept["renders"]] == [theirs] and kept["overlays"] == []
    assert left(storage) == sorted(
        [
            f"{root}/agent/judge/mixed/1-photo.jpg",
            f"{root}/agent/judge/mixed/1-render.jpg",
            f"{root}/agent/judge/other/0-photo.jpg",
            f"{root}/agent/judge/other/0-render.jpg",
            f"{root}/mcp/feedback/other/0.png",
        ]
    )


def test_the_worker_forgets_a_deleted_run_with_room_to_spare(
    db: Session, sessions: sessionmaker[Session], storage: S3Storage, tmp_path: Path
) -> None:
    _, _, capture = mesh_place(db)
    job = Job(capture_id=capture.id, recipe="x", recipe_version="1", status=RunStatus.COMPLETE)
    db.add(job)
    db.commit()
    cfg = config(tmp_path)
    root = cfg.workdir_root
    gone = uuid.uuid4()
    for run in (job.id, gone):
        workdir_with_scratch(root, run)
        (root / f"{run}.sandbox").mkdir()
    (root / "reaper.sandbox").mkdir()
    Worker(sessions, storage, cfg).run_forever(max_jobs=0)
    assert sorted(p.name for p in root.iterdir()) == sorted(
        [str(job.id), f"{job.id}.sandbox", "reaper.sandbox"]
    )
    assert DiskGuard(sessions, tmp_path / "none", min_free_gb=0, evict_after_days=1).forget() == []


def test_the_worker_is_woken_only_when_a_pass_left_it_something(
    db: Session, storage: S3Storage, monkeypatch: pytest.MonkeyPatch
) -> None:
    woken: list[str] = []
    monkeypatch.setattr(worker_wake, "after_purge", lambda: woken.append("worker"))
    monkeypatch.setattr(retention_schedule, "get_storage", lambda: storage)
    _, scan, capture = mesh_place(db)
    db.commit()
    retention_schedule.sweep(db, [storage], write=True)
    assert woken == []
    db.add(Job(capture_id=capture.id, recipe="x", recipe_version="1", status=RunStatus.COMPLETE))
    scan.deleted_at = utcnow() - OLD
    db.commit()
    retention_schedule.sweep(db, [storage], write=True)
    assert woken == ["worker"]
