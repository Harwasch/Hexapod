"""The quick build is in the place while the full one still runs."""

from __future__ import annotations

import json
import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.models import Job, JobStep
from app.models.enums import RunStatus
from app.services import scan_build
from app.storage import S3Storage
from app.worker import mesh_publish
from app.worker.runner import JobSupervisor
from tests.test_scan_mesh import levels, mesh_place, meshes
from tests.test_worker import config
from tests.test_worker_stops import claimed


def test_it_shows_at_once_and_stays_when_the_full_build_fails(
    db: Session, sessions: sessionmaker[Session], storage: S3Storage, tmp_path: Path
) -> None:
    head, scan, capture = mesh_place(db)
    job = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="t-quick", recipe_version="1")
    db.add(job)
    db.commit()
    claimed(sessions, job)
    # Its second stage always fails, so whatever is shown came before the end of the run.
    assert JobSupervisor(sessions, storage, config(tmp_path)).run(job.id) != "complete"
    db.expire_all()
    shown = meshes(db, head)
    assert sorted(shown) == [f"real:{scan.sensor_id}:lod{n}" for n in (0, 1)]


def test_a_refused_quick_build_does_not_stop_the_run(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    head, _, capture = mesh_place(db)

    def refuse(*_: Any) -> None:
        raise mesh_publish.MeshRefusedError("the scan moved")

    monkeypatch.setattr(mesh_publish, "publish_quick", refuse)
    job = Job(
        id=uuid.uuid4(),
        capture_id=capture.id,
        recipe="t-quick",
        recipe_version="1",
    )
    db.add(job)
    db.commit()
    claimed(sessions, job)
    supervisor = JobSupervisor(sessions, storage, config(tmp_path))
    supervisor.run(job.id)
    db.expire_all()
    # The run went on to its second stage, whose failure is the one it reports.
    after = db.get(Job, job.id)
    assert after is not None and "after" in str(after.error)
    assert not meshes(db, head)


def test_it_never_replaces_a_model_and_the_full_build_replaces_it(
    db: Session, tmp_path: Path
) -> None:
    head, _, capture = mesh_place(db)
    quick, full = uuid.uuid4(), uuid.uuid4()
    first = mesh_publish.publish_quick(db, capture.id, quick, levels(tmp_path / "a", [0, 1]))
    assert first is not None and len(meshes(db, head)) == 2
    mesh_publish.publish(db, capture.id, full, levels(tmp_path / "b", [0, 1]))
    before = meshes(db, head)
    assert all(str(full) in e.evidence_refs for e in before.values())
    again = mesh_publish.publish_quick(db, capture.id, quick, levels(tmp_path / "c", [0]))
    assert again is None and meshes(db, head) == before
    # A quick build that came to nothing changes nothing.
    assert mesh_publish.publish_quick(db, capture.id, quick, levels(tmp_path / "d", [])) is None


@pytest.mark.parametrize(
    ("first", "final", "stays"),
    [(0.98, 0.55, True), (0.98, 0.95, False), (0.98, None, False), (None, 0.4, False)],
)
def test_a_final_model_that_lost_the_room_leaves_the_first_one(
    db: Session, tmp_path: Path, first: float | None, final: float | None, stays: bool
) -> None:
    head, _, capture = mesh_place(db)

    def job(**covered: float | None) -> uuid.UUID:
        row = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="photo-mesh", recipe_version="1")
        db.add(row)
        db.flush()
        for ordinal, (stage, share) in enumerate(covered.items()):
            metrics = {} if share is None else {"lidarCovered": share}
            db.add(
                JobStep(job_id=row.id, stage_id=stage, ordinal=ordinal, impl="x", metrics=metrics)
            )
        row.status = RunStatus.IN_PROGRESS if "quick" in covered else RunStatus.COMPLETE
        db.flush()
        return row.id

    build = job(quick=first, mesh=final)
    mesh_publish.publish_quick(db, capture.id, build, levels(tmp_path / "a", [0, 1]))
    reason = mesh_publish.lost_too_much(db, capture.id, build)
    assert (reason is not None) is stays
    if reason:
        mesh_publish.hold_back(db, build, reason)
        row = db.get(Job, build)
        assert row
        row.status = RunStatus.COMPLETE
        db.flush()
        # A later build is held against the first model too, not the one that never showed.
        worse, better = job(mesh=0.6), job(mesh=0.97)
        assert mesh_publish.lost_too_much(db, capture.id, worse) is not None
        assert mesh_publish.lost_too_much(db, capture.id, better) is None
    assert len(meshes(db, head)) == 2


@pytest.mark.parametrize(
    ("held", "refused", "corrected"),
    [(True, True, True), (False, True, False), (True, False, True), (False, False, True)],
)
def test_photos_follow_the_path_of_the_model_that_shows(
    db: Session, tmp_path: Path, held: bool, refused: bool, corrected: bool
) -> None:
    """The first model stands on the corrected path even when the camera step refused it."""
    _, _, capture = mesh_place(db)

    def build(*words: bool) -> uuid.UUID:
        row = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="photo-mesh", recipe_version="1")
        db.add(row)
        db.flush()
        told = [{"truePath": json.dumps({"corrected": word})} for word in words]
        for ordinal, (stage, metrics) in enumerate(
            zip(("normalize", "pose", "mesh"), [*told, {}], strict=True)
        ):
            db.add(
                JobStep(job_id=row.id, stage_id=stage, ordinal=ordinal, impl="x", metrics=metrics)
            )
        row.status = RunStatus.COMPLETE
        db.flush()
        return row.id

    first = build(True, not refused)
    mesh_publish.publish_quick(db, capture.id, first, levels(tmp_path / "a", [0, 1]))
    if held:
        mesh_publish.hold_back(db, first, "it covers 61% of the LiDAR, the model shown 100%")
    else:
        mesh_publish.publish(db, capture.id, first, levels(tmp_path / "b", [0, 1]))
    db.flush()
    assert scan_build.path_corrected(db, capture.id) is corrected
    # A later build that never shows changes nothing.
    mesh_publish.hold_back(db, build(False, False), "worse")
    db.flush()
    assert scan_build.path_corrected(db, capture.id) is corrected


def test_before_final_publication_the_normalize_path_still_shows(
    db: Session, tmp_path: Path
) -> None:
    _, _, capture = mesh_place(db)
    job = Job(id=uuid.uuid4(), capture_id=capture.id, recipe="photo-mesh", recipe_version="1")
    db.add(job)
    db.flush()
    for i, stage in enumerate(("normalize", "pose")):
        db.add(
            JobStep(
                job_id=job.id,
                stage_id=stage,
                ordinal=i,
                impl="x",
                metrics={"truePath": json.dumps({"corrected": i == 0})},
            )
        )
    db.flush()
    mesh_publish.publish_quick(db, capture.id, job.id, levels(tmp_path / "a", [0]))
    assert scan_build.path_corrected(db, capture.id)
