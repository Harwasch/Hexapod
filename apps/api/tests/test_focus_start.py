"""A Focus area run takes its photos and cameras from the scan's finished build."""

from __future__ import annotations

import shutil
import struct
import uuid
from pathlib import Path
from typing import Any

import numpy as np
import pytest
from sqlalchemy.orm import Session, sessionmaker

from app.models import Capture, Job
from app.models.enums import RunStatus
from app.models.job import Artifact, JobStep
from app.models.scene import Scene, SceneScan
from app.storage import S3Storage
from app.worker import focus_start
from app.worker.child import load_impl_modules, resolve_recipe
from app.worker.outputs import kind_for
from app.worker.pipeline_bridge import checksum_of, plan_recipe
from app.worker.runner import JobSupervisor
from tests.test_scan_mesh import mesh_place
from tests.test_worker import RECIPES, config, steps_by_stage
from tests.test_worker_stops import claimed

FOCUS = {"center": [0.0, 0.0, 2.0], "radiusM": 0.5}
Built = tuple[Scene, SceneScan, Capture, Job, Job]


def solved(directory: Path, facing: int, away: int) -> dict[str, Any]:
    """Cameras at the origin, `facing` of them looking down +z at a wall 2 m away and
    `away` the other way. Returns the LiDAR."""
    directory.mkdir(parents=True)
    camera = struct.pack("<IiQQ4d", 1, 1, 640, 480, 500.0, 500.0, 320.0, 240.0)
    (directory / "cameras.bin").write_bytes(struct.pack("<Q", 1) + camera)
    rows, lidar = [], {}
    for n in range(facing + away):
        turn = (1.0, 0.0, 0.0, 0.0) if n < facing else (0.0, 0.0, 1.0, 0.0)
        name = f"{n:05d}.jpg"
        rows.append(
            struct.pack("<I7dI", n + 1, *turn, 0.0, 0.0, 0.0, 1)
            + name.encode()
            + b"\0"
            + struct.pack("<Q", 0)
        )
        lidar[f"{n:05d}.depth"] = np.full((48, 64), 2.0, np.float16)
        lidar[f"{n:05d}.confidence"] = np.full((48, 64), 2, np.uint8)
    (directory / "images.bin").write_bytes(struct.pack("<Q", len(rows)) + b"".join(rows))
    (directory / "points3D.bin").write_bytes(struct.pack("<Q", 0))
    return lidar


def built(
    db: Session, storage: S3Storage, tmp_path: Path, facing: int = 12, away: int = 8
) -> Built:
    """A scan with a finished build in the bucket and a queued Focus area run."""
    head, scan, capture = mesh_place(db)
    params = {"mesh": {"focus": FOCUS}, "quick": {"enabled": False}}
    done, job = (
        Job(id=uuid.uuid4(), capture_id=capture.id, recipe="t-focus", recipe_version="1", params=p)
        for p in ({}, params)
    )
    done.status = RunStatus.COMPLETE
    db.add_all([done, job])
    db.flush()
    scan.build_job_id, scan.improve_job_id, scan.improve_option = done.id, job.id, "area"
    files = tmp_path / "kept"
    lidar = solved(files / "poses", facing, away)
    np.savez(files / "lidar.npz", **lidar)
    (files / "frames").mkdir()
    for n in range(facing + away):
        (files / "frames" / f"{n:05d}.jpg").write_bytes(b"photo %d" % n)
    load_impl_modules(("tests.worker_stages",))
    for stage in plan_recipe(resolve_recipe("t-focus", str(RECIPES))).stages[:-1]:
        if stage.id == "quick":  # A build from before there was one.
            continue
        row = JobStep(
            job_id=done.id,
            stage_id=stage.id,
            ordinal=stage.index,
            impl=stage.impl.name,
            attempt=1,
            status=RunStatus.COMPLETE,
        )
        db.add(row)
        for decl in stage.impl.produces:
            path = files / decl.name
            if not path.exists():
                path.write_text("{}")
            key = f"runs/{done.id}/{stage.id}/{decl.name}"
            for member in path.rglob("*") if path.is_dir() else [path]:
                name = f"{key}/{member.relative_to(path)}" if path.is_dir() else key
                storage.put_object(name, member.read_bytes(), "application/octet-stream")
            row.artifacts.append(
                Artifact(
                    kind=kind_for(decl.name),
                    storage_key=key,
                    bytes=1,
                    checksum=checksum_of(path),
                )
            )
    db.commit()
    return head, scan, capture, done, job


