"""The quick build is in the place while the full one still runs."""

from __future__ import annotations

import uuid
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.models import Job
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