def build_of(db: Session, job: Job) -> focus_start.Build | None:
    plan = plan_recipe(resolve_recipe("t-focus", str(RECIPES)))
    return focus_start.find(db, job, plan, job.params)


def test_the_run_starts_at_the_mesh(
    db: Session, sessions: sessionmaker[Session], storage: S3Storage, tmp_path: Path
) -> None:
    _, _, _, done, job = built(db, storage, tmp_path)
    claimed(sessions, job)
    assert JobSupervisor(sessions, storage, config(tmp_path)).run(job.id) == "complete"
    db.expire_all()
    rows = steps_by_stage(db, job.id)
    assert [rows[k].status for k in ("normalize", "pose", "mesh")] == [RunStatus.COMPLETE] * 3
    for stage in ("normalize", "pose"):
        assert (rows[stage].metrics or {})["startedFrom"] == str(done.id)
        # The build still owns its files.
        assert rows[stage].artifacts == []
    # The place already has its model: the quick build is passed over, on no machine.
    assert (rows["quick"].metrics or {})["skipped"] == "off"
    stages = config(tmp_path).workdir_for(job.id) / "stages"
    assert len(list((stages / "normalize/out/frames").iterdir())) == 20


def test_a_resumed_run_fetches_nothing_again(
    db: Session,
    sessions: sessionmaker[Session],
    storage: S3Storage,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    *_, job = built(db, storage, tmp_path)
    supervisor = JobSupervisor(sessions, storage, config(tmp_path))
    plan = plan_recipe(resolve_recipe("t-focus", str(RECIPES)))
    root = config(tmp_path).workdir_for(job.id)
    assert supervisor._start_from_build(db, job, plan, job.params, root)
    monkeypatch.setattr(focus_start, "fetch", lambda *_: pytest.fail("fetched again"))
    assert supervisor._start_from_build(db, job, plan, job.params, root)
    # The workdir went with its machine: the rows alone prove nothing.
    monkeypatch.undo()
    shutil.rmtree(root)
    assert supervisor._start_from_build(db, job, plan, job.params, root)
    assert (root / "stages/pose/step.json").is_file()


@pytest.mark.parametrize("change", ["file", "missing", "row", "failed", "no focus", "other"])
def test_anything_but_a_whole_build_means_the_full_run(
    db: Session, storage: S3Storage, tmp_path: Path, change: str
) -> None:
    _, scan, _, done, job = built(db, storage, tmp_path)
    prefix = f"runs/{done.id}"
    if change == "file":
        storage.put_object(f"{prefix}/pose/poses/points3D.bin", b"changed", "x/y")
    elif change == "missing":
        storage.delete_object(f"{prefix}/normalize/frames/00003.jpg")
    elif change == "row":
        row = steps_by_stage(db, done.id)["normalize"]
        row.artifacts = [a for a in row.artifacts if not a.storage_key.endswith("lidar.npz")]
    elif change == "failed":
        done.status = RunStatus.ERROR
    elif change == "no focus":
        job.params = {"mesh": {}}
    else:
        scan.build_job_id = None
    db.commit()
    build = build_of(db, job)
    assert (build is not None) == (change in ("file", "missing"))
    if build is not None:
        assert not focus_start.fetch(storage, build, tmp_path / "work")
        left = [p for p in (tmp_path / "work").rglob("*") if p.is_file()]
        assert left == []


@pytest.mark.parametrize(
    ("facing", "away", "enough"),
    [(12, 8, True), (12, 38, False), (40, 10, True), (0, 20, False)],
    ids=["all there are", "thinned and few", "thinned but many", "none"],
)
def test_a_thinned_build_needs_enough_photos_of_the_area(
    db: Session, storage: S3Storage, tmp_path: Path, facing: int, away: int, enough: bool
) -> None:
    *_, job = built(db, storage, tmp_path, facing, away)
    build = build_of(db, job)
    assert build is not None
    assert focus_start.fetch(storage, build, tmp_path / "work") is enough
